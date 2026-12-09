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


class JsonFile:
    def __init__(self, path, default):
        self.path = path
        self.data = default
        self.dirty = False
        self.lock = threading.RLock()
        self._save_lock = threading.Lock()
    def load(self):
        with self.lock:
            try:
                if self.path and os.path.exists(self.path):
                    with open(self.path, "r", encoding="utf-8") as f:
                        d = json.load(f)
                    if isinstance(d, dict):
                        self.data.update(d)
            except Exception:
                wlog_exc("load " + str(self.path))
                try:
                    os.replace(self.path, self.path + ".bad")
                except Exception:
                    pass
        return self
    def touch(self):
        self.dirty = True
    def save(self, force=False):
        with self._save_lock:
            with self.lock:
                if not self.path or not (self.dirty or force):
                    return
                try:
                    text = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
                except Exception:
                    wlog_exc("save " + str(self.path))
                    return
                self.dirty = False
            try:
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(tmp, self.path)
            except Exception:
                self.dirty = True
                wlog_exc("save " + str(self.path))
ARTIST_DELTAS = {
    "complete": 1.0,
    "partial": 0.3,
    "skip": -0.7,
    "like": 3.0,
    "unlike": -3.0,
    "dislike": -4.0,
}
LISTEN_OUTCOMES = ("complete", "partial", "skip", "seen")
class Profile:
    def __init__(self, jf):
        self.jf = jf
        d = jf.data
        d.setdefault("tracks", {})
        d.setdefault("artists", {})
        d.setdefault("history", [])
        d.setdefault("bans", {})
        d.setdefault("sq", [])
        d.setdefault("fv", {})
        d.setdefault("schema", 1)
        d.setdefault("streak", {"n": 0, "best": 0, "miss": 0})
        self._listened = sum(1 for t in d["tracks"].values() if t.get("p", 0) > 0)
    def listened(self):
        return self._listened
    @property
    def schema(self):
        return int(self.jf.data.get("schema", 1))
    def set_schema(self, value):
        with self.jf.lock:
            self.jf.data["schema"] = int(value)
            self.jf.touch()
    def taste_add(self, pairs, delta, now=None):
        if not pairs or not delta:
            return
        now = now or time.time()
        with self.jf.lock:
            fv = self.jf.data["fv"]
            for k, v in pairs:
                rec = fv.get(k)
                if rec:
                    age = max(0.0, now - rec[1])
                    rec[0] = round(rec[0] * 0.5 ** (age / TASTE_HALF_LIFE) + delta * v, 4)
                    rec[1] = int(max(now, rec[1]))
                else:
                    fv[k] = [round(delta * v, 4), int(now)]
            if len(fv) > TASTE_MAX:
                for k, _ in sorted(fv.items(), key=lambda kv: abs(kv[1][0]))[: len(fv) - TASTE_MAX]:
                    fv.pop(k, None)
            self.jf.touch()
    def taste(self, now=None):
        now = now or time.time()
        with self.jf.lock:
            rows = list(self.jf.data["fv"].items())
        return {k: r[0] * 0.5 ** (max(0.0, now - r[1]) / TASTE_HALF_LIFE) for k, r in rows if r[0]}
    @property
    def tracks(self):
        return self.jf.data["tracks"]
    @property
    def artists(self):
        return self.jf.data["artists"]
    def artist_score(self, ak, now=None):
        r = self.artists.get(ak)
        if not r:
            return 0.0
        now = now or time.time()
        age = max(0.0, now - r.get("ts", now))
        return float(r.get("sc", 0.0)) * (0.5 ** (age / HALF_LIFE))
    def artist_plays(self, ak):
        r = self.artists.get(ak)
        return int(r.get("p", 0)) if r else 0
    def track(self, tk):
        return self.tracks.get(tk)
    def is_played(self, tk):
        r = self.tracks.get(tk)
        return bool(r and r.get("p", 0) > 0)
    def is_liked(self, tk):
        r = self.tracks.get(tk)
        return bool(r and r.get("l"))
    def is_disliked(self, tk):
        r = self.tracks.get(tk)
        return bool(r and r.get("x"))
    def is_banned(self, ak):
        return bool(ak) and ak in self.jf.data["bans"]
    def ban(self, ak, name):
        with self.jf.lock:
            if ak:
                self.jf.data["bans"][ak] = name or ak
                self.jf.touch()
    def unban(self, ak):
        with self.jf.lock:
            self.jf.data["bans"].pop(ak, None)
            self.jf.touch()
    def bans(self):
        return dict(self.jf.data["bans"])
    def liked_tracks(self):
        out = []
        for tk, r in self.tracks.items():
            if r and r.get("l"):
                name = r.get("n") or str(tk)
                ts = int(r.get("lt") or r.get("lp") or 0)
                out.append((tk, name, ts))
        out.sort(key=lambda item: (-item[2], item[1].lower()))
        return out
    def unlike(self, tk):
        with self.jf.lock:
            r = self.tracks.get(tk)
            if r and "l" in r:
                r.pop("l", None)
                r.pop("lt", None)
                self.jf.touch()
    def record(self, tk, ak, artist_name, title, outcome, now=None):
        now = now or time.time()
        with self.jf.lock:
            t = self.tracks.setdefault(tk, {"p": 0})
            if title and not t.get("n"):
                t["n"] = ((artist_name or "") + " — " + title)[:120]
            if outcome in LISTEN_OUTCOMES:
                if not t.get("p"):
                    self._listened += 1
                t["p"] = int(t.get("p", 0)) + 1
                t["lp"] = int(now)
            if outcome == "complete":
                t["c"] = int(t.get("c", 0)) + 1
            elif outcome == "skip":
                t["s"] = int(t.get("s", 0)) + 1
            elif outcome == "like":
                t["l"] = 1
                t["lt"] = int(now)
                t.pop("x", None)
            elif outcome == "unlike":
                t.pop("l", None)
                t.pop("lt", None)
            elif outcome == "dislike":
                t["x"] = 1
                t.pop("l", None)
            if ak:
                a = self.artists.setdefault(ak, {"n": artist_name or ak, "sc": 0.0, "ts": now, "p": 0})
                delta = ARTIST_DELTAS.get(outcome, 0.0)
                if delta:
                    a["sc"] = round(self.artist_score(ak, now) + delta, 4)
                    a["ts"] = now
                if outcome in LISTEN_OUTCOMES:
                    a["p"] = int(a.get("p", 0)) + 1
                if artist_name:
                    a["n"] = artist_name
            hist = self.jf.data["history"]
            hist.append([tk, int(now), outcome])
            del hist[:-400]
            self.jf.touch()
    def streak(self):
        s = self.jf.data["streak"]
        return int(s["n"]), int(s["best"])
    def streak_update(self, outcome):
        with self.jf.lock:
            s = self.jf.data["streak"]
            if outcome == "complete":
                s["n"] = int(s["n"]) + 1
                s["miss"] = 0
                s["best"] = max(int(s["best"]), s["n"])
            elif outcome == "partial":
                s["miss"] = 0
            elif outcome == "skip":
                s["miss"] = int(s["miss"]) + 1
                if s["miss"] >= STREAK_MISSES:
                    s["n"], s["miss"] = 0, 0
            elif outcome == "dislike":
                s["n"], s["miss"] = 0, 0
            else:
                return int(s["n"])
            self.jf.touch()
            return int(s["n"])
    def add_time(self, ak, name, seconds):
        if not ak or seconds <= 0:
            return
        with self.jf.lock:
            a = self.artists.setdefault(ak, {"n": name or ak, "sc": 0.0, "ts": time.time(), "p": 0})
            a["sec"] = round(float(a.get("sec", 0.0)) + seconds, 1)
            self.jf.touch()
    def top_by_time(self, n=10):
        with self.jf.lock:
            rows = [(float(a.get("sec", 0.0)), a.get("n") or ak) for ak, a in self.artists.items() if a.get("sec")]
        rows.sort(key=lambda r: -r[0])
        return [(primary_artist(name), sec) for sec, name in rows[:n]]
    def top_artists(self, n=30, min_score=0.0):
        now = time.time()
        rows = []
        with self.jf.lock:
            snapshot = list(self.artists.items())
        for ak, r in snapshot:
            sc = self.artist_score(ak, now)
            if sc > min_score:
                rows.append((sc, ak, r.get("n") or ak))
        rows.sort(reverse=True)
        return [(ak, sc, name) for sc, ak, name in rows[:n]]
    def reset(self):
        with self.jf.lock:
            for k in ("tracks", "artists", "history", "fv"):
                self.jf.data[k] = {} if k != "history" else []
            self.jf.data["streak"] = {"n": 0, "best": 0, "miss": 0}
            self.jf.data.pop("time_est", None)
            self._listened = 0
            self.jf.touch()
