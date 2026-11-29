import hashlib
import json
import math
import os
import queue
import random
import re
import threading
import time
import traceback
import zipfile
from collections import OrderedDict
from base_plugin import BasePlugin, MethodHook, MenuItemData, MenuItemType
try:
    from base_plugin import AppEvent
except Exception:
    AppEvent = None
from android_utils import log as _sdk_log, run_on_ui_thread, R as JRunnable
from client_utils import send_request, get_last_fragment
from ui.settings import Header, Divider, Switch, Selector, Input, Text
from ui.bulletin import BulletinHelper
from ui.alert import AlertDialogBuilder
from hook_utils import find_class
from file_utils import get_plugins_dir, ensure_dir_exists
from java import jfloat, jint, jlong, jarray
from java.lang import Integer, Long, Boolean
from java.util import ArrayList, Locale
from org.telegram.tgnet import TLRPC
from org.telegram.messenger import (
    ApplicationLoader,
    ChatObject,
    LocaleController,
    MediaController,
    MessageObject,
    MessagesController,
    MessagesStorage,
    NotificationCenter,
    SharedConfig,
    UserConfig,
)
from .core import *
from .storage import *


class NetError(Exception):
    pass
class Http:
    def __init__(self, name, min_interval, headers=None, timeout=(4.0, 8.0), fail_limit=3, cooldown=1800.0):
        self.name = name
        self.min_interval = min_interval
        self.headers = dict(headers or {})
        self.timeout = timeout
        self.fail_limit = fail_limit
        self.cooldown = cooldown
        self._lock = threading.Lock()
        self._last = 0.0
        self._session = None
        self.fails = 0
        self.open_until = 0.0
        self.ok_count = 0
        self.err_count = 0
        self.total_ms = 0.0
    def available(self):
        return time.time() >= self.open_until
    def _throttle(self):
        with self._lock:
            now = time.time()
            wait = self._last + self.min_interval - now
            self._last = now + max(0.0, wait)
        if wait > 0:
            time.sleep(wait)
    def _sess(self):
        if self._session is None:
            import requests
            s = requests.Session()
            s.headers.update(self.headers)
            self._session = s
        return self._session
    def _failed(self):
        self.err_count += 1
        self.fails += 1
        if self.fails >= self.fail_limit:
            self.fails = 0
            self.open_until = time.time() + self.cooldown
            wlog("%s: недоступен, пауза %d мин" % (self.name, self.cooldown / 60))
    def request(self, method, url, **kw):
        if not self.available():
            raise NetError(self.name + ": пауза после сбоев")
        self._throttle()
        t0 = time.time()
        try:
            r = self._sess().request(method, url, timeout=self.timeout, **kw)
        except Exception as e:
            self._session = None
            self._failed()
            raise NetError("%s: %s" % (self.name, type(e).__name__)) from None
        if r.status_code == 429 or r.status_code >= 500:
            self._failed()
            raise NetError("%s: HTTP %d" % (self.name, r.status_code))
        self.fails = 0
        self.ok_count += 1
        self.total_ms += (time.time() - t0) * 1000.0
        return r
    def json(self, method, url, **kw):
        r = self.request(method, url, **kw)
        try:
            return r.json()
        except Exception:
            self._failed()
            raise NetError(self.name + ": плохой ответ") from None
    def report(self):
        avg = self.total_ms / self.ok_count if self.ok_count else 0.0
        state = "ok" if self.available() else tl("пауза")
        return tl("%s: %s, успешно %d (среднее %.0f мс), сбоев %d") % (tl(self.name), state, self.ok_count, avg, self.err_count)
class LastFmError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, "Last.fm %s: %s" % (code, message))
        self.code = int(code or 0)
        self.message = message
def _as_list(x):
    if x is None:
        return []
    if isinstance(x, list):
        return x
    return [x]
