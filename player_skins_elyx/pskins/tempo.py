"""Player Skins: tempo and beat grid of a track, found from a few short pieces of its audio."""
import math
import operator
import time
from array import array
from java import jarray, jlong
from .core import *  # noqa


# ---------------------------------------------------------------- analysis (plain Python, no Android)

FPS = 100
MIN_BPM, MAX_BPM = 60.0, 200.0
LOW_W, FULL_W = 1.0, 0.5
LOW_C, FULL_C = 1.0, 0.3
DOUBLE_AT = 0.6
DOUBLE_MAX = 185.0
HALVE_FROM = 125.0
HALVE_AT = 0.5
TEMPO_V = 2
WINDOWS = 8
WINDOW_S = 8.0


def _onset(lg, w=25):
    """Rises of a log loudness curve, minus their local mean: peaks where something is struck."""
    n = len(lg)
    on = [0.0] * n
    for i in range(2, n):
        d = lg[i] - max(lg[i - 1], lg[i - 2] * 0.5 + lg[i - 1] * 0.5)
        on[i] = d if d > 0 else 0.0
    pre = [0.0]
    for v in on:
        pre.append(pre[-1] + v)
    out = [0.0] * n
    for i in range(n):
        lo, hi = max(0, i - w), min(n, i + w + 1)
        d = on[i] - (pre[hi] - pre[lo]) / float(hi - lo)
        out[i] = d if d > 0 else 0.0
    return out


