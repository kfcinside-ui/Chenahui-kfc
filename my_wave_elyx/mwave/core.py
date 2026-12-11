import functools
import hashlib
import json
import math
import os
import queue
import random
import re
import struct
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


VERSION = "2.3.18"
DAY = 86400.0
HALF_LIFE = 45 * DAY
MEMORY_MSGS = 1500
TENTATIVE = 3
HISTORY_KEEP = 40
REPEAT_GAP = 8
UA = {"User-Agent": "MyWave-exteraGram-plugin/1.1"}
M3_CLASS = "com.exteragram.messenger.player.MusicPlayerSheet"
TABS_CLASS = "org.telegram.ui.MainTabsActivity"
TAB_VIEW_CLASS = "org.telegram.ui.Components.glass.GlassTabView"
MD3_URL = "https://t.me/exteraSettings?s=md3Styles"
ITEM_OPTIONS = "org.telegram.ui.Components.ItemOptions"
CHARACTERS = ["Обычный", "Любимое", "Незнакомое", "Популярное"]
CHARACTER_HINTS = [
    "сбалансированно",
    "ближе к вашему вкусу",
    "больше новых исполнителей",
    "то, что слушают многие",
]
COLD_CHARACTER = 4
WARM_PLAYS = 30
WEIGHTS = {
    0: {"T": 1.0, "S": 1.0, "G": 1.0, "Q": 0.7, "Qf": 1.6, "P": 0.4, "F": 0.1, "N": 0.2, "R": 0.15, "eps": 0.15},
    1: {"T": 2.0, "S": 0.6, "G": 1.4, "Q": 0.7, "Qf": 1.2, "P": 0.2, "F": 0.8, "N": -0.3, "R": 0.10, "eps": 0.08},
    2: {"T": 0.3, "S": 1.4, "G": 1.2, "Q": 0.7, "Qf": 1.6, "P": 0.2, "F": -1.0, "N": 1.0, "R": 0.15, "eps": 0.30},
    3: {"T": 0.6, "S": 0.5, "G": 0.5, "Q": 0.7, "Qf": 1.0, "P": 2.0, "F": 0.0, "N": 0.1, "R": 0.20, "eps": 0.12},
    4: {"T": 0.4, "S": 0.4, "G": 0.6, "Q": 0.9, "Qf": 1.8, "P": 1.6, "F": 0.0, "N": 0.2, "R": 0.20, "eps": 0.20},
}
PROFILE_SCHEMA = 3
TASTE_HALF_LIFE = 60 * DAY
TASTE_MAX = 3000
TASTE_PRIOR = 2.0
SESSION_PRIOR = 0.5
SESSION_DECAY = 0.75
CURRENT_TRACK_WEIGHT = 0.3
MMR_LAMBDA = 0.3
PICK_SCAN = 150
PICK_POOL = 60
RERANK_TOP = 1500
DRIFT_EVERY = (4, 6)
FEATURE_DELTAS = {"complete": 1.0, "partial": 0.3, "skip": -1.0, "like": 2.0, "dislike": -2.0, "unlike": -2.0}
FEAT_W = {"genre": 1.0, "family": 0.5, "artist_genre": 0.5, "tag": 0.3, "channel": 0.4, "ru": 0.4, "epoch": 0.4}
_Y_RAP = ("rap", "rusrap", "foreignrap", "turkishrap", "israelirap", "arabicrap", "kazakhrap", "uzbekrap",
          "egyptrap", "khaleejirap", "levantrap", "moroccanrap", "urduhiphop")
_Y_ROCK = ("allrock", "rock", "rusrock", "ukrrock", "rnr", "prog", "postrock", "newwave", "folkrock",
           "stonerrock", "hardrock", "turkishrock", "israelirock")
_Y_POP = ("pop", "ruspop", "disco", "kpop", "japanesepop", "hyperpopgenre", "turkishpop", "uzbekpop",
          "israelipop", "azerbaijanpop", "arabicpop", "egyptianpop", "khaleejipop", "qazaqpop", "levantpop",
          "iraqipop", "moroccanpop", "punjabipopgenre", "urdupopgenre", "mizrahi")
_Y_METAL = ("metal", "progmetal", "epicmetal", "folkmetal", "gothicmetal", "industrial", "sludgemetal", "postmetal",
            "numetal", "metalcoregenre", "classicmetal", "thrashmetal", "deathmetal", "blackmetal", "doommetal",
            "alternativemetal")
_Y_PUNK = ("punk", "postpunk")
_Y_ALT = ("alternative", "indie", "local-indie", "posthardcore", "hardcore", "turkishalternative")
_Y_ELECTRO = ("electronics", "dance", "edmgenre", "techno", "house", "trance", "breakbeatgenre", "bassgenre", "dnb",
              "dubstep", "triphopgenre", "ukgaragegenre", "idmgenre", "experimental")
_Y_JAZZ = ("jazz", "tradjazz", "conjazz", "bebopgenre", "vocaljazz", "smoothjazz", "bigbands", "bestofjazz")
_Y_CLASSIC = ("classicalmusic", "vocal", "modern", "classical", "classicalmasterpieces")
_Y_RNB = ("rnb", "soul", "funk")
_Y_CHILL = ("relax", "meditation", "lounge", "ambientgenre", "newage", "triphopgenre")
_Y_NOT_STYLE = ("soundtrack", "films", "tvseries", "animated", "videogame", "musical", "bollywood", "animemusic",
                "holiday", "sport", "other", "children", "forchildren")
_Y_ENERGY = ("dance", "edmgenre", "techno", "trance", "dnb", "dubstep", "hardrock", "numetal", "metalcoregenre",
             "thrashmetal", "phonkgenre", "punk")
MOOD_ANY = "Любое"
MOODS = [
    ("Грустное", ("sad",), ("грустное", "sad songs", "грустный рэп", "melancholy"), ()),
    ("Бодрое", ("energetic", "sport"), ("бодрое", "workout rap", "для тренировки", "motivation"), _Y_ENERGY),
    ("Спокойное", ("relax", "beautiful"), ("спокойная музыка", "chill", "chill rap", "relax"), _Y_CHILL),
    ("Мрачное", ("dark", "aggressive"), ("мрачное", "dark rap", "dark phonk"), ()),
    ("Весёлое", (), ("весёлая музыка", "happy hits", "good vibes"), ()),
    ("Про любовь", (), ("про любовь", "love songs", "romantic"), ()),
    ("Ностальгия", (), ("ностальгия", "nostalgia", "throwback"), ()),
    ("Агрессивное", ("aggressive",), ("агрессивная музыка", "aggressive", "rage"), ()),
    ("На драйве", (), ("драйв", "adrenaline", "hype"), _Y_ENERGY),
    ("Дерзкое", (), ("дерзкий рэп", "swagger", "confidence"), ()),
    ("Ночное", (), ("ночная музыка", "late night", "night drive"), ()),
    ("Мечтательное", (), ("мечтательное", "dreamy", "dream pop"), ()),
    ("Меланхолия", (), ("меланхолия", "melancholic", "melancholy"), ()),
    ("Для тренировки", ("sport",), ("для тренировки", "workout", "gym"), _Y_ENERGY),
    ("Для фокуса", (), ("для учёбы", "deep focus", "focus"), _Y_CHILL),
    ("В дорогу", (), ("в дорогу", "road trip", "driving"), ()),
    ("Вечеринка", (), ("вечеринка", "party hits", "party"), ("dance", "edmgenre", "house")),
    ("Перед сном", (), ("перед сном", "sleep", "lullaby"), ("relax", "meditation", "ambientgenre")),
]
MOOD_CORE = 4
MOOD_KEYS = ["sad", "energetic", "calm", "dark", "happy", "love", "nostalgia", "aggressive", "drive", "bold", "night",
             "dreamy", "melancholy", "workout", "focus", "road", "party", "sleep"]
