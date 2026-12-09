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
from .net import *


class Similarity:
    TTL_SIM = 21 * DAY
    TTL_INFO = 30 * DAY
    def __init__(self, jf, lastfm, deezer, use_deezer):
        self.jf = jf
        self.lastfm = lastfm
        self.deezer = deezer
        self.use_deezer = use_deezer
        self.lfm_broken = False
        self.dirty = set()
        jf.data.setdefault("c", {})
        self._forget_old_genre_cache()
    def _forget_old_genre_cache(self):
        with self.jf.lock:
            c = self.jf.data["c"]
            stale = [k for k, r in c.items()
                     if (k[:2] in ("i:", "g:") and r.get("src") != "lfm") or (k[:2] == "g:" and not r.get("v"))]
            for k in stale:
                c.pop(k, None)
            if stale:
                self.jf.touch()
    @property
    def c(self):
        return self.jf.data["c"]
    def lfm_ok(self):
        return self.lastfm.available() and not self.lfm_broken
    def source(self):
        if self.lfm_ok():
            return "lfm"
        if self.use_deezer():
            return "dz"
        return None
    def _fresh(self, rec, ttl):
        return rec is not None and (time.time() - rec.get("ts", 0)) < ttl
    def _put(self, key, rec):
        with self.jf.lock:
            rec["ts"] = int(time.time())
            self.c[key] = rec
            if key.startswith("i:"):
                self.dirty.add(key[2:])
            self.jf.touch()
    def take_dirty(self):
        with self.jf.lock:
            out, self.dirty = self.dirty, set()
        return out
    def cached_similar(self, ak):
        rec = self.c.get("s:" + ak)
        return rec.get("v") if rec else None
    def cached_info(self, ak):
        return self.c.get("i:" + ak)
    def has_similar(self, ak):
        rec = self.c.get("s:" + ak)
        if not self._fresh(rec, self.TTL_SIM):
            return False
        return not (rec.get("src") == "dz" and self.lfm_ok())
    def has_info(self, ak):
        return self._fresh(self.c.get("i:" + ak), self.TTL_INFO)
    def _similar_raw(self, name):
        if self.source() == "lfm":
            try:
                return self.lastfm.similar(name), "lfm"
            except LastFmError as e:
                if e.code in (10, 26):
                    self.lfm_broken = True
                    wlog("Last.fm: неверный API key")
                else:
                    raise
        if self.source() == "dz":
            return self.deezer.similar(name), "dz"
        return None, None
    def fetch_similar(self, name):
        ak = artist_key(name)
        if not ak or self.has_similar(ak):
            return self.cached_similar(ak)
        if not self.source():
            return None
        try:
            raw, src = self._similar_raw(name)
        except LastFmError as e:
            if e.code != 6:
                raise
            raw, src = [], "lfm"
        if src is None:
            return None
        best = {}
        for nm, m in raw:
            k = artist_key(nm)
            if k and k != ak and m > best.get(k, -1):
                best[k] = m
        v = sorted(([k, round(m, 3)] for k, m in best.items()), key=lambda x: -x[1])[:50]
        self._put("s:" + ak, {"v": v, "src": src})
        return v
    def fetch_info(self, name):
        ak = artist_key(name)
        if not ak or self.has_info(ak):
            return self.cached_info(ak)
        if not self.lfm_ok():
            return None
        try:
            info = self.lastfm.info(name)
        except LastFmError as e:
            if e.code in (10, 26):
                self.lfm_broken = True
                return None
            if e.code != 6:
                raise
            info = {"tags": [], "l": 0}
        info["src"] = "lfm"
        self._put("i:" + ak, info)
        return info
class TrackGenres:
    TTL_MISS = 30 * DAY
    def __init__(self, jf):
        self.jf = jf
        jf.data.setdefault("t", {})
        jf.data.setdefault("a", {})
        jf.data.setdefault("yr", {})
        self.dirty = set()
        self.by_artist = {}
        self._al = {}
        for tk, rec in jf.data["t"].items():
            self._count(tk, rec[1:2])
    def _count(self, tk, labels):
        ak = tk.split("|", 1)[0]
        if ak and labels:
            self._al.pop(ak, None)
            row = self.by_artist.setdefault(ak, {})
            for lb in labels:
                row[lb] = row.get(lb, 0) + 1
    def has(self, tk, now=None):
        rec = self.jf.data["t"].get(tk)
        if not rec:
            return False
        return len(rec) > 1 or ((now or time.time()) - rec[0]) < self.TTL_MISS
    def labels(self, tk):
        rec = self.jf.data["t"].get(tk)
        return rec[1:] if rec else []
    def put(self, tk, labels, year=0):
        with self.jf.lock:
            self.jf.data["t"][tk] = [int(time.time())] + list(labels)
            self._count(tk, list(labels)[:1])
            if year:
                self.jf.data["yr"][tk] = int(year)
            self.dirty.add(tk.split("|", 1)[0])
            self.jf.touch()
    def year(self, tk):
        return int(self.jf.data["yr"].get(tk, 0))
    def take_dirty(self):
        with self.jf.lock:
            out, self.dirty = self.dirty, set()
        return out
    def has_artist(self, ak, now=None):
        rec = self.jf.data["a"].get(ak)
        if not rec:
            return False
        return len(rec) > 1 or ((now or time.time()) - rec[0]) < self.TTL_MISS
    def put_artist(self, ak, labels):
        with self.jf.lock:
            self.jf.data["a"][ak] = [int(time.time())] + list(labels)
            self._al.pop(ak, None)
            self.dirty.add(ak)
            self.jf.touch()
    def artist_labels(self, ak):
        out = self._al.get(ak)
        if out is not None:
            return out
        row = self.by_artist.get(ak)
        if row:
            out = sorted(row, key=lambda lb: -row[lb])
        else:
            rec = self.jf.data["a"].get(ak)
            out = rec[1:] if rec else []
        self._al[ak] = out
        return out
    def artist_known(self, ak):
        return bool(self.artist_labels(ak))
    def pending(self, items, limit=40):
        now = time.time()
        counts = {}
        for i, tr in enumerate(items):
            if not i & 511:
                breathe()
            counts[tr.ak] = counts.get(tr.ak, 0) + 1
        first, rest = [], []
        seen_tk, seen_ak = set(), set()
        done = 0
        for i, tr in enumerate(items):
            if not i & 127:
                breathe()
            if tr.tk in seen_tk:
                continue
            seen_tk.add(tr.tk)
            if self.has(tr.tk, now):
                done += 1
            elif tr.ak and tr.ak not in seen_ak and not self.artist_known(tr.ak):
                seen_ak.add(tr.ak)
                first.append(tr)
            else:
                rest.append(tr)
        first.sort(key=lambda t: -counts.get(t.ak, 0))
        rest.sort(key=lambda t: -t.dt)
        return (first + rest)[:limit], done, len(seen_tk)
