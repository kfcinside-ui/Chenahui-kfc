"""Player Skins: core."""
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



VERSION = "0.8.5"

PKG = "com.exteragram.messenger.player"
SHEET = PKG + ".MusicPlayerSheet"
LAYOUT = SHEET + "$PlayerLayout"
MINI = PKG + ".mini.MiniPlayerUiHelper"
ITEM_OPTIONS = "org.telegram.ui.Components.ItemOptions"
STYLE_OFF, STYLE_SPOTIFY, STYLE_YANDEX, STYLE_SOUNDCLOUD = 0, 1, 2, 3
STYLE_NAMES = ["off", "spotify", "yandex", "soundcloud"]
FONT_NAMES = {"spotify": "Manrope", "yandex": "Golos Text", "soundcloud": "Inter"}
EXACTLY = 1073741824
VISIBLE, INVISIBLE, GONE = 0, 4, 8
SP = 2
FONT_MIRRORS = ["https://cdn.jsdelivr.net/gh/google/fonts@main/", "https://raw.githubusercontent.com/google/fonts/main/"]
FONT_FILES = {
    "spotify": ("manrope.ttf", "ofl/manrope/Manrope%5Bwght%5D.ttf"),
    "yandex": ("golostext.ttf", "ofl/golostext/GolosText%5Bwght%5D.ttf"),
    "soundcloud": ("inter.ttf", "ofl/inter/Inter%5Bopsz%2Cwght%5D.ttf"),
}
DEEZER_SEARCH = "https://api.deezer.com/search/artist"
MYWAVE_POST = "https://t.me/floppamother_bio/11"
MD3_URL = "https://t.me/exteraSettings?s=md3Styles"
WAVE_BINS = 250
DAY = 86400.0
ARTIST_SPLIT = re.compile(r"\s*(?:,|;|&|/|\bfeat\.?|\bft\.?|\bfeaturing\b|\bx\b|×)\s*", re.I)
STR = {
    "style": ("Стиль плеера", "Player style"),
    "style_off": ("Выключен", "Off"),
    "style_y": ("Яндекс Музыка", "Yandex Music"),
    "theme": ("Тема", "Theme"),
    "hdr_main": ("Оформление", "Look"),
    "hdr_style": ("Настройки стиля «%s»", "%s style settings"),
    "pick_style": ("Выберите стиль, и здесь появятся его настройки", "Pick a style to see its settings"),
    "font_one": ("Шрифт как в оригинале", "Font like the original"),
    "font_one_sub": ("%s — свободный шрифт, близкий к оригинальному. Уже встроен в плагин",
                     "%s, a free font close to the original. Bundled with the plugin"),
    "timer_sub_button": ("Кнопка в плеере и пункт в меню ⋮", "A button in the player and an item in the ⋮ menu"),
    "timer_sub_menu": ("Пункт в меню ⋮ плеера", "An item in the player's ⋮ menu"),
    "note_common": ("Изменения применяются при следующем открытии плеера. Нужен новый плеер exteraGram. "
                    "В альбомной ориентации и на планшетах остаётся обычный вид.",
                    "Changes apply the next time the player is opened. Requires the new exteraGram player. "
                    "Landscape and tablets keep the stock look."),
    "note_dark": ("Этот стиль всегда тёмный, как оригинал.", "This style is always dark, like the original."),
    "theme_dark": ("Тёмная", "Dark"),
    "theme_light": ("Светлая", "Light"),
    "theme_tg": ("Как в Telegram", "Same as Telegram"),
    "mini": ("Оформлять мини-плеер", "Style the mini player"),
    "wave": ("Настоящая форма волны", "Real waveform"),
    "wave_sub": ("Считается по файлу трека, пока считается — имитация",
                 "Computed from the track file, an imitation is shown meanwhile"),
    "photos": ("Фото исполнителей", "Artist photos"),
    "photos_sub": ("Фото с Deezer, туда уходит только имя исполнителя. Нет фото — обложка",
                   "Photos from Deezer, only the artist name is sent. No photo - the cover"),
    "timer_on": ("Таймер сна", "Sleep timer"),
    "timer_place": ("Где кнопка таймера", "Timer button"),
    "others": ("Скрывать кнопки других плагинов", "Hide other plugins' buttons"),
    "others_sub": ("Например, лайки «Моей волны». В стиле свои кнопки на месте оригинала, и они тоже работают через «Мою волну»",
                   "My Wave's likes, for example. The style has its own buttons where the original app has them, "
                   "and they work through My Wave too"),
    "timer_row": ("В нижнем ряду", "In the bottom row"),
    "timer_repeat": ("Вместо повтора (он уйдёт в меню ⋮)", "Instead of repeat (it moves to the ⋮ menu)"),
    "log": ("Отправить журнал плагина в Избранное", "Send the plugin log to Saved Messages"),
    "log_sent": ("Журнал отправлен в Избранное", "Log sent to Saved Messages"),
    "log_fail": ("Не удалось отправить журнал", "Could not send the log"),
    "log_caption": ("Журнал плагина «Скины плеера» %s", "Player Skins %s log"),
    "md3": ("Нужен MD3-плеер exteraGram", "The exteraGram MD3 player is required"),
    "md3_sub": ("Плагин работает только с MD3-плеером. Нажмите, чтобы открыть настройку",
                "The plugin works only with the MD3 player. Tap to open the setting"),
    "md3_fail": ("Не удалось открыть настройку MD3", "Could not open the MD3 setting"),
    "debug": ("Подробный журнал", "Verbose log"),
    "debug_sub": ("Пишет каждый вызов, хук и ошибку. Включайте, когда что-то работает не так",
                  "Logs every call, hook and error. Turn it on when something misbehaves"),
    "swipe": ("Свайп вверх — текст песни", "Swipe up for lyrics"),
    "spicy": ("Интеграция Spicy Lyrics", "Spicy Lyrics integration"),
    "spicy_sub": ("Живой текст: подсветка по словам, размытие строк, фон по обложке, нажатие на строку перематывает. "
                  "Своя реализация по мотивам Spicy Lyrics, слова подсвечиваются приблизительно",
                  "Animated lyrics: word highlight, blurred lines, cover background, tap a line to seek. "
                  "Our own take inspired by Spicy Lyrics, words are lit approximately"),
    "swipe_sub": ("Свайп вниз в начале текста возвращает к плееру", "Swipe down at the top of the lyrics to go back to the player"),
    "reopen": ("Откройте плеер заново, чтобы увидеть изменения", "Reopen the player to see the changes"),
    "from_channel": ("Играет из канала", "Playing from Channel"),
    "from_group": ("Играет из группы", "Playing from Group"),
    "from_chat": ("Играет из чата", "Playing from Chat"),
    "from_saved": ("Играет из Избранного", "Playing from Saved Messages"),
    "from_profile": ("Играет из профиля", "Playing from Profile"),
    "from_search": ("Играет из поиска", "Playing from Search"),
    "from_music": ("Играет из музыки", "Playing from Music"),
    "lyrics_preview": ("Текст песни", "Lyrics preview"),
    "vibe_by_track": ("Моя волна по треку", "My Wave by track"),
    "vibe_form": ("Вид кнопки волны", "Wave button look"),
    "vibe_form_pill": ("Маленькая, в ряду кнопок", "Small, in the button row"),
    "vibe_form_card": ("Большая, над текстом песни", "Large, above the lyrics line"),
    "cfont": ("Свои шрифты", "Your own fonts"),
    "cfont_none": ("Нажмите на файл .ttf или .otf в любом чате и выберите «%s». Можно добавить несколько начертаний",
                   "Tap a .ttf or .otf file in any chat and pick “%s”. You can add several weights"),
    "cfont_some": ("%s · начертаний: %d. Нажмите, чтобы убрать", "%s · weights: %d. Tap to remove"),
    "cfont_pick": ("Шрифт для какого стиля?", "Font for which style?"),
    "cfont_added": ("Шрифт «%s» (%d) добавлен для %s. Откройте плеер заново", "“%s” (%d) added for %s. Reopen the player"),
    "cfont_bad": ("Это не шрифт, который Android может открыть (.ttf / .otf)", "Not a font Android can open (.ttf / .otf)"),
    "cfont_nofile": ("Сначала скачайте файл в чате", "Download the file in the chat first"),
    "cfont_clear": ("Убрать свои шрифты для %s?", "Remove your fonts for %s?"),
    "cfont_cleared": ("Свои шрифты убраны", "Your fonts removed"),
    "cfont_menu": ("Шрифт для плеера", "Font for the player"),
    "cfont_remove": ("Убрать", "Remove"),
    "cancel": ("Отмена", "Cancel"),
    "streak_row": ("подряд", "in a row"),
    "streak_best": ("рекорд %d", "best %d"),
    "streak_next": ("«{name}» через {left}", "{name} in {left}"),
    "streak_top": ("высший уровень", "top level"),
    "streak_lost": ("серия прервалась", "streak lost"),
    "vibe_short": ("Моя волна", "My Wave"),
    "vibe_opt": ("Моя волна по треку", "My Wave by track"),
    "vibe_opt_sub": ("Кнопка запуска волны по текущему треку. Без плагина «Моя волна» — с замочком",
                     "Starts a wave from the current track. Without the My Wave plugin it shows a lock"),
    "comment_hint": ("Комментарий…", "Comment…"),
    "speed": ("Скорость воспроизведения", "Playback speed"),
    "order": ("Порядок и повтор", "Order and repeat"),
    "lyrics": ("Текст песни", "Lyrics"),
    "dislike": ("Не нравится", "Dislike"),
    "timer": ("Таймер сна", "Sleep timer"),
    "timer_off": ("Выключить таймер", "Turn off the timer"),
    "timer_min": ("%d мин", "%d min"),
    "timer_hour": ("1 час", "1 hour"),
    "timer_track": ("До конца трека", "End of track"),
    "timer_left": ("Осталось %d мин", "%d min left"),
    "timer_set": ("Таймер сна: %s", "Sleep timer: %s"),
    "timer_cancel": ("Таймер сна выключен", "Sleep timer is off"),
    "timer_fired": ("Таймер сна: музыка на паузе", "Sleep timer: playback paused"),
    "liked": ("Добавлено в «Нравится»", "Added to Liked"),
    "unliked": ("Убрано из «Нравится»", "Removed from Liked"),
    "saved": ("Трек сохранён в Избранное", "Track saved to Saved Messages"),
    "playlist": ("Добавить в плейлист", "Add to playlist"),
    "pl_title": ("Сохранить в", "Saved in"),
    "pl_done": ("Готово", "Done"),
    "pl_liked": ("Любимое", "Liked Songs"),
    "pl_liked_sub_on": ("В любимом · нажмите, чтобы убрать", "In Liked · tap to remove"),
    "pl_liked_sub_off": ("Избранное / Моя волна", "Saved Messages / My Wave"),
    "pl_new": ("Добавить плейлист", "New playlist"),
    "pl_new_sub": ("Выбрать Telegram-канал как плейлист", "Choose a Telegram channel as a playlist"),
    "pl_added": ("Добавлено в «%s»", "Added to %s"),
    "pl_already": ("Трек уже добавлен в «%s»", "Already in %s"),
    "pl_tracks": ("%d треков", "%d songs"),
    "pl_pick_title": ("Выберите канал-плейлист", "Choose a channel playlist"),
    "pl_no_channels": ("Не найдено каналов с правом публикации", "No channels found where you can post"),
    "pl_exists": ("Этот канал уже добавлен", "This channel is already added"),
    "pl_cfg": ("Плейлисты (%d)", "Playlists (%d)"),
    "pl_cfg_sub": ("Каналы для добавления треков из плеера", "Channels used as playlists in the player"),
    "pl_tap_remove": ("Нажмите, чтобы убрать из списка", "Tap to remove from list"),
    "pl_removed": ("Плейлист «%s» убран", "Removed playlist %s"),
    "pl_empty": ("Плейлисты не выбраны", "No playlists selected"),
    "pl_ya_title": ("Добавить в плейлист", "Add to playlist"),
    "pl_ya_fav": ("Мне нравится", "My Favorites"),
    "pl_ya_new": ("Создать плейлист", "Create new playlist"),
    "pl_sc_new": ("Создать плейлист", "Create playlist"),
    "wave_needed": ("Нужен плагин «Моя волна»", "The My Wave plugin is needed"),
    "wave_needed_text": ("«Моя волна по треку» работает вместе с плагином «Моя волна». Установите его из поста автора, "
                         "и кнопка откроется.",
                         "My Wave by track works together with the My Wave plugin. Install it from the author's post "
                         "and the button unlocks."),
    "open_post": ("Открыть пост", "Open the post"),
    "close": ("Закрыть", "Close"),
    "no_wave": ("Дизлайки работают вместе с плагином «Моя волна»", "Dislikes work together with the My Wave plugin"),
    "no_cast": ("Трансляция на устройства недоступна", "Casting is not available"),
    "no_chat": ("Этот трек не из чата", "This track is not from a chat"),
    "protected": ("Автор запретил сохранение", "Saving is restricted"),
}
_RU_LANGS = ("ru", "uk", "be", "kk")
_LANG = {"ru": None, "ts": 0.0}
LOG = []
ERR_SEEN = {}


