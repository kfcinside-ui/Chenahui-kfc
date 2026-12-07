"""Menu tree. Nodes load their entries lazily; settings are rebuilt on every look."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from typing import Callable

from .. import __version__
from ..audio.base import EQ_NAMES
from ..library import db
from . import poster as P

LIKED = ("Лайк", "трек в «Избранном»")
UNLIKED = ("Убрано", "из «Избранного»")
REPEAT_NAMES = {"off": "выкл", "all": "вся очередь", "one": "один трек"}
SLEEP_STEPS = (None, 15, 30, 60)


def plural(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        word = one
    elif 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        word = few
    else:
        word = many
    return f"{n} {word}"


@dataclass
class Entry:
    label: str
    sub: str = ""
    open: Callable[[], "Node"] | None = None
    act: Callable[[], object] | None = None     # may return a toast: title or (title, sub)
    hold: Callable[[], object] | None = None


@dataclass
class Node:
    title: str
    loader: Callable[[], list[Entry]]
    dynamic: bool = False
    _cache: list[Entry] | None = field(default=None, repr=False)

    def entries(self) -> list[Entry]:
        if self.dynamic or self._cache is None:
            self._cache = self.loader()
        return self._cache


class Menus:
    """Builds nodes; ``app`` provides player, library, ui and actions."""

    def __init__(self, app):
        self.app = app

    # -- helpers ------------------------------------------------------------------

    def _play(self, items, i: int):
        def go():
            self.app.play(items, i)
            self.app.ui.close_menu()
        return go

    def _track_entries(self, items, with_artist: bool = False) -> list[Entry]:
        out = []
        for i, it in enumerate(items):
            sub = it.artist if with_artist else (P.fmt_time(it.duration) if it.duration else "")
            out.append(Entry(it.title, sub, act=self._play(items, i), hold=self._fav_toggle(it)))
        return out

    def _fav_toggle(self, item):
        def go():
            if item.kind != "local":
                return None
            on = self.app.library.toggle_favorite(item.ref)
            return LIKED if on else UNLIKED
        return go

    # -- nodes --------------------------------------------------------------------------

    def root(self) -> Node:
        def load():
            a = self.app
            out = []
            cur = a.player.current
            if cur is not None:
                out.append(Entry("Сейчас играет", cur.title, act=a.ui.close_menu))
            n = a.library.count()
            out += [
                Entry("Исполнители", plural(n, "трек", "трека", "треков") if n else "медиатека пуста",
                      open=self.artists),
                Entry("Альбомы", open=self.albums),
                Entry("Папки", open=lambda: self.folder("")),
                Entry("Избранное", open=self.favorites),
            ]
            out += a.extra_root_entries()
            out += [Entry("Настройки", open=self.settings),
                    *a.late_root_entries(),
                    Entry("Выключить", "или держи «меню» 3 с", act=a.request_shutdown)]
            return out
        return Node("Меню", load, dynamic=True)

    def artists(self) -> Node:
        def load():
            return [Entry(name, plural(n, "альбом", "альбома", "альбомов"), open=lambda name=name: self.artist(name))
                    for name, n in self.app.library.artists()]
        return Node("Исполнители", load)

    def artist(self, name: str) -> Node:
        def load():
            L = self.app.library
            albums = L.albums(name)
            tracks = L.artist_tracks(name)
            out = [Entry("Все треки", plural(len(tracks), "трек", "трека", "треков"),
                         act=self._play(tracks, 0))]
            out += [Entry(a.album or db.UNKNOWN_ALBUM, str(a.year) if a.year else plural(a.tracks, "трек", "трека", "треков"),
                          open=lambda a=a: self.album(a.group, a.album)) for a in albums]
            return out
        return Node(name, load)

    def albums(self) -> Node:
        def load():
            return [Entry(a.album or db.UNKNOWN_ALBUM, a.group, open=lambda a=a: self.album(a.group, a.album))
                    for a in self.app.library.albums()]
        return Node("Альбомы", load)

    def album(self, group: str, album: str | None) -> Node:
        return Node(album or db.UNKNOWN_ALBUM,
                    lambda: self._track_entries(self.app.library.album_tracks(group, album)))

    def folder(self, path: str) -> Node:
        def load():
            L = self.app.library
            subs, tracks = L.folder(path)
            out = []
            if subs or tracks:
                out.append(Entry("Играть всё", "с подпапками",
                                 act=lambda: self._play(L.folder_tracks_recursive(path), 0)()))
            out += [Entry(s, "папка", open=lambda s=s: self.folder(f"{path}/{s}" if path else s)) for s in subs]
            out += self._track_entries(tracks, with_artist=True)
            return out
        title = path.rsplit("/", 1)[-1] if path else "Папки"
        return Node(title, load)

    def favorites(self) -> Node:
        def load():
            items = self.app.library.favorites()
            out = self._track_entries(items, with_artist=True)
            return out
        return Node("Избранное", load, dynamic=True)

    def settings(self) -> Node:
        def load():
            a = self.app
            p = a.player
            q = p.queue
            sleep_min = int(p.sleep_left(a.clock()) // 60) + 1 if p.sleep_until else None

            def shuffle():
                q.set_shuffle(not q.shuffle)
                p._preload_next()

            def repeat():
                q.cycle_repeat()
                p._preload_next()

            def eq():
                names = list(EQ_NAMES)
                p.set_eq(names[(names.index(p.eq) + 1) % len(names)] if p.eq in names else "flat")

            def sleep():
                cur = SLEEP_STEPS.index(a.sleep_choice) if a.sleep_choice in SLEEP_STEPS else 0
                a.sleep_choice = SLEEP_STEPS[(cur + 1) % len(SLEEP_STEPS)]
                p.set_sleep(a.sleep_choice)

            def brightness():
                a.set_brightness((a.brightness + 1) % 3)

            return [
                Entry("Перемешивание", "вкл" if q.shuffle else "выкл", act=shuffle),
                Entry("Повтор", REPEAT_NAMES[q.repeat], act=repeat),
                Entry("Эквалайзер", EQ_NAMES.get(p.eq, p.eq), act=eq),
                Entry("Таймер сна", f"осталось {sleep_min} мин" if sleep_min else "выкл", act=sleep),
                Entry("Яркость", f"{a.brightness + 1} из 3", act=brightness),
                Entry("Пересканировать", "ищет новые файлы", act=a.rescan),
                *a.extra_settings_entries(),
                Entry("О плеере", open=self.about),
            ]
        return Node("Настройки", load, dynamic=True)

    def about(self) -> Node:
        def load():
            a = self.app
            try:
                free = shutil.disk_usage(a.cfg.data_dir).free / 1e9
                free_s = f"{free:.1f} ГБ свободно"
            except OSError:
                free_s = "место неизвестно"
            n = a.library.count()
            return [*a.extra_about_entries(),
                    Entry(plural(n, "трек", "трека", "треков"), "в медиатеке"),
                    Entry(free_s, str(a.cfg.data_dir)),
                    Entry(f"Версия {__version__}", "pocketplayer")]
        return Node("О плеере", load, dynamic=True)