class MoodBook:
    TTL = 30 * DAY
    def __init__(self, jf):
        self.jf = jf
        jf.data.setdefault("t", {})
        jf.data.setdefault("a", {})
        jf.data.setdefault("ts", 0)
        self._rebase()
    def _rebase(self):
        totals = [0] * len(MOODS)
        for row in self.jf.data["a"].values():
            for i, n in enumerate(row[: len(totals)]):
                totals[i] += n
        total = sum(totals)
        self.base = [x / total if total else 0.0 for x in totals]
    def ready(self):
        return bool(self.jf.data["t"])
    def stale(self, now=None):
        if int(self.jf.data.get("n", MOOD_CORE)) != len(MOODS):
            return True
        return (now or time.time()) - self.jf.data["ts"] >= self.TTL
    def replace(self, by_mood, now=None):
        tracks, artists = {}, {}
        for mood, rows in enumerate(by_mood):
            bit = 1 << mood
            seen = set()
            for artist, title in rows:
                ak = artist_key(artist)
                tk = track_key(artist, title)
                if not ak or tk in seen:
                    continue
                seen.add(tk)
                tracks[tk] = tracks.get(tk, 0) | bit
                artists.setdefault(ak, [0] * len(MOODS))[mood] += 1
        with self.jf.lock:
            self.jf.data["t"] = tracks
            self.jf.data["a"] = artists
            self.jf.data["ts"] = int(now or time.time())
            self.jf.data["n"] = len(MOODS)
            self.jf.touch()
        self._rebase()
    def level(self, tk, ak, mood):
        mask = self.jf.data["t"].get(tk)
        if mask:
            return MOOD_DIRECT if mask >> mood & 1 else 0.0
        row = self.jf.data["a"].get(ak) if ak else None
        if not row or sum(row) < MOOD_MIN_ARTIST or mood >= len(self.base) or not self.base[mood]:
            return None
        share = ((row[mood] if mood < len(row) else 0) + 0.5 * self.base[mood]) / (sum(row) + 0.5)
        return MOOD_ARTIST if share >= MOOD_LIFT * self.base[mood] else 0.0
    def counts(self):
        out = [0] * len(MOODS)
        for mask in self.jf.data["t"].values():
            for i in range(len(MOODS)):
                out[i] += mask >> i & 1
        return out
def dot_pairs(pairs, vec):
    total = 0.0
    get = vec.get
    for k, v in pairs:
        x = get(k)
        if x:
            total += v * x
    return total
def softmax_pick(pool, rng, tau=0.35):
    if not pool:
        return None
    m = max(s for s, _ in pool)
    ws = [math.exp((s - m) / tau) for s, _ in pool]
    r = rng.random() * sum(ws)
    acc = 0.0
    for w, (_, pk) in zip(ws, pool, strict=False):
        acc += w
        if acc >= r:
            return pk
    return pool[-1][1]
VIBE_MIN_TRACKS = 10
VIBE_MIN_ARTISTS = 2
VIBE_ARTIST_TRACKS = 5
VIBE_MAX_SINGLE = 26
VIBE_MAX = 46
VIBE_MAX_ARTISTS = 8
VIBE_SAME = 0.9


