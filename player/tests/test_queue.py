import random

from pocketplayer.playback.queue import Item, Queue


def items(n):
    return [Item("local", f"a/{i}.flac", f"T{i}", "A", "Al") for i in range(n)]


def titles(q, steps, auto=True):
    out = [q.current().title]
    for _ in range(steps):
        it = q.advance(auto)
        out.append(it.title if it else None)
    return out


def test_plain_order_stops_at_end():
    q = Queue()
    q.replace(items(3), 1)
    assert titles(q, 2) == ["T1", "T2", None]
    assert q.current().title == "T2"          # stays on the last track


def test_repeat_all_wraps():
    q = Queue()
    q.repeat = "all"
    q.replace(items(3), 1)
    assert titles(q, 3) == ["T1", "T2", "T0", "T1"]


def test_repeat_one_repeats_on_auto_but_next_moves_on():
    q = Queue()
    q.repeat = "one"
    q.replace(items(3))
    assert q.peek_next().title == "T0"
    assert q.advance(auto=True).title == "T0"
    assert q.advance(auto=False).title == "T1"


def test_back():
    q = Queue()
    q.replace(items(3), 1)
    assert q.back().title == "T0"
    assert q.back().title == "T0"             # no wrap without repeat
    q.repeat = "all"
    assert q.back().title == "T2"


def test_shuffle_keeps_current_and_covers_all():
    q = Queue(random.Random(1))
    q.replace(items(10), 4)
    q.set_shuffle(True)
    assert q.current().title == "T4"
    seen = titles(q, 9)
    assert sorted(seen) == sorted(f"T{i}" for i in range(10))
    q.set_shuffle(False)
    assert q.current().title == seen[-1]       # still on the same track


def test_replace_with_shuffle_on_starts_with_chosen_track():
    q = Queue(random.Random(2))
    q.shuffle = True
    q.replace(items(5), 3)
    assert q.current().title == "T3"


def test_cycle_repeat():
    q = Queue()
    assert [q.cycle_repeat() for _ in range(3)] == ["all", "one", "off"]


def test_roundtrip_and_corrupt_state():
    q = Queue(random.Random(3))
    q.shuffle = True
    q.repeat = "all"
    q.replace(items(4), 2)
    q.advance()
    q2 = Queue.from_dict(q.to_dict())
    assert q2.current() == q.current()
    assert q2.order == q.order and q2.repeat == "all" and q2.shuffle
    bad = Queue.from_dict({"items": q.to_dict()["items"], "order": [0, 0], "pos": 9})
    assert bad.pos == 0 and bad.order == [0, 1, 2, 3]
    assert len(Queue.from_dict({"items": [{"nope": 1}]})) == 0


def test_empty_queue():
    q = Queue()
    assert q.replace([]) is None
    assert q.current() is None and q.advance() is None and q.back() is None and q.peek_next() is None


def test_linear_queue_ignores_shuffle_and_repeat_and_grows():
    q = Queue()
    q.shuffle, q.repeat = True, "all"
    its = [Item("yandex", str(i), f"T{i}", "A", "") for i in range(3)]
    q.replace(its, 0, linear=True)
    assert [i.ref for i in q.upcoming()] == ["1", "2"]
    q.advance()
    q.advance()
    assert q.peek_next() is None                  # no wrap-around in a stream
    q.extend([Item("yandex", "9", "T9", "A", "")])
    assert q.advance().ref == "9"
    q.pos = 1
    q.drop_upcoming()
    assert [i.ref for i in q.items] == ["0", "1"] and q.current().ref == "1"
    d = Queue.from_dict(q.to_dict())
    assert d.linear and d.current().ref == "1"
