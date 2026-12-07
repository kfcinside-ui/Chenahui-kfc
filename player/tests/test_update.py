"""Updating by copying a new version into /data/app/new."""

import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

from pocketplayer.update import FRESH, Updater

PKG = Path(__file__).resolve().parent.parent / "pocketplayer"


def layout(tmp_path, new=True):
    app = tmp_path / "app"
    (app / "src" / "pocketplayer").mkdir(parents=True)
    (app / "src" / "pocketplayer" / "__main__.py").write_text("# old\n")
    if new:
        (app / "new" / "pocketplayer").mkdir(parents=True)
        (app / "new" / "pocketplayer" / "__main__.py").write_text("# new\n")
    return app


def runner(codes):
    calls = []

    def run(cmd, **kw):
        calls.append((cmd[-1], kw["cwd"], kw["env"]["PYTHONPATH"]))
        code = codes.pop(0)
        return NS(returncode=code, stdout="", stderr="" if code == 0 else "boom\nImportError: no mpv")
    return run, calls


def test_nothing_pending_without_a_new_folder_or_outside_src(tmp_path):
    assert not Updater(layout(tmp_path, new=False)).pending()
    dev = tmp_path / "dev"
    (dev / "new" / "pocketplayer").mkdir(parents=True)
    (dev / "new" / "pocketplayer" / "__main__.py").write_text("")
    assert not Updater(dev).pending()                # a dev checkout has no src/


def test_good_update_rotates_and_marks_fresh(tmp_path):
    app = layout(tmp_path)
    run, calls = runner([0, 0])
    u = Updater(app, python="py", run=run)
    assert u.pending()
    assert u.check() == (True, "")
    assert [c[0] for c in calls] == ["pocketplayer", "--selftest"]
    assert all(c[1] == app / "new" and c[2] == str(app / "new") for c in calls)
    (app / "prev").mkdir()                            # an older prev is replaced
    u.apply()
    assert (app / "src" / "pocketplayer" / "__main__.py").read_text() == "# new\n"
    assert (app / "prev" / "pocketplayer" / "__main__.py").read_text() == "# old\n"
    assert (app / "src" / FRESH).exists() and not (app / "new").exists()
    u.mark_good()
    assert not (app / "src" / FRESH).exists()
    u.mark_good()                                     # twice is fine


def test_failed_selftest_rejects_with_a_reason(tmp_path):
    app = layout(tmp_path)
    run, _ = runner([0, 1])
    u = Updater(app, python="py", run=run)
    ok, why = u.check()
    assert not ok and "no mpv" in why
    u.reject(why)
    assert (app / "rejected" / "WHY.txt").read_text().strip().endswith("no mpv")
    assert (app / "src" / "pocketplayer" / "__main__.py").read_text() == "# old\n"
    assert not u.pending()


def test_rollback_mark_is_reported_once(tmp_path):
    app = layout(tmp_path)
    (app / "rolled-back").write_text("")
    u = Updater(app)
    assert u.rolled_back() and not u.rolled_back()


def test_real_selftest_accepts_this_code_and_rejects_a_broken_copy(tmp_path):
    app = layout(tmp_path, new=False)
    shutil.copytree(PKG, app / "new" / "pocketplayer",
                    ignore=shutil.ignore_patterns("__pycache__"))
    u = Updater(app, python=sys.executable, run=subprocess.run)
    assert u.check() == (True, "")
    (app / "new" / "pocketplayer" / "update.py").write_text("def broken(:\n")
    ok, why = u.check()
    assert not ok