class VibeBook:

    def __init__(self, jf):
        self.jf = jf
        jf.data.setdefault("items", [])
        jf.data.setdefault("ts", 0)
        self.lock = threading.Lock()
        self.version = 0
        self.building = False

    def items(self):
        return list(self.jf.data.get("items") or [])
    def avail(self):
        a = self.jf.data.get("avail")
        return a if isinstance(a, dict) else {"m": list(range(len(MOODS))), "l": ["ru", "en"]}

    def age(self):
        return time.time() - float(self.jf.data.get("ts") or 0)

    def build(self, engine, catalog, profile, day=None):
        t0 = time.time()
        counts = {}
        total, ru = 0, 0
        names = {}
        dur_on = bool(engine.settings("duration_filter", True))
        seen = set()
        for i, tr in enumerate(list(catalog.items.values())):
            if not i & 127:
                breathe()
            if tr.tk in seen or not tr.ak:
                continue
            seen.add(tr.tk)
            t = profile.track(tr.tk)
            if (t and t.get("x")) or profile.is_banned(tr.ak) or (dur_on and tr.d and (tr.d < 60 or tr.d > 900)):
                continue
            gks, fams, lang = engine.track_tags(tr)
            moods = engine.moods_of(tr)
            total += 1
            ru += lang == "ru"
            names.setdefault(tr.ak, tr.a)
            gl = [("g", g) for g in gks] + [("f", f) for f in fams if FAMILY_GENRE.get(f) not in gks]
            keys = ["l:" + lang, "a:" + tr.ak]
            for kind, g in gl:
                keys.append("%s:%s" % (kind, g))
                if not (kind == "g" and VIBE_GENRES[g][4]):
                    keys.append("%s:%s|l:%s" % (kind, g, lang))
            for m in moods:
                keys.append("m:%d" % m)
                keys.append("m:%d|l:%s" % (m, lang))
                for kind, g in gl:
                    keys.append("m:%d|%s:%s" % (m, kind, g))
                    if not (kind == "g" and VIBE_GENRES[g][4]):
                        keys.append("m:%d|%s:%s|l:%s" % (m, kind, g, lang))
            for k in keys:
                row = counts.get(k)
                if row is None:
                    row = counts[k] = [0, set()]
                row[0] += 1
                if len(row[1]) < VIBE_MIN_ARTISTS:
                    row[1].add(tr.ak)
        good = {}
        for k, (n, arts) in counts.items():
            if k.startswith("a:"):
                if n >= VIBE_ARTIST_TRACKS:
                    good[k] = n
            elif n >= VIBE_MIN_TRACKS and len(arts) >= VIBE_MIN_ARTISTS:
                good[k] = n
        for lang in ("ru", "en"):
            k = "l:" + lang
            share = (ru if lang == "ru" else total - ru) / float(total or 1)
            if k in good and not (0.1 <= share <= 0.9):
                del good[k]

        def parents(k):
            parts = k.split("|")
            return ["|".join(parts[:i] + parts[i + 1:]) for i in range(len(parts))] if len(parts) > 1 else []
        for k in sorted(good, key=lambda x: -x.count("|")):
            if k.startswith("a:"):
                continue
            for pk in parents(k):
                pn = counts.get(pk, [0])[0]
                if pn and good.get(k, 0) >= VIBE_SAME * pn:
                    good.pop(k, None)
                    break
        for k in list(good):
            if k.startswith("f:") and "|" not in k:
                fam = k[2:]
                if any(kk.startswith("g:") and "|" not in kk and VIBE_GENRES[kk[2:]][3] == fam and good[kk] >= VIBE_SAME * good[k]
                       for kk in good):
                    good.pop(k, None)
        avail = {"m": sorted(int(k[2:]) for k in good if k.startswith("m:") and "|" not in k),
                 "l": [lang for lang in ("ru", "en") if "l:" + lang in good]}
        singles = sorted((k for k in good if "|" not in k and not k.startswith("a:")), key=lambda k: -good[k])[:VIBE_MAX_SINGLE]
        combos = sorted((k for k in good if "|" in k), key=lambda k: -(good[k] ** 0.5) * (1.0 + 0.25 * k.count("|")))
        chosen = singles + combos[:max(0, VIBE_MAX - len(singles))]
        artists = sorted((k for k in good if k.startswith("a:")), key=lambda k: -good[k])[:VIBE_MAX_ARTISTS]
        rng = random.Random(day or time.strftime("%Y-%m-%d"))
        rng.shuffle(chosen)
        rng.shuffle(artists)
        out = []
        for k in chosen:
            out.append(k)
            if artists and len(out) % 4 == 3:
                out.append(artists.pop())
        out += artists
        items = []
        for k in out:
            v = vibe_parse(k)
            it = {"id": vibe_id(v), "n": good[k]}
            if v.get("a"):
                it["name"] = names.get(v["a"], v["a"])
            items.append(it)
        for i in range(1, len(items)):
            a, b = vibe_parse(items[i - 1]["id"]), vibe_parse(items[i]["id"])
            if (vibe_glyph(a) == vibe_glyph(b) and not b.get("a")) or (a.get("m") is not None and a.get("m") == b.get("m")):
                for j in range(i + 1, len(items)):
                    c = vibe_parse(items[j]["id"])
                    if vibe_glyph(c) != vibe_glyph(a) and (c.get("m") is None or c.get("m") != a.get("m")):
                        items[i], items[j] = items[j], items[i]
                        break
        with self.lock:
            same = items == self.jf.data.get("items") and avail == self.jf.data.get("avail")
            self.jf.data["items"] = items
            self.jf.data["avail"] = avail
            self.jf.data["ts"] = int(time.time())
            self.jf.data["tracks"] = total
            self.jf.touch()
            if not same:
                self.version += 1
        wlog("вайбы: %d из %d треков за %d мс" % (len(items), total, int((time.time() - t0) * 1000)))
        return items
