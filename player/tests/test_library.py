import os

from pocketplayer.library import db
from pocketplayer.library.browse import Library
from pocketplayer.library.scanner import Tags, scan, title_from_filename

from audio_fixtures import make_audio, needs_ffmpeg


def fake_reader(table):
    return lambda path: table.get(path.name, Tags())


def touch(root, rel, data=b"x"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def lib(tmp_path):
    con = db.connect(tmp_path / "state" / "library.db")
    return con, Library(con)


def test_sort_key_orders_digits_latin_cyrillic_and_ignores_the():
    names = ["кино", "The Beatles", "Ёлка", "abba", "Земфира", "2Pac", "Ария"]
    assert sorted(names, key=db.sort_key) == ["2Pac", "abba", "The Beatles", "Ария", "Ёлка", "Земфира", "кино"]


def test_group_artist():
    assert db.group_artist("Кино", None, False) == "Кино"
    assert db.group_artist("Feat X", "Кино", False) == "Кино"
    assert db.group_artist("X", "Various Artists", False) == db.COMPILATIONS
    assert db.group_artist("X", None, True) == db.COMPILATIONS
    assert db.group_artist(None, "  ", False) == db.UNKNOWN_ARTIST


def test_title_from_filename():
    assert title_from_filename("01 - Группа крови.flac") == "Группа крови"
    assert title_from_filename("07.Kukushka.mp3") == "Kukushka"
    assert title_from_filename("1984.mp3") == "1984"


def test_scan_browse_and_incremental_update(tmp_path):
    music = tmp_path / "music"
    tags = {
        "01.flac": Tags("Группа крови", "Кино", None, "Группа крови", 1, 1, 1988, 285),
        "02.flac": Tags("Закрой за мной дверь", "Кино", None, "Группа крови", 2, 1, 1988, 254),
        "a.mp3": Tags("Хочешь?", "Земфира", None, "ПММЛ", 3, None, 2000, 230),
        "x.ogg": Tags("Track", "Someone", "Various Artists", "Mix", 1, None, None, 100),
        "loose.opus": Tags(),
    }
    touch(music, "Кино/Группа крови/02.flac")
    touch(music, "Кино/Группа крови/01.flac")
    touch(music, "Земфира/ПММЛ/a.mp3")
    touch(music, "mix/x.ogg")
    touch(music, "loose.opus")
    touch(music, "Кино/Группа крови/cover.jpg")       # not audio
    touch(music, ".hidden/secret.mp3")                # hidden: skipped
    con, L = lib(tmp_path)
    r = scan(con, music, fake_reader(tags))
    assert (r.total, r.added, r.removed) == (5, 5, 0)
    assert L.count() == 5

    assert L.artists() == [("Земфира", 1), ("Кино", 1), (db.UNKNOWN_ARTIST, 1), (db.COMPILATIONS, 1)]
    albums = L.albums("Кино")
    assert [(a.album, a.year, a.tracks) for a in albums] == [("Группа крови", 1988, 2)]
    tracks = L.album_tracks("Кино", "Группа крови")
    assert [t.title for t in tracks] == ["Группа крови", "Закрой за мной дверь"]
    assert tracks[0].ref == "Кино/Группа крови/01.flac"
    loose = L.track("loose.opus")
    assert loose.title == "loose" and loose.artist == db.UNKNOWN_ARTIST

    subs, here = L.folder("")
    assert subs == ["mix", "Земфира", "Кино"] and [t.ref for t in here] == ["loose.opus"]
    subs, here = L.folder("Кино")
    assert subs == ["Группа крови"] and here == []
    assert len(L.folder_tracks_recursive("Кино")) == 2
    assert len(L.folder_tracks_recursive("")) == 5

    # second scan: nothing changed, nothing re-read
    calls = []
    r2 = scan(con, music, lambda p: calls.append(p) or Tags())
    assert (r2.added, r2.updated, r2.removed, calls) == (0, 0, 0, [])

    # change one file, delete another
    p = music / "Земфира/ПММЛ/a.mp3"
    p.write_bytes(b"longer content")
    os.utime(p, (1, 1))
    (music / "mix/x.ogg").unlink()
    r3 = scan(con, music, fake_reader(tags))
    assert (r3.updated, r3.removed) == (1, 1)
    assert L.count() == 4


def test_favorites_and_inks(tmp_path):
    music = tmp_path / "music"
    touch(music, "a/1.mp3")
    con, L = lib(tmp_path)
    scan(con, music, fake_reader({"1.mp3": Tags("One", "Art", None, "Alb")}))
    assert L.toggle_favorite("a/1.mp3") is True
    assert [t.title for t in L.favorites()] == ["One"]
    assert L.toggle_favorite("a/1.mp3") is False
    assert L.favorites() == []
    key = db.album_key("Art", "Alb")
    assert L.get_inks(key) is None
    L.set_inks(key, ((255, 0, 10), (1, 2, 3)))
    assert L.get_inks(key) == ((255, 0, 10), (1, 2, 3))
    L.set_inks(key, None)
    assert L.get_inks(key) == ()


@needs_ffmpeg
def test_real_files_all_formats(tmp_path):
    music = tmp_path / "music"
    for ext in (".flac", ".mp3", ".ogg", ".opus", ".m4a"):
        make_audio(music / f"Band/Record/track{ext}", 1.0, title=f"Song {ext}", artist="Бэнд",
                   album="Пластинка", track="2/10", date="1999")
    con, L = lib(tmp_path)
    r = scan(con, music)
    assert r.total == 5
    tracks = L.album_tracks("Бэнд", "Пластинка")
    assert len(tracks) == 5
    assert all(t.duration and 0.8 < t.duration < 1.3 for t in tracks)
    row = con.execute("SELECT track_no, year FROM tracks LIMIT 1").fetchone()
    assert (row["track_no"], row["year"]) == (2, 1999)
