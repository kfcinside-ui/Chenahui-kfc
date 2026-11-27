"""Player Skins: media."""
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


# ---------------------------------------------------------------- storage, fonts, waveform

class Store:
    @_t("Store.__init__")
    def __init__(self, path, default):
        self.path = path
        self.data = default
        self.lock = threading.Lock()
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, type(default)):
                    self.data = loaded
        except Exception:
            log_exc("store load")

    @_t("Store.save")
    def save(self):
        try:
            with self.lock:
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, self.path)
        except Exception:
            log_exc("store save")

    @_t("Store.save_async")
    def save_async(self):
        _DThread(target=self.save, name="PlayerSkins-save", daemon=True).start()



FONT_EXTS = (".ttf", ".otf")


def font_info(path):
    """(weight, is_variable, family) read from the font file's own tables (OS/2 usWeightClass, fvar, name);
    None if this is not a font Android can load. Collections (.ttc) are not supported."""
    import struct
    try:
        with open(path, "rb") as f:
            data = f.read(1 << 20)
    except Exception:
        return None
    if len(data) < 12 or data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        return None
    try:
        n = struct.unpack(">H", data[4:6])[0]
        tables = {}
        for i in range(n):
            o = 12 + 16 * i
            tag = data[o:o + 4]
            off, ln = struct.unpack(">II", data[o + 8:o + 16])
            tables[tag] = (off, ln)
        weight = 400
        if b"OS/2" in tables:
            off = tables[b"OS/2"][0]
            if off + 6 <= len(data):
                weight = int(struct.unpack(">H", data[off + 4:off + 6])[0]) or 400
        family = ""
        if b"name" in tables:
            off = tables[b"name"][0]
            if off + 6 <= len(data):
                count, sto = struct.unpack(">HH", data[off + 2:off + 6])
                best = {}
                for i in range(count):
                    r = off + 6 + 12 * i
                    if r + 12 > len(data):
                        break
                    pid, eid, lid, nid, ln, so = struct.unpack(">HHHHHH", data[r:r + 12])
                    if nid not in (1, 4, 16):
                        continue
                    raw = data[off + sto + so:off + sto + so + ln]
                    try:
                        txt = raw.decode("utf-16-be") if pid in (0, 3) else raw.decode("latin-1")
                    except Exception:
                        continue
                    best.setdefault(nid, txt)
                family = best.get(4) or best.get(16) or best.get(1) or ""
        return max(1, min(1000, weight)), (b"fvar" in tables), family.strip()
    except Exception:
        return None



def bundled_font(name, copy_to):
    """Path of a font shipped in the archive's assets/fonts. If the runtime gives no real file path,
    the bytes are copied once next to the downloaded fonts. None when the archive has no such font."""
    try:
        from elyx import get_environment
        assets = get_environment().get("assets")
    except Exception:
        return None
    if assets is None:
        return None
    asset = None
    for key in ("fonts/" + name, "fonts/" + name.rsplit(".", 1)[0]):
        try:
            asset = assets[key]
            break
        except Exception:
            continue
    if asset is None:
        log("font %s: not in assets" % name)
        return None
    try:
        path = str(asset.path_str)
        if path and os.path.exists(path):
            return path
    except Exception:
        _dexc("bundled_font:path")
    try:
        data = asset.content_bytes()
        os.makedirs(os.path.dirname(copy_to), exist_ok=True)
        tmp = copy_to + ".tmp"
        with open(tmp, "wb") as f:
            f.write(bytes(data))
        os.replace(tmp, copy_to)
        log("font %s copied from assets (%d bytes)" % (name, len(data)))
        return copy_to
    except Exception:
        log_exc("bundled font")
        return None


