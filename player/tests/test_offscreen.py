"""The after-halt picture: packing matches luma, the hook talks to the panel correctly."""

import importlib.machinery
import importlib.util
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

from pocketplayer.power import offscreen

HOOK = Path(__file__).resolve().parents[1] / "system" / "shutdown" / "player-offscreen"


def sample():
    img = Image.new("RGB", (128, 128))
    for x in range(128):
        for y in range(128):
            img.putpixel((x, y), (x * 2, y * 2, (x + y) % 256))
    return img


def test_rgb565_packing():
    img = Image.new("RGB", (128, 128), (255, 0, 0))
    img.putpixel((1, 0), (0, 255, 0))
    img.putpixel((2, 0), (0, 0, 255))
    data = offscreen.rgb565_bytes(img)
    assert len(data) == 128 * 128 * 2
    assert data[0:2] == b"\xf8\x00" and data[2:4] == b"\x07\xe0" and data[4:6] == b"\x00\x1f"


class Recorder:
    """luma serial interface that keeps what would go over SPI."""

    def __init__(self):
        self.out = []

    def command(self, *cmd):
        self.out.append(("cmd", list(cmd)))

    def data(self, data):
        self.out.append(("data", list(data)))

    def cleanup(self):
        pass


@pytest.mark.parametrize("rotate", [0, 1, 2])
def test_same_bytes_as_luma(rotate):
    device = pytest.importorskip("luma.oled.device")
    from luma.core.framebuffer import full_frame
    rec = Recorder()
    dev = device.ssd1351(rec, rotate=rotate, framebuffer=full_frame())
    dev.persist = True                       # no cleanup traffic at exit
    rec.out.clear()
    img = sample()
    dev.display(img)
    sent = bytes(rec.out[-1][1])
    assert sent == offscreen.rgb565_bytes(img, rotate)


def test_build_writes_frame(tmp_path):
    out = tmp_path / "off.rgb565"
    assert offscreen.main([str(out), "--rotate", "0"]) == 0
    assert out.stat().st_size == 128 * 128 * 2


# -- the shutdown hook with fake spidev/lgpio -------------------------------------------

def load_hook():
    loader = importlib.machinery.SourceFileLoader("player_offscreen", str(HOOK))
    spec = importlib.util.spec_from_loader("player_offscreen", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def fakes(monkeypatch):
    log = []
    state = {"dc": None}

    class SpiDev:
        def open(self, bus, dev):
            log.append(("open", bus, dev))

        def writebytes(self, data):
            assert len(data) <= 4096
            log.append(("spi", state["dc"], bytes(data)))

        def close(self):
            log.append(("close",))

    spidev = types.SimpleNamespace(SpiDev=SpiDev)
    lgpio = types.SimpleNamespace(
        gpiochip_open=lambda n: log.append(("chip", n)) or 7,
        gpio_claim_output=lambda h, pin, level: state.update(dc=level) or log.append(("claim", pin)),
        gpio_write=lambda h, pin, v: state.update(dc=v),
        gpiochip_close=lambda h: log.append(("chip_close", h)),
    )
    monkeypatch.setitem(sys.modules, "spidev", spidev)
    monkeypatch.setitem(sys.modules, "lgpio", lgpio)
    return log


def test_hook_pushes_frame_on_poweroff(tmp_path, fakes, monkeypatch):
    frame = offscreen.build(0)
    path = tmp_path / "off.rgb565"
    path.write_bytes(frame)
    hook = load_hook()
    monkeypatch.setattr(hook, "FRAME", str(path))
    assert hook.main(["hook", "poweroff"]) == 0
    spi = [e for e in fakes if e[0] == "spi"]
    commands = [e[2][0] for e in spi if e[1] == 0]
    assert commands == [0xAF, 0x15, 0x75, 0x5C]
    assert spi[2][1:] == (1, bytes([0, 127]))           # column window is data
    pixels = b"".join(e[2] for e in spi[spi.index(next(e for e in spi if e[2] == b"\x5c")) + 1:])
    assert pixels == frame
    assert ("claim", 25) in fakes and ("close",) in fakes


@pytest.mark.parametrize("arg", ["reboot", "kexec", None])
def test_hook_stays_quiet_on_reboot(tmp_path, fakes, monkeypatch, arg):
    path = tmp_path / "off.rgb565"
    path.write_bytes(offscreen.build(0))
    hook = load_hook()
    monkeypatch.setattr(hook, "FRAME", str(path))
    assert hook.main(["hook"] + ([arg] if arg else [])) == 0
    assert fakes == []


def test_hook_gives_up_quietly_without_frame(tmp_path, fakes, monkeypatch):
    hook = load_hook()
    monkeypatch.setattr(hook, "FRAME", str(tmp_path / "missing"))
    assert hook.main(["hook", "poweroff"]) == 0
    assert fakes == []
