"""Stage 5 in the app: maintenance mode, updates on leaving upload mode, boot time."""

import threading
from types import SimpleNamespace as NS

from test_app_loop import Rig

from pocketplayer.app import ROLLED_BACK, UPDATE_BAD, UPDATING
from pocketplayer.events import AudioStarted, Btn
from pocketplayer.ui import theme as T
from pocketplayer.ui.screens import afisha as A
from pocketplayer.update import FRESH


def toast(r):
    o = r.app.ui.overlay
    return (o.title, o.sub) if o is not None and o.kind == "toast" else None


def hold(r, b, seconds):
    r.hal.buttons.set(b, True)
    r.run(seconds, dt=0.02)
    r.hal.buttons.set(b, False)
    r.run(0.06)


def test_settings_reboots_into_maintenance_and_back(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Настройки", "Обслуживание", "Перезагрузить")
    sys_ = r.hal.system
    assert ("maint", True) in sys_.calls and r.app.service is not None
    assert r.app.yandex.service.hold                       # bursts must not switch Wi-Fi off
    r.run(2.1)
    assert r.app.render(r.clock()).tobytes() == A.service("ready", "192.168.1.42", T.INK_PAIRS[3]).tobytes()
    hold(r, Btn.BACK, 1.0)                                  # too short: nothing happens
    assert r.app.service is not None and r.app.ui.overlay is None
    hold(r, Btn.BACK, 2.2)
    assert ("maint", False) in sys_.calls and r.app.service is None


def test_maintenance_boot_shows_service_and_does_not_play(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.app.save(force=True)
    r2 = Rig.__new__(Rig)
    r.hal.system.maint = True
    r2.__init__(tmp_path, clock=r.clock)
    r2.hal.system.maint = True
    r2.app.boot()                                           # boot again now that the flag is set
    assert r2.app.service is not None
    assert not r2.app.player.playing
    assert r2.app.render(r2.clock()).tobytes() == A.service(
        r2.app.service.phase(r2.clock()), r2.app.service.ip, T.INK_PAIRS[3]).tobytes()


def test_leaving_maintenance_on_the_pi_says_rebooting(tmp_path):
    r = Rig(tmp_path)
    r.hal.kind = "pi"
    r.hal.system.maint = True
    r.app.boot()
    hold(r, Btn.BACK, 2.2)
    assert r.app.halted and r.shows(A.rebooting())
    assert r.hal.system.calls[-1] == ("maint", False)


def test_failed_maintenance_switch_is_reported(tmp_path):
    r = Rig(tmp_path)
    r.hal.kind = "pi"
    r.hal.system.maint_ok = False
    r.open_path("Настройки", "Обслуживание", "Перезагрузить")
    assert not r.app.halted and toast(r) == ("Не вышло", "перезагрузка не удалась")


def app_dirs(tmp_path):
    app = tmp_path / "app"
    for d in ("src", "new"):
        (app / d / "pocketplayer").mkdir(parents=True)
        (app / d / "pocketplayer" / "__main__.py").write_text(f"# {d}\n")
    return app


def leave_upload(r, code):
    r.app.updater.run = lambda cmd, **kw: NS(returncode=code, stdout="", stderr="ImportError: x")
    r.open_path("Режим загрузки")
    r.run(0.1)
    r.press(Btn.BACK)
    for _ in range(100):                           # the check runs in a thread
        if toast(r) in (UPDATING, UPDATE_BAD):
            break
        r.run(0.05)


def test_good_update_restarts_into_the_new_version(tmp_path):
    app = app_dirs(tmp_path)
    r = Rig(tmp_path)
    leave_upload(r, 0)
    assert toast(r) == UPDATING
    assert (app / "src" / "pocketplayer" / "__main__.py").read_text() == "# new\n"
    assert (app / "src" / FRESH).exists() and (app / "prev").is_dir()
    r.run(1.6)
    assert r.app.quit_reason == "update"


def test_bad_update_keeps_the_old_version(tmp_path):
    app = app_dirs(tmp_path)
    r = Rig(tmp_path)
    leave_upload(r, 1)
    assert toast(r) == UPDATE_BAD
    assert (app / "src" / "pocketplayer" / "__main__.py").read_text() == "# src\n"
    assert (app / "rejected").is_dir()
    r.run(2)
    assert r.app.quit_reason == ""


def test_rollback_is_announced_and_a_fresh_version_is_approved(tmp_path):
    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    (app / "src" / FRESH).write_text("")
    (app / "rolled-back").write_text("")
    r = Rig(tmp_path)
    assert toast(r) == ROLLED_BACK[:2]
    r.run(121, dt=0.5)
    assert not (app / "src" / FRESH).exists()


def test_boot_time_in_about(tmp_path):
    r = Rig(tmp_path)
    r.hal.kind = "pi"
    r.app.uptime = lambda: 11.6
    r.app.post(AudioStarted("x"))
    r.run(0.05)
    r.open_path("Настройки", "О плеере")
    entries = r.app.ui.stack[-1].node.entries()
    assert (entries[0].label, entries[0].sub) == ("Звук через 12 с", "после включения")


def test_a_slow_check_says_so_and_music_keeps_playing(tmp_path):
    app_dirs(tmp_path)
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    gate = threading.Event()

    def slow(cmd, **kw):
        gate.wait(5)
        return NS(returncode=0, stdout="", stderr="")
    r.app.updater.run = slow
    r.app.start_upload()
    r.run(0.1)
    r.press(Btn.BACK)
    r.run(0.5)
    assert toast(r) == ("Проверяю обновление", "это до минуты") and r.app.player.playing
    gate.set()
    for _ in range(100):
        if toast(r) == UPDATING:
            break
        r.run(0.05)
    assert toast(r) == UPDATING