class Fonts:
    @_t("Fonts.__init__")
    def __init__(self, directory):
        self.dir = directory
        self.cache = {}
        self.custom = {}
        self.loading = set()
        self.on_ready = None

    @_t("Fonts.path")
    def path(self, skin):
        """The font file to use: the copy bundled in the .elyx archive, or the downloaded one as a fallback."""
        name = FONT_FILES[skin][0]
        local = os.path.join(self.dir, name)
        if os.path.exists(local):
            return local
        return bundled_font(name, local) or local

    # ---- the user's own font files (the original apps' fonts are not free, so they can not ship here)
    def custom_dir(self, skin):
        return os.path.join(self.dir, "custom", skin)

    @_t("Fonts.custom_files")
    def custom_files(self, skin):
        """[(weight, variable, path, family)] the user added for a skin, read once and kept until changed."""
        got = self.custom.get(skin)
        if got is not None:
            return got
        out = []
        d = self.custom_dir(skin)
        try:
            for name in sorted(os.listdir(d)):
                if name.lower().endswith(FONT_EXTS):
                    path = os.path.join(d, name)
                    info = font_info(path)
                    if info is not None:
                        out.append((info[0], info[1], path, info[2] or name))
        except Exception:
            pass
        self.custom[skin] = out
        return out

    @_t("Fonts.add_custom")
    def add_custom(self, skin, src_path, name=None):
        """Copies a font file in for a skin. Returns (weight, family) or None if it is not a usable font."""
        info = font_info(src_path)
        if info is None:
            return None
        d = self.custom_dir(skin)
        os.makedirs(d, exist_ok=True)
        base = os.path.basename(name or src_path)
        if not base.lower().endswith(FONT_EXTS):
            base += ".ttf"
        dst = os.path.join(d, base)
        tmp = dst + ".tmp"
        with open(src_path, "rb") as fi, open(tmp, "wb") as fo:
            fo.write(fi.read())
        os.replace(tmp, dst)
        self.forget(skin)
        return info[0], info[2] or base

    @_t("Fonts.clear_custom")
    def clear_custom(self, skin):
        d = self.custom_dir(skin)
        try:
            for name in os.listdir(d):
                os.remove(os.path.join(d, name))
        except Exception:
            pass
        self.forget(skin)

    def forget(self, skin):
        self.custom.pop(skin, None)
        for key in [k for k in self.cache if k[0] == skin]:
            self.cache.pop(key, None)

    def _custom_typeface(self, skin, weight):
        files = self.custom_files(skin)
        if not files:
            return None
        upright = [f for f in files if not re.search(r"italic|oblique|курсив", f[3], re.I)]
        files = upright or files
        var = [f for f in files if f[1]]
        if var:
            builder = A.Typeface.Builder(var[0][2])
            builder.setFontVariationSettings("'wght' %d" % weight)
            return builder.build()
        # static files: the nearest weight; on a tie the heavier one, so bold text never looks thin
        pick = min(files, key=lambda f: (abs(f[0] - weight), -f[0]))
        return A.Typeface.Builder(pick[2]).build()

    @_t("Fonts.get")
    def get(self, skin, weight, enabled=True):
        """Typeface of the skin font, or the system one while the font is not downloaded yet."""
        key = (skin, weight)
        tf = self.cache.get(key)
        if tf is not None:
            return tf
        if enabled and skin in FONT_FILES:
            try:
                tf = self._custom_typeface(skin, weight)
            except Exception:
                tf = None
                log_exc("custom typeface")
            if tf is not None:
                self.cache[key] = tf
                return tf
            path = self.path(skin)
            if os.path.exists(path):
                try:
                    builder = A.Typeface.Builder(path)
                    builder.setFontVariationSettings("'wght' %d" % weight)
                    tf = builder.build()
                    if tf is not None:
                        self.cache[key] = tf
                        return tf
                except Exception:
                    log_exc("typeface")
            else:
                self.download(skin)
        return AndroidUtilities.bold() if weight >= 600 else AndroidUtilities.regular()

    @_t("Fonts.download")
    def download(self, skin):
        if skin in self.loading:
            return
        self.loading.add(skin)
        _DThread(target=self._download, args=(skin,), name="PlayerSkins-font", daemon=True).start()

    @_t("Fonts._download")
    def _download(self, skin):
        try:
            import requests
            name, rel = FONT_FILES[skin]
            for base in FONT_MIRRORS:
                try:
                    resp = requests.get(base + rel, timeout=(6, 30))
                    data = resp.content if resp.status_code == 200 else b""
                    if len(data) > 20000 and data[:4] in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
                        os.makedirs(self.dir, exist_ok=True)
                        tmp = self.path(skin) + ".tmp"
                        with open(tmp, "wb") as f:
                            f.write(data)
                        os.replace(tmp, self.path(skin))
                        log("font %s downloaded (%d bytes)" % (name, len(data)))
                        if self.on_ready is not None:
                            ui(self.on_ready)
                        return
                    log("font %s: bad response from %s (%s)" % (name, base, resp.status_code))
                except Exception as e:
                    log("font %s: %s failed: %r" % (name, base, e))
        except Exception:
            log_exc("font download")
        finally:
            self.loading.discard(skin)


def fake_wave(seed_text, bins=WAVE_BINS):
    """Plausible-looking waveform, always the same for the same track."""
    digest = hashlib.sha256(seed_text.encode("utf-8", "replace")).digest()
    vals = []
    for i in range(bins):
        x = i / float(bins)
        b = digest[i % len(digest)] / 255.0
        b2 = digest[(i * 7 + 3) % len(digest)] / 255.0
        slow = 0.5 + 0.28 * math.sin(x * 6.2832 * (1.5 + digest[0] / 128.0) + digest[1] / 40.0)
        mid = 0.2 * math.sin(x * 6.2832 * (6 + digest[2] / 32.0) + digest[3] / 40.0)
        env = min(1.0, x * 14.0) * min(1.0, (1.0 - x) * 10.0 + 0.25)
        vals.append(max(0.08, min(1.0, (slow + mid) * (0.55 + 0.45 * b) * env + 0.12 * b2)))
    return vals