class WaveEngine:
    def __init__(self, catalog, profile, sim, settings, genres=None, moods=None):
        self.catalog = catalog
        self.profile = profile
        self.sim = sim
        self.settings = settings
        self.genres = genres if genres is not None else TrackGenres(JsonFile(None, {}))
        self.moods = moods if moods is not None else MoodBook(JsonFile(None, {}))
        self.lock = threading.RLock()
        self.rng = random.Random()
        self.base_rank = []
        self.explore_pool = []
        self.eligible_count = 0
        self.exhausted = False
        self.repeating = False
        self.drift_pool = []
        self._fv = {}
        self._pairs = {}
        self._rarity = {}
        self._rarity_n = -1
        self._rarity_changes = 0
        self._adj = {}
        self._rc_lock = threading.Lock()
        self.new_session()
    def character(self):
        try:
            return max(0, min(3, int(self.settings("character", 0))))
        except Exception:
            return 0
    def warm(self):
        return self.profile.listened() >= WARM_PLAYS
    def effective_character(self):
        return self.character() if self.warm() else COLD_CHARACTER
    def weights(self):
        return WEIGHTS[self.effective_character()]
    def mood(self):
        try:
            value = int(self.settings("mood", 0))
        except Exception:
            return None
        return value - 1 if 1 <= value <= len(MOODS) else None
    def mood_level(self, tr, mood):
        if mood >= len(MOODS):
            return 0.0
        level = self.moods.level(tr.tk, tr.ak, mood)
        if level is not None:
            return level
        labels = self.genres.labels(tr.tk)[:1] or self.genres.artist_labels(tr.ak)[:1]
        return MOOD_GENRE if labels and labels[0] in MOODS[mood][3] else 0.0
    def moods_of(self, tr):
        mb = self.moods
        mask = mb.jf.data["t"].get(tr.tk)
        if mask:
            return [i for i in range(len(MOODS)) if mask >> i & 1]
        row = mb.jf.data["a"].get(tr.ak) if tr.ak else None
        total = sum(row) if row else 0
        base = mb.base
        lab = None
        out = []
        for i in range(len(MOODS)):
            if row and total >= MOOD_MIN_ARTIST and i < len(base) and base[i]:
                if ((row[i] if i < len(row) else 0) + 0.5 * base[i]) / (total + 0.5) >= MOOD_LIFT * base[i]:
                    out.append(i)
                continue
            if lab is None:
                found = self.genres.labels(tr.tk)[:1] or self.genres.artist_labels(tr.ak)[:1]
                lab = found[0] if found else ""
            if lab and lab in MOODS[i][3]:
                out.append(i)
        return out
    def skip_threshold(self):
        try:
            return SKIP_THRESHOLDS[int(self.settings("skip_threshold", 1))]
        except Exception:
            return 0.30
    def new_session(self, seed_ak=None, seed_tk=None):
        with self.lock:
            self.session = {}
            self.recent = []
            self.session_played = set()
            self.session_songs = set()
            self.skip_streak = 0
            self.skipped_recent = []
            self.skipped_tracks = []
            self.explore_boost = 0
            self.seed_ak = seed_ak or None
            self.recent_tks = []
            self.repeating = False
            self.sv = {}
            self.cur_tk = None
            self.cur_rec = None
            self.drift_left = self.rng.randint(*DRIFT_EVERY)
            if seed_ak:
                self._bump(seed_ak, 1.0)
            if seed_tk or seed_ak:
                self._sv_add(self._feats_by_key(seed_tk or "", seed_ak or ""), 1.0)
            self._refresh_sv()
    def _raw_feats(self, tk, ak, cid, cyr):
        labels = self.genres.labels(tk)
        artist_labels = self.genres.artist_labels(ak)[:3] if ak else []
        primary = labels[0] if labels else (artist_labels[0] if artist_labels else None)
        out = {}
        if labels:
            out["g:" + labels[0]] = FEAT_W["genre"]
        for lb in artist_labels:
            out["ga:" + lb] = FEAT_W["artist_genre"]
        fam = genre_family(primary) if primary else None
        if fam:
            out["f:" + fam] = FEAT_W["family"]
        info = self.sim.cached_info(ak) if ak else None
        for tag in (info.get("tags") or [])[:5] if info else ():
            out["t:" + str(tag)] = FEAT_W["tag"]
        if cid:
            out["ch:%d" % cid] = FEAT_W["channel"]
        if cyr:
            out["ru"] = FEAT_W["ru"]
        year = self.genres.year(tk) if tk else 0
        if year:
            out["e:%d" % (year // 10 * 10)] = FEAT_W["epoch"]
        return out, primary
    def _make_feats(self, tk, ak, cid, cyr):
        raw, primary = self._raw_feats(tk, ak, cid, cyr)
        pairs = []
        total = 0.0
        for k, v in raw.items():
            x = round(v * self._rarity.get(k, 1.0), 3)
            if x > 0:
                key = (k, x)
                pairs.append(self._pairs.setdefault(key, key))
                total += x * x
        return tuple(pairs), math.sqrt(total), primary
    def feats(self, tr):
        row = self._fv.get(tr.ak)
        if row is None:
            row = self._fv[tr.ak] = {}
        rec = row.get(tr.pk)
        if rec is None:
            rec = row[tr.pk] = self._make_feats(tr.tk, tr.ak, tr.cid, tr.cyr)
        return rec
    def _track_by_key(self, tk):
        pk = self.catalog.by_tk.get(tk)
        return self.catalog.items.get(pk) if pk else None
    def _feats_by_key(self, tk, ak):
        tr = self._track_by_key(tk)
        return self.feats(tr) if tr is not None else self._make_feats(tk, ak, 0, False)
    def _refresh_features(self, items):
        dirty = self.genres.take_dirty()
        take = getattr(self.sim, "take_dirty", None)
        if take is not None:
            dirty = dirty | take()
        self._rarity_changes += len(dirty)
        n = len(items)
        if self._rarity_n < 0 or abs(n - self._rarity_n) >= max(20, n // 20) or self._rarity_changes >= max(20, n // 40):
            self._rebuild_rarity(items)
            return
        for ak in dirty:
            self._fv.pop(ak, None)
    def _rebuild_rarity(self, items):
        df = {}
        for i, tr in enumerate(items):
            if not i & 127:
                breathe()
            for k in self._raw_feats(tr.tk, tr.ak, tr.cid, tr.cyr)[0]:
                df[k] = df.get(k, 0) + 1
        n = max(1, len(items))
        self._rarity = {k: 1.0 - c / n for k, c in df.items()}
        self._rarity_n = len(items)
        self._rarity_changes = 0
        self._pairs = {}
        self._fv = {}
        try:
            self._build_adjacency()
        except Exception:
            wlog_exc("adjacency")
    def _build_adjacency(self):
        pair, cnt = {}, {}
        def link(a, b, w):
            pair[(a, b)] = pair.get((a, b), 0.0) + w
            pair[(b, a)] = pair.get((b, a), 0.0) + w
        rows = [list(r) for r in list(self.genres.by_artist.values())]
        rows += [rec[1:4] for rec in list(self.genres.jf.data["a"].values())]
        for row in rows:
            labels = [lb for lb in row if lb not in _Y_NOT_STYLE][:5]
            for i, a in enumerate(labels):
                cnt[a] = cnt.get(a, 0) + 1
                for b in labels[i + 1:]:
                    link(a, b, 1.0)
        prev = None
        for tk, ts, outcome in list(self.profile.jf.data["history"]):
            label = self.genres.labels(tk)[:1] if outcome in ("complete", "partial", "like") else []
            if label and prev and prev[0] != label[0] and ts - prev[1] < 3600:
                link(prev[0], label[0], 2.0)
            prev = (label[0], ts) if label else None
        adj = {}
        for (a, b), w in pair.items():
            adj.setdefault(a, {})[b] = w / math.sqrt(max(1, cnt.get(a, 1)) * max(1, cnt.get(b, 1)))
        families = {}
        for k in self._rarity:
            if k.startswith("g:"):
                fam = genre_family(k[2:])
                if fam:
                    families.setdefault(fam, []).append(k[2:])
        for labels in families.values():
            for a in labels:
                for b in labels:
                    if a != b:
                        row = adj.setdefault(a, {})
                        row[b] = row.get(b, 0.0) + 0.2
        self._adj = {a: dict(sorted(row.items(), key=lambda kv: -kv[1])[:4]) for a, row in adj.items()}
    def migrate_profile(self):
        p = self.profile
        if p.schema < 2:
            now = time.time()
            rows = sorted(list(p.tracks.items()), key=lambda kv: kv[1].get("lp", 0))
            for tk, t in rows:
                delta = (int(t.get("c", 0)) * FEATURE_DELTAS["complete"] + int(t.get("s", 0)) * FEATURE_DELTAS["skip"]
                         + (FEATURE_DELTAS["like"] if t.get("l") else 0.0) + (FEATURE_DELTAS["dislike"] if t.get("x") else 0.0))
                if delta:
                    p.taste_add(self._raw_pairs(tk, tk.split("|", 1)[0]), delta, now=int(t.get("lp") or now))
            wlog("профиль: долгий вкус собран, признаков %d" % len(p.jf.data["fv"]))
        if p.schema < 3:
            self._estimate_listening_time()
        if p.schema < PROFILE_SCHEMA:
            p.set_schema(PROFILE_SCHEMA)
    def _estimate_listening_time(self):
        p = self.profile
        found = False
        for tk, t in list(p.tracks.items()):
            ak = tk.split("|", 1)[0]
            if ak not in p.artists:
                continue
            tr = self._track_by_key(tk)
            dur = float(tr.d) if tr is not None and tr.d else 200.0
            done, skipped = int(t.get("c", 0)), int(t.get("s", 0))
            rest = max(0, int(t.get("p", 0)) - done - skipped)
            seconds = dur * (done + 0.6 * rest + 0.15 * skipped)
            if seconds > 0:
                p.add_time(ak, None, seconds)
                found = True
        if found:
            p.jf.data["time_est"] = 1
    def _raw_pairs(self, tk, ak):
        tr = self._track_by_key(tk)
        cid, cyr = (tr.cid, tr.cyr) if tr is not None else (0, False)
        return list(self._raw_feats(tk, ak, cid, cyr)[0].items())
    def _sv_add(self, rec, delta):
        for k, v in rec[0]:
            self.sv[k] = self.sv.get(k, 0.0) + delta * v
    def _refresh_sv(self):
        vec = dict(self.sv)
        if self.cur_rec:
            for k, v in self.cur_rec[0]:
                vec[k] = vec.get(k, 0.0) + CURRENT_TRACK_WEIGHT * v
        self._sv_eff = vec
        self._sv_norm = math.sqrt(sum(x * x for x in vec.values()))
    def _learn(self, tk, ak, outcome):
        delta = FEATURE_DELTAS.get(outcome)
        if not delta or not tk:
            return
        self._sv_add(self._feats_by_key(tk, ak), delta)
        if tk == self.cur_tk:
            self.cur_tk, self.cur_rec = None, None
        self.profile.taste_add(self._raw_pairs(tk, ak), delta)
    def _bump(self, ak, delta):
        if not ak:
            return
        self.session[ak] = self.session.get(ak, 0.0) + delta
        for a2, m in (self.sim.cached_similar(ak) or [])[:25]:
            self.session[a2] = self.session.get(a2, 0.0) + delta * float(m) * 0.6
    def on_track_started(self, tk, ak):
        with self.lock:
            for k in list(self.session):
                self.session[k] *= 0.88
            for k in list(self.sv):
                v = self.sv[k] * SESSION_DECAY
                if abs(v) < 0.02:
                    del self.sv[k]
                else:
                    self.sv[k] = v
            if ak:
                self.recent.append(ak)
                del self.recent[:-8]
            if tk:
                self.session_played.add(tk)
                self.session_songs.add(self._song_of(tk))
                self.recent_tks.append(tk)
                del self.recent_tks[:-REPEAT_GAP]
            self.cur_tk = tk or None
            self.cur_rec = self._feats_by_key(tk, ak) if tk else None
            if self.explore_boost > 0:
                self.explore_boost -= 1
            self.drift_left -= 1
            if self.drift_left < 0:
                self.drift_left = self.rng.randint(*DRIFT_EVERY)
            self._refresh_sv()
    def on_feedback(self, tk, ak, outcome, in_wave):
        deltas = {"complete": 1.0, "partial": 0.2, "skip": -1.2, "like": 2.5, "dislike": -3.0, "ban": -4.0}
        with self.lock:
            d = deltas.get(outcome)
            if d:
                self._bump(ak, d)
            self._learn(tk, ak, outcome)
            if not in_wave:
                self._refresh_sv()
                return False
            if outcome in ("skip", "dislike"):
                self.skip_streak += 1
                if ak:
                    self.skipped_recent.append(ak)
                    del self.skipped_recent[:-4]
                if tk:
                    self.skipped_tracks.append((tk, ak))
                    del self.skipped_tracks[:-4]
            elif outcome in ("complete", "partial", "like"):
                self.skip_streak = 0
            if self.skip_streak >= 2:
                self.change_direction()
                return True
            self._refresh_sv()
            return False
    def change_direction(self):
        with self.lock:
            for ak in self.skipped_recent[-2:]:
                self._bump(ak, -1.5)
            for tk, ak in self.skipped_tracks[-2:]:
                for k, v in self._feats_by_key(tk, ak)[0]:
                    self.sv[k] = min(self.sv.get(k, 0.0), 0.0) - 0.5 * v
            self.explore_boost = 3
            self.skip_streak = 0
            self.drift_left = self.rng.randint(*DRIFT_EVERY)
            self._refresh_sv()
    def vibe(self):
        try:
            return vibe_parse(str(self.settings("vibe", "") or ""))
        except Exception:
            return {}
    def track_tags(self, tr):
        labels = self.genres.labels(tr.tk)[:2] or self.genres.artist_labels(tr.ak)[:2]
        gks, fams = [], []
        for lb in labels:
            gk = genre_key(lb)
            if gk and gk not in gks:
                gks.append(gk)
            fam = genre_family(lb) or (VIBE_GENRES[gk][3] if gk else None)
            if fam and fam not in fams:
                fams.append(fam)
        if tr.cyr or any(VIBE_GENRES[g][4] == "ru" for g in gks):
            lang = "ru"
        else:
            lang = "en"
        return gks, fams, lang
    def vibe_match(self, tr, v):
        if not v or not (v.get("g") or v.get("f") or v.get("l")):
            return True
        gks, fams, lang = self.track_tags(tr)
        if v.get("g") and v["g"] not in gks:
            return False
        if v.get("f") and v["f"] not in fams:
            return False
        return not v.get("l") or v["l"] == lang
    def filter_ctx(self):
        return {"dur": bool(self.settings("duration_filter", True)), "mood": self.mood(), "vibe": self.vibe()}
    def _song_of(self, tk):
        tr = self._track_by_key(tk)
        return same_song_key(tr.a, tr.t) if tr is not None else tk
    def played_in_session(self, tr):
        if tr.tk in self.session_played:
            return True
        if not self.session_songs:
            return False
        return same_song_key(tr.a, tr.t) in self.session_songs
    def _song_index(self, items):
        idx = getattr(self, "_song_idx", None)
        if idx is None or idx[0] is not self.catalog.items:
            m = {}
            for i, tr in enumerate(items):
                if not i & 127:
                    breathe()
                m.setdefault(same_song_key(tr.a, tr.t), []).append(tr.tk)
            idx = self._song_idx = (self.catalog.items, m)
        return idx[1]
    def _expand_played(self, items):
        if not self.session_songs:
            return
        index = self._song_index(items)
        with self.lock:
            for sk in list(self.session_songs):
                self.session_played.update(index.get(sk, ()))
    def reset_played(self):
        with self.lock:
            cur = self.cur_tk
            self.session_played = {cur} if cur else set()
            self.session_songs = {self._song_of(cur)} if cur else set()
            self.recent_tks = [cur] if cur else []
    def eligible(self, tr, allow_played, ctx=None, allow_session=False):
        ctx = ctx or self.filter_ctx()
        if not allow_session and tr.tk in self.session_played:
            return False
        t = self.profile.track(tr.tk)
        if t and t.get("x"):
            return False
        if tr.ak and self.profile.is_banned(tr.ak):
            return False
        if ctx["dur"] and tr.d and (tr.d < 60 or tr.d > 900):
            return False
        if not allow_played and t and t.get("p", 0) > 0:
            return False
        if ctx["mood"] is not None and self.mood_level(tr, ctx["mood"]) <= 0:
            return False
        if ctx.get("vibe") and not self.vibe_match(tr, ctx["vibe"]):
            return False
        return True
    def similarity_map(self):
        seeds = [(ak, math.tanh(sc / 3.0)) for ak, sc, _ in self.profile.top_artists(30, 0.2)]
        if self.seed_ak:
            seeds.append((self.seed_ak, 1.5))
        sim_map = {}
        total = 0.0
        for ak, wt in seeds:
            lst = self.sim.cached_similar(ak)
            if not lst:
                continue
            total += wt
            for a2, m in lst:
                sim_map[a2] = sim_map.get(a2, 0.0) + wt * float(m)
        if total > 0:
            for k in sim_map:
                sim_map[k] = min(1.0, sim_map[k] / total)
        return sim_map
    def _artist_block(self, ak, w, sim_map, now):
        sc = self.profile.artist_score(ak, now) if ak else 0.0
        T = math.tanh(sc / 3.0)
        S = sim_map.get(ak, 0.0) if ak else 0.0
        plays_a = self.profile.artist_plays(ak) if ak else 0
        F = min(1.0, math.log1p(plays_a) / math.log1p(30))
        N = 1.0 if plays_a == 0 else 0.0
        info = self.sim.cached_info(ak) if ak else None
        L = min(1.0, math.log10(info["l"] + 1) / 7.0) if info and info.get("l") else 0.35
        part = w["T"] * T + w["S"] * S + w["F"] * F + w["N"] * N
        if not ak:
            part -= 0.25
        return part, L
    def _taste_vector(self, now):
        rarity = self._rarity
        vec = {}
        total = 0.0
        for k, v in self.profile.taste(now).items():
            x = v * rarity.get(k, 1.0)
            if x:
                vec[k] = x
                total += x * x
        norm = math.sqrt(total)
        return vec, (1.0 / (norm + TASTE_PRIOR) if norm > 0 else 0.0)
    def base_score(self, tr, w, sim_map, now, played_rec=None, blocks=None, taste=None, taste_k=0.0):
        ak = tr.ak
        block = blocks.get(ak) if blocks is not None else None
        if block is None:
            block = self._artist_block(ak, w, sim_map, now)
            if blocks is not None:
                blocks[ak] = block
        P = 0.6 * tr.vp + 0.4 * block[1]
        R = max(0.0, 1.0 - (now - tr.dt) / (365 * DAY)) if tr.dt else 0.3
        s = block[0] + w["P"] * P + w["R"] * R
        if taste_k:
            pairs, norm, _ = self.feats(tr)
            if norm:
                s += w["G"] * taste_k * dot_pairs(pairs, taste) / norm
        if played_rec:
            lp = played_rec.get("lp", 0)
            s -= 1.0 * max(0.0, 1.0 - (now - lp) / (30 * DAY))
            if played_rec.get("l"):
                s += 0.5
        return s + self.rng.gauss(0, 0.05)
    def _rank_with_session(self, rows, w, vec, norm):
        if norm <= 0:
            return [(s, pk) for s, pk, _ in rows[:400]]
        k = w["Qf"] / (norm + SESSION_PRIOR)
        scored = []
        for i, (s, pk, tr) in enumerate(rows[:RERANK_TOP]):
            if not i & 127:
                breathe()
            pairs, fnorm, _ = self.feats(tr)
            scored.append((s + k * dot_pairs(pairs, vec) / fnorm if fnorm else s, s, pk))
        scored.sort(reverse=True)
        return [(s, pk) for _, s, pk in scored[:400]]
    def _drift_candidates(self, rows, vec):
        best, val = None, 0.0
        for k, v in vec.items():
            if v > val and k.startswith("g:"):
                best, val = k[2:], v
        neighbours = self._adj.get(best) if best else None
        if not neighbours:
            return []
        out = []
        for s, pk, tr in rows:
            if self.feats(tr)[2] in neighbours:
                out.append((s, pk))
                if len(out) >= PICK_POOL:
                    break
        return out
    def recompute(self):
        now = time.time()
        with self._rc_lock:
            with self.lock:
                w = self.weights()
                ctx = self.filter_ctx()
                items = list(self.catalog.items.values())
                vec, norm = dict(self._sv_eff), self._sv_norm
            self._refresh_features(items)
            self._expand_played(items)
            sim_map = self.similarity_map()
            taste, taste_k = self._taste_vector(now)
            blocks = {}
            best = {}
            stage = 0
            for stage in range(2):
                best.clear()
                for i, tr in enumerate(items):
                    if not i & 127:
                        breathe()
                    if not self.eligible(tr, stage >= 1, ctx, stage >= 2):
                        continue
                    prec = self.profile.track(tr.tk) if stage >= 1 else None
                    s = self.base_score(tr, w, sim_map, now, prec, blocks, taste, taste_k)
                    if ctx["mood"] is not None:
                        s += MOOD_WEIGHT * self.mood_level(tr, ctx["mood"])
                    cur = best.get(tr.tk)
                    if cur is None or cur[0] < s:
                        best[tr.tk] = (s, tr.pk, tr)
                if len(best) >= (5 if stage == 0 else 1):
                    break
            rows = sorted(best.values(), key=lambda x: -x[0])
            base_rank = self._rank_with_session(rows, w, vec, norm)
            drift_pool = self._drift_candidates(rows, vec)
            unexplored = []
            for i, (s, pk, tr) in enumerate(rows):
                if not i & 255:
                    breathe()
                if not tr.ak or self.profile.artist_plays(tr.ak) > 0 or sim_map.get(tr.ak, 0) > 0.15:
                    continue
                if abs(self.profile.artist_score(tr.ak, now)) > 0.05:
                    continue
                unexplored.append((0.6 * tr.vp + self.rng.random() * 0.4, s, pk))
            unexplored.sort(reverse=True)
            pool = unexplored[:150]
            self.rng.shuffle(pool)
            explore_pool = sorted(((s, pk) for _, s, pk in pool[:60]), key=lambda x: -x[0])
            with self.lock:
                self.exhausted = stage >= 1
                self.repeating = stage >= 2
                self.base_rank = base_rank
                self.drift_pool = drift_pool
                self.explore_pool = explore_pool
                self.eligible_count = len(rows)
                return self.eligible_count
    def prefetch_candidates(self, n=45, exclude=()):
        with self.lock:
            out = []
            for _, pk in self.base_rank:
                if pk not in exclude:
                    out.append(pk)
                if len(out) >= n - 15:
                    break
            for _, pk in self.drift_pool[:8] + self.explore_pool[:15]:
                if pk not in exclude and pk not in out:
                    out.append(pk)
            return out
    def _near_artists(self):
        near = {}
        last = [ak for ak in self.recent[-3:] if ak]
        for ak in last:
            for a2, m in (self.sim.cached_similar(ak) or [])[:25]:
                x = float(m) * 0.7
                if x > near.get(a2, 0.0):
                    near[a2] = x
        for ak in last:
            near[ak] = 1.0
        return near
    def pick(self, is_ready, exclude=(), ready_only=True, exclude_tks=(), offset=0, sv=None):
        with self.lock:
            w = self.weights()
            vec, norm = sv if sv is not None else (self._sv_eff, self._sv_norm)
            qf = w["Qf"] / (norm + SESSION_PRIOR) if norm > 0 else 0.0
            eps = w["eps"] + (0.45 if self.explore_boost > 0 else 0.0)
            use_explore = bool(self.explore_pool) and self.rng.random() < eps
            if self.drift_pool and self.drift_left - offset == 0:
                sources = [self.drift_pool, self.base_rank]
            elif use_explore:
                sources = [self.explore_pool, self.base_rank]
            else:
                sources = [self.base_rank]
            last_ak = self.recent[-1] if self.recent else None
            recent5 = self.recent[-5:]
            near = self._near_artists()
            session = self.session
            gap = min(REPEAT_GAP, max(0, len(self.base_rank) - 1)) if self.repeating else 0
            blocked = set(self.recent_tks[-gap:]) if gap else ()
            ex_songs = {self._song_of(t) for t in exclude_tks} if exclude_tks else ()
            for allow_same_artist in (False, True):
                for source in sources:
                    pool = []
                    for base, pk in source:
                        if pk in exclude:
                            continue
                        tr = self.catalog.items.get(pk)
                        if tr is None or tr.tk in exclude_tks or tr.tk in blocked:
                            continue
                        if self.played_in_session(tr) or (ex_songs and same_song_key(tr.a, tr.t) in ex_songs):
                            continue
                        if ready_only and not is_ready(pk):
                            continue
                        if tr.ak and tr.ak == last_ak and not allow_same_artist:
                            continue
                        if tr.ak and self.profile.is_banned(tr.ak):
                            continue
                        if self.profile.is_disliked(tr.tk):
                            continue
                        s = base - 0.5 * recent5.count(tr.ak) - MMR_LAMBDA * near.get(tr.ak, 0.0)
                        q = session.get(tr.ak, 0.0) if tr.ak else 0.0
                        if q:
                            s += w["Q"] * math.tanh(q / 2.0)
                        if qf:
                            pairs, fnorm, _ = self.feats(tr)
                            if fnorm:
                                s += qf * dot_pairs(pairs, vec) / fnorm
                        pool.append((s, pk))
                        if len(pool) >= PICK_SCAN:
                            break
                    if pool:
                        pool.sort(reverse=True)
                        return softmax_pick(pool[:PICK_POOL], self.rng)
            return None
    def pick_many(self, n, is_ready, exclude=(), ready_only=True, exclude_tks=()):
        out = []
        ex = set(exclude)
        ex_tks = set(exclude_tks)
        with self.lock:
            saved_recent = list(self.recent)
            vec = dict(self._sv_eff)
            try:
                for i in range(n):
                    norm = math.sqrt(sum(x * x for x in vec.values()))
                    pk = self.pick(is_ready, ex, ready_only, ex_tks, i, (vec, norm))
                    if pk is None:
                        break
                    out.append(pk)
                    ex.add(pk)
                    tr = self.catalog.items.get(pk)
                    if tr:
                        ex_tks.add(tr.tk)
                        if tr.ak:
                            self.recent.append(tr.ak)
                        vec = {k: v * SESSION_DECAY for k, v in vec.items()}
                        for k, v in self.feats(tr)[0]:
                            vec[k] = vec.get(k, 0.0) + CURRENT_TRACK_WEIGHT * v
            finally:
                self.recent = saved_recent
        return out
class Play:
    __slots__ = ("key", "tk", "ak", "a", "t", "d", "start", "listened", "prog", "in_wave",
                 "scrobbled", "last_seen", "acc")
    def __init__(self, key, a, t, d, in_wave, acc):
        self.key = key
        self.a = a or ""
        self.t = t or ""
        self.d = int(d or 0)
        self.ak = artist_key(self.a)
        self.tk = track_key(self.a, self.t)
        self.start = time.time()
        self.listened = 0.0
        self.prog = 0.0
        self.in_wave = in_wave
        self.scrobbled = False
        self.last_seen = time.time()
        self.acc = acc


__all__ = [
    'VIBE_MIN_TRACKS',
    'VIBE_MIN_ARTISTS',
    'VIBE_ARTIST_TRACKS',
    'VIBE_MAX_SINGLE',
    'VIBE_MAX',
    'VIBE_MAX_ARTISTS',
    'VIBE_SAME',
    'VibeBook',
    'Similarity',
    'TrackGenres',
    'MoodBook',
    'dot_pairs',
    'softmax_pick',
    'WaveEngine',
    'Play',
]
