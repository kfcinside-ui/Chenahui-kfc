"""Approximately-uniform random sampling of Spotify tracks.

Spotify has no "list every track" endpoint, so each pick is an independent
random "roll":

* a random 1-2 character query drawn from a random writing system
  (global coverage, not only English-language music);
* sometimes a random `year:` filter (otherwise results lean recent);
* sometimes the niche branch: `tag:hipster` album search (lowest 10% by
  popularity), then a random track from a random album;
* otherwise a track search at a random offset (low offset = mainstream,
  high offset = deep cuts);
* one random track out of the returned page.
"""

from __future__ import annotations

import datetime as _dt
import random
from dataclasses import dataclass, field
from typing import Protocol

MAX_OFFSET = 990  # Spotify search: offset + limit must stay <= 1000
MIN_YEAR = 1950

# (name, characters) — common characters per writing system.
SCRIPTS: list[tuple[str, str]] = [
    ("latin", "abcdefghijklmnopqrstuvwxyz"),
    ("latin-ext", "áàâäãåçéèêëíìîïñóòôöõúùûüýßøæœłšžčćđğış"),
    ("cyrillic", "абвгдеёжзийклмнопрстуфхцчшщыэюяіїєў"),
    ("digits", "0123456789"),
    ("kana", "あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわん"
             "アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワン"),
    ("hanzi", "的一是不了人我在有他这中大来上国个到说们为子和你地出道也时年得就那要下以生会自着去之过家学对可"
              "爱心天风月花夜梦雨光海星"),
    ("hangul", "가나다라마바사아자차카타파하고노도로모보소오조호구누두루무부수우주후사랑너나"),
    ("arabic", "ابتثجحخدذرزسشصضطظعغفقكلمنهوي"),
    ("greek", "αβγδεζηθικλμνξοπρστυφχψω"),
    ("devanagari", "अआइईउऊएऐओऔकखगघचछजझटठडढतथदधनपफबभमयरलवशसह"),
    ("hebrew", "אבגדהוזחטיכלמנסעפצקרשת"),
    ("thai", "กขคงจฉชซญดตถทธนบปผพฟภมยรลวศสหอฮ"),
    ("georgian", "აბგდევზთიკლმნოპჟრსტუფქღყშჩცძწჭხჯჰ"),
    ("armenian", "աբգդեզէըթժիլխծկհձղճմյնշոչպջռսվտրցւփքօֆ"),
]

# Latin is weighted up because most of the catalogue is titled in it,
# but every script keeps a real chance.
SCRIPT_WEIGHTS = {"latin": 6, "latin-ext": 2, "cyrillic": 2, "digits": 1}


class Api(Protocol):
    def search(self, q: str, type_: str, offset: int = 0, limit: int = 10) -> dict: ...
    def album_tracks(self, album_id: str, limit: int = 50) -> list[dict]: ...


@dataclass
class Pick:
    id: str
    uri: str
    name: str
    artists: str
    branch: str
    query: str
    offset: int
    primary_artist: str = ""


@dataclass
class Sampler:
    api: Api
    rng: random.Random = field(default_factory=random.Random)
    hipster_share: float = 0.3
    year_share: float = 0.4
    max_year: int = field(default_factory=lambda: _dt.date.today().year)
    hipster_enabled: bool = True
    _hipster_misses: int = 0

    # --- query building --------------------------------------------------
    def random_query(self) -> str:
        names = [n for n, _ in SCRIPTS]
        weights = [SCRIPT_WEIGHTS.get(n, 1) for n in names]
        name = self.rng.choices(names, weights=weights, k=1)[0]
        chars = dict(SCRIPTS)[name]
        length = self.rng.choice((1, 1, 2))
        return "".join(self.rng.choice(chars) for _ in range(length))

    def _maybe_year(self, q: str) -> str:
        if self.rng.random() < self.year_share:
            return f"{q} year:{self.rng.randint(MIN_YEAR, self.max_year)}"
        return q

    # --- branches --------------------------------------------------------
    def _search_random_offset(self, q: str, type_: str, low: int = 0) -> tuple[list[dict], int]:
        offset = self.rng.randint(low, MAX_OFFSET)
        page = self.api.search(q, type_, offset=offset)
        items = page.get("items") or []
        total = page.get("total") or 0
        if not items and total > 0:
            # Offset overshot the result count: retry inside the real range.
            offset = self.rng.randint(0, max(0, min(total, MAX_OFFSET + 10) - 1))
            offset = min(offset, MAX_OFFSET)
            page = self.api.search(q, type_, offset=offset)
            items = page.get("items") or []
        return [i for i in items if i], offset

    def _normal(self, q: str, deep: bool = False) -> tuple[list[dict], int]:
        return self._search_random_offset(q, "track", low=500 if deep else 0)

    def _hipster(self, q: str) -> tuple[list[dict], int]:
        albums, offset = self._search_random_offset(f"{q} tag:hipster", "album")
        if not albums:
            self._hipster_misses += 1
            # Many empty niche searches in a row: the tag probably stopped
            # working, so stop wasting requests on it this run.
            if self._hipster_misses >= 15:
                self.hipster_enabled = False
            return [], offset
        self._hipster_misses = 0
        album = self.rng.choice(albums)
        tracks = self.api.album_tracks(album["id"])
        for t in tracks:
            t.setdefault("album", {"name": album.get("name", "")})
        return tracks, offset

    # --- public ----------------------------------------------------------
    def roll(self, exclude_ids: set[str], exclude_artists: set[str]) -> Pick | None:
        q = self._maybe_year(self.random_query())
        branch = "hipster" if self.hipster_enabled and self.rng.random() < self.hipster_share else "normal"
        if branch == "hipster":
            candidates, offset = self._hipster(q)
            if not candidates:
                branch = "deep"
                candidates, offset = self._normal(q, deep=True)
        else:
            candidates, offset = self._normal(q)

        candidates = [
            t
            for t in candidates
            if t.get("id")
            and t.get("uri")
            and not t.get("is_local")
            and t["id"] not in exclude_ids
            and _primary_artist(t) not in exclude_artists
        ]
        if not candidates:
            return None
        t = self.rng.choice(candidates)
        return Pick(
            id=t["id"],
            uri=t["uri"],
            name=t.get("name", ""),
            artists=", ".join(a.get("name", "") for a in t.get("artists", [])),
            branch=branch,
            query=q,
            offset=offset,
            primary_artist=_primary_artist(t),
        )

    def collect(self, count: int, exclude_ids: set[str], max_rolls: int | None = None) -> list[Pick]:
        """Roll until `count` new tracks are found (or the roll budget runs out)."""
        seen_ids = set(exclude_ids)
        seen_artists: set[str] = set()
        picks: list[Pick] = []
        budget = max_rolls if max_rolls is not None else count * 10
        for _ in range(budget):
            if len(picks) >= count:
                break
            p = self.roll(seen_ids, seen_artists)
            if p is None:
                continue
            picks.append(p)
            seen_ids.add(p.id)
            seen_artists.add(p.primary_artist)
        return picks


def _primary_artist(track: dict) -> str:
    artists = track.get("artists") or []
    return artists[0].get("name", "") if artists else ""
