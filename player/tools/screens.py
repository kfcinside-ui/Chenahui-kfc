"""Drive the real app headless through a scripted session and save its screens.

    python tools/screens.py OUT_DIR          (needs ffmpeg for the demo library)

Builds a small tagged demo library with folder covers, then presses buttons
and turns the knob like a person would, saving what the panel shows. Output:
one PNG per screen (x4) and sheet.png with all of them.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pocketplayer.app import App  # noqa: E402
from pocketplayer.audio.fake import FakeAudio  # noqa: E402
from pocketplayer.config import Config  # noqa: E402
from pocketplayer.events import Btn  # noqa: E402
from pocketplayer.hal.headless import make_headless  # noqa: E402
from pocketplayer.ui import theme as T  # noqa: E402
from pocketplayer.yandex.fake import FakeYandex  # noqa: E402

DEMO = [
    # artist, album, year, cover colours, tracks (title, seconds)
    ("Кино", "Группа крови", 1988, ((180, 20, 30), (230, 200, 40)),
     [("Группа крови", 286), ("Закрой за мной дверь, я ухожу", 255), ("Война", 233)]),
    ("Земфира", "Земфира", 1999, ((30, 60, 160), (240, 120, 160)),
     [("Ариведерчи", 230), ("Синоптик", 214)]),
    ("Massive Attack", "Mezzanine", 1998, ((20, 20, 20), (200, 200, 200)),
     [("Angel", 379), ("Teardrop", 330)]),
    ("Molchat Doma", "Этажи", 2018, ((40, 160, 120), (250, 240, 220)),
     [("Судно (Борис Рыжий)", 140), ("Танцевать", 225)]),
]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make_cover(path: Path, a, b) -> None:
    img = Image.new("RGB", (300, 300), a)
    d = ImageDraw.Draw(img)
    d.ellipse((60, 60, 260, 260), fill=b)
    d.rectangle((0, 220, 300, 300), fill=(15, 15, 15))
    img.save(path, quality=85)


def make_track(path: Path, seconds: int, **tags) -> None:
    meta = []
    for k, v in tags.items():
        meta += ["-metadata", f"{k}={v}"]
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "anullsrc=r=8000:cl=mono", "-t", str(seconds), "-c:a", "flac", *meta, str(path)],
                   check=True)


def build_library(music: Path) -> None:
    for artist, album, year, cover, tracks in DEMO:
        d = music / artist / album
        d.mkdir(parents=True, exist_ok=True)
        make_cover(d / "cover.jpg", *cover)
        for i, (title, secs) in enumerate(tracks, 1):
            make_track(d / f"{i:02d} {title}.flac", secs, title=title, artist=artist,
                       album=album, date=year, track=i)


class Session:
    def __init__(self, data: Path, yandex: FakeYandex | None = None):
        self.cfg = Config(data_dir=data)
        self.cfg.ensure_dirs()
        self.cfg.yandex.min_free_gb = 0.01
        self.hal = make_headless(self.cfg)
        self.clock = Clock()
        self.app = App(self.cfg, self.hal, self.clock,
                       audio_factory=lambda post: FakeAudio(post, self.clock),
                       yandex_client=yandex, wall=lambda: 1.7e9 + self.clock.t)
        self.svc = self.app.yandex.service if yandex is not None else None
        if self.svc is not None:
            self.svc.open()                               # stepped inline, no thread
        self.app.hal.buttons.start(self.app._on_raw_button)
        self.shots: list[tuple[str, Image.Image]] = []
        self.battery(64)

    def battery(self, soc, crate=-4.0, reads=1):
        self.hal.gauge.set(soc, crate)
        for _ in range(reads):
            self.app.power.step(force_gauge=True)
            self.run(0.05)

    def run(self, seconds, dt=0.02):
        end = self.clock.t + seconds
        while self.clock.t < end - 1e-9:
            self.clock.t = round(self.clock.t + dt, 6)
            for _ in range(50 if self.svc is not None else 0):
                if not self.svc.step(self.clock.t):
                    break
            self.app.step(0)
            while not self.app.covers.q.empty():          # covers inline, no thread
                self.app.covers.process(*self.app.covers.q.get_nowait())

    def press(self, b, hold=0.08):
        self.hal.buttons.set(b, True)
        self.run(hold)
        self.hal.buttons.set(b, False)
        self.run(0.08)

    def turn(self, clicks):
        self.app.knob.step()
        self.hal.knob.turn(clicks)
        self.app.knob.step()
        self.run(0.06)

    def click(self, clicks):
        """Turn one detent at a time, slowly (no acceleration)."""
        for _ in range(abs(clicks)):
            self.turn(1 if clicks > 0 else -1)
            self.run(0.25)

    def wake(self):
        self.app.screen.force_on(self.clock())
        self.app._wake()

    def root(self):
        if not self.app.ui.in_menu:
            self.press(Btn.MENU)
        while len(self.app.ui.stack) > 1:
            self.press(Btn.BACK)

    def goto(self, *labels):
        if not self.app.ui.in_menu:
            self.press(Btn.MENU)
        for label in labels:
            view = self.app.ui.stack[-1]
            names = [e.label for e in view.node.entries()]
            steps = names.index(label) - view.index
            if steps:
                self.click(-steps)
            self.press(Btn.NEXT)

    def shot(self, name):
        self.wake()
        self.app.dirty = True
        self.app._last_render = -1e9
        self.app.step(0)
        self.shots.append((name, self.hal.display.image.copy()))


def scenario(s: Session) -> None:
    app = s.app
    s.run(0.1)
    s.shot("пустая медиатека")
    build_library(s.cfg.music_dir)
    app.rescan(manual=True)
    app.scanner.join(30)
    s.run(0.1)
    s.shot("пересканировано")
    s.run(2)
    s.press(Btn.MENU)
    s.shot("меню")
    s.goto("Исполнители")
    s.shot("исполнители")
    s.goto("Кино")
    s.shot("исполнитель")
    s.goto("Группа крови")
    s.click(-1)
    s.shot("альбом")
    s.press(Btn.NEXT)
    s.run(28)
    s.shot("играет: 0:28")
    s.wake()
    s.turn(4)
    s.shot("громкость")
    s.run(2)
    s.run(60)
    s.wake()
    s.press(Btn.PLAY)
    s.shot("пауза")
    s.press(Btn.PLAY)
    s.press(Btn.PLAY, hold=1.0)
    s.shot("лайк")
    s.run(2)
    s.wake()
    s.press(Btn.NEXT)
    s.run(150)
    s.battery(12, -6)
    s.run(0.3)
    s.shot("предупреждение 12 %")
    s.run(4.5)
    s.shot("12 % в строке")
    s.battery(64, 30)
    s.run(2.2)
    s.wake()
    s.root()
    s.goto("Настройки", "Таймер сна")
    s.click(-1)
    s.click(1)
    s.shot("настройки: таймер сна")
    s.press(Btn.MENU)
    s.run(20)
    s.shot("сон и зарядка")
    s.wake()
    s.hal.buttons.set(Btn.BACK, True)
    s.hal.buttons.set(Btn.NEXT, True)
    s.run(2.2)
    s.hal.buttons.set(Btn.BACK, False)
    s.hal.buttons.set(Btn.NEXT, False)
    s.run(0.1)
    s.shot("заблокировано")
    s.run(3)
    s.shot("с замком")
    s.hal.buttons.set(Btn.MENU, True)
    s.run(1.7)
    s.shot("держи «меню»")
    s.run(1.5)
    s.hal.buttons.set(Btn.MENU, False)
    s.run(0.05)
    s.shots.append(("выключаюсь", app.render(s.clock())))
    s.run(1)
    s.shots.append(("можно сдвигать", s.hal.display.image.copy()))


def power_screens(out: list) -> None:
    """Low-battery countdown and the LBO one."""
    with tempfile.TemporaryDirectory() as tmp:
        s = Session(Path(tmp))
        s.run(0.1)
        s.battery(4, reads=3)
        s.run(3.1)
        s.shot("отсчёт по 5 %")
        out += s.shots
    with tempfile.TemporaryDirectory() as tmp:
        s = Session(Path(tmp))
        s.run(0.1)
        s.hal.lbo.low = True
        s.app.power.step()
        s.run(2.3)
        s.shot("отсчёт по LBO")
        out += s.shots


def fast_scroll(out: list) -> None:
    """A long list scrolled fast shows the big letter."""
    with tempfile.TemporaryDirectory() as tmp:
        s = Session(Path(tmp))
        names = ["Аквариум", "Алиса", "Би-2", "Бумбокс", "Валентин Стрыкало", "Високосный год",
                 "Гражданская оборона", "Дельфин", "ДДТ", "Звери", "Земфира", "Кино", "Король и Шут",
                 "Ленинград", "Мумий Тролль", "Наутилус Помпилиус", "Ночные снайперы", "Пикник",
                 "Сплин", "Чайф"] + [f"Группа {i}" for i in range(30)]
        with s.app.con:
            for i, n in enumerate(names):
                s.app.con.execute(
                    "INSERT INTO tracks(path, folder, mtime, size, title, artist, album, group_artist,"
                    " artist_sort, album_sort, title_sort, seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,1)",
                    (f"{n}/{i}.flac", n, 0, 0, "x", n, "A", n, _sk(n), "a", "x"))
        s.press(Btn.MENU)
        s.goto("Исполнители")
        s.app.ui.accel.apply(-1, s.clock())
        for _ in range(4):
            s.clock.t += 0.02
            s.turn(-2)
        s.shot("быстрая прокрутка")
        out += s.shots


def yandex_screens(out: list) -> None:
    """Yandex menus, the wave, waiting, no network, upload mode, token trouble."""
    with tempfile.TemporaryDirectory() as tmp:
        fake = FakeYandex(named=True)
        s = Session(Path(tmp), yandex=fake)
        s.run(0.1)
        s.press(Btn.MENU)
        s.goto("Яндекс")
        s.run(1)
        s.shot("Яндекс")
        s.click(-1)
        s.shot("Яндекс: Мне нравится")
        s.goto("Плейлисты")
        s.press(Btn.PLAY, hold=1.0)                   # hold: keep this playlist offline
        s.shot("держу офлайн")
        s.run(2)
        s.goto("В дорогу")
        s.run(1)
        s.click(-1)
        s.shot("треки плейлиста")
        s.press(Btn.BACK)
        s.press(Btn.BACK)
        s.goto("Моя волна")
        s.run(3)
        s.svc.burst.state = "online"                   # catch the radio mark mid-burst
        s.shot("волна: играет")
        s.svc.burst.state = "off"
        s.run(40)
        s.wake()
        s.press(Btn.PLAY, hold=1.0)
        s.shot("лайк в Яндексе")
        s.run(2)
        s.app.yandex.service.want_playlist(7)          # lists came earlier; tracks stay uncached
        s.run(1)
        s.hal.system.connect_ok = False                # the network goes away
        s.wake()
        s.root()
        s.goto("Яндекс", "Плейлисты", "Ночное")
        s.run(0.3)
        s.goto("Ариведерчи")
        s.run(0.3)
        s.shot("Загружаю…")
        s.run(21)
        s.shot("нет сети: не скачан")
        s.run(2)
        s.wake()
        s.root()
        s.goto("Яндекс", "Моя волна")
        s.run(0.2)
        s.shot("волна без сети")
        s.hal.system.connect_ok = True
        s.app.yandex.store.set_meta("low_space", 1)
        s.wake()
        s.root()
        s.goto("Настройки", "О плеере")
        s.shot("О плеере: мало места")
        s.root()
        s.goto("Режим загрузки")
        s.run(0.2)
        s.hal.system.connect_ok = False
        s.shot("загрузка: подключаюсь")
        s.hal.system.connect_ok = True
        s.run(3)
        s.shot("загрузка: адрес")
        s.hal.system.clients = 1
        s.run(3)
        s.shot("загрузка: копирую")
        s.hal.system.clients = 0
        s.hal.system.connect_ok = False
        s.app.upload.ip = None
        s.run(31)
        s.shot("загрузка: нет Wi-Fi")
        s.wake()
        s.press(Btn.BACK)
        s.hal.system.connect_ok = True
        fake.mode = "token"
        s.svc.burst.state = "off"
        s.svc.burst.retry_at = 0
        s.app.yandex.service.want_meta(force=True)
        s.run(2)
        s.shot("токен не подходит")
        out += s.shots
    with tempfile.TemporaryDirectory() as tmp:
        s = Session(Path(tmp))
        s.run(0.1)
        s.press(Btn.MENU)
        s.goto("Яндекс")
        s.shot("нет токена")
        out += s.shots


def system_screens(out: list) -> None:
    """Stage 5: maintenance, rebooting, updates from upload mode, rollback, boot time."""
    import threading
    import time
    from types import SimpleNamespace as NS

    from pocketplayer.events import AudioStarted
    from pocketplayer.update import FRESH

    def toast_until(s, title, limit=5.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            o = s.app.ui.overlay
            if o is not None and o.title == title:
                return
            s.run(0.05)
            time.sleep(0.01)

    with tempfile.TemporaryDirectory() as tmp:
        s = Session(Path(tmp))
        s.run(0.1)
        s.press(Btn.MENU)
        s.goto("Настройки")
        view = s.app.ui.stack[-1]
        names = [e.label for e in view.node.entries()]
        s.click(view.index - names.index("Обслуживание"))
        s.shot("Настройки: Обслуживание")
        s.press(Btn.NEXT)
        s.shot("Обслуживание")
        s.hal.system.connect_ok = False
        s.press(Btn.NEXT)
        s.run(0.5)
        s.shot("Сервис: подключаюсь")
        s.hal.system.connect_ok = True
        s.run(2.1)
        s.shot("Сервис: адрес")
        s.hal.buttons.set(Btn.BACK, True)
        s.run(1.0)
        s.shot("Сервис: держи «назад»")
        s.hal.buttons.set(Btn.BACK, False)
        s.run(0.1)
        s.hal.kind = "pi"
        s.hal.buttons.set(Btn.BACK, True)
        s.run(2.2)
        s.hal.buttons.set(Btn.BACK, False)
        s.run(0.1)
        s.shots.append(("Перезагружаюсь", s.hal.display.image.copy()))
        out += s.shots

    with tempfile.TemporaryDirectory() as tmp:
        app_dir = Path(tmp) / "app"
        for d in ("src", "new"):
            (app_dir / d / "pocketplayer").mkdir(parents=True)
            (app_dir / d / "pocketplayer" / "__main__.py").write_text(f"# {d}\n")
        s = Session(Path(tmp))
        s.run(0.1)
        gate = threading.Event()

        def slow(cmd, **kw):
            gate.wait(5)
            return NS(returncode=0, stdout="", stderr="")
        s.app.updater.run = slow
        s.app.start_upload()
        s.run(0.2)
        s.press(Btn.BACK)
        s.run(0.3)
        s.shot("проверяю обновление")
        gate.set()
        toast_until(s, "Обновляюсь")
        s.shot("обновляюсь")
        out += s.shots[-2:]

    with tempfile.TemporaryDirectory() as tmp:
        app_dir = Path(tmp) / "app"
        for d in ("src", "new"):
            (app_dir / d / "pocketplayer").mkdir(parents=True)
            (app_dir / d / "pocketplayer" / "__main__.py").write_text(f"# {d}\n")
        s = Session(Path(tmp))
        s.run(0.1)
        s.app.updater.run = lambda cmd, **kw: NS(returncode=1, stdout="", stderr="ImportError: x")
        s.app.start_upload()
        s.run(0.2)
        s.press(Btn.BACK)
        toast_until(s, "Обновление не подошло")
        s.shot("обновление не подошло")
        out += s.shots[-1:]

    with tempfile.TemporaryDirectory() as tmp:
        app_dir = Path(tmp) / "app"
        (app_dir / "src").mkdir(parents=True)
        (app_dir / "src" / FRESH).write_text("")
        (app_dir / "rolled-back").write_text("")
        s = Session(Path(tmp))
        s.app.boot()
        s.run(0.1)
        s.shot("откатил обновление")
        s.run(4)
        s.hal.kind = "pi"
        s.app.uptime = lambda: 11.6
        s.app.post(AudioStarted("x"))
        s.run(0.05)
        s.press(Btn.MENU)
        s.goto("Настройки", "О плеере")
        s.shot("О плеере: звук через")
        out += s.shots[-2:]


def _sk(n):
    from pocketplayer.library.db import sort_key
    return sort_key(n)


def sheet(shots, cols=5, scale=2) -> Image.Image:
    cw, ch = 128 * scale + 16, 128 * scale + 34
    rows = (len(shots) + cols - 1) // cols
    img = Image.new("RGB", (cols * cw + 16, rows * ch + 16), (58, 58, 58))
    d = ImageDraw.Draw(img)
    f = T.small(13)
    for i, (name, shot) in enumerate(shots):
        x, y = 16 + (i % cols) * cw, 16 + (i // cols) * ch
        img.paste(shot.resize((128 * scale, 128 * scale), Image.NEAREST), (x, y))
        d.text((x, y + 128 * scale + 18), name, font=f, fill=(225, 225, 225), anchor="ls")
    return img


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        s = Session(Path(tmp))
        scenario(s)
        shots = s.shots
        s.app.stop()
    power_screens(shots)
    fast_scroll(shots)
    yandex_screens(shots)
    system_screens(shots)
    for i, (name, img) in enumerate(shots):
        img.resize((512, 512), Image.NEAREST).save(out / f"{i:02d}.png")
    sheet(shots).save(out / "sheet.png")
    print(f"{len(shots)} screens -> {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "screens"))