def _lang_code():
    try:
        loc = LocaleController.getInstance().getCurrentLocale()
        code = str(loc.getLanguage() or "") if loc is not None else ""
        if code:
            return code
    except Exception:
        _dexc("_lang_code:L158")
        pass
    try:
        return str(Locale.getDefault().getLanguage() or "")
    except Exception:
        _dexc("_lang_code:L163")
        return ""


def is_ru():
    now = time.time()
    if _LANG["ru"] is None or now - _LANG["ts"] > 5.0:
        _LANG["ru"] = _lang_code().lower().replace("-", "_").split("_")[0] in _RU_LANGS
        _LANG["ts"] = now
    return _LANG["ru"]


def T(key):
    pair = STR[key]
    return pair[0] if is_ru() else pair[1]


# ---- logging (rewritten) ----
_DEBUG = {"on": False, "max": 400, "max_off": 400, "path": None, "t_persist": 0.0, "plugin": None, "keys": ['fonts', 'fonts_soundcloud', 'fonts_spotify', 'fonts_yandex', 'mini', 'mini_soundcloud', 'mini_spotify', 'mini_yandex', 'others', 'others_soundcloud', 'others_spotify', 'others_yandex', 'photos', 'real_wave', 'spicy_lyrics', 'style', 'swipe_lyrics', 'theme', 'timer', 'timer_place', 'timer_soundcloud', 'timer_spotify', 'timer_yandex', 'vibe_form_spotify', 'vibe_soundcloud', 'vibe_spotify', 'vibe_yandex']}