MOOD_WEIGHT = 1.0
MOOD_DIRECT = 1.0
MEME_CHANCE = 0.1
MEME_MS = 6000
MEME_DROP_MS = 3950
MOOD_ARTIST = 0.6
MOOD_GENRE = 0.3
MOOD_LIFT = 1.5
MOOD_MIN_ARTIST = 2
MOOD_PLAYLISTS = 10
MOOD_MIN_TRACKS = 50
_FAMILY = {}
for _fam, _ids in (("rap", _Y_RAP), ("rock", _Y_ROCK), ("pop", _Y_POP), ("metal", _Y_METAL), ("punk", _Y_PUNK),
                   ("alt", _Y_ALT), ("electro", _Y_ELECTRO), ("jazz", _Y_JAZZ), ("classic", _Y_CLASSIC),
                   ("rnb", _Y_RNB), ("chill", _Y_CHILL)):
    for _id in _ids:
        _FAMILY.setdefault(_id, _fam)
_IT_FAMILY = (("metal", "metal"), ("punk", "punk"), ("hip-hop", "rap"), ("hip hop", "rap"), ("rap", "rap"), ("rock", "rock"),
              ("k-pop", "pop"), ("pop", "pop"), ("electronic", "electro"), ("dance", "electro"), ("house", "electro"),
              ("techno", "electro"), ("trance", "electro"), ("dubstep", "electro"), ("jazz", "jazz"), ("classical", "classic"),
              ("r&b", "rnb"), ("soul", "rnb"), ("funk", "rnb"), ("alternative", "alt"), ("indie", "alt"))
def genre_family(label):
    if label.startswith("it:"):
        name = label[3:]
        return next((fam for part, fam in _IT_FAMILY if part in name), None)
    return _FAMILY.get(label)
STREAK_TIERS = [
    (0, "Штиль", "Дослушивай треки подряд"),
    (7, "Рябь", "Первая серия"),
    (30, "Прибой", "Волна тебя поняла"),
    (50, "Волна", "Полсотни без остановки"),
    (100, "Шторм", "Сотня подряд"),
    (200, "Цунами", "Выше уровня нет"),
]
MEDALS = ("🥇", "🥈", "🥉")
STREAK_MISSES = 2
STREAK_INVERT_FROM = 4
def streak_tier(n):
    return max(i for i, (low, _, _) in enumerate(STREAK_TIERS) if n >= low)
