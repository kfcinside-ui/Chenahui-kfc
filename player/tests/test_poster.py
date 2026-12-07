"""Giant type fitting: never lose words, hyphenate like a Russian typesetter."""

import pytest

from pocketplayer.ui import poster as P
from pocketplayer.ui.menus import plural
from pocketplayer.ui.screens import afisha as A

GIANT = "DelaGothicOne"


def joined(lines):
    out = ""
    for line in lines:
        out += line[:-1] if line.endswith("-") else line + " "
    return out.strip()


def test_hyphen_points_follow_the_rules():
    assert [w[:i] for w in ["Исполнители"] for i in P.hyphen_points(w)] == \
        ["Ис", "Испол", "Исполни", "Исполните"]
    assert 4 not in P.hyphen_points("Подъезд")         # never «Под-ъезд»
    assert P.hyphen_points("Сон") == []                # too short to split
    assert P.hyphen_points("Встать") == []             # one vowel only


@pytest.mark.parametrize("text", ["Исполнители", "Пересканировать", "Закрой за мной дверь, я ухожу",
                                  "Выключить", "Massive Attack", "Сейчас играет"])
def test_words_are_kept_or_marked(text):
    fnt, lines = P.poster_lines(text, GIANT, max_lines=3, sizes=A.LIST_SIZES, bleed=0.98)
    assert all(P.width(line, fnt) <= 128 * 0.98 for line in lines)
    assert joined(lines) == text or lines[-1].endswith("…")


def test_long_word_is_hyphenated_rather_than_tiny():
    fnt, lines = P.poster_lines("Исполнители", GIANT, max_lines=2, sizes=A.LIST_SIZES, bleed=0.98)
    assert lines == ["Испол-", "нители"] and fnt.size >= 24


def test_impossible_text_ends_with_ellipsis():
    fnt, lines = P.poster_lines("Очень длинное название которое не помещается никак вообще", GIANT,
                                max_lines=2, sizes=(40, 30), bleed=0.98)
    assert len(lines) == 2 and lines[-1].endswith("…")


@pytest.mark.parametrize("title", ["", "A", "Закрой за мной дверь, я ухожу",
                                   "Pneumonoultramicroscopicsilicovolcanoconiosis", "🙂 смайл"])
def test_screens_render_any_title(title):
    st = A.Status(battery=50, charging=True, locked=True, sleep_left=600)
    inks = ((200, 40, 40), (40, 200, 200))
    for img in (A.now_playing(A.Now(title, title, 12, 200, True), inks, st),
                A.list_screen(title or "x", [A.Row(title, title), A.Row("b")], 0, inks, st),
                A.message(title or "x", title, inks[0])):
        assert img.size == (128, 128)


def test_plural():
    assert [plural(n, "трек", "трека", "треков") for n in (1, 2, 5, 11, 21, 22, 112)] == \
        ["1 трек", "2 трека", "5 треков", "11 треков", "21 трек", "22 трека", "112 треков"]