def _dbg_ts():
    t = time.time()
    return "%s.%03d %-12s" % (time.strftime("%H:%M:%S", time.localtime(t)), int((t % 1) * 1000), threading.current_thread().name[:12])


def log(msg):
    try:
        LOG.append("%s %s" % (_dbg_ts(), msg))
        del LOG[:-_DEBUG["max"]]
    except Exception:
        pass


def log_exc(where):
    """Records an exception once per place, so per-frame hooks cannot flood the log."""
    try:
        n = ERR_SEEN.get(where, 0) + 1
        ERR_SEEN[where] = n
        if n <= 3:
            log("ERROR in %s (#%d):\n%s" % (where, n, traceback.format_exc().strip()))
    except Exception:
        pass
    _derr(where)


def _dlog(msg):
    if _DEBUG["on"]:
        log(msg)


def _dinfo(msg):
    log(msg)


def _dbg_ring():
    return list(LOG)


def _dbg_header():
    out = ["Player Skins %s" % VERSION, "verbose: %s, uptime %ds" % ("ON" if _DEBUG["on"] else "off", time.time() - _DBG_T0)]
    out += _dbg_env()
    p = _DEBUG.get("plugin")
    if p is None:
        return out
    def part(label, fn):
        try:
            out.append("%s: %s" % (label, fn()))
        except Exception as e:
            out.append("%s: <%s>" % (label, _tn(e)))
    part("hooks", lambda: p.hooks_ok)
    part("style", lambda: "style=%s theme=%s fonts=%s mini=%s photos=%s timer=%s others=%s" % (
        p.style(), p.get_setting("theme", 0), p.fonts_enabled(), p.per_style("mini"), p.photos_enabled(),
        p.timer_enabled(), p.hide_others()))
    part("controller", lambda: "none" if p.ctrl is None else "active=%s closed=%s fails=%s" % (
        p.ctrl.active, p.ctrl.closed, p.ctrl.fails))
    part("my wave", lambda: "found" if p.mywave() is not None else "not found")
    part("stores", lambda: "likes=%d saved=%d waves=%d" % (len(p.likes.data), len(p.saved.data), len(p.waves.data)))
    part("error counters", lambda: dict(ERR_SEEN))
    return out