def format_duration(seconds):
    minutes = int(seconds // 60)
    if minutes < 1:
        return tl("меньше минуты")
    hours, rest = divmod(minutes, 60)
    if not hours:
        return tl("%d мин") % rest
    return tl("%d ч %d мин") % (hours, rest) if rest else tl("%d ч") % hours
SKIP_THRESHOLDS = [0.15, 0.30, 0.50]
INDEX_ALL = 1 << 30
LFM_CREATE_URL = "https://www.last.fm/api/account/create"
LFM_DEFAULT = True
ALERT_LIKE, ALERT_DISLIKE, ALERT_BAN, ALERT_PANEL = range(7101, 7105)
EN = {
    "Обычный": "Default",
    "Любимое": "Favorites",
    "Незнакомое": "Discover",
    "Популярное": "Popular",
    "Любое": "Any",
    "Грустное": "Sad",
    "Бодрое": "Energetic",
    "Спокойное": "Calm",
    "Мрачное": "Dark",
    "Штиль": "Still Water",
    "Дослушивай треки подряд": "Listen to tracks to the end, one after another",
    "Рябь": "Ripple",
    "Первая серия": "Your first streak",
    "Прибой": "Surf",
    "Волна тебя поняла": "The wave gets you",
    "Волна": "Wave",
    "Полсотни без остановки": "Fifty without stopping",
    "Шторм": "Storm",
    "Сотня подряд": "A hundred in a row",
    "Цунами": "Tsunami",
    "Выше уровня нет": "There is no higher level",
    "Яндекс Музыка": "Yandex Music",
    "M3-плеер": "M3 player",
    "Серия в плеере": "Streak in the player",
    "Избранное": "Saved Messages",
    "ещё не вызывался": "not called yet",
    "пустой ответ": "empty response",
    "канал недоступен": "channel unavailable",
    "сбой индексации": "indexing failed",
    "меньше минуты": "less than a minute",
    "%d мин": "%d min",
    "%d ч %d мин": "%d h %d min",
    "%d ч": "%d h",
    "пауза": "paused",
    "%s: %s, успешно %d (среднее %.0f мс), сбоев %d": "%s: %s, OK %d (average %.0f ms), failures %d",
    "Моя волна": "My Wave",
    "Настроение": "Mood",
    "Характер": "Character",
    "Настройки": "Settings",
    "Только треки 1–15 минут": "Only tracks of 1–15 minutes",
    "Учиться на всей музыке": "Learn from all music",
    "Плашка при смене трека": "Banner on track change",
    "Все настройки и каналы": "All settings and channels",
    "Добавить канал-источник": "Add a source channel",
    "Взять музыку из Избранного": "Use music from Saved Messages",
    "Все настройки": "All settings",
    "Остановить волну": "Stop the wave",
    "Запустить волну": "Start the wave",
    "Волна знакомится с вами: %d из %d треков. Потом здесь можно будет выбрать её характер.":
        "The wave is getting to know you: %d of %d tracks. After that, you can choose its character here.",
    "До уровня «%s» осталось %d. Рекорд: %d": "Until “%s”: %d more. Best: %d",
    "Рекорд: %d": "Best: %d",
    "Убрать": "Unlike",
    "Нравится": "Like",
    "Не то": "Not this",
    "Скрыть": "Hide",
    "По этому треку": "Based on this track",
    "Убрать из «Нравится»": "Remove from Liked",
    "Не нравится": "Dislike",
    "Моя волна: быстрая настройка": "My Wave: quick setup",
    "Шаг 1 из 3. Откуда брать музыку?\n\n"
    "Волна играет треки из ваших источников и учится на прослушиваниях. "
    "Источники можно добавить и позже в настройках или через ⋮ внутри канала.":
        "Step 1 of 3. Where should the music come from?\n\n"
        "The wave plays tracks from your sources and learns from what you listen to. "
        "You can also add sources later in the settings or via ⋮ inside a channel.",
    "Пропустить": "Skip",
    "Канал": "Channel",
    "Шаг 2 из 3. Подключить Last.fm?\n\n"
    "С ним точнее подбираются похожие исполнители и работает скробблинг. "
    "Нужен бесплатный ключ: кнопка «Получить API key» в настройках, затем вход в аккаунт.\n\n"
    "Без Last.fm похожих исполнителей подскажет Deezer.":
        "Step 2 of 3. Connect Last.fm?\n\n"
        "With it, similar artists are matched more accurately and scrobbling works. "
        "You need a free key: the “Get API key” button in the settings, then sign in to your account.\n\n"
        "Without Last.fm, Deezer will suggest similar artists.",
    "Подключить": "Connect",
    "Без Last.fm": "No Last.fm",
    "Настройка пропущена — всё есть в настройках плагина": "Setup skipped. Everything is in the plugin settings",
    "Готово": "Done",
    "Шаг 3 из 3. Волна запускается вкладкой «Волна» внизу или через меню ⋮ плеера.\n\n"
    "Дослушали трек — волна запомнит, что он нравится. Пропустили в начале — будет реже такое ставить.":
        "Step 3 of 3. Start the wave from the «Wave» tab at the bottom or the player's ⋮ menu.\n\n"
        "Listen to a track to the end and the wave remembers that you like it. "
        "Skip it early and it will play tracks like it less often.",
    "\n\nОсталось ввести API key и Shared secret в настройках и нажать «Войти в аккаунт Last.fm».":
        "\n\nAll that's left is to enter the API key and Shared secret in the settings and tap “Sign in to Last.fm”.",
    "Настроить Last.fm": "Set up Last.fm",
    "Открыть волну": "Open the wave",
    "Закрыть": "Close",
    "класс не найден": "class not found",
    "класс не найден — кнопки через боковое меню и плашку": "class not found, buttons via the side menu and the banner",
    "нет (%s) — режим плейлиста": "no (%s), playlist mode",
    "нет (%s) — опрос раз в секунду": "no (%s), polling once per second",
    "нет (%s) — кнопки через боковое меню и плашку": "no (%s), buttons via the side menu and the banner",
    "нет (%s)": "no (%s)",
    "ошибка: %s": "error: %s",
    "Моя волна: источник": "My Wave: source",
    "Добавить / убрать канал": "Add / remove the channel",
    "Не предлагать исполнителя": "Don't suggest this artist",
    "Меняю направление волны": "Changing the wave's direction",
    "Подбираю следующий трек…": "Picking the next track…",
    "Волна остановлена — играет другая музыка": "Wave stopped: other music is playing",
    "Сначала добавьте каналы-источники": "Add source channels first",
    "Волна уже настраивается…": "The wave is already being set up…",
    "Настраиваю волну…": "Setting up the wave…",
    "Волна остановлена": "Wave stopped",
    "Загружаю настроения, это около двух минут…": "Loading moods, this takes about two minutes…",
    "Не удалось загрузить настроения — проверьте соединение": "Could not load moods. Check your connection",
    "Нет треков с настроением «%s» — выберите другое": "No tracks with the “%s” mood. Choose another one",
    "Каналы ещё индексируются — попробуйте через минуту": "Channels are still being indexed. Try again in a minute",
    "В каналах-источниках не нашлось музыки": "No music found in the source channels",
    "Telegram не отдал треки — проверьте соединение и запустите ещё раз":
        "Telegram did not return the tracks. Check your connection and start again",
    "Знакомство": "Getting to know you",
    "Моя волна: ": "My Wave: ",
    "Треки с настроением «%s» закончились — волна остановлена": "No more tracks with the “%s” mood. Wave stopped",
    "Подходящие треки закончились — волна остановлена": "No more suitable tracks. Wave stopped",
    "Не удалось загрузить следующий трек — волна остановлена": "Could not load the next track. Wave stopped",
    "сбой (%s), загрузка через поиск": "failed (%s), loading via search",
    "Волна перестроена": "Wave rebuilt",
    "Last.fm: сессия истекла, войдите заново": "Last.fm: the session has expired, please sign in again",
    "Сначала введите API key и Shared secret Last.fm": "Enter the Last.fm API key and Shared secret first",
    "Разрешите доступ в браузере и вернитесь в Telegram": "Allow access in the browser and come back to Telegram",
    "Last.fm: вошли как %s": "Last.fm: signed in as %s",
    "Вы вышли из Last.fm": "You have signed out of Last.fm",
    "Сейчас не играет музыка": "No music is playing right now",
    "Убрано из «Нравится»": "Removed from Liked",
    "Нравится (%d)": "Liked (%d)",
    "Нажмите, чтобы убрать из «Нравится»": "Tap to remove from Liked",
    "Нажмите сердечко в плеере, чтобы добавить трек": "Tap the heart in the player to add a track",
    "Сохранённые понравившиеся треки": "Saved liked tracks",
    "Нравится: %s": "Liked: %s",
    "Больше не поставлю этот трек": "I won't play this track again",
    "Серия %d: %s": "Streak %d: %s",
    "Не удалось определить исполнителя": "Could not identify the artist",
    "%s скрыт(а) из волны": "%s is hidden from the wave",
    "Источником может быть только канал или супергруппа": "Only a channel or a supergroup can be a source",
    "Канал «%s» убран из Моей волны": "Channel “%s” removed from My Wave",
    "Избранное уже в источниках": "Saved Messages is already a source",
    "«%s» добавлен, индексирую музыку…": "“%s” added, indexing music…",
    "«%s»: %d треков (+%d)": "“%s”: %d tracks (+%d)",
    "Приватный канал добавьте через ⋮ внутри самого канала": "Add a private channel via ⋮ inside the channel itself",
    "Не похоже на @username канала": "This doesn't look like a channel @username",
    "@%s — это не канал": "@%s is not a channel",
    "Каналы обновлены: %d треков": "Channels updated: %d tracks",
    "Обновляю каналы…": "Updating channels…",
    "Копировать": "Copy",
    "Панель волны не открылась — открываю настройки": "The wave panel did not open. Opening the settings",
    "Волна играет": "The wave is playing",
    "Волна не запущена": "The wave is not running",
    "Загружаю настроения…": "Loading moods…",
    "Настроения загрузятся при запуске волны": "Moods will load when the wave starts",
    "@channel или t.me/channel": "@channel or t.me/channel",
    "Добавить канал": "Add a channel",
    "Публичный канал по @username или ссылке. Приватный — через ⋮ внутри канала.":
        "A public channel by @username or link. A private one: via ⋮ inside the channel.",
    "Добавить": "Add",
    "Отмена": "Cancel",
    "Канал убран": "Channel removed",
    "«%s»: %d треков": "“%s”: %d tracks",
    "Переиндексировать": "Reindex",
    "Убрать из волны": "Remove from the wave",
    "Треков в каталоге: %d (каналов: %d)": "Tracks in the catalog: %d (channels: %d)",
    "Прослушиваний учтено: %d": "Plays counted: %d",
    "Нравится: %d · Не нравится: %d · Скрыто исполнителей: %d": "Liked: %d · Disliked: %d · Hidden artists: %d",
    "Жанры определены: %d из %d": "Genres detected: %d of %d",
    "Источник похожих: %s": "Similar artists source: %s",
    "нет": "no",
    "да": "yes",
    "Топ-10 по времени:": "Top 10 by listening time:",
    "пока пусто — послушайте волну": "empty for now. Listen to the wave",
    "Время до версии 1.4.0 оценено по длине треков.": "Time before version 1.4.0 is estimated from track lengths.",
    "Топ по оценке волны:": "Top by wave score:",
    "Статистика волны": "Wave statistics",
    "Версия: ": "Version: ",
    "Хуки:": "Hooks:",
    "%s: %d из %d": "%s: %d of %d",
    "Волна активна: %s, в плейлисте %d, готово следующих %d": "Wave active: %s, in the playlist: %d, next ready: %d",
    "Подходящих треков: %d%s": "Suitable tracks: %d%s",
    " (новые закончились — берутся слышанные раньше)": " (new ones ran out, taking ones heard before)",
    "Сообщений в памяти: %d": "Messages in memory: %d",
    "Жанры определены: %d из %d%s": "Genres detected: %d of %d%s",
    " (идёт)": " (in progress)",
    "Настроения: ": "Moods: ",
    "Характеры: ": "Characters: ",
    "открыты": "unlocked",
    "знакомство, %d из %d треков": "getting to know you, %d of %d tracks",
    "Индексация: ": "Indexing: ",
    "не идёт": "not running",
    "Last.fm: ключ %s, сессия %s, в очереди скробблов %d": "Last.fm: key: %s, session: %s, scrobbles in queue: %d",
    "есть": "yes",
    "Сеть:": "Network:",
    "  Telegram: таймаутов %d, FLOOD_WAIT %d, getMessages: %s": "  Telegram: timeouts %d, FLOOD_WAIT %d, getMessages: %s",
    "Последние события:": "Recent events:",
    "Диагностика": "Diagnostics",
    "загружаются": "loading",
    "не загружены": "not loaded",
    "Моя волна: данные для оценки подбора": "My Wave: data for evaluating recommendations",
    "Архив отправлен в Избранное": "Archive sent to Saved Messages",
    "Не удалось выгрузить данные": "Could not export the data",
    "Сбросить историю?": "Reset the history?",
    "Оценки исполнителей, лайки и история прослушиваний будут удалены. Каналы и кэш Last.fm останутся.":
        "Artist scores, likes and listening history will be deleted. Channels and the Last.fm cache will stay.",
    "Сбросить": "Reset",
    "История сброшена": "History reset",
    "Откройте: Настройки → Плагины → Моя волна": "Open: Settings → Plugins → My Wave",
    "Скрытые исполнители": "Hidden artists",
    "Список пуст": "The list is empty",
    "Нажмите, чтобы вернуть в волну": "Tap to bring back to the wave",
    "%s снова в волне": "%s is back in the wave",
    "Данные": "Data",
    "Статистика": "Statistics",
    "Скрытые исполнители (%d)": "Hidden artists (%d)",
    "Выгрузить данные подбора в Избранное": "Export recommendation data to Saved Messages",
    "История, каталог и жанры для оценки алгоритма. Ключей там нет":
        "History, catalog and genres for evaluating the algorithm. No keys are included",
    "Подробный лог": "Verbose log",
    "Сбросить историю": "Reset history",
    "Last.fm и скробблинг": "Last.fm and scrobbling",
    "Выключено — похожие исполнители берутся из Deezer": "When off, similar artists come from Deezer",
    "Получить API key": "Get API key",
    "Откроет страницу last.fm, где выдают API key и Shared secret":
        "Opens the last.fm page that issues the API key and Shared secret",
    "Строка «API key» со страницы last.fm": "The “API key” line from the last.fm page",
    "Строка «Shared secret» с той же страницы": "The “Shared secret” line from the same page",
    "После ввода API key и Shared secret останется только войти в аккаунт кнопкой ниже. "
    "Без входа авторизация будет незавершённой и скробблинг не заработает.":
        "After entering the API key and Shared secret, just sign in with the button below. "
        "Without signing in, authorization stays incomplete and scrobbling won't work.",
    "Вошли как ": "Signed in as ",
    "Нажмите, чтобы выйти": "Tap to sign out",
    "Войти в аккаунт Last.fm": "Sign in to Last.fm",
    "Я подтвердил доступ — завершить вход": "I've allowed access, finish signing in",
    "Скробблинг": "Scrobbling",
    "Отправлять прослушанное в Last.fm": "Send what you listen to to Last.fm",
    "Что скробблить": "What to scrobble",
    "Всю музыку": "All music",
    "Только волну": "Only the wave",
    "Deezer, если нет ключа Last.fm": "Deezer if there is no Last.fm key",
    "Похожие исполнители без ключа": "Similar artists without a key",
    "Не удалось открыть last.fm": "Could not open last.fm",
    "Характер волны": "Wave character",
    "Откроется, когда волна узнает ваш вкус: %d из %d треков": "Unlocks when the wave learns your taste: %d of %d tracks",
    "Ранний пропуск — раньше": "Early skip: before",
    "15% трека": "15% of the track",
    "30% трека": "30% of the track",
    "50% трека": "50% of the track",
    "Учитывать прослушивания и вне волны": "Count listening outside the wave too",
    "Отсекает джинглы, подкасты и часовые миксы": "Filters out jingles, podcasts and hour-long mixes",
    "Определять жанры треков": "Detect track genres",
    "Нужны подбору похожих треков. Уходят только имя исполнителя и название":
        "Needed to find similar tracks. Only the artist name and title are sent",
    "С кнопкой «Не нравится». Те же действия есть в меню ⋮ плеера":
        "With a “Dislike” button. The same actions are in the player's ⋮ menu",
    "Серия на панели волны": "Streak on the wave panel",
    "Вкладка «Волна» внизу": "“Wave” tab at the bottom",
    "Кнопка в нижней панели приложения открывает панель волны": "A button in the app's bottom bar opens the wave panel",
    "Вкладка внизу": "Bottom tab",
    "панель вкладок не найдена": "tab bar not found",
    "Стоп": "Stop",
    "Бесконечный поток из ваших каналов под ваше настроение": "An endless stream from your channels, in your mood",
    "Скрыть исполнителя": "Hide artist",
    "Настроить волну": "Customize the wave",
    "Статистика": "Stats",
    "Треков в каталоге": "Tracks in the catalog",
    "Каналов-источников": "Source channels",
    "Прослушано": "Listened",
    "всё подряд": "a bit of everything",
    "энергия и драйв": "energy and drive",
    "фон и отдых": "background and rest",
    "под настроение": "for the mood",
    "тёмное и тяжёлое": "dark and heavy",
    "Откройте плеер с мини-плеера над чатами": "Open the player from the mini player above the chats",
    "нет активности": "no activity",
    "Счётчик прослушанных подряд внизу панели и в плеере":
        "A counter of tracks played in a row at the bottom of the panel and in the player",
    "Каналы-источники": "Source channels",
    "Добавить Избранное": "Add Saved Messages",
    "Добавить музыку профиля": "Add your profile music",
    "Треки, закреплённые в вашем профиле, станут источником волны и попадут в «Нравится»": "Tracks pinned to your profile become a wave source and go to Liked",
    "Музыка профиля": "Profile music",
    "Музыка профиля уже в источниках": "Profile music is already a source",
    "музыка профиля не поддерживается": "profile music is not supported by this app version",
    "%d треков · синхронизируется с профилем": "%d tracks · synced with your profile",

    "Музыка из ваших «Избранных» станет источником волны": "Music from your Saved Messages becomes a wave source",
    "%d треков": "%d tracks",
    "индексируется: %d из %d": "indexing: %d of %d",
    "Обновить все каналы": "Update all channels",
    "Каналы также добавляются через ⋮ → «Моя волна: источник» внутри канала. Наружу уходят только имена исполнителей и названия треков. Сообщения и чаты не передаются.":
        "You can also add channels via ⋮ → “My Wave: source” inside a channel. Only artist names and track titles leave your device. Messages and chats are never sent.",
    "Статистика, диагностика, скрытые исполнители, сброс": "Statistics, diagnostics, hidden artists, reset",
    "«Моя волна» работает только с MD3-плеером exteraGram": "My Wave works only with the exteraGram MD3 player",
    "Включить": "Enable",
    "Не удалось открыть настройку MD3": "Could not open the MD3 setting",
    "Нужен MD3-плеер exteraGram": "The exteraGram MD3 player is required",
    "Плагин работает только с MD3-плеером. Нажмите, чтобы открыть настройку":
        "The plugin works only with the MD3 player. Tap to open the setting",
}
_RU_LANGS = ("ru", "uk", "be", "kk")
_LANG = {"ru": None, "ts": 0.0}
def _lang_code():
    try:
        loc = LocaleController.getInstance().getCurrentLocale()
        code = str(loc.getLanguage() or "") if loc is not None else ""
        if code:
            return code
    except Exception:
        pass
    try:
        return str(Locale.getDefault().getLanguage() or "")
    except Exception:
        return ""
def is_ru():
    now = time.time()
    if _LANG["ru"] is None or now - _LANG["ts"] > 5.0:
        _LANG["ru"] = _lang_code().lower().replace("-", "_").split("_")[0] in _RU_LANGS
        _LANG["ts"] = now
    return _LANG["ru"]
def tl(text):
    return text if is_ru() else EN.get(text, text)
def mood_names():
    return [tl(MOOD_ANY)] + [tl(m[0]) for m in MOODS]
def character_names():
    return [tl(c) for c in CHARACTERS]
def tier_name(i):
    return tl(STREAK_TIERS[i][1])
def tier_line(i):
    return tl(STREAK_TIERS[i][2])
def ch_title(ch):
    from .tg import is_saved_ch
    title = (ch or {}).get("title")
    return tl(title) if title and int((ch or {}).get("id", 0) or 0) < 0 else title
_LOG_RING = []
_DEBUG = {"on": False, "logger": None}
_SECRET_RE = re.compile(r"(api_key|api_sig|session_key|token|secret|\bsk)=[^&\s'\")]+", re.I)
def scrub(text):
    return _SECRET_RE.sub(lambda m: m.group(1) + "=***", str(text))
def wlog(msg, debug=False):
    if debug and not _DEBUG["on"]:
        return
    text = scrub(msg)
    _LOG_RING.append(time.strftime("%H:%M:%S") + " " + text)
    del _LOG_RING[:-80]
    try:
        lg = _DEBUG["logger"]
        if lg is not None:
            (lg.debug if debug else lg.info)("%s", text)
        else:
            _sdk_log("[MyWave] " + text)
    except Exception:
        pass
def wlog_exc(where):
    wlog(where + ": " + traceback.format_exc().strip().splitlines()[-1])
    wlog(traceback.format_exc(), debug=True)
def to_list(jl):
    if jl is None:
        return []
    if isinstance(jl, (list, tuple)):
        return list(jl)
    try:
        return [jl.get(i) for i in range(jl.size())]
    except Exception:
        pass
    try:
        return list(jl)
    except Exception:
        return []
def ctx_get(ctx, key):
    if ctx is None:
        return None
    try:
        return ctx.get(key)
    except Exception:
        pass
    try:
        return ctx[key]
    except Exception:
        return None
_UI_TID = [None]
_BREATH = threading.local()
def breathe():
    tid = threading.get_ident()
    if tid == _UI_TID[0]:
        return
    now = time.perf_counter()
    last = getattr(_BREATH, "t", None)
    if last is None:
        _BREATH.t = now
    elif now - last >= 0.002:
        pause = getattr(_BREATH, "p", 0.0003)
        time.sleep(pause)
        end = time.perf_counter()
        if pause and end - now > 0.003:
            _BREATH.p = 0
        _BREATH.t = end
_DENS = [None]
def _f32(x):
    return struct.unpack("f", struct.pack("f", x))[0]
def dp_density(refresh=False):
    if refresh or _DENS[0] is None:
        try:
            from org.telegram.messenger import AndroidUtilities
            _DENS[0] = _f32(float(AndroidUtilities.density))
        except Exception:
            if _DENS[0] is None:
                return 1.0
    return _DENS[0]
def dp_px(value, dens=None):
    v = float(value)
    if v == 0:
        return 0
    d = dp_density() if dens is None else dens
    return int(math.ceil(_f32(d * _f32(v))))
def ui(fn, delay=0):
    def _wrapped():
        _UI_TID[0] = threading.get_ident()
        try:
            fn()
        except Exception:
            wlog_exc("ui")
    if delay:
        run_on_ui_thread(_wrapped, delay)
    else:
        run_on_ui_thread(_wrapped)
def _m3_bulletin(text):
    from .tg import _field
    try:
        sheet = _field(M3_CLASS, "instance").get(None)
        if sheet is None or not sheet.isShowing():
            return False
        from org.telegram.messenger import R as R_tg
        from org.telegram.ui.Components import BulletinFactory
        factory = BulletinFactory.of(sheet.getBulletinContainer(), sheet.getBulletinResourcesProvider())
        factory.createSimpleBulletin(R_tg.raw.info, text).show()
        return True
    except Exception:
        return False
def _toast(kind, text):
    text = scrub(text)
    def _show():
        if _m3_bulletin(text):
            return
        try:
            getattr(BulletinHelper, kind)(text)
        except Exception:
            pass
    ui(_show)
def toast_info(text):
    _toast("show_info", text)
def toast_ok(text):
    _toast("show_success", text)
def toast_err(text):
    _toast("show_error", text)
_BRACKETS_JUNK = re.compile(
    r"[\(\[\{][^\)\]\}]*(official|video|audio|lyric|lyrics|clip|клип|премьера|hq|hd|320|kbps|mp3|remaster|visualizer|full version)[^\)\]\}]*[\)\]\}]",
    re.I,
)
_FEAT = re.compile(r"[\(\[]\s*(feat\.?|ft\.?|featuring|при уч\.?)\s+[^\)\]]*[\)\]]|\s+(feat\.?|ft\.?|featuring)\s+.*$", re.I)
_NON_WORD = re.compile(r"[^\w\s]+", re.U)
_SPACES = re.compile(r"\s+")
_ARTIST_SPLIT = re.compile(r"\s*[,;]\s*|\s+(?:&|feat\.?|ft\.?|featuring|vs\.?|x|×)\s+", re.I)
def norm_text(s):
    s = (s or "").casefold().replace("ё", "е")
    s = s.replace("_", " ")
    s = _NON_WORD.sub(" ", s)
    return _SPACES.sub(" ", s).strip()
def primary_artist(artist):
    a = (artist or "").strip()
    parts = [p.strip() for p in _ARTIST_SPLIT.split(a) if p and p.strip()]
    return parts[0] if parts else a
@functools.lru_cache(maxsize=16384)
def artist_key(artist):
    return norm_text(primary_artist(artist))
@functools.lru_cache(maxsize=16384)
def title_key(title):
    t = _BRACKETS_JUNK.sub(" ", title or "")
    t = _FEAT.sub(" ", t)
    return norm_text(t)
def track_key(artist, title):
    return artist_key(artist) + "|" + title_key(title)
_ANY_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_TITLE_TAIL = re.compile(r"\s+[-–—|]\s+")
@functools.lru_cache(maxsize=16384)
def same_song_key(artist, title):
    t = _FEAT.sub(" ", _ANY_BRACKETS.sub(" ", title or ""))
    t = _TITLE_TAIL.split(t, 1)[0]
    return artist_key(artist) + "|" + (norm_text(t) or title_key(title))
_CYR_RE = re.compile("[а-яё]", re.I)
_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e",
    "ю": "yu", "я": "ya",
}
def has_cyrillic(s):
    return bool(_CYR_RE.search(s or ""))
