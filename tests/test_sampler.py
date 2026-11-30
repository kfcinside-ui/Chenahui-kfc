import random
from collections import Counter

from bot.sampler import MAX_OFFSET, SCRIPTS, Sampler


def track(i, artist=None, local=False):
    return {
        "id": f"t{i}",
        "uri": f"spotify:track:t{i}",
        "name": f"Song {i}",
        "artists": [{"name": artist or f"Artist {i}"}],
        "is_local": local,
    }


class FakeApi:
    """Every search returns 10 fresh tracks; records calls."""

    def __init__(self, total=5000, hipster_works=True):
        self.calls = []
        self.total = total
        self.hipster_works = hipster_works
        self.n = 0

    def search(self, q, type_, offset=0, limit=10):
        self.calls.append((q, type_, offset))
        if "tag:hipster" in q and not self.hipster_works:
            return {"items": [], "total": 0}
        if offset >= self.total:
            return {"items": [], "total": self.total}
        if type_ == "album":
            return {"items": [{"id": f"a{offset}", "name": "Alb"}], "total": self.total}
        items = []
        for _ in range(10):
            self.n += 1
            items.append(track(self.n))
        return {"items": items, "total": self.total}

    def album_tracks(self, album_id, limit=50):
        self.calls.append((album_id, "album_tracks", 0))
        out = []
        for _ in range(5):
            self.n += 1
            out.append(track(self.n))
        return out


def test_queries_cover_many_scripts():
    s = Sampler(FakeApi(), rng=random.Random(1))
    all_chars = {name: set(chars) for name, chars in SCRIPTS}
    hits = Counter()
    for _ in range(3000):
        q = s.random_query()
        assert 1 <= len(q) <= 2
        for name, chars in all_chars.items():
            if q[0] in chars:
                hits[name] += 1
                break
    # every writing system shows up
    assert set(hits) == set(all_chars)


def test_collect_returns_unique_tracks_and_artists():
    api = FakeApi()
    s = Sampler(api, rng=random.Random(2))
    picks = s.collect(40, exclude_ids=set())
    assert len(picks) == 40
    assert len({p.id for p in picks}) == 40
    assert len({p.primary_artist for p in picks}) == 40
    branches = Counter(p.branch for p in picks)
    assert branches["hipster"] > 0 and branches["normal"] > 0


def test_offsets_stay_in_spotify_range_and_spread():
    api = FakeApi()
    s = Sampler(api, rng=random.Random(3), hipster_share=0)
    s.collect(200, exclude_ids=set())
    offsets = [o for _, t, o in api.calls if t == "track"]
    assert all(0 <= o <= MAX_OFFSET for o in offsets)
    assert min(offsets) < 100 and max(offsets) > 900


def test_overshooting_offset_retries_inside_total():
    api = FakeApi(total=25)
    s = Sampler(api, rng=random.Random(4), hipster_share=0)
    picks = s.collect(5, exclude_ids=set())
    assert len(picks) == 5
    # each overshoot is followed by a retry with offset < total
    for (_, _, o1), (_, _, o2) in zip(api.calls, api.calls[1:]):
        if o1 >= 25:
            assert o2 < 25


def test_excludes_existing_and_local_tracks():
    class Api(FakeApi):
        def search(self, q, type_, offset=0, limit=10):
            self.calls.append((q, type_, offset))
            return {"items": [track(1), track(2, local=True), track(3)], "total": 3}

    s = Sampler(Api(), rng=random.Random(5), hipster_share=0)
    picks = s.collect(5, exclude_ids={"t1"}, max_rolls=50)
    assert [p.id for p in picks] == ["t3"]


def test_same_artist_only_once_per_run():
    class Api(FakeApi):
        def search(self, q, type_, offset=0, limit=10):
            self.n += 1
            return {"items": [track(self.n, artist="Same")], "total": 1}

    s = Sampler(Api(), rng=random.Random(6), hipster_share=0)
    picks = s.collect(5, exclude_ids=set(), max_rolls=30)
    assert len(picks) == 1


def test_hipster_falls_back_and_disables_when_tag_dead():
    api = FakeApi(hipster_works=False)
    s = Sampler(api, rng=random.Random(7), hipster_share=1.0)
    picks = s.collect(30, exclude_ids=set())
    assert len(picks) == 30
    assert all(p.branch == "deep" for p in picks[:10])
    assert s.hipster_enabled is False
    assert picks[-1].branch == "normal"


def test_year_filter_share():
    s = Sampler(FakeApi(), rng=random.Random(8), year_share=0.4)
    with_year = sum("year:" in s._maybe_year("a") for _ in range(2000))
    assert 650 < with_year < 950