# ======================= debug toolkit (added) =======================
# Always on (cheap): error ring with full tracebacks, counters of swallowed exceptions, per-session log file.
# Only with "verbose log" switched on: method tracing, hook / task / network traces, slow-call detection.
_DBG_LOCK = threading.Lock()
_PERSIST_LOCK = threading.Lock()
_DBG_ERRS = {}      # "place | last line" -> [count, first time, last time, traceback]
_DBG_SILENT = {}    # place -> [count, last exception text]
_DBG_SAMPLE = {}    # key -> [window start, calls, not logged]
_DBG_BUCKET = [40.0, 0.0]
_DBG_T0 = time.time()
_DBG_STATS = {}     # label -> [calls, total ms, max ms], filled only while verbose log is on
_SECRETISH = ("key", "secret", "token", "session")
_TOKENISH = re.compile(r"[A-Za-z0-9_\-+=]{20,}")


def _tn(v):
    """Short type name, e.g. ValueError or ArrayList."""
    try:
        return str(type(v)).split("'")[1].rsplit(".", 1)[-1]
    except Exception:
        return "?"


def _dsafe(v, n=60):
    """Short, side-effect free description of a value (never calls repr() on foreign objects)."""
    try:
        if v is None or isinstance(v, (bool, int, float)):
            s = repr(v)
        elif isinstance(v, str):
            # token-like strings (hex / encoded keys) are never shown, only their length
            s = "<str %d>" % len(v) if _TOKENISH.fullmatch(v) else repr(v)
        elif isinstance(v, (list, tuple, set, frozenset, dict)):
            s = "%s[%d]" % (_tn(v), len(v))
        else:
            s = "<%s>" % _tn(v)
        return s if len(s) <= n else s[:n - 1] + "~"
    except Exception:
        return "<?>"


