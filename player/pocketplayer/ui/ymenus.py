"""Menu pages for Yandex Music. Lists come from yandex.db, so they work offline."""

from __future__ import annotations

from ..yandex.hub import BAD_TOKEN, NEED_TOKEN
from .menus import Entry, Node, plural

__all__ = ["BAD_TOKEN", "NEED_TOKEN", "YandexMenus"]


def tracks_word(n: int) -> str:
    return plural(n, "трек", "трека", "треков")


class YandexMenus:
    def __init__(self, app, hub):
        self.app = app
        self.hub = hub

    # -- the root entry -------------------------------------------------------------------

    def root_entry(self) -> Entry:
        h = self.hub
        if h.service.disabled == "no_token":
            return Entry("Яндекс", "нужен токен", act=lambda: NEED_TOKEN)
        if h.service.disabled:
            return Entry("Яндекс", "токен не подходит", act=lambda: BAD_TOKEN)
        sub = "нет сети" if h.service.offline() else ""
        return Entry("Яндекс", sub, open=self.open_root)

    def open_root(self) -> Node:
        self.hub.refresh_lists()
        return self.root()

    def root(self) -> Node:
        def load():
            h = self.hub
            n, have = h.likes_summary()
            lists = h.store.playlists()
            pinned = sum(1 for p in lists if p["pinned"])
            wave_sub = "играет" if h.wave.active else "подбор под тебя"
            if n:
                likes_sub = "скачано всё" if have == n else f"скачано {have} из {n}"
            else:
                likes_sub = "список ещё не пришёл"
            lists_sub = plural(len(lists), "плейлист", "плейлиста", "плейлистов") if lists else "список ещё не пришёл"
            if pinned:
                lists_sub += f", {pinned} офлайн"
            return [Entry("Моя волна", wave_sub, act=self._start_wave),
                    Entry("Мне нравится", likes_sub, open=self.likes),
                    Entry("Плейлисты", lists_sub, open=self.playlists)]
        return Node("Яндекс", load, dynamic=True)

    def _start_wave(self):
        msg = self.hub.wave.start(self.app.clock())
        self.app.ui.close_menu()
        return msg

    # -- lists ------------------------------------------------------------------------------

    def _track_entries(self, tracks) -> list[Entry]:
        h = self.hub
        out = []
        for i, t in enumerate(tracks):
            sub = t.artist if h.cache.has(t.id) else f"не скачан, {t.artist}"
            out.append(Entry(t.title, sub, act=self._play(tracks, i),
                             hold=lambda t=t: h.toggle_like(t.id)))
        return out

    def _play(self, tracks, i):
        def go():
            self.hub.play(tracks, i)
            self.app.ui.close_menu()
        return go

    def likes(self) -> Node:
        def load():
            tracks = self.hub.store.liked_tracks()
            if not tracks:
                return [self._empty()]
            return self._track_entries(tracks)
        return Node("Мне нравится", load)

    def playlists(self) -> Node:
        def load():
            h = self.hub
            out = []
            for p in h.store.playlists():
                n, have = h.playlist_summary(p["kind"])
                n = n or p["count"]
                if p["pinned"]:
                    sub = "офлайн, скачано всё" if n and have >= n else f"офлайн, {have} из {n}"
                else:
                    sub = tracks_word(n)
                out.append(Entry(p["title"], sub, open=lambda k=p["kind"]: self.playlist(k),
                                 hold=lambda k=p["kind"]: h.toggle_pin(k)))
            return out or [self._empty()]
        return Node("Плейлисты", load)

    def playlist(self, kind: int) -> Node:
        h = self.hub
        pl = h.store.playlist(kind) or {"title": "Плейлист", "fetched": -1, "revision": 0}
        if pl["fetched"] != pl["revision"]:
            h.service.want_playlist(kind)

        def load():
            tracks = h.store.playlist_tracks(kind)
            return self._track_entries(tracks) if tracks else [self._empty()]
        return Node(pl["title"], load)

    def _empty(self) -> Entry:
        if self.hub.service.offline():
            return Entry("Нет сети", "список появится после подключения")
        return Entry("Загружаю список", "нужно несколько секунд")

    # -- «О плеере» ---------------------------------------------------------------------------

    def about_entries(self) -> list[Entry]:
        h = self.hub
        out = []
        if h.low_space():
            out.append(Entry("Мало места", "скачано не всё"))
        n, size = h.store.cache_total()
        if n:
            amount = f"{size / 1e9:.1f} ГБ".replace(".", ",") if size >= 1e8 else f"{max(1, round(size / 1e6))} МБ"
            out.append(Entry(f"Кэш Яндекса {amount}", tracks_word(n)))
        return out