def _latin(s):
    return "".join(_TRANSLIT.get(c, c) for c in norm_text(s))
def same_artist(local, remote):
    target = _latin(remote).replace(" ", "")
    if not target:
        return False
    names = [local] + _ARTIST_SPLIT.split(local or "")
    return any(_latin(n).replace(" ", "") == target for n in names if n)
def _clean_title(title):
    t = _BRACKETS_JUNK.sub(" ", title or "")
    return _SPACES.sub(" ", _FEAT.sub(" ", t)).strip()
def same_title(local, remote):
    a, b = _latin(_clean_title(local)), _latin(_clean_title(remote))
    if not a or not b:
        return False
    if a == b:
        return True
    short, longer = sorted((a, b), key=len)
    return len(short) >= 4 and longer.startswith(short + " ")
_CHANNEL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?(?:t\.me/|telegram\.me/|telegram\.dog/)?(?:s/)?@?([A-Za-z][A-Za-z0-9_]{3,31})(?:[/?#].*)?$",
    re.I,
)
_TG_RESOLVE_RE = re.compile(r"^tg://resolve\?(?:.*&)?domain=([A-Za-z][A-Za-z0-9_]{3,31})", re.I)
def parse_channel_ref(text):
    u = (text or "").strip()
    m = _CHANNEL_RE.match(u) or _TG_RESOLVE_RE.match(u)
    return m.group(1) if m else None
def parse_filename(fname):
    base = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", fname or "").replace("_", " ")
    base = re.sub(r"^\s*\d{1,3}\s*[\.\-)]\s*", "", base)
    for sep in (" - ", " – ", " — ", " -- "):
        if sep in base:
            a, t = base.split(sep, 1)
            return a.strip(), t.strip()
    return "", base.strip()
def classify_outcome(reason, progress, listened, threshold):
    progress = max(0.0, min(1.0, float(progress or 0.0)))
    if reason == "end" or progress >= 0.85:
        return "complete"
    if reason == "next" and progress < threshold and listened >= 1.0:
        return "skip"
    if progress >= 0.4 or listened >= 90:
        return "partial"
    return "none"


EN.update({"Из Music Library": "From Music Library",
           "Нужен плагин Music Library": "The Music Library plugin is needed",
           "подключено %d": "%d connected",
           "Плейлисты и каналы вашей библиотеки": "Playlists and channels of your library",
           "Установите и включите Music Library, чтобы подключать её плейлисты": "Install and enable Music Library to connect its playlists",
           "Каналы библиотеки": "Library channels",
           "источник": "source",
           "Мои плейлисты": "My playlists",
           "в волне": "in the wave",
           "нажмите, чтобы подключить": "tap to connect",
           "Канал из библиотеки становится обычным источником. Плейлист добавляет в волну только свои треки и сам обновляется вместе с библиотекой.": "A library channel becomes a regular source. A playlist adds only its own tracks to the wave and follows the library.",
           "Уже источник волны": "Already a wave source",
           "Плейлист «%s» отключён от волны": "Playlist «%s» is disconnected from the wave",
           "Плейлист «%s» подключён к волне": "Playlist «%s» is connected to the wave",
           "Фан-факты у звёздочки": "Fun facts by the spark",
           "Мужик с кассетой": "The cassette guy",
           "Иногда при запуске волны (примерно в 1 из 10 раз) показывается короткий мем, музыка начинается, когда кассета падает": "Now and then (about 1 in 10 starts) a short meme plays when the wave starts; the music begins when the cassette drops",
           "Короткий факт об исполнителе на экране волны, по нажатию — полный текст": "A short fact about the artist on the wave screen, tap for the full text",
           "Случайный факт": "Random fact", "Ещё факт": "Another fact", " (готовый)": " (reused)", "Ассеты": "Assets", "нет: %s": "no: %s", "Экран волны": "Wave screen",
           "Экран волны не открылся: %s": "The wave screen did not open: %s",
           "панель вкладок не на экране — открыта панель": "the tab bar is not on screen, the panel was opened"})


def elyx_asset(name):
    from elyx import get_environment
    assets = get_environment().get("assets")
    if assets is None:
        raise RuntimeError("no assets in the environment")
    asset = None
    for key in (name, name.rsplit(".", 1)[0]):
        try:
            asset = assets[key]
            break
        except Exception:
            continue
    if asset is None:
        raise RuntimeError("%s not found" % name)
    try:
        path = str(asset.path_str)
        if path and os.path.exists(path):
            return path, None
    except Exception:
        pass
    return None, bytes(asset.content_bytes())



_FACTS = None
_FACT_RE = re.compile(r'^"(.+)"\s*-\s*при ключевом слове:\s*(.+?)\s*$')


def parse_facts(text):
    out = []
    for line in (text or "").splitlines():
        m = _FACT_RE.match(line.strip())
        if not m:
            continue
        keys = tuple(k for k in (norm_text(x) for x in m.group(2).split("/")) if k)
        if keys:
            out.append((keys, m.group(1).strip()))
    return out


def facts_all():
    global _FACTS
    if _FACTS is None:
        out = []
        try:
            path, data = elyx_asset("facts.md")
            if path:
                with open(path, encoding="utf-8") as f:
                    out = parse_facts(f.read())
            else:
                out = parse_facts(data.decode("utf-8"))
        except Exception:
            wlog_exc("facts")
        _FACTS = out
    return _FACTS


def facts_for(artist):
    parts = {norm_text(x) for x in _ARTIST_SPLIT.split(artist or "") if x and x.strip()}
    parts.add(norm_text(artist))
    parts.discard("")

    def hit(k):
        return any(p == k or p.startswith(k + " ") or p.endswith(" " + k) for p in parts)
    return [t for keys, t in facts_all() if any(hit(k) for k in keys)]


def fact_teaser(text, limit=70):
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sp = cut.rfind(" ")
    if sp > limit * 0.6:
        cut = cut[:sp]
    return cut.rstrip(" ,.:;—–-") + "…"


def asset_bitmap(name):
    cache = _ASSET_BITMAPS
    if name in cache:
        return cache[name]
    bmp = None
    try:
        from android.graphics import BitmapFactory
        path, data = elyx_asset(name)
        bmp = BitmapFactory.decodeFile(path) if path else BitmapFactory.decodeByteArray(data, 0, len(data))
    except Exception:
        wlog_exc("asset %s" % name)
    cache[name] = bmp
    return bmp


_ASSET_BITMAPS = {}


def preload_assets(names):
    todo = [n for n in names if n not in _ASSET_BITMAPS]
    if not todo:
        return

    def run():
        t0 = time.time()
        for n in todo:
            asset_bitmap(n)
        wlog("картинки готовы: %d за %d мс" % (len(todo), int((time.time() - t0) * 1000)), debug=True)
    threading.Thread(target=run, name="MyWave-assets", daemon=True).start()


def asset_check():
    try:
        path, data = elyx_asset("check.png")
        from android.graphics import BitmapFactory
        bmp = BitmapFactory.decodeFile(path) if path else BitmapFactory.decodeByteArray(data, 0, len(data))
        if bmp is None:
            return tl("нет: %s") % "decode"
        line = "ok (%s, %dx%d)" % ("file" if path else "%d B" % len(data), int(bmp.getWidth()), int(bmp.getHeight()))
    except Exception as e:
        return tl("нет: %s") % e
    wave = asset_bitmap("wave/spark.png")
    return line + "; wave/: " + ("ok" if wave is not None else tl("нет: %s") % "wave/spark.png")


VIBE_GENRES = {
    "rusrap": ("Русский рэп", "Russian rap", "m", "rap", "ru"), "foreignrap": ("Зарубежный рэп", "Foreign rap", "m", "rap", "en"),
    "rap": ("Рэп", "Rap", "m", "rap", None), "phonk": ("Фонк", "Phonk", "m", "rap", None), "trap": ("Трэп", "Trap", "m", "rap", None),
    "rock": ("Рок", "Rock", "m", "rock", None), "rusrock": ("Русский рок", "Russian rock", "m", "rock", "ru"),
    "hardrock": ("Хард-рок", "Hard rock", "m", "rock", None), "postrock": ("Пост-рок", "Post-rock", "m", "rock", None),
    "folkrock": ("Фолк-рок", "Folk rock", "m", "rock", None), "rnr": ("Рок-н-ролл", "Rock and roll", "m", "rock", None),
    "prog": ("Прог-рок", "Prog rock", "m", "rock", None), "newwave": ("Нью-вейв", "New wave", "m", "rock", None),
    "stoner": ("Стоунер-рок", "Stoner rock", "m", "rock", None),
    "metal": ("Метал", "Metal", "m", "metal", None), "numetal": ("Ню-метал", "Nu metal", "m", "metal", None),
    "metalcore": ("Металкор", "Metalcore", "m", "metal", None), "deathmetal": ("Экстрим-метал", "Extreme metal", "m", "metal", None),
    "industrial": ("Индастриал", "Industrial", "m", "metal", None), "doom": ("Дум-метал", "Doom metal", "m", "metal", None),
    "punk": ("Панк", "Punk", "m", "punk", None), "postpunk": ("Пост-панк", "Post-punk", "m", "punk", None),
    "alt": ("Альтернатива", "Alternative", "f", "alt", None), "indie": ("Инди", "Indie", "n", "alt", None),
    "posthardcore": ("Пост-хардкор", "Post-hardcore", "m", "alt", None),
    "pop": ("Поп", "Pop", "m", "pop", None), "ruspop": ("Русский поп", "Russian pop", "m", "pop", "ru"),
    "kpop": ("K-pop", "K-pop", "m", "pop", None), "disco": ("Диско", "Disco", "n", "pop", None),
    "hyperpop": ("Гиперпоп", "Hyperpop", "m", "pop", None),
    "electro": ("Электроника", "Electronica", "f", "electro", None), "dance": ("Танцевальная музыка", "Dance music", "f", "electro", None),
    "techno": ("Техно", "Techno", "n", "electro", None), "house": ("Хаус", "House", "m", "electro", None),
    "trance": ("Транс", "Trance", "m", "electro", None), "breakbeat": ("Брейкбит", "Breakbeat", "m", "electro", None),
    "bass": ("Басс-музыка", "Bass music", "f", "electro", None), "dnb": ("Драм-н-бейс", "Drum and bass", "m", "electro", None),
    "dubstep": ("Дабстеп", "Dubstep", "m", "electro", None), "triphop": ("Трип-хоп", "Trip-hop", "m", "electro", None),
    "idm": ("IDM", "IDM", "n", "electro", None), "experimental": ("Экспериментальная музыка", "Experimental", "f", "electro", None),
    "jazz": ("Джаз", "Jazz", "m", "jazz", None), "classical": ("Классика", "Classical", "f", "classic", None),
    "rnb": ("R&B", "R&B", "m", "rnb", None), "soul": ("Соул", "Soul", "m", "rnb", None), "funk": ("Фанк", "Funk", "m", "rnb", None),
    "relax": ("Релакс", "Relax", "m", "chill", None), "meditation": ("Медитация", "Meditation", "f", "chill", None),
    "lounge": ("Лаунж", "Lounge", "m", "chill", None), "ambient": ("Эмбиент", "Ambient", "m", "chill", None),
    "newage": ("Нью-эйдж", "New age", "m", "chill", None),
    "shanson": ("Шансон", "Chanson", "m", None, "ru"), "estrada": ("Эстрада", "Estrada", "f", None, "ru"),
    "folk": ("Фолк", "Folk", "m", None, None), "reggae": ("Регги", "Reggae", "n", None, None),
    "country": ("Кантри", "Country", "n", None, None), "blues": ("Блюз", "Blues", "m", None, None),
    "soundtrack": ("Саундтреки", "Soundtracks", "p", None, None), "videogame": ("Музыка из игр", "Game music", "f", None, None),
    "latin": ("Латино", "Latin", "n", None, None), "anime": ("Музыка из аниме", "Anime music", "f", None, None),
}
FAMILY_GENRE = {"rap": "rap", "rock": "rock", "pop": "pop", "metal": "metal", "punk": "punk", "alt": "alt", "electro": "electro",
                "jazz": "jazz", "classic": "classical", "rnb": "rnb", "chill": "relax"}
_LABEL_GENRE = {
    "rusrap": "rusrap", "foreignrap": "foreignrap", "rap": "rap", "phonkgenre": "phonk", "phonk": "phonk", "trap": "trap",
    "allrock": "rock", "rock": "rock", "rusrock": "rusrock", "ukrrock": "rock", "hardrock": "hardrock", "postrock": "postrock",
    "folkrock": "folkrock", "rnr": "rnr", "prog": "prog", "newwave": "newwave", "stonerrock": "stoner",
    "metal": "metal", "classicmetal": "metal", "progmetal": "metal", "epicmetal": "metal", "folkmetal": "metal",
    "gothicmetal": "metal", "sludgemetal": "metal", "postmetal": "metal", "alternativemetal": "metal", "thrashmetal": "metal",
    "numetal": "numetal", "metalcoregenre": "metalcore", "deathmetal": "deathmetal", "blackmetal": "deathmetal",
    "industrial": "industrial", "doommetal": "doom",
    "punk": "punk", "postpunk": "postpunk", "alternative": "alt", "indie": "indie", "local-indie": "indie",
    "posthardcore": "posthardcore", "hardcore": "posthardcore",
    "pop": "pop", "ruspop": "ruspop", "kpop": "kpop", "disco": "disco", "hyperpopgenre": "hyperpop",
    "electronics": "electro", "dance": "dance", "edmgenre": "dance", "techno": "techno", "house": "house", "trance": "trance",
    "breakbeatgenre": "breakbeat", "bassgenre": "bass", "ukgaragegenre": "bass", "dnb": "dnb", "dubstep": "dubstep",
    "triphopgenre": "triphop", "idmgenre": "idm", "experimental": "experimental",
    "jazz": "jazz", "tradjazz": "jazz", "conjazz": "jazz", "bebopgenre": "jazz", "vocaljazz": "jazz", "smoothjazz": "jazz",
    "bigbands": "jazz", "bestofjazz": "jazz", "classicalmusic": "classical", "classical": "classical", "modern": "classical",
    "classicalmasterpieces": "classical", "rnb": "rnb", "soul": "soul", "funk": "funk",
    "relax": "relax", "meditation": "meditation", "lounge": "lounge", "ambientgenre": "ambient", "newage": "newage",
    "shanson": "shanson", "estrada": "estrada", "rusestrada": "estrada", "folk": "folk", "rusfolk": "folk", "folkgenre": "folk",
    "reggae": "reggae", "country": "country", "blues": "blues", "soundtrack": "soundtrack", "films": "soundtrack",
    "tvseries": "soundtrack", "videogame": "videogame", "latinfolk": "latin", "latin": "latin", "animemusic": "anime",
}
_IT_GENRE = (("phonk", "phonk"), ("trap", "trap"), ("hip-hop", "rap"), ("hip hop", "rap"), ("rap", "rap"),
             ("hard rock", "hardrock"), ("metal", "metal"), ("punk", "punk"), ("rock", "rock"), ("alternative", "alt"),
             ("indie", "indie"), ("k-pop", "kpop"), ("disco", "disco"), ("house", "house"), ("techno", "techno"),
             ("trance", "trance"), ("dubstep", "dubstep"), ("drum", "dnb"), ("dance", "dance"), ("electronic", "electro"),
             ("jazz", "jazz"), ("classical", "classical"), ("r&b", "rnb"), ("soul", "soul"), ("funk", "funk"),
             ("ambient", "ambient"), ("new age", "newage"), ("reggae", "reggae"), ("country", "country"), ("blues", "blues"),
             ("soundtrack", "soundtrack"), ("anime", "anime"), ("latin", "latin"), ("chanson", "shanson"), ("folk", "folk"),
             ("singer/songwriter", "folk"), ("pop", "pop"))


def genre_key(label):
    if label.startswith("it:"):
        name = label[3:]
        return next((k for part, k in _IT_GENRE if part in name), None)
    return _LABEL_GENRE.get(label)


_MOOD_ADJ = {
    "sad": ("грустный", "грустная", "грустное", "грустные"), "energetic": ("бодрый", "бодрая", "бодрое", "бодрые"),
    "calm": ("спокойный", "спокойная", "спокойное", "спокойные"), "dark": ("мрачный", "мрачная", "мрачное", "мрачные"),
    "happy": ("весёлый", "весёлая", "весёлое", "весёлые"),
    "nostalgia": ("ностальгический", "ностальгическая", "ностальгическое", "ностальгические"),
    "aggressive": ("агрессивный", "агрессивная", "агрессивное", "агрессивные"), "bold": ("дерзкий", "дерзкая", "дерзкое", "дерзкие"),
    "night": ("ночной", "ночная", "ночное", "ночные"), "dreamy": ("мечтательный", "мечтательная", "мечтательное", "мечтательные"),
    "melancholy": ("меланхоличный", "меланхоличная", "меланхоличное", "меланхоличные"),
}
_MOOD_SUFFIX = {"love": "про любовь", "drive": "на драйве"}
_MOOD_PREFIX = {"workout": "Для тренировки", "focus": "Для фокуса", "road": "В дорогу", "party": "Вечеринка", "sleep": "Перед сном"}
_MOOD_EN = {"sad": "Sad", "energetic": "Energetic", "calm": "Calm", "dark": "Dark", "happy": "Happy", "nostalgia": "Nostalgic",
            "aggressive": "Aggressive", "bold": "Bold", "night": "Night", "dreamy": "Dreamy", "melancholy": "Melancholic"}
_MOOD_EN_SUFFIX = {"love": "love songs", "drive": "for the drive"}
_MOOD_EN_PREFIX = {"workout": "Workout", "focus": "Focus", "road": "Road trip", "party": "Party", "sleep": "Bedtime"}
_LANG_ADJ = {"ru": ("русский", "русская", "русское", "русские"), "en": ("зарубежный", "зарубежная", "зарубежное", "зарубежные")}
_GENDER = {"m": 0, "f": 1, "n": 2, "p": 3}
VIBE_TINTS = {
    "sad": 0xFF282CD2, "energetic": 0xFFEC6014, "calm": 0xFF0096A8, "dark": 0xFF781EAA, "happy": 0xFFE6BE14,
    "love": 0xFFE22860, "nostalgia": 0xFFC4823C, "aggressive": 0xFFC81028, "drive": 0xFFF0461E, "bold": 0xFFD61E96,
    "night": 0xFF24288C, "dreamy": 0xFF966EE6, "melancholy": 0xFF506EA0, "workout": 0xFF78BE1E, "focus": 0xFF00A082,
    "road": 0xFFDC961E, "party": 0xFFE628C8, "sleep": 0xFF3C4696, "neutral": 0xFF5C709C, "artist": 0xFF6034C4,
}
VIBE_ORDER = ("m", "g", "f", "l", "a")


def vibe_parse(vid):
    out = {}
    for part in (vid or "").split("|"):
        if ":" in part:
            k, v = part.split(":", 1)
            if k == "m":
                try:
                    i = int(v)
                except ValueError:
                    continue
                if 0 <= i < len(MOODS):
                    out["m"] = i
            elif k in ("g", "f", "l", "a") and v:
                out[k] = v
    return out


def vibe_id(v):
    return "|".join("%s:%s" % (k, v[k]) for k in VIBE_ORDER if v.get(k) is not None)


def _cap(s):
    return s[:1].upper() + s[1:]


def _mid(name):
    return name if name[:2].isupper() or name.startswith(("K-", "R&B")) else name[:1].lower() + name[1:]


def vibe_name(v, artist=None):
    if v.get("a"):
        return artist or v["a"]
    mi = v.get("m")
    mk = MOOD_KEYS[mi] if mi is not None else None
    gk = v.get("g") or (FAMILY_GENRE.get(v["f"]) if v.get("f") else None)
    lang = v.get("l")
    if gk is None and mk is None:
        return tl("Только на русском") if lang == "ru" else (tl("Зарубежное") if lang == "en" else tl("Моя волна"))
    if is_ru():
        if gk is None:
            return MOODS[mi][0] + (" на русском" if lang == "ru" else (": зарубежное" if lang == "en" else ""))
        g, _, gen, _, _ = VIBE_GENRES[gk]
        gi = _GENDER[gen]
        adj = ([_MOOD_ADJ[mk][gi]] if mk in _MOOD_ADJ else []) + ([_LANG_ADJ[lang][gi]] if lang else [])
        phrase = _cap(" ".join(adj + [_mid(g)])) if adj else g
        if mk in _MOOD_SUFFIX:
            phrase += " " + _MOOD_SUFFIX[mk]
        if mk in _MOOD_PREFIX:
            phrase = _MOOD_PREFIX[mk] + ": " + _mid(phrase)
        return phrase
    if gk is None:
        return tl(MOODS[mi][0]) + (" in Russian" if lang == "ru" else (": foreign" if lang == "en" else ""))
    g = VIBE_GENRES[gk][1]
    adj = ([_MOOD_EN[mk]] if mk in _MOOD_EN else []) + (["Russian" if lang == "ru" else "foreign"] if lang else [])
    phrase = _cap(" ".join(adj + [g if g.startswith("Russian") else _mid(g)])) if adj else g
    if mk in _MOOD_EN_SUFFIX:
        phrase += " " + _MOOD_EN_SUFFIX[mk]
    if mk in _MOOD_EN_PREFIX:
        phrase = _MOOD_EN_PREFIX[mk] + ": " + _mid(phrase)
    return phrase


def vibe_glyph(v):
    if v.get("g"):
        return v["g"]
    if v.get("f"):
        return FAMILY_GENRE.get(v["f"], "any")
    if v.get("m") is not None:
        return MOOD_KEYS[v["m"]]
    if v.get("l"):
        return "ru" if v["l"] == "ru" else "foreign"
    return "any"


def vibe_tint(v):
    if v.get("a"):
        return VIBE_TINTS["artist"]
    if v.get("m") is not None:
        return VIBE_TINTS.get(MOOD_KEYS[v["m"]], VIBE_TINTS["neutral"])
    return VIBE_TINTS["neutral"]


EN.update({
    "Весёлое": "Happy", "Про любовь": "Love songs", "Ностальгия": "Nostalgia", "Агрессивное": "Aggressive",
    "На драйве": "On the drive", "Дерзкое": "Bold", "Ночное": "Night", "Мечтательное": "Dreamy", "Меланхолия": "Melancholy",
    "Для тренировки": "Workout", "Для фокуса": "Focus", "В дорогу": "Road trip", "Вечеринка": "Party", "Перед сном": "Bedtime",
    "Только на русском": "Only in Russian", "Зарубежное": "Only foreign", "Исполнитель": "Artist",
    "Вайб волны — листайте ниже": "The wave's vibe: swipe below",
    "Нет треков для «%s» — выберите другое": "No tracks for «%s», pick another one",
    "Треки для «%s» закончились — волна остановлена": "Tracks for «%s» ran out, the wave stopped",
})


__all__ = [
    'VERSION',
    'breathe',
    'dp_density',
    'dp_px',
    'DAY',
    'HALF_LIFE',
    'MEMORY_MSGS',
    'TENTATIVE',
    'HISTORY_KEEP',
    'REPEAT_GAP',
    'UA',
    'M3_CLASS',
    'TABS_CLASS',
    'TAB_VIEW_CLASS',
    'MD3_URL',
    'ITEM_OPTIONS',
    'CHARACTERS',
    'CHARACTER_HINTS',
    'COLD_CHARACTER',
    'WARM_PLAYS',
    'WEIGHTS',
    'PROFILE_SCHEMA',
    'TASTE_HALF_LIFE',
    'TASTE_MAX',
    'TASTE_PRIOR',
    'SESSION_PRIOR',
    'SESSION_DECAY',
    'CURRENT_TRACK_WEIGHT',
    'MMR_LAMBDA',
    'PICK_SCAN',
    'PICK_POOL',
    'RERANK_TOP',
    'DRIFT_EVERY',
    'FEATURE_DELTAS',
    'FEAT_W',
    '_Y_RAP',
    '_Y_ROCK',
    '_Y_POP',
    '_Y_METAL',
    '_Y_PUNK',
    '_Y_ALT',
    '_Y_ELECTRO',
    '_Y_JAZZ',
    '_Y_CLASSIC',
    '_Y_RNB',
    '_Y_CHILL',
    '_Y_NOT_STYLE',
    '_Y_ENERGY',
    'MOOD_ANY',
    'MOODS',
    'MOOD_WEIGHT',
    'MOOD_DIRECT',
    'MEME_CHANCE',
    'MEME_MS',
    'MEME_DROP_MS',
    'MOOD_ARTIST',
    'MOOD_GENRE',
    'MOOD_LIFT',
    'MOOD_MIN_ARTIST',
    'MOOD_PLAYLISTS',
    'MOOD_MIN_TRACKS',
    '_FAMILY',
    '_fam',
    '_ids',
    '_IT_FAMILY',
    'genre_family',
    'STREAK_TIERS',
    'MEDALS',
    'STREAK_MISSES',
    'STREAK_INVERT_FROM',
    'streak_tier',
    'format_duration',
    'SKIP_THRESHOLDS',
    'INDEX_ALL',
    'LFM_CREATE_URL',
    'LFM_DEFAULT',
    'ALERT_LIKE',
    'ALERT_DISLIKE',
    'ALERT_BAN',
    'ALERT_PANEL',
    'EN',
    '_RU_LANGS',
    '_LANG',
    '_lang_code',
    'is_ru',
    'tl',
    'mood_names',
    'character_names',
    'tier_name',
    'tier_line',
    'ch_title',
    '_LOG_RING',
    '_DEBUG',
    '_SECRET_RE',
    'scrub',
    'wlog',
    'wlog_exc',
    'to_list',
    'ctx_get',
    'ui',
    '_m3_bulletin',
    '_toast',
    'toast_info',
    'toast_ok',
    'toast_err',
    '_BRACKETS_JUNK',
    '_FEAT',
    '_NON_WORD',
    '_SPACES',
    '_ARTIST_SPLIT',
    'norm_text',
    'primary_artist',
    'artist_key',
    'title_key',
    'track_key',
    '_CYR_RE',
    '_TRANSLIT',
    'has_cyrillic',
    '_latin',
    'same_artist',
    'same_song_key',
    'parse_facts',
    'facts_all',
    'facts_for',
    'fact_teaser',
    '_clean_title',
    'same_title',
    '_CHANNEL_RE',
    '_TG_RESOLVE_RE',
    'parse_channel_ref',
    'parse_filename',
    'classify_outcome',
    'elyx_asset',
    'asset_bitmap',
    '_ASSET_BITMAPS',
    'asset_check',
    'preload_assets',
    'MOOD_CORE',
    'MOOD_KEYS',
    'VIBE_GENRES',
    'FAMILY_GENRE',
    '_LABEL_GENRE',
    '_IT_GENRE',
    'genre_key',
    '_MOOD_ADJ',
    '_MOOD_SUFFIX',
    '_MOOD_PREFIX',
    '_MOOD_EN',
    '_MOOD_EN_SUFFIX',
    '_MOOD_EN_PREFIX',
    '_LANG_ADJ',
    '_GENDER',
    'VIBE_TINTS',
    'VIBE_ORDER',
    'vibe_parse',
    'vibe_id',
    '_cap',
    '_mid',
    'vibe_name',
    'vibe_glyph',
    'vibe_tint',
]