def _dargs(args, kw):
    parts = [_dsafe(a) for a in args[:6]] + ["%s=%s" % (k, _dsafe(v)) for k, v in list(kw.items())[:4]]
    if len(args) > 6:
        parts.append("+%d" % (len(args) - 6))
    return ", ".join(parts)


def _dsample(key, limit=5, window=5.0):
    """True while `key` has logged fewer than `limit` lines in the current `window` seconds; the rest is only counted."""
    now = time.time()
    carry = 0
    with _DBG_LOCK:
        s = _DBG_SAMPLE.get(key)
        if s is None or now - s[0] >= window:
            carry = s[2] if s else 0
            s = _DBG_SAMPLE[key] = [now, 0, 0]
        s[1] += 1
        ok = s[1] <= limit
        if not ok:
            s[2] += 1
    if carry:
        _dlog("%s: +%d calls not logged (sampling)" % (key, carry))
    return ok


def _dbudget():
    """Global cap for trace lines (about 25 per second, bursts up to 40), so tracing cannot flood the log."""
    now = time.time()
    with _DBG_LOCK:
        b = _DBG_BUCKET
        b[0] = min(40.0, b[0] + (now - b[1]) * 25.0) if b[1] else 40.0
        b[1] = now
        if b[0] >= 1.0:
            b[0] -= 1.0
            return True
    return False