def envelope(pcm, sr, ch):
    """Onset curve at FPS frames a second, (mixed, low band). The low band is a box average of the samples
    (kick, bass, snare body), so offbeat hi-hats do not pull the beat off the kick."""
    x = pcm if isinstance(pcm, array) else array("h", pcm)
    blk = max(1, int(sr / 1400.0)) * ch
    m = len(x) // blk
    low = [sum(x[i * blk:(i + 1) * blk]) for i in range(m)]
    fr = sr / float(FPS) / (blk // ch)
    n = int(m / fr)
    lamp = [0.0] * n
    famp = [0.0] * n
    hop = max(1, int(sr / FPS)) * ch
    for i in range(n):
        seg = low[int(i * fr):int((i + 1) * fr)]
        lamp[i] = sum(map(abs, seg)) / float(max(1, len(seg)) * blk)
        s = x[i * hop:(i + 1) * hop:2 * ch]
        famp[i] = sum(map(abs, s)) / float(max(1, len(s)))
    cl = max(1.0, LOW_C * sum(lamp) / max(1, n))
    cf = max(1.0, FULL_C * sum(famp) / max(1, n))
    lo = _onset([math.log(1.0 + a / cl) for a in lamp])
    fu = _onset([math.log(1.0 + a / cf) for a in famp])
    return [LOW_W * a + FULL_W * b for a, b in zip(lo, fu)], lo


def _autocorr(o, lags):
    n = len(o)
    return {L: (sum(map(operator.mul, o[:n - L], o[L:])) / float(n - L) if n > L else 0.0) for L in lags}


def pick_period(envs):
    """Beat period in frames: autocorrelation of all pieces, leaning to ~120 BPM when octaves compete."""
    lo, hi = int(FPS * 60 / MAX_BPM), int(FPS * 60 / MIN_BPM) + 1
    lags = list(range(max(2, lo // 2), hi * 2 + 2))
    tot = dict.fromkeys(lags, 0.0)
    for o in envs:
        r = _autocorr(o, lags)
        for L in lags:
            tot[L] += r[L]
    best, bl, sc = -1.0, None, {}
    for L in range(lo, hi + 1):
        bpm = 60.0 * FPS / L
        prior = math.exp(-0.5 * (math.log(bpm / 120.0, 2) / 0.9) ** 2)
        v = tot[L] + 0.5 * tot.get(2 * L, 0.0) + 0.25 * (tot.get(L // 2, 0.0) + tot.get((L + 1) // 2, 0.0))
        sc[L] = v * prior
        if sc[L] > best:
            best, bl = sc[L], L
    if bl is None or best <= 0:
        return None
    a, c = sc.get(bl - 1, best), sc.get(bl + 1, best)
    den = a - 2 * best + c
    off = 0.5 * (a - c) / den if den < 0 else 0.0
    return bl + max(-0.5, min(0.5, off))


def comb(o, T, phi):
    n = len(o)
    s, cnt, t = 0.0, 0, phi
    while t < n - 1:
        i = int(t + 0.5)
        v = o[i]
        if i > 0 and o[i - 1] > v:
            v = o[i - 1]
        if i + 1 < n and o[i + 1] > v:
            v = o[i + 1]
        s += v
        cnt += 1
        t += T
    return s / max(1, cnt)


def best_phase(o, T):
    best, bp = -1.0, 0.0
    for p in range(int(T)):
        sc = comb(o, T, float(p))
        if sc > best:
            best, bp = sc, float(p)
    return bp, best


def refine_period(o, T):
    best = (-1.0, T)
    for k in range(-20, 21):
        TT = T * (1.0 + k * 0.001)
        sc = best_phase(o, TT)[1]
        if sc > best[0]:
            best = (sc, TT)
    return best[1]


def mid_ratio(envs, lows, T):
    """How strong the low band hits halfway between beats, against on them: kick-snare-kick-snare at a
    fast tempo looks like a half tempo with strong middles."""
    on = mid = 0.0
    for o, lo in zip(envs, lows):
        ph = best_phase(o, T)[0]
        on += comb(lo, T, ph)
        mid += comb(lo, T, ph + T / 2.0)
    return mid / on if on > 0 else 0.0


def analyze(windows):
    """windows: [(start_s, pcm16, sample_rate, channels)]. -> {"bpm", "anchors": [(beat_s, period_s)],
    "strength"} or None. Each piece gets its own beat phase, so a tempo that drifts a bit still lines up."""
    both = [(t0, envelope(pcm, sr, ch)) for t0, pcm, sr, ch in windows]
    both = [(t0, e) for t0, e in both if len(e[0]) > 300]
    if not both:
        return None
    envs = [e[0] for _, e in both]
    T = pick_period(envs)
    if T is None:
        return None
    lows = [e[1] for _, e in both]
    doubled = halved = False
    mid = mid_ratio(envs, lows, T)
    if mid >= DOUBLE_AT and 60.0 * FPS / (T / 2.0) <= DOUBLE_MAX:
        T = T / 2.0
        doubled = True
    elif 60.0 * FPS / T >= HALVE_FROM and mid_ratio(envs, lows, 2.0 * T) < HALVE_AT:
        T = 2.0 * T
        halved = True
    anchors, strength = [], []
    for t0, (o, _) in both:
        Tw = refine_period(o, T)
        ph, sc = best_phase(o, Tw)
        mean = sum(o) / len(o)
        strength.append(sc / mean if mean > 0 else 0.0)
        anchors.append((round(t0 + ph / FPS, 3), round(Tw / FPS, 5)))
    return {"bpm": round(60.0 * FPS / T, 2), "anchors": anchors, "v": TEMPO_V,
            "strength": round(sum(strength) / len(strength), 2), "mid": round(mid, 3),
            "doubled": doubled, "halved": halved}


class BeatGrid:
    """Beats of the whole track from the anchors: between two analysed pieces the period is stretched so
    that a whole number of beats fits, when that number is clear."""

    def __init__(self, res):
        self.bpm = float(res["bpm"])
        self.strength = float(res.get("strength", 0.0))
        self.doubled = bool(res.get("doubled", False))
        self.mid = float(res.get("mid", 0.0))
        period = 60.0 / self.bpm
        a = sorted((float(b), float(p)) for b, p in res["anchors"])
        segs = []
        for i, (b, p) in enumerate(a):
            per = p
            if i + 1 < len(a):
                n = (a[i + 1][0] - b) / period
                k = int(round(n))
                if k > 0 and abs(n - k) < 0.3:
                    per = (a[i + 1][0] - b) / k
            segs.append((b, per))
        self.segs = segs
        self.starts = [b for b, _ in segs]

    def next_beat(self, t):
        """First beat at or after t seconds."""
        import bisect
        j = max(0, bisect.bisect_right(self.starts, t) - 1)
        b, p = self.segs[j]
        k = math.ceil((t - b) / p - 1e-6)
        nb = b + k * p
        if j + 1 < len(self.segs) and nb > self.starts[j + 1]:
            nb = self.starts[j + 1]
        return nb


# ---------------------------------------------------------------- decoding (Android)

def window_starts(dur, count=WINDOWS, wlen=WINDOW_S):
    count = max(1, min(count, int(dur / (wlen * 1.5))))
    return [max(0.0, min(dur - wlen, dur * (i + 0.5) / count - wlen / 2.0)) for i in range(count)]


def decode_windows(path, wlen=WINDOW_S, count=WINDOWS, budget=30.0):
    """Short pieces of 16-bit PCM spread over the track: [(start_s, bytes, sample_rate, channels)]."""
    from android.media import MediaExtractor, MediaCodec
    from java import jbyte
    started = time.time()
    ex = MediaExtractor()
    codec = None
    out_list = []
    try:
        ex.setDataSource(path)
        fmt = mime = None
        for i in range(ex.getTrackCount()):
            cand = ex.getTrackFormat(i)
            m = cand.getString("mime")
            if m is not None and str(m).startswith("audio/"):
                ex.selectTrack(i)
                fmt, mime = cand, str(m)
                break
        if fmt is None or not fmt.containsKey("durationUs"):
            raise RuntimeError("no audio track")
        dur = int(fmt.getLong("durationUs")) / 1e6
        if dur < 20:
            raise RuntimeError("too short")
        sr = int(fmt.getInteger("sample-rate"))
        ch = int(fmt.getInteger("channel-count"))
        codec = MediaCodec.createDecoderByType(mime)
        codec.configure(fmt, None, None, 0)
        codec.start()
        info = MediaCodec.BufferInfo()
        bufs = {}
        for s in window_starts(dur, count, wlen):
            if time.time() - started > budget:
                break
            ex.seekTo(jlong(int(s * 1e6)), MediaExtractor.SEEK_TO_PREVIOUS_SYNC)
            codec.flush()
            parts, t0, got, eos = [], None, 0, False
            need = int(wlen * sr) * ch * 2
            for _ in range(4000):
                if got >= need:
                    break
                if not eos:
                    idx = codec.dequeueInputBuffer(jlong(5000))
                    if idx >= 0:
                        size = ex.readSampleData(codec.getInputBuffer(idx), 0)
                        if size < 0:
                            codec.queueInputBuffer(idx, 0, 0, jlong(0), MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            eos = True
                        else:
                            codec.queueInputBuffer(idx, 0, size, jlong(int(ex.getSampleTime())), 0)
                            ex.advance()
                out = codec.dequeueOutputBuffer(info, jlong(5000))
                if out == -2:
                    of = codec.getOutputFormat()
                    sr = int(of.getInteger("sample-rate"))
                    ch = int(of.getInteger("channel-count"))
                    if of.containsKey("pcm-encoding") and int(of.getInteger("pcm-encoding")) not in (2,):
                        raise RuntimeError("pcm encoding %d" % int(of.getInteger("pcm-encoding")))
                    need = int(wlen * sr) * ch * 2
                elif out >= 0:
                    n = int(info.size) & ~1
                    pts = int(info.presentationTimeUs) / 1e6
                    if n > 0 and pts + 0.05 >= s:
                        chunk = bufs.get(n)
                        if chunk is None:
                            chunk = bufs[n] = jarray(jbyte)([0] * n)
                        buf = codec.getOutputBuffer(out)
                        buf.position(int(info.offset))
                        buf.get(chunk, 0, n)
                        if t0 is None:
                            t0 = pts
                        parts.append(bytes(chunk))
                        got += n
                    codec.releaseOutputBuffer(out, False)
                    if int(info.flags) & 4:
                        break
            if t0 is not None and got > sr * ch * 2 * 3:
                out_list.append((t0, b"".join(parts), sr, ch))
        return out_list
    finally:
        try:
            if codec is not None:
                codec.stop()
                codec.release()
        except Exception:
            _dexc("decode_windows:stop")
        try:
            ex.release()
        except Exception:
            _dexc("decode_windows:release")


def track_tempo(path):
    started = time.time()
    wins = decode_windows(path)
    if not wins:
        return None
    mid = time.time()
    res = analyze(wins)
    log("tempo: %s bpm, strength %s, %d pieces, decode %.1fs, analyse %.1fs" % (
        res and res["bpm"], res and res["strength"], len(wins), mid - started, time.time() - mid))
    return res


__all__ = [
    'analyze',
    'BeatGrid',
    'TEMPO_V',
    'decode_windows',
    'track_tempo',
    'window_starts',
]
