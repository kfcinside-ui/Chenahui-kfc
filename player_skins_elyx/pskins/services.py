"""Player Skins: services."""
import bisect
import colorsys
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import traceback
from base_plugin import BasePlugin
from android_utils import run_on_ui_thread, OnClickListener, R as JRunnable
from ui.settings import Header, Divider, Switch, Selector, Text
from ui.bulletin import BulletinHelper
from hook_utils import find_class, get_private_field
from file_utils import get_plugins_dir
from java import jfloat, jint, jlong, jarray, dynamic_proxy
from java.util import Locale
from org.telegram.messenger import ApplicationLoader, AndroidUtilities, MediaController, UserConfig, LocaleController, SharedConfig
from .core import *  # noqa
from .util import *  # noqa
from .icons import *  # noqa
from .media import *  # noqa


# ---------------------------------------------------------------- services

class ArtistPhotos:
    """Artist photos from the public Deezer search; only the artist name leaves the device."""

    @_t("ArtistPhotos.__init__")
    def __init__(self, directory):
        self.dir = directory
        try:
            os.makedirs(directory, exist_ok=True)
        except Exception:
            log_exc("photos dir")
        self.index = Store(os.path.join(directory, "index.json"), {})
        self.lock = threading.Lock()
        self.waiters = {}

    @staticmethod
    @_t("ArtistPhotos.norm", False, False)
    def norm(name):
        s = (name or "").casefold().replace("ё", "е")
        return "".join(ch for ch in s if ch.isalnum())

    @_t("ArtistPhotos.cached")
    def cached(self, name):
        rec = self.index.data.get(self.norm(name))
        if rec and rec.get("f"):
            path = os.path.join(self.dir, rec["f"])
            if os.path.exists(path):
                return path
        return None

    @_t("ArtistPhotos.request")
    def request(self, name, done):
        """Returns a cached file path now, or None and calls done(path) on the UI thread later."""
        n = self.norm(name)
        if not n:
            return None
        path = self.cached(name)
        if path:
            return path
        rec = self.index.data.get(n)
        if rec is not None:
            retry = 7 * DAY if rec.get("miss") else 600.0
            if time.time() - float(rec.get("t", 0)) < retry:
                return None
        with self.lock:
            first = n not in self.waiters
            self.waiters.setdefault(n, []).append(done)
        if first:
            _DThread(target=self._fetch, args=(name, n), name="PlayerSkins-photo", daemon=True).start()
        return None

    @_t("ArtistPhotos._fetch")
    def _fetch(self, name, n):
        fname = ""
        miss = False
        try:
            import requests
            resp = requests.get(DEEZER_SEARCH, params={"q": name, "limit": 5}, timeout=(5, 10))
            items = (resp.json().get("data") or []) if resp.status_code == 200 else []
            url = None
            miss = resp.status_code == 200
            for item in items:
                if self.norm(item.get("name", "")) == n:
                    url = item.get("picture_medium") or item.get("picture_big") or item.get("picture")
                    break
            if url and "/artist//" not in url:
                img = requests.get(url, timeout=(5, 15))
                data = img.content if img.status_code == 200 else b""
                if len(data) > 1000 and (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
                    fname = hashlib.md5(n.encode("utf-8")).hexdigest() + ".img"
                    with open(os.path.join(self.dir, fname), "wb") as f:
                        f.write(data)
                    miss = False
        except Exception as e:
            log("photo %r: %r" % (name, e))
            miss = False
        self.index.data[n] = {"f": fname, "t": time.time(), "miss": bool(miss and not fname)}
        self.index.save()
        with self.lock:
            waiters = self.waiters.pop(n, [])
        path = os.path.join(self.dir, fname) if fname else None
        for done in waiters:
            ui(lambda done=done: done(path))


class SleepTimer:
    MINUTES = (5, 10, 15, 30, 45, 60)

    @_t("SleepTimer.__init__")
    def __init__(self, plugin):
        self.p = plugin
        self.mode = None
        self.end_at = 0.0
        self.track = None
        self.ev = None

    @_t("SleepTimer.active")
    def active(self):
        return self.mode is not None

    @staticmethod
    @_t("SleepTimer.label", False, False)
    def label(minutes):
        return T("timer_hour") if minutes == 60 else T("timer_min") % minutes

    @_t("SleepTimer.remaining")
    def remaining(self):
        if self.mode == "track":
            return T("timer_track")
        if self.mode == "time":
            return T("timer_left") % max(1, int(math.ceil((self.end_at - time.time()) / 60.0)))
        return None

    @_t("SleepTimer.set")
    def set(self, minutes):
        """minutes > 0: pause after that long; -1: pause at the end of the current track; 0: turn off."""
        was = self.active()
        self._stop()
        if minutes == 0:
            if was:
                self.p.notify(T("timer_cancel"))
            self.p.timer_changed()
            return
        if minutes < 0:
            mo = playing()
            if mo is None:
                self.p.timer_changed()
                return
            self.mode = "track"
            self.track = msg_key(mo)
            text = T("timer_track")
        else:
            self.mode = "time"
            self.end_at = time.time() + minutes * 60.0
            text = self.label(minutes)
        ev = threading.Event()
        self.ev = ev
        _DThread(target=self._loop, args=(ev,), name="PlayerSkins-timer", daemon=True).start()
        log("sleep timer: %s" % text)
        self.p.notify(T("timer_set") % text)
        self.p.timer_changed()

    @_t("SleepTimer._stop")
    def _stop(self):
        if self.ev is not None:
            self.ev.set()
        self.ev = None
        self.mode = None

    @_t("SleepTimer._loop")
    def _loop(self, ev):
        while not ev.wait(0.5):
            try:
                if self.mode == "time" and time.time() >= self.end_at:
                    ui(lambda: self._fire(ev))
                    return
                if self.mode == "track":
                    mo = playing()
                    if mo is None:
                        continue
                    if msg_key(mo) != self.track:
                        ui(lambda: self._fire(ev))
                        return
                    duration = float(mo.getDuration())
                    if duration > 1 and duration - position_ms(mo) / 1000.0 <= 0.8:
                        ui(lambda: self._fire(ev))
                        return
            except Exception:
                log_exc("timer loop")

    @_t("SleepTimer._fire")
    def _fire(self, ev):
        if ev is not self.ev:
            return
        self._stop()
        mc = MediaController.getInstance()
        mo = mc.getPlayingMessageObject()
        if mo is not None and not as_bool(mc.isMessagePaused()):
            mc.pauseMessage(mo)
        log("sleep timer fired")
        self.p.notify(T("timer_fired"))
        self.p.timer_changed()

    @_t("SleepTimer.shutdown")
    def shutdown(self):
        self._stop()


__all__ = [
    'ArtistPhotos',
    'SleepTimer',
]