def _derr(where):
    """Remembers the exception being handled with its full traceback (always, independent of the verbose switch)."""
    try:
        tb = traceback.format_exc().strip()
        last = tb.splitlines()[-1] if tb else ""
        k = "%s | %s" % (where, last[:140])
        now = time.strftime("%H:%M:%S")
        with _DBG_LOCK:
            rec = _DBG_ERRS.get(k)
            if rec is None:
                if len(_DBG_ERRS) >= 40:
                    _DBG_ERRS.pop(next(iter(_DBG_ERRS)))
                rec = _DBG_ERRS[k] = [0, now, now, tb]
            rec[0] += 1
            rec[2] = now
        _persist()
    except Exception:
        pass


def _dexc(where):
    """Called from an `except` block that swallows an exception: counts it per place and logs the first ones."""
    try:
        with _DBG_LOCK:
            rec = _DBG_SILENT.get(where)
            if rec is None:
                rec = _DBG_SILENT[where] = [0, ""]
            rec[0] += 1
            n = rec[0]
        if n <= 3 or _DEBUG["on"]:
            rec[1] = traceback.format_exc().strip().splitlines()[-1][:200]
        if _DEBUG["on"] and (n <= 3 or n % 200 == 0):
            _dlog("swallowed at %s (#%d) %s" % (where, n, rec[1]))
    except Exception:
        pass


def _trace(fn, label, light, method):
    """Wraps a method: with verbose log on, logs call, result, time and exceptions. `light` = per-frame code:
    only exceptions and slow calls are logged."""
    import functools

    @functools.wraps(fn)
    def w(*a, **kw):
        if not _DEBUG["on"]:
            return fn(*a, **kw)
        full = (not light) and _dsample(label) and _dbudget()
        if full:
            _dlog("-> %s(%s)" % (label, _dargs(a[1:] if method else a, kw)))
        t0 = time.time()
        try:
            r = fn(*a, **kw)
        except BaseException as e:
            if _dsample(label + " !", 5, 30.0):
                _dlog("!! %s raised %s: %s" % (label, _tn(e), str(e)[:160]))
            raise
        dt = (time.time() - t0) * 1000.0
        st = _DBG_STATS.get(label)
        if st is None:
            st = _DBG_STATS[label] = [0, 0.0, 0.0]
        st[0] += 1
        st[1] += dt
        if dt > st[2]:
            st[2] = dt
        if full:
            _dlog("<- %s = %s  %.0fms" % (label, _dsafe(r), dt))
        if dt >= (80.0 if light else 400.0) and _dsample(label + " slow", 3, 30.0):
            _dlog("SLOW %s %.0fms" % (label, dt))
        return r
    return w


def _t(label, light=False, method=True):
    """Decorator for a method; with verbose log on it traces the call (see _trace)."""
    def deco(fn):
        return _trace(fn, label, light, method)
    return deco


class _DThread(threading.Thread):
    """Thread that records start, end and uncaught exceptions."""

    def run(self):
        _dlog("thread start: %s" % self.name)
        try:
            threading.Thread.run(self)
        except BaseException:
            _derr("thread " + str(self.name))
            _dinfo("thread %s died: %s" % (self.name, traceback.format_exc().strip().splitlines()[-1]))
            raise
        finally:
            _dlog("thread end: %s" % self.name)


