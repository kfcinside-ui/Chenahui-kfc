"""Entry point: python -m pocketplayer [--hal auto|pi|emu|headless] [--data DIR] [--fake-yandex [MP3]]

Also: --selftest (can this copy run here?) and --check-yandex (does the token work?).
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import signal
import sys

from . import config


def setup_logging(cfg, verbose: bool) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root.addHandler(console)
    try:
        cfg.logs_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(cfg.logs_dir / "player.log",
                                                  maxBytes=1_000_000, backupCount=3)
        fh.setLevel(logging.WARNING)
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(fh)
    except OSError as e:
        logging.warning("file logging disabled: %s", e)


def fake_client(mp3: str | None):
    from pathlib import Path

    from .yandex.fake import FakeYandex
    return FakeYandex(named=True, audio=Path(mp3) if mp3 else None)


def check_yandex(cfg, fake: str | None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    from .hal.pi import PiSystem, is_raspberry_pi
    from .yandex.check import run
    system = PiSystem(cfg.data_dir) if is_raspberry_pi() else None
    return run(cfg, system, fake_client(fake) if fake is not None else None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pocketplayer")
    ap.add_argument("--hal", default="auto", choices=["auto", "pi", "emu", "headless"])
    ap.add_argument("--data", help="data directory (default: /data on the Pi, ./devdata on a PC)")
    ap.add_argument("--scale", type=int, default=4, help="emulator window scale")
    ap.add_argument("--fake-yandex", nargs="?", const="", metavar="MP3",
                    help="try Yandex screens without a token: a made-up catalogue; every download"
                         " is a copy of MP3 (if given)")
    ap.add_argument("--selftest", action="store_true",
                    help="import everything and draw a screen; exit code 0 if this copy can run")
    ap.add_argument("--check-yandex", action="store_true",
                    help="log in with the token, download one track, report and exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        from .selftest import run
        return run()

    cfg = config.load(args.data)
    if args.check_yandex:
        return check_yandex(cfg, args.fake_yandex)
    cfg.ensure_dirs()
    setup_logging(cfg, args.verbose)

    from .hal import make_hal
    hal = make_hal(args.hal, cfg, args.scale)

    # Show something before the heavy imports (mpv, library, yandex).
    from .ui.splash import splash
    hal.display.show(splash())

    from .app import App
    from .events import Quit
    client = fake_client(args.fake_yandex) if args.fake_yandex is not None else None
    app = App(cfg, hal, yandex_client=client)
    # systemd stops us with SIGTERM: leave the loop normally so state gets saved.
    signal.signal(signal.SIGTERM, lambda *_: app.post(Quit("sigterm")))
    try:
        app.run()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        hal.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
