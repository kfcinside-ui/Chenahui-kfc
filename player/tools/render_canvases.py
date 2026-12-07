"""Render design canvases for the poster style: 3 variants x 7 screens.

    python tools/render_canvases.py [out_dir]

Writes every screen at x1 and x4 plus a comparison sheet. Covers are drawn
procedurally so no real artwork is needed.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pocketplayer.ui import poster as P  # noqa: E402
from pocketplayer.ui import theme as T  # noqa: E402
from pocketplayer.ui.palette import inks_from_cover  # noqa: E402

# --------------------------------------------------------------------------
# sample content


def cover_sunset() -> Image.Image:
    """Warm synthetic 'photo': sunset gradient, sun, two dark figures."""
    im = Image.new("RGB", (256, 256))
    d = ImageDraw.Draw(im)
    for y in range(256):
        k = y / 255
        d.line((0, y, 255, y), fill=(int(250 - 120 * k), int(120 - 90 * k), int(60 + 110 * k)))
    d.ellipse((120, 70, 210, 160), fill=(255, 205, 120))
    d.polygon([(0, 200), (60, 150), (130, 190), (190, 140), (256, 185), (256, 256), (0, 256)], fill=(40, 18, 60))
    d.ellipse((60, 110, 84, 134), fill=(25, 10, 35))
    d.rectangle((64, 130, 80, 200), fill=(25, 10, 35))
    return im.filter(ImageFilter.GaussianBlur(1.2))


def cover_fish() -> Image.Image:
    """Cold synthetic cover: deep water, light shafts, a shoal."""
    im = Image.new("RGB", (256, 256))
    d = ImageDraw.Draw(im)
    for y in range(256):
        k = y / 255
        d.line((0, y, 255, y), fill=(int(20 + 10 * k), int(120 - 80 * k), int(170 - 90 * k)))
    for i in range(5):
        x = 30 + i * 50
        d.polygon([(x, 0), (x + 18, 0), (x + 60, 256), (x + 30, 256)], fill=(60, 190, 200))
    for i in range(26):
        cx = 128 + 80 * math.cos(i * 0.9)
        cy = 140 + 50 * math.sin(i * 1.7)
        d.ellipse((cx - 9, cy - 4, cx + 9, cy + 4), fill=(250, 150, 60))
    return im.filter(ImageFilter.GaussianBlur(1.5))


TRACK_PLAIN = dict(title="Группа крови", artist="Кино", album="Группа крови",
                   pos=102, dur=285, cover=None)
TRACK_COVER = dict(title="Weird Fishes / Arpeggi", artist="Radiohead", album="In Rainbows",
                   pos=131, dur=318, cover=cover_fish())
MENU = dict(section="Исполнители",
            items=["Звери", "Земфира", "Иван Дорн", "Кино", "Король и Шут", "Кровосток", "Ленинград"],
            sel=3, index=36, total=212)
BATTERY = 82
VOLUME = 42


def inks_of(track):
    if track["cover"] is not None:
        inks = inks_from_cover(track["cover"])
        if inks:
            return inks
    return T.inks_for(track["album"])


def status_line(d, x_right, y, battery=BATTERY, extra=""):
    f = T.small(10)
    txt = f"{extra}{battery} %"
    d.text((x_right, y), txt, font=f, fill=T.TEXT_DIM, anchor="rs")


# --------------------------------------------------------------------------
# Variant A «Афиша»: stacked giant title, two inks, overprint, letters = progress

A_FONT = "DelaGothicOne"


def a_now(track):
    ink1, ink2 = inks_of(track)
    fnt, lines = P.poster_lines(track["title"], A_FONT, max_lines=3,
                                sizes=(50, 44, 38, 33, 28, 24))
    asc = fnt.getmetrics()[0]
    lead = int(fnt.size * 0.86)
    baselines = [int(asc * 0.88) + i * lead for i in range(len(lines))]
    img = P.filled_lines(lines, fnt, -2, baselines, (ink1, ink2), track["pos"] / track["dur"])
    d = ImageDraw.Draw(img)
    f = T.small(11)
    d.text((3, 108), P.ellipsize(track["artist"], f, 88), font=f, fill=T.TEXT, anchor="ls")
    d.text((3, 123), f"{P.fmt_time(track['pos'])} из {P.fmt_time(track['dur'])}",
           font=T.small(10), fill=T.TEXT_DIM, anchor="ls")
    status_line(d, 125, 123)
    return img


def a_menu(m=MENU):
    ink1, ink2 = T.inks_for("menu")
    img = P.canvas()
    d = ImageDraw.Draw(img)
    f10, f11 = T.small(10), T.small(11)
    d.text((3, 11), m["section"], font=f10, fill=T.TEXT_DIM, anchor="ls")
    d.text((125, 11), f"{m['index']} из {m['total']}", font=f10, fill=T.TEXT_DIM, anchor="rs")
    items, s = m["items"], m["sel"]
    if s > 0:
        d.text((3, 28), items[s - 1], font=f11, fill=T.TEXT_DIM, anchor="ls")
    fnt, lines = P.poster_lines(items[s], A_FONT, max_lines=2, sizes=(40, 34, 28, 24, 20), bleed=0.98)
    lead = int(fnt.size * 0.9)
    top = 34 + fnt.getmetrics()[0] * 0.85
    giant = P.filled_lines(lines, fnt, -2, [int(top + i * lead) for i in range(len(lines))],
                           (ink1, ink2), 1.0)
    img = P.screen(img, giant)
    d = ImageDraw.Draw(img)
    y = int(top + (len(lines) - 1) * lead) + 22
    for k, item in enumerate(items[s + 1: s + 4]):
        d.text((3, y + k * 15), item, font=f11, fill=T.TEXT if k == 0 else P.mix(T.TEXT_DIM, (0, 0, 0), k * 0.3),
               anchor="ls")
    return img


def a_volume(track=TRACK_PLAIN, vol=VOLUME):
    ink1, ink2 = inks_of(track)
    img = P.canvas()
    fnt = T.font(A_FONT, 92)
    m = P.text_mask(str(vol), fnt, (-4, 96))
    img = P.screen(img, P.layer(m, ink1))
    d = ImageDraw.Draw(img)
    d.text((3, 113), "громкость", font=T.small(11), fill=T.TEXT, anchor="ls")
    # 50 steps of 2 % as a ruler along the bottom edge
    for i in range(50):
        x = 2 + i * 124 / 49
        on = i * 2 < vol
        d.line((x, 120, x, 126), fill=ink2 if on else P.dim(ink2, 0.25))
    return img


def a_lock(track=TRACK_PLAIN):
    ink1, ink2 = inks_of(track)
    img = P.canvas()
    d = ImageDraw.Draw(img)
    P.padlock(d, 36, 4, 56, ink1, shackle=ink2)
    f = T.small(11)
    P.icon_text(d, (64, 108), "Держи ◀ и ▶,", f, T.TEXT, anchor="ms")
    d.text((64, 122), "чтобы открыть", font=f, fill=T.TEXT, anchor="ms")
    return img


def a_battery(soc=5, secs=9):
    img = P.canvas()
    fnt = T.font(A_FONT, 70)
    m = P.text_mask(f"{soc}%", fnt, (-3, 70))
    img = P.screen(img, P.layer(m, T.WARN))
    d = ImageDraw.Draw(img)
    f = T.small(11)
    d.text((3, 98), "Батарея села", font=f, fill=T.TEXT, anchor="ls")
    d.text((3, 113), f"Выключаюсь через {secs} с", font=f, fill=T.TEXT_DIM, anchor="ls")
    return img


def a_shutdown():
    img = P.canvas()
    fnt, lines = P.poster_lines("Можно сдвигать ползунок", A_FONT, box_w=124, max_lines=3,
                                sizes=(30, 26, 24, 22, 20), bleed=1.0)
    for i, line in enumerate(lines):
        m = P.text_mask(line, fnt, (2, 46 + i * int(fnt.size * 1.1)))
        img = P.screen(img, P.layer(m, (200, 200, 200)))
    return img


# --------------------------------------------------------------------------
# Variant B «Корешок»: vertical giant title on an ink spine that fills up

B_FONT = "Tektur-cond-900"
SPINE = 46


def spine(text, ink, progress, size=44):
    """Spine band: dim ink, lit from the bottom by progress, title knocked out."""
    band = Image.new("RGB", (SPINE, P.H), P.dim(ink, 0.30))
    fill_h = int(P.H * progress)
    if fill_h:
        band.paste(ink, (0, P.H - fill_h, SPINE, P.H))
    fnt = T.font(B_FONT, size)
    strip = Image.new("L", (P.H + 80, SPINE), 0)
    ImageDraw.Draw(strip).text((4, SPINE - 6), text, font=fnt, fill=255, anchor="ls")
    strip = strip.crop((0, 0, P.H, SPINE)).rotate(90, expand=True)
    band.paste((0, 0, 0), (0, 0), strip)
    return band


def b_now(track):
    ink1, ink2 = inks_of(track)
    img = P.canvas()
    img.paste(spine(track["title"].upper(), ink1, track["pos"] / track["dur"]), (0, 0))
    d = ImageDraw.Draw(img)
    x = SPINE + 6
    col = 128 - x - 2
    f10, f11 = T.small(10), T.small(11)
    y = 4
    if track["cover"] is not None:
        img.paste(track["cover"].resize((col, col), Image.LANCZOS), (x, 2))
        y = col + 4
    d.text((x, y + 11), P.ellipsize(track["artist"], f11, col), font=f11, fill=T.TEXT, anchor="ls")
    d.text((x, y + 24), P.ellipsize(track["album"], f10, col), font=f10, fill=T.TEXT_DIM, anchor="ls")
    if track["cover"] is None:
        big = T.font(B_FONT, 34)
        d.text((x - 1, 90), P.fmt_time(track["pos"]), font=big, fill=ink2, anchor="ls")
        d.text((x, 104), f"из {P.fmt_time(track['dur'])}", font=f10, fill=T.TEXT_DIM, anchor="ls")
    else:
        d.text((x, 112), f"{P.fmt_time(track['pos'])} из {P.fmt_time(track['dur'])}",
               font=f10, fill=ink2, anchor="ls")
    status_line(d, 125, 124)
    return img


def b_menu(m=MENU):
    ink1, ink2 = T.inks_for("menu")
    img = P.canvas()
    img.paste(spine(m["section"].upper(), ink2, m["index"] / m["total"], size=40), (0, 0))
    d = ImageDraw.Draw(img)
    x = SPINE + 6
    col = 128 - x - 2
    items, s = m["items"], m["sel"]
    f11 = T.small(11)
    big = T.font(B_FONT, 26)
    y = 22
    for k in range(-1, 4):
        i = s + k
        if not 0 <= i < len(items):
            continue
        if k == 0:
            fnt, lines = P.poster_lines(items[i], B_FONT, box_w=col, max_lines=2,
                                        sizes=(28, 24, 20, 18), bleed=1.0)
            for j, line in enumerate(lines):
                d.text((x - 1, y + fnt.size - 4 + j * (fnt.size - 3)), line, font=fnt, fill=ink1, anchor="ls")
            y += 8 + len(lines) * (fnt.size - 3)
        else:
            d.text((x, y + 8), P.ellipsize(items[i], f11, col), font=f11,
                   fill=T.TEXT if k == 1 else T.TEXT_DIM, anchor="ls")
            y += 16
    d.text((x, 124), f"{m['index']} из {m['total']}", font=T.small(10), fill=T.TEXT_DIM, anchor="ls")
    return img


def b_volume(track=TRACK_PLAIN, vol=VOLUME):
    ink1, ink2 = inks_of(track)
    img = P.canvas()
    img.paste(spine("ГРОМКОСТЬ", ink1, vol / 100, size=40), (0, 0))
    d = ImageDraw.Draw(img)
    d.text((SPINE + 2, 92), str(vol), font=T.font(B_FONT, 72), fill=ink2, anchor="ls")
    d.text((SPINE + 6, 110), "из 100", font=T.small(11), fill=T.TEXT_DIM, anchor="ls")
    return img


def b_lock(track=TRACK_PLAIN):
    ink1, ink2 = inks_of(track)
    img = P.canvas()
    img.paste(spine("ЗАМОК", P.dim(ink1, 0.7), 0.0, size=40), (0, 0))
    d = ImageDraw.Draw(img)
    P.padlock(d, SPINE + 18, 10, 44, ink2)
    f = T.small(11)
    x = SPINE + 6
    for i, line in enumerate(["Держи", "◀ и ▶ две", "секунды"]):
        P.icon_text(d, (x, 92 + i * 14), line, f, T.TEXT)
    return img


def b_battery(soc=5, secs=9):
    img = P.canvas()
    img.paste(spine("ЗАРЯДИ", T.WARN, soc / 100, size=40), (0, 0))
    d = ImageDraw.Draw(img)
    x = SPINE + 4
    d.text((x, 70), f"{soc}%", font=T.font(B_FONT, 60), fill=T.WARN, anchor="ls")
    f = T.small(11)
    d.text((x + 2, 96), "Батарея села", font=f, fill=T.TEXT, anchor="ls")
    d.text((x + 2, 110), "Выключаюсь", font=f, fill=T.TEXT_DIM, anchor="ls")
    d.text((x + 2, 124), f"через {secs} с", font=f, fill=T.TEXT_DIM, anchor="ls")
    return img


def b_shutdown():
    img = P.canvas()
    img.paste(spine("ВЫКЛЮЧЕН", (90, 90, 90), 0.0, size=40), (0, 0))
    d = ImageDraw.Draw(img)
    fnt, lines = P.poster_lines("Можно сдвигать ползунок", B_FONT, box_w=128 - SPINE - 8,
                                max_lines=3, sizes=(30, 26, 24, 22, 20, 18, 16), bleed=1.0)
    for i, line in enumerate(lines):
        d.text((SPINE + 5, 50 + i * int(fnt.size * 0.95)), line, font=fnt, fill=(200, 200, 200), anchor="ls")
    return img


# --------------------------------------------------------------------------
# Variant C «Тираж»: cover printed in two inks with a coarse dither, condensed giant type

C_FONT = "AlumniSans-900"


def field_from_inks(ink1, ink2):
    """Fallback 'cover' when there is none: soft diagonal light."""
    im = Image.new("L", (64, 64))
    px = im.load()
    for y in range(64):
        for x in range(64):
            px[x, y] = int(255 * (0.15 + 0.75 * (1 - abs((x + y) / 126 - 0.45))) ** 1.6)
    return im.resize((128, 128), Image.BILINEAR)


def c_print(track, height=86):
    ink1, ink2 = inks_of(track)
    src = track["cover"] if track["cover"] is not None else field_from_inks(ink1, ink2)
    return P.dither3(src, P.dim(ink2, 0.75), ink1, size=(128, height))


def c_now(track):
    ink1, ink2 = inks_of(track)
    img = P.canvas()
    img.paste(c_print(track), (0, 0))
    fnt, lines = P.poster_lines(track["title"], C_FONT, max_lines=2, sizes=(48, 42, 36, 30))
    d = ImageDraw.Draw(img)
    lead = int(fnt.size * 0.82)
    base = 86 - (len(lines) - 1) * lead
    for i, line in enumerate(lines):
        d.text((1, base + i * lead), line, font=fnt, fill=T.TEXT, anchor="ls",
               stroke_width=2, stroke_fill=(0, 0, 0))
    prog = int(126 * track["pos"] / track["dur"])
    d.rectangle((1, 92, 126, 93), fill=P.dim(ink1, 0.3))
    d.rectangle((1, 92, 1 + prog, 93), fill=ink1)
    f11 = T.small(11)
    d.text((3, 109), P.ellipsize(track["artist"], f11, 84), font=f11, fill=T.TEXT, anchor="ls")
    d.text((3, 123), f"{P.fmt_time(track['pos'])} из {P.fmt_time(track['dur'])}",
           font=T.small(10), fill=T.TEXT_DIM, anchor="ls")
    status_line(d, 125, 123)
    return img


def c_menu(m=MENU):
    ink1, ink2 = T.inks_for("menu")
    img = P.canvas()
    letter = m["items"][m["sel"]][0]
    mask = P.text_mask(letter, T.font(C_FONT, 150), (60, 128))
    field = P.dither3(field_from_inks(ink1, ink2), P.dim(ink2, 0.6), ink2)
    img.paste(field, (0, 0), mask)
    d = ImageDraw.Draw(img)
    f10, f11 = T.small(10), T.small(11)
    d.text((3, 11), m["section"], font=f10, fill=T.TEXT_DIM, anchor="ls")
    d.text((125, 11), f"{m['index']} из {m['total']}", font=f10, fill=T.TEXT_DIM, anchor="rs")
    items, s = m["items"], m["sel"]
    big = T.font(C_FONT, 40)
    d.text((3, 30), items[s - 1], font=f11, fill=T.TEXT_DIM, anchor="ls")
    d.text((1, 66), items[s], font=big, fill=T.TEXT, anchor="ls", stroke_width=2, stroke_fill=(0, 0, 0))
    for k, item in enumerate(items[s + 1: s + 4]):
        d.text((3, 86 + k * 15), item, font=f11, fill=T.TEXT if k == 0 else T.TEXT_DIM, anchor="ls",
               stroke_width=1, stroke_fill=(0, 0, 0))
    return img


def c_volume(track=TRACK_COVER, vol=VOLUME):
    ink1, ink2 = inks_of(track)
    img = P.canvas()
    pr = c_print(track, height=128)
    mask = P.text_mask(str(vol), T.font(C_FONT, 140), (-2, 112))
    img.paste(pr, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.text((125, 123), "громкость", font=T.small(11), fill=T.TEXT, anchor="rs")
    return img


def c_lock(track=TRACK_COVER):
    ink1, ink2 = inks_of(track)
    img = P.canvas()
    pr = c_print(track, height=128)
    lockmask = Image.new("L", (128, 128), 0)
    P.padlock(ImageDraw.Draw(lockmask), 30, 2, 68, 255, keyhole=0)
    img.paste(pr, (0, 0), lockmask)
    d = ImageDraw.Draw(img)
    f = T.small(11)
    P.icon_text(d, (64, 112), "Держи ◀ и ▶,", f, T.TEXT, anchor="ms")
    d.text((64, 125), "чтобы открыть", font=f, fill=T.TEXT, anchor="ms")
    return img


def c_battery(soc=5, secs=9):
    img = P.canvas()
    field = P.dither3(field_from_inks(T.WARN, T.WARN), P.dim(T.WARN, 0.45), T.WARN)
    mask = P.text_mask(f"{soc}%", T.font(C_FONT, 120), (-2, 92))
    img.paste(field, (0, 0), mask)
    d = ImageDraw.Draw(img)
    f = T.small(11)
    d.text((3, 108), "Батарея села", font=f, fill=T.TEXT, anchor="ls")
    d.text((3, 122), f"Выключаюсь через {secs} с", font=f, fill=T.TEXT_DIM, anchor="ls")
    return img


def c_shutdown():
    img = P.canvas()
    fnt, lines = P.poster_lines("Можно сдвигать ползунок", C_FONT, box_w=124, max_lines=3,
                                sizes=(46, 42, 38, 34), bleed=1.0)
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((2, 42 + i * int(fnt.size * 0.86)), line, font=fnt, fill=(200, 200, 200), anchor="ls")
    return img


# --------------------------------------------------------------------------

VARIANTS = {
    "A_afisha": ("A «Афиша»", [
        ("now", lambda: a_now(TRACK_PLAIN)), ("now_cover", lambda: a_now(TRACK_COVER)),
        ("menu", a_menu), ("volume", a_volume), ("lock", a_lock), ("battery", a_battery),
        ("shutdown", a_shutdown)]),
    "B_koreshok": ("B «Корешок»", [
        ("now", lambda: b_now(TRACK_PLAIN)), ("now_cover", lambda: b_now(TRACK_COVER)),
        ("menu", b_menu), ("volume", b_volume), ("lock", b_lock), ("battery", b_battery),
        ("shutdown", b_shutdown)]),
    "C_tirazh": ("C «Тираж»", [
        ("now", lambda: c_now(TRACK_PLAIN)), ("now_cover", lambda: c_now(TRACK_COVER)),
        ("menu", c_menu), ("volume", c_volume), ("lock", c_lock), ("battery", c_battery),
        ("shutdown", c_shutdown)]),
}

LABELS = {"now": "Сейчас играет", "now_cover": "С обложкой", "menu": "Меню", "volume": "Громкость",
          "lock": "Замок", "battery": "Заряд 5 %", "shutdown": "Выключено"}


def bezel(img: Image.Image, scale: int) -> Image.Image:
    """The screen as it sits in a dark case, scaled with hard pixels."""
    big = img.resize((128 * scale, 128 * scale), Image.NEAREST)
    pad = 6 * scale // 2
    out = Image.new("RGB", (big.width + 2 * pad, big.height + 2 * pad), (28, 28, 30))
    out.paste(big, (pad, pad))
    return out


def progress_sheet(out_dir: Path) -> None:
    """How the title fills up (A) and the spine rises (B) during a track."""
    steps = (0.12, 0.5, 0.88)
    cell = 128 * 2 + 12
    sheet = Image.new("RGB", (150 + len(steps) * 2 * (cell + 10), cell + 50), (18, 18, 20))
    d = ImageDraw.Draw(sheet)
    lf = T.font("Golos-500", 15)
    x = 150
    d.text((14, cell // 2 + 10), "Прогресс\nтрека", font=T.font("Golos-600", 20), fill=(235, 235, 235))
    for fn, name in ((a_now, "A"), (b_now, "B")):
        for k in steps:
            tr = dict(TRACK_PLAIN, pos=int(TRACK_PLAIN["dur"] * k))
            sheet.paste(bezel(fn(tr), 2), (x, 10))
            d.text((x + 4, cell + 16), f"{name}, {int(k * 100)} %", font=lf, fill=(150, 150, 150))
            x += cell + 10
    sheet.save(out_dir / "progress.png")


def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    scale = 2
    cell = 128 * scale + 6 * scale
    label_h = 26
    rows = []
    for key, (title, screens) in VARIANTS.items():
        row = []
        for name, fn in screens:
            img = fn()
            img.save(out_dir / f"{key}_{name}_x1.png")
            bezel(img, 4).save(out_dir / f"{key}_{name}_x4.png")
            row.append((name, bezel(img, scale)))
        rows.append((title, row))
    left = 150
    sheet = Image.new("RGB", (left + len(rows[0][1]) * (cell + 10) + 10,
                              24 + len(rows) * (cell + label_h + 16)), (18, 18, 20))
    d = ImageDraw.Draw(sheet)
    title_font = T.font("Golos-600", 22)
    label_font = T.font("Golos-500", 15)
    for r, (title, row) in enumerate(rows):
        y = 24 + r * (cell + label_h + 16)
        d.text((14, y + cell // 2), title, font=title_font, fill=(235, 235, 235), anchor="lm")
        for c, (name, im) in enumerate(row):
            x = left + c * (cell + 10)
            sheet.paste(im, (x, y))
            d.text((x + 4, y + cell + 6), LABELS[name], font=label_font, fill=(150, 150, 150))
    sheet.save(out_dir / "sheet.png")
    progress_sheet(out_dir)
    print(out_dir / "sheet.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("canvases"))