def _dbg_env():
    out = []
    try:
        from java import jclass
        b = jclass("android.os.Build")
        v = jclass("android.os.Build$VERSION")
        out.append("device: %s %s, Android %s (API %s)" % (b.MANUFACTURER, b.MODEL, v.RELEASE, v.SDK_INT))
    except Exception as e:
        out.append("device: unknown (%s)" % _tn(e))
    try:
        from java import jclass
        bv = jclass("org.telegram.messenger.BuildVars")
        out.append("app: %s (%s)" % (bv.BUILD_VERSION_STRING, bv.BUILD_VERSION))
    except Exception as e:
        out.append("app: unknown (%s)" % _tn(e))
    try:
        from java import jclass
        out.append("locale: %s" % jclass("java.util.Locale").getDefault().toString())
    except Exception:
        pass
    return out


def _dbg_settings():
    p = _DEBUG.get("plugin")
    out = []
    if p is None:
        return out
    for k in _DEBUG["keys"]:
        try:
            v = p.get_setting(k, None)
        except Exception as e:
            v = "<%s>" % _tn(e)
        if any(s in k.lower() for s in _SECRETISH):
            v = "set" if v else "empty"
        out.append("%s=%s" % (k, _dsafe(v, 40)))
    return [", ".join(out[i:i + 5]) for i in range(0, len(out), 5)]


def _dbg_digest(top=8):
    """A few lines for the on-screen diagnostics: most frequent errors and swallowed exceptions."""
    with _DBG_LOCK:
        errs = sorted(_DBG_ERRS.items(), key=lambda kv: -kv[1][0])[:top]
        sil = sorted(_DBG_SILENT.items(), key=lambda kv: -kv[1][0])[:top]
    lines = []
    if errs:
        lines.append("Errors:")
        lines += ["  x%d %s" % (r[0], k) for k, r in errs]
    if sil:
        lines.append("Swallowed exceptions:")
        lines += ["  x%d %s - %s" % (r[0], k, r[1]) for k, r in sil]
    return lines


def _dbg_dump():
    out = ["== header =="]
    try:
        out += _dbg_header()
    except Exception as e:
        out.append("header failed: %r" % (e,))
    out.append("settings:")
    try:
        out += ["  " + l for l in _dbg_settings()]
    except Exception as e:
        out.append("  failed: %r" % (e,))
    with _DBG_LOCK:
        errs = list(_DBG_ERRS.items())
        sil = sorted(_DBG_SILENT.items(), key=lambda kv: -kv[1][0])[:40]
    out += ["", "== errors, always recorded (%d kinds) ==" % len(errs)]
    for k, r in errs:
        out.append("[x%d %s..%s] %s" % (r[0], r[1], r[2], k))
        out.append(r[3])
    out += ["", "== swallowed exceptions: count, place, last =="]
    out += ["x%d  %s  %s" % (r[0], k, r[1]) for k, r in sil]
    out += ["", "== hot spots (verbose only): total ms, calls, avg ms, max ms, method =="] + _dbg_hotspots()
    out += ["", "== log, verbose %s ==" % ("ON" if _DEBUG["on"] else "off")] + _dbg_ring()
    return "\n".join(out)


def _dbg_hotspots(top=25):
    rows = sorted(list(_DBG_STATS.items()), key=lambda kv: -kv[1][1])[:top]
    return ["%9.0f  %7d  %7.3f  %7.1f  %s" % (r[1], r[0], r[1] / max(1, r[0]), r[2], k) for k, r in rows]