def decode_wave(path, bins=WAVE_BINS, budget=30.0):
    """Loudness sampled at `bins` positions of an audio file, 0..1. Raises on failure."""
    import audioop
    from android.media import MediaExtractor, MediaCodec
    from java import jbyte
    started = time.time()
    extractor = MediaExtractor()
    codec = None
    try:
        extractor.setDataSource(path)
        fmt = None
        mime = None
        for i in range(extractor.getTrackCount()):
            cand = extractor.getTrackFormat(i)
            m = cand.getString("mime")
            if m is not None and str(m).startswith("audio/"):
                extractor.selectTrack(i)
                fmt, mime = cand, str(m)
                break
        if fmt is None or not fmt.containsKey("durationUs"):
            raise RuntimeError("no audio track")
        duration = int(fmt.getLong("durationUs"))
        if duration <= 0:
            raise RuntimeError("zero duration")
        codec = MediaCodec.createDecoderByType(mime)
        codec.configure(fmt, None, None, 0)
        codec.start()
        info = MediaCodec.BufferInfo()
        chunk = jarray(jbyte)([0] * 4096)
        peaks = []
        for b in range(bins):
            if time.time() - started > budget:
                raise RuntimeError("time budget exceeded at bin %d" % b)
            extractor.seekTo(jlong(int(duration * (b + 0.5) / bins)), MediaExtractor.SEEK_TO_CLOSEST_SYNC)
            codec.flush()
            level = 0
            got = 0
            eos = False
            for _ in range(24):
                if not eos:
                    idx = codec.dequeueInputBuffer(jlong(5000))
                    if idx >= 0:
                        size = extractor.readSampleData(codec.getInputBuffer(idx), 0)
                        if size < 0:
                            codec.queueInputBuffer(idx, 0, 0, jlong(0), MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            eos = True
                        else:
                            codec.queueInputBuffer(idx, 0, size, jlong(int(extractor.getSampleTime())), 0)
                            extractor.advance()
                out = codec.dequeueOutputBuffer(info, jlong(5000))
                if out >= 0:
                    n = min(int(info.size), 4096) & ~1
                    if n > 0:
                        buf = codec.getOutputBuffer(out)
                        buf.position(int(info.offset))
                        buf.get(chunk, 0, n)
                        try:
                            data = bytes(chunk)[:n]
                        except Exception:
                            _dexc("decode_wave:L1476")
                            data = bytes((chunk[k] & 0xFF) for k in range(n))
                        level = max(level, audioop.rms(data, 2))
                        got += 1
                    codec.releaseOutputBuffer(out, False)
                    if got >= 2 or (int(info.flags) & 4):
                        break
            peaks.append(level)
        top = float(max(peaks)) if peaks else 0.0
        if top <= 0:
            raise RuntimeError("silent result")
        return [max(0.06, min(1.0, (p / top) ** 0.7)) for p in peaks]
    finally:
        try:
            if codec is not None:
                codec.stop()
                codec.release()
        except Exception:
            _dexc("decode_wave:L1494")
            pass
        try:
            extractor.release()
        except Exception:
            _dexc("decode_wave:L1499")
            pass


def sc_wave_bitmap(vals, up, down):
    """White mask, one bar per value: bars above the baseline and a fainter reflection under it."""
    bar, gap = max(2, P(2.2)), max(1, P(1.1))
    count = len(vals)
    width = count * (bar + gap)
    height = up + gap + down
    bmp = A.Bitmap.createBitmap(max(1, width), max(1, height), A.Bitmap.Config.ARGB_8888)
    canvas = A.Canvas(bmp)
    paint = A.Paint(1)
    paint.setStyle(A.Paint.Style.FILL)
    for i, v in enumerate(vals):
        x = i * (bar + gap)
        hu = max(P(2), int(up * v))
        hd = max(1, int(down * v))
        paint.setColor(jint(WHITE))
        canvas.drawRect(F(x), F(up - hu), F(x + bar), F(up), paint)
        paint.setColor(jint(with_alpha(WHITE, 0.5)))
        canvas.drawRect(F(x), F(up + gap), F(x + bar), F(up + gap + hd), paint)
    return bmp, width, height


__all__ = [
    'FONT_EXTS',
    'font_info',
    'bundled_font',
    'Store',
    'Fonts',
    'fake_wave',
    'decode_wave',
    'sc_wave_bitmap',
]