class LastFm:
    URL = "https://ws.audioscrobbler.com/2.0/"
    def __init__(self, settings):
        self.settings = settings
        self.http = Http("Last.fm", 0.22, UA)
    @property
    def key(self):
        return str(self.settings("lfm_key", "") or "").strip()
    @property
    def secret(self):
        return str(self.settings("lfm_secret", "") or "").strip()
    @property
    def session(self):
        return str(self.settings("lfm_session", "") or "").strip()
    @property
    def enabled(self):
        return bool(self.settings("lfm_enabled", LFM_DEFAULT))
    def available(self):
        return self.enabled and bool(self.key)
    def can_scrobble(self):
        return self.enabled and bool(self.key and self.secret and self.session)
    def sign(self, params):
        s = "".join(k + str(params[k]) for k in sorted(params) if k not in ("format", "callback"))
        s += self.secret
        return hashlib.md5(s.encode("utf-8")).hexdigest()
    def call(self, method, params, signed=False, post=False):
        p = {k: v for k, v in params.items() if v is not None}
        p["method"] = method
        p["api_key"] = self.key
        if signed:
            p["api_sig"] = self.sign(p)
        p["format"] = "json"
        if post:
            j = self.http.json("POST", self.URL, data=p)
        else:
            j = self.http.json("GET", self.URL, params=p)
        if isinstance(j, dict) and "error" in j:
            raise LastFmError(j.get("error"), j.get("message"))
        return j
    def similar(self, artist, limit=40):
        j = self.call("artist.getSimilar", {"artist": artist, "limit": limit, "autocorrect": 1})
        out = []
        for x in _as_list((j.get("similarartists") or {}).get("artist")):
            try:
                out.append((x.get("name") or "", float(x.get("match") or 0)))
            except Exception:
                pass
        return out
    def info(self, artist):
        j = self.call("artist.getInfo", {"artist": artist, "autocorrect": 1})
        a = j.get("artist") or {}
        listeners = 0
        try:
            listeners = int((a.get("stats") or {}).get("listeners") or 0)
        except Exception:
            pass
        tags = [str(t.get("name", "")).lower() for t in _as_list((a.get("tags") or {}).get("tag")) if isinstance(t, dict)]
        return {"tags": tags, "l": listeners}
    def get_token(self):
        return self.call("auth.getToken", {}, signed=True).get("token")
    def get_session(self, token):
        s = self.call("auth.getSession", {"token": token}, signed=True).get("session") or {}
        return s.get("key"), s.get("name")
    def now_playing(self, artist, title, duration):
        p = {"artist": artist, "track": title, "sk": self.session}
        if duration:
            p["duration"] = int(duration)
        self.call("track.updateNowPlaying", p, signed=True, post=True)
    def scrobble(self, batch):
        p = {"sk": self.session}
        for i, (artist, title, ts, dur) in enumerate(batch[:50]):
            p["artist[%d]" % i] = artist
            p["track[%d]" % i] = title
            p["timestamp[%d]" % i] = int(ts)
            if dur:
                p["duration[%d]" % i] = int(dur)
        self.call("track.scrobble", p, signed=True, post=True)
class Deezer:
    URL = "https://api.deezer.com"
    def __init__(self):
        self.http = Http("Deezer", 0.15, UA)
    def _get(self, path, params=None):
        j = self.http.json("GET", self.URL + path, params=params or {})
        if isinstance(j, dict) and j.get("error"):
            raise NetError("Deezer: ошибка API")
        return j
    def _artist(self, name):
        data = self._get("/search/artist", {"q": name, "limit": 1}).get("data") or []
        return data[0] if data else None
    def artist_picture(self, name):
        for a in self._get("/search/artist", {"q": primary_artist(name), "limit": 3}).get("data") or []:
            if not same_artist(name, a.get("name")):
                continue
            url = a.get("picture_medium") or a.get("picture_big") or ""
            if url and "/artist//" not in url:
                return url
        return None
    def similar(self, name, limit=40):
        a = self._artist(name)
        if not a:
            return []
        data = self._get("/artist/%s/related" % a.get("id"), {"limit": limit}).get("data") or []
        n = max(1, len(data))
        return [(x.get("name") or "", round(1.0 - i / (n + 1.0), 3)) for i, x in enumerate(data)]
    def mood_tracks(self, query, playlists=4, tracks=300):
        out = []
        for pl in self._get("/search/playlist", {"q": query, "limit": playlists}).get("data") or []:
            for x in self._get("/playlist/%s/tracks" % pl.get("id"), {"limit": tracks}).get("data") or []:
                name = (x.get("artist") or {}).get("name")
                if name and x.get("title"):
                    out.append((name, x["title"]))
        return out