def _dbg_prev(n=150):
    p = _DEBUG.get("path")
    try:
        with open(str(p) + ".prev", encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()[-n:]
    except Exception:
        return []


def _dbg_report():
    """Everything for a bug report: this session plus the tail of the previous one (what happened before a crash)."""
    prev = _dbg_prev()
    text = _dbg_dump()
    if prev:
        text += "\n\n== previous session, tail ==\n" + "\n".join(prev)
    return text


def _persist(force=False):
    """Writes the session log to disk (at most every 5 s), so it survives a crash or a restart."""
    p = _DEBUG.get("path")
    now = time.time()
    if not p or (not force and now - _DEBUG["t_persist"] < 5.0):
        return
    if not _PERSIST_LOCK.acquire(False):
        return
    try:
        _DEBUG["t_persist"] = now
        with open(p, "w", encoding="utf-8") as f:
            f.write(_dbg_dump())
    except Exception:
        pass
    finally:
        _PERSIST_LOCK.release()


def _dbg_start(path, plugin):
    """Opens a debug session: keeps the previous session's file as .prev and records the environment."""
    try:
        _DEBUG["plugin"] = plugin
        _DEBUG["path"] = path
        _DEBUG["t_persist"] = 0.0
        if os.path.exists(path):
            os.replace(path, path + ".prev")
    except Exception:
        _dexc("_dbg_start")
    _dinfo("session start, version %s" % VERSION)
    for line in _dbg_env():
        _dinfo(line)


def _dbg_stop():
    _dinfo("session end")
    _persist(True)
    _DEBUG["plugin"] = None


def _dbg_set_debug(on):
    on = bool(on)
    _DEBUG["on"] = on
    _DEBUG["max"] = 3000 if on else _DEBUG["max_off"]
    _dinfo("verbose log %s" % ("ON" if on else "off"))
    if on:
        _persist(True)
# ===================== end of debug toolkit =====================


def ui(fn, delay=0):
    def _run():
        try:
            fn()
        except Exception:
            log_exc("ui")
    try:
        if delay:
            run_on_ui_thread(_run, delay)
        else:
            run_on_ui_thread(_run)
    except Exception:
        log_exc("run_on_ui_thread")


def toast(text, kind="show_info"):
    def _show():
        try:
            if kind == "show_success":
                BulletinHelper.show_success(text)
            elif kind == "show_error":
                BulletinHelper.show_error(text)
            else:
                BulletinHelper.show_info(text)
        except Exception:
            _dexc("toast._show:L592")
            pass
    ui(_show)


__all__ = [
    'VERSION',
    'PKG',
    'SHEET',
    'LAYOUT',
    'MINI',
    'ITEM_OPTIONS',
    'STYLE_OFF',
    'STYLE_SPOTIFY',
    'STYLE_YANDEX',
    'STYLE_SOUNDCLOUD',
    'STYLE_NAMES',
    'FONT_NAMES',
    'EXACTLY',
    'VISIBLE',
    'INVISIBLE',
    'GONE',
    'SP',
    'FONT_MIRRORS',
    'FONT_FILES',
    'DEEZER_SEARCH',
    'MYWAVE_POST',
    'MD3_URL',
    'WAVE_BINS',
    'DAY',
    'ARTIST_SPLIT',
    'STR',
    '_RU_LANGS',
    '_LANG',
    'LOG',
    'ERR_SEEN',
    '_lang_code',
    'is_ru',
    'T',
    '_DEBUG',
    '_dbg_ts',
    'log',
    'log_exc',
    '_dlog',
    '_dinfo',
    '_dbg_ring',
    '_dbg_header',
    '_DBG_LOCK',
    '_PERSIST_LOCK',
    '_DBG_ERRS',
    '_DBG_SILENT',
    '_DBG_SAMPLE',
    '_DBG_BUCKET',
    '_DBG_T0',
    '_DBG_STATS',
    '_SECRETISH',
    '_TOKENISH',
    '_tn',
    '_dsafe',
    '_dargs',
    '_dsample',
    '_dbudget',
    '_derr',
    '_dexc',
    '_trace',
    '_t',
    '_DThread',
    '_dbg_env',
    '_dbg_settings',
    '_dbg_digest',
    '_dbg_dump',
    '_dbg_hotspots',
    '_dbg_prev',
    '_dbg_report',
    '_persist',
    '_dbg_start',
    '_dbg_stop',
    '_dbg_set_debug',
    'ui',
    'toast',
]