class Track:
    __slots__ = ("pk", "cid", "mid", "a", "t", "d", "v", "dt", "ak", "tk", "vp", "cyr")
    def __init__(self, cid, mid, a, t, d, v, dt):
        self.cid = int(cid)
        self.mid = int(mid)
        self.pk = "%d:%d" % (self.cid, self.mid)
        self.a = a or ""
        self.t = t or ""
        self.d = int(d or 0)
        self.v = int(v or 0)
        self.dt = int(dt or 0)
        self.ak = artist_key(self.a)
        self.tk = track_key(self.a, self.t)
        self.vp = 0.5
        self.cyr = has_cyrillic(self.a) or has_cyrillic(self.t)
class Catalog:
    def __init__(self, jf):
        self.jf = jf
        jf.data.setdefault("channels", {})
        jf.data.setdefault("tracks", {})
        self.items = {}
        self.by_tk = {}
        self.memory = OrderedDict()
        self.mem_lock = threading.Lock()
        self._known = {}
        self.rebuild()
    @property
    def channels(self):
        return self.jf.data["channels"]
    def channel(self, cid):
        return self.channels.get(str(int(cid)))
    def add_channel(self, cid, acc, title, username):
        with self.jf.lock:
            ch = self.channels.setdefault(str(int(cid)), {"id": int(cid), "max_id": 0, "min_id": 0, "end": False, "ts": 0})
            ch["acc"] = int(acc)
            ch["title"] = title or ch.get("title") or str(cid)
            ch["username"] = username or ch.get("username") or ""
            ch.pop("err", None)
            self.jf.touch()
            return ch
    def remove_channel(self, cid):
        with self.jf.lock:
            self.channels.pop(str(int(cid)), None)
            self.jf.data["tracks"].pop(str(int(cid)), None)
            self._known.pop(str(int(cid)), None)
            self.jf.touch()
        prefix = "%d:" % int(cid)
        with self.mem_lock:
            for pk in [k for k in self.memory if k.startswith(prefix)]:
                self.memory.pop(pk, None)
        self.rebuild()
    def channel_count(self, cid):
        return len(self.jf.data["tracks"].get(str(int(cid)), []))
    def add_entries(self, cid, entries):
        added = 0
        with self.jf.lock:
            key = str(int(cid))
            lst = self.jf.data["tracks"].setdefault(key, [])
            cache = self._known.get(key)
            if cache is None or cache[0] is not lst or cache[1] != len(lst):
                cache = [lst, len(lst), {int(e[0]) for e in lst}]
                self._known[key] = cache
            known = cache[2]
            for mid, m in entries:
                mid = int(mid)
                if mid in known:
                    continue
                known.add(mid)
                lst.append([mid, m.get("a", ""), m.get("t", ""), int(m.get("d", 0)), int(m.get("v", 0)), int(m.get("dt", 0))])
                added += 1
            cache[1] = len(lst)
            if added:
                self.jf.touch()
        return added
    def set_entries(self, cid, entries):
        key = str(int(cid))
        with self.jf.lock:
            old = self.jf.data["tracks"].get(key, [])
            before = {int(e[0]) for e in old}
            lst = []
            now_ids = set()
            for mid, m in entries:
                mid = int(mid)
                if mid in now_ids:
                    continue
                now_ids.add(mid)
                lst.append([mid, m.get("a", ""), m.get("t", ""), int(m.get("d", 0)), int(m.get("v", 0)), int(m.get("dt", 0))])
            self.jf.data["tracks"][key] = lst
            self._known.pop(key, None)
            self.jf.touch()
        gone = before - now_ids
        if gone:
            with self.mem_lock:
                for mid in gone:
                    self.memory.pop("%d:%d" % (int(cid), mid), None)
        return len(now_ids - before), len(gone)
    def remove_entry(self, pk):
        try:
            cid, mid = pk.split(":")
            mid = int(mid)
        except Exception:
            return
        with self.jf.lock:
            lst = self.jf.data["tracks"].get(cid)
            if lst:
                self.jf.data["tracks"][cid] = [e for e in lst if int(e[0]) != mid]
                self.jf.touch()
        if pk in self.items:
            items = dict(self.items)
            items.pop(pk, None)
            self.items = items
        with self.mem_lock:
            self.memory.pop(pk, None)
    def rebuild(self):
        items = {}
        by_tk = {}
        with self.jf.lock:
            for cid, lst in self.jf.data["tracks"].items():
                if cid not in self.channels:
                    continue
                chan = []
                for e in lst:
                    try:
                        tr = Track(int(cid), e[0], e[1], e[2], e[3], e[4], e[5])
                    except Exception:
                        continue
                    if not tr.t:
                        continue
                    chan.append(tr)
                if chan:
                    order = sorted(chan, key=lambda x: x.v)
                    n = max(1, len(order) - 1)
                    for i, tr in enumerate(order):
                        tr.vp = i / n if len(order) > 1 else 0.5
                for tr in chan:
                    items[tr.pk] = tr
                    best = by_tk.get(tr.tk)
                    if best is None or items[best].v < tr.v:
                        by_tk[tr.tk] = tr.pk
        self.items = items
        self.by_tk = by_tk
    def artists(self):
        cnt = {}
        for tr in list(self.items.values()):
            if tr.ak:
                cnt[tr.ak] = cnt.get(tr.ak, 0) + 1
        return cnt
    def remember(self, pk, msg):
        with self.mem_lock:
            self.memory[pk] = msg
            self.memory.move_to_end(pk)
            while len(self.memory) > MEMORY_MSGS:
                self.memory.popitem(last=False)
    def get_msg(self, pk):
        with self.mem_lock:
            m = self.memory.get(pk)
            if m is not None:
                self.memory.move_to_end(pk)
            return m
    def has_msg(self, pk):
        return pk in self.memory


__all__ = [
    'JsonFile',
    'ARTIST_DELTAS',
    'LISTEN_OUTCOMES',
    'Profile',
    'Track',
    'Catalog',
]