class Yandex:
    URL = "https://api.music.yandex.net"
    HEADERS = {
        "User-Agent": "Yandex-Music-API",
        "X-Yandex-Music-Client": "YandexMusicAndroid/24023621",
        "Accept-Language": "ru",
    }
    def __init__(self):
        self.http = Http("Яндекс Музыка", 0.34, self.HEADERS, fail_limit=5, cooldown=300.0)
    def _search(self, text, kind, size):
        j = self.http.json("GET", self.URL + "/search", params={
            "text": text, "type": kind, "page": 0, "pageSize": size, "nococrrect": "false",
        })
        result = (j.get("result") or {}) if isinstance(j, dict) else {}
        return (result.get(kind + "s") or {}).get("results") or []
    def track_labels(self, artist, title):
        return self.track_info(artist, title)[0]
    def track_info(self, artist, title):
        query = (primary_artist(artist) + " " + _clean_title(title)).strip()
        labels = []
        year = 0
        for x in self._search(query, "track", 5):
            if not same_title(title, x.get("title")):
                continue
            if not any(same_artist(artist, y.get("name")) for y in x.get("artists") or []):
                continue
            for album in x.get("albums") or []:
                g = album.get("genre")
                if g and g not in labels:
                    labels.append(g)
                y = album.get("year")
                if isinstance(y, int) and y > 1900:
                    year = min(year or y, y)
        labels.sort(key=lambda g: g in _Y_NOT_STYLE)
        return labels, year
    def artist_cover(self, artist):
        for x in self._search(primary_artist(artist), "artist", 3):
            if not same_artist(artist, x.get("name")):
                continue
            uri = (x.get("cover") or {}).get("uri") or x.get("ogImage") or ""
            if uri:
                return "https://" + uri.replace("%%", "200x200")
        return None
    def artist_labels(self, artist):
        for x in self._search(primary_artist(artist), "artist", 3):
            if same_artist(artist, x.get("name")):
                return [g for g in x.get("genres") or [] if g]
        return []
    def mood_tracks(self, tag, playlists=MOOD_PLAYLISTS):
        j = self.http.json("GET", self.URL + "/tags/%s/playlist-ids" % tag)
        ids = ((j.get("result") or {}).get("ids") or []) if isinstance(j, dict) else []
        out = []
        for it in ids[:playlists]:
            out += self._playlist_tracks(it.get("uid"), it.get("kind"))
        return out
    def _playlist_tracks(self, uid, kind):
        j = self.http.json("GET", "%s/users/%s/playlists/%s" % (self.URL, uid, kind))
        rows = ((j.get("result") or {}).get("tracks") or []) if isinstance(j, dict) else []
        out = []
        for row in rows:
            tr = row.get("track") or {}
            artists = tr.get("artists") or []
            if artists and tr.get("title"):
                out.append((artists[0].get("name") or "", tr["title"]))
        return out
class ITunes:
    URL = "https://itunes.apple.com/search"
    def __init__(self):
        self.http = Http("iTunes", 3.1, UA)
    def track_labels(self, artist, title):
        query = (primary_artist(artist) + " " + _clean_title(title)).strip()
        j = self.http.json("GET", self.URL, params={"term": query, "entity": "song", "limit": 5, "country": "us"})
        labels = []
        for x in (j.get("results") or []) if isinstance(j, dict) else []:
            if same_title(title, x.get("trackName")) and same_artist(artist, x.get("artistName")):
                g = "it:" + str(x.get("primaryGenreName") or "").lower()
                if len(g) > 3 and g not in labels:
                    labels.append(g)
        return labels


__all__ = [
    'NetError',
    'Http',
    'LastFmError',
    '_as_list',
    'LastFm',
    'Deezer',
    'Yandex',
    'ITunes',
]
