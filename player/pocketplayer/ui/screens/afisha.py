"""Design A «Афиша»: every screen of the player.

One bold element per screen (giant Dela Gothic type, cropped by the edge,
in two inks from the album cover); everything else small and quiet.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw

from .. import poster as P
from .. import theme as T

GIANT = "DelaGothicOne"


@dataclass
class Status:
    battery: float | None = None
    charging: bool = False
    locked: bool = False
    sleep_left: float | None = None      # seconds
    wifi: bool = False                   # a Wi-Fi burst is on


@dataclass
class Now:
    title: str
    artist: str
    position: float
    duration: float | None
    paused: bool
    finished: bool = False
    waiting: str = ""                    # instead of the time: «Загружаю…»


# -- small pieces -------------------------------------------------------------------

def _bolt(d, x, y, color):
    d.polygon([(x + 3, y), (x, y + 5), (x + 2, y + 5), (x + 1, y + 9), (x + 5, y + 3), (x + 3, y + 3), (x + 4, y)],
              fill=color)


def status_right(d: ImageDraw.ImageDraw, y: int, st: Status, color=T.TEXT_DIM) -> int:
    """Battery and state marks, right-aligned on baseline y; returns their left edge."""
    f = T.small(10)
    x = 125
    if st.battery is not None:
        txt = f"{int(round(st.battery))} %"
        d.text((x, y), txt, font=f, fill=T.WARN if st.battery <= 15 and not st.charging else color, anchor="rs")
        x -= P.width(txt, f) + 3
    if st.charging:
        _bolt(d, x - 6, y - 9, color)
        x -= 9
    if st.locked:
        P.tiny_lock(d, x - 7, y - 9, color)
        x -= 10
    if st.wifi:
        P.tiny_wifi(d, x - 9, y - 8, color)
        x -= 12
    return x


def _time_row(d, now: Now, y: int, room: int) -> None:
    f = T.small(10)
    if now.finished or now.waiting:
        text = now.waiting or "Конец очереди"
        d.text((3, y), P.ellipsize(text, f, room), font=f, fill=T.TEXT_DIM, anchor="ls")
        return
    dur = P.fmt_time(now.duration) if now.duration else "?"
    text = f"{P.fmt_time(now.position)} из {dur}"
    if now.paused:
        text = "‖ " + text
    P.icon_text(d, (3, y), text, f, T.TEXT_DIM)


def _block_geometry(size: int, top: int, lead_k: float):
    asc = T.font(GIANT, size).getmetrics()[0]
    return top + int(asc * 0.88), int(size * lead_k)


def giant_block(text: str, inks, top: int, progress: float = 1.0, max_lines: int = 3,
                sizes=(50, 44, 38, 33, 28, 24), bleed: float = 1.22, x: int = -2,
                lead_k: float = 0.86, bottom: int | None = None) -> tuple[Image.Image, int]:
    """Giant lines starting at ``top``; returns the layer and the y below the last line.

    With ``bottom``, smaller sizes may use more lines as long as they end above it.
    """
    def cap(size):
        if bottom is None:
            return max_lines
        first, lead = _block_geometry(size, top, lead_k)
        n = 1 + (bottom - first - int(size * 0.18)) // lead
        return max(1, min(n, max_lines))

    fnt, lines = P.poster_lines(text, GIANT, max_lines=cap, sizes=sizes, bleed=bleed)
    first, lead = _block_geometry(fnt.size, top, lead_k)
    baselines = [first + i * lead for i in range(len(lines))]
    layer = P.filled_lines(lines, fnt, x, baselines, inks, progress)
    return layer, baselines[-1] + int(fnt.size * 0.18)


LIST_SIZES = (40, 34, 28, 24, 20, 17, 14)


# -- screens ----------------------------------------------------------------------------

def now_playing(now: Now, inks, st: Status) -> Image.Image:
    prog = 0.0
    if now.duration:
        prog = max(0.0, min(1.0, now.position / now.duration))
    img, _ = giant_block(now.title, inks, 0, prog, max_lines=4, bottom=100,
                         sizes=(50, 44, 38, 33, 28, 24, 20))
    d = ImageDraw.Draw(img)
    f = T.small(11)
    right = ""
    if st.sleep_left:
        right = f"сон {max(1, int(st.sleep_left // 60))} мин"
        d.text((125, 108), right, font=T.small(10), fill=T.TEXT_DIM, anchor="rs")
    room = 122 - (P.width(right, T.small(10)) + 6 if right else 0)
    d.text((3, 108), P.ellipsize(now.artist, f, room), font=f, fill=T.TEXT, anchor="ls")
    left = status_right(d, 123, st)
    _time_row(d, now, 123, left - 8)
    return img


@dataclass
class Row:
    label: str
    sub: str = ""


def list_screen(title: str, rows: list[Row], index: int, inks, st: Status,
                count_label: bool = True) -> Image.Image:
    img = P.canvas()
    d = ImageDraw.Draw(img)
    f10, f11 = T.small(10), T.small(11)
    head_right = f"{index + 1} из {len(rows)}" if count_label and len(rows) > 1 else ""
    hw = P.width(head_right, f10)
    d.text((3, 11), P.ellipsize(title, f10, 120 - hw), font=f10, fill=T.TEXT_DIM, anchor="ls")
    if head_right:
        d.text((125, 11), head_right, font=f10, fill=T.TEXT_DIM, anchor="rs")
    if not rows:
        d.text((3, 40), "Здесь пусто", font=f11, fill=T.TEXT, anchor="ls")
        return img
    if index > 0:
        d.text((3, 28), P.ellipsize(rows[index - 1].label, f11, 122), font=f11, fill=T.TEXT_DIM, anchor="ls")
    giant, bottom = giant_block(rows[index].label, inks, 32, 1.0, max_lines=3, bottom=96,
                                sizes=LIST_SIZES, bleed=0.98, x=1, lead_k=0.9)
    img = P.screen(img, giant)
    d = ImageDraw.Draw(img)
    y = bottom + 10
    sub = rows[index].sub
    if sub:
        d.text((3, y), P.ellipsize(sub, f10, 122), font=f10, fill=inks[1], anchor="ls")
        y += 15
    else:
        y += 2
    fade = (T.TEXT, T.TEXT_DIM, P.mix(T.TEXT_DIM, T.PAPER, 0.4))
    for k, row in enumerate(rows[index + 1:]):
        if y > 126:
            break
        d.text((3, y), P.ellipsize(row.label, f11, 122), font=f11, fill=fade[min(k, 2)], anchor="ls")
        y += 15
    return img


def volume(vol: float, inks) -> Image.Image:
    img = P.canvas()
    m = P.text_mask(str(int(round(vol))), T.font(GIANT, 92), (-4, 96))
    img = P.screen(img, P.layer(m, inks[0]))
    d = ImageDraw.Draw(img)
    d.text((3, 113), "громкость", font=T.small(11), fill=T.TEXT, anchor="ls")
    for i in range(50):
        x = round(2 + i * 124 / 49)
        d.line((x, 120, x, 126), fill=inks[1] if i * 2 < vol else P.dim(inks[1], 0.25))
    return img


def lock_hint(inks, unlocking: bool = False) -> Image.Image:
    img = P.canvas()
    d = ImageDraw.Draw(img)
    P.padlock(d, 36, 4, 56, inks[0], shackle=inks[1])
    f = T.small(11)
    if unlocking:
        d.text((64, 115), "Открыто", font=f, fill=T.TEXT, anchor="ms")
    else:
        P.icon_text(d, (64, 108), "Держи ◀ и ▶,", f, T.TEXT, anchor="ms")
        d.text((64, 122), "чтобы открыть", font=f, fill=T.TEXT, anchor="ms")
    return img


def message(title: str, sub: str = "", ink=T.TEXT, sub2: str = "") -> Image.Image:
    """Full-screen notice: giant word(s) plus one or two quiet lines."""
    img, bottom = giant_block(title, (ink, ink), 6, 1.0, max_lines=3, sizes=(40, 34, 28, 24, 20),
                              bleed=0.98, x=2)
    d = ImageDraw.Draw(img)
    f = T.small(11)
    y = max(bottom + 14, 70)
    for line in _wrap(sub, f, 122) + _wrap(sub2, T.small(10), 122):
        if y > 126:
            break
        d.text((3, y), line, font=f, fill=T.TEXT_DIM, anchor="ls")
        y += 14
    return img


def hold_progress(word: str, progress: float, ink) -> Image.Image:
    """Holding a button: the giant word fills up; let go to cancel."""
    img, bottom = giant_block(word, (ink, ink), 18, progress, max_lines=2, sizes=(40, 34, 28, 24),
                              bleed=0.98, x=2)
    d = ImageDraw.Draw(img)
    d.text((3, 118), "Отпусти для отмены", font=T.small(10), fill=T.TEXT_DIM, anchor="ls")
    return img


def upload(phase: str, ip: str | None, clients: int, left_min: int | None, inks) -> Image.Image:
    """Upload mode. phase: connecting | ready | nowifi. The address is the thing to read."""
    img, _ = giant_block("Загрузка", inks, 6, 1.0, max_lines=1, sizes=(24, 22), x=-3)
    d = ImageDraw.Draw(img)
    f14, f10 = T.small(14), T.small(10)
    if phase == "ready" and ip:
        d.text((3, 64), ip, font=f14, fill=T.TEXT, anchor="ls")
        d.text((3, 80), "вход: player", font=f10, fill=T.TEXT_DIM, anchor="ls")
        d.text((3, 93), "папка /data/music", font=f10, fill=T.TEXT_DIM, anchor="ls")
        if clients:
            d.text((3, 108), "подключено", font=f10, fill=inks[1], anchor="ls")
        elif left_min is not None:
            d.text((3, 108), f"выход через {left_min} мин", font=f10, fill=T.TEXT_DIM, anchor="ls")
    else:
        _wifi_trouble(d, phase)
    P.icon_text(d, (3, 123), "◀ выйти", f10, T.TEXT_DIM)
    return img


def _wifi_trouble(d, phase: str) -> None:
    f14, f10 = T.small(14), T.small(10)
    if phase == "nowifi":
        d.text((3, 64), "Нет Wi-Fi", font=f14, fill=T.WARN, anchor="ls")
        d.text((3, 80), "проверь wifi.conf", font=f10, fill=T.TEXT_DIM, anchor="ls")
        d.text((3, 93), "в /data/config", font=f10, fill=T.TEXT_DIM, anchor="ls")
        d.text((3, 106), "или на boot-разделе", font=f10, fill=T.TEXT_DIM, anchor="ls")
    else:
        d.text((3, 64), "Подключаюсь", font=f14, fill=T.TEXT, anchor="ls")
        d.text((3, 80), "к Wi-Fi", font=f10, fill=T.TEXT_DIM, anchor="ls")


def service(phase: str, ip: str | None, inks) -> Image.Image:
    """Maintenance boot: the root is writable, Wi-Fi and SSH are on. Same frame as upload."""
    img, _ = giant_block("Сервис", inks, 6, 1.0, max_lines=1, sizes=(30, 28, 26, 24), x=-3)
    d = ImageDraw.Draw(img)
    f14, f10 = T.small(14), T.small(10)
    if phase == "ready" and ip:
        d.text((3, 64), ip, font=f14, fill=T.TEXT, anchor="ls")
        d.text((3, 80), "корень на запись", font=f10, fill=T.TEXT_DIM, anchor="ls")
        d.text((3, 93), "Wi-Fi и SSH включены", font=f10, fill=T.TEXT_DIM, anchor="ls")
    else:
        _wifi_trouble(d, phase)
    P.icon_text(d, (3, 123), "держи ◀ — выйти", f10, T.TEXT_DIM)
    return img


def letter(ch: str, inks) -> Image.Image:
    img = P.canvas()
    m = P.text_mask(ch.upper(), T.font(GIANT, 120), (64, 108), anchor="ms")
    return P.screen(img, P.layer(m, inks[0]))


def battery_low(soc: float, seconds_left: int | None, reason: str = "battery") -> Image.Image:
    """Warning: the giant percentage. Countdown: the giant seconds left
    (after LBO the gauge can't be trusted, and seconds are what matters)."""
    img = P.canvas()
    f = T.small(11)
    if seconds_left is None:
        m = P.text_mask(f"{int(soc)}%", T.font(GIANT, 70), (-3, 70))
        img = P.screen(img, P.layer(m, T.WARN))
        d = ImageDraw.Draw(img)
        d.text((3, 98), "Пора зарядить", font=f, fill=T.TEXT, anchor="ls")
        return img
    d = ImageDraw.Draw(img)
    d.text((3, 14), "Батарея на пределе" if reason == "lbo" else "Батарея села", font=f,
           fill=T.TEXT, anchor="ls")
    d.text((3, 29), "выключаюсь через", font=T.small(10), fill=T.TEXT_DIM, anchor="ls")
    m = P.text_mask(str(seconds_left), T.font(GIANT, 80), (-2, 104))
    img = P.screen(img, P.layer(m, T.WARN))
    d = ImageDraw.Draw(img)
    d.text((3, 123), _seconds_word(seconds_left), font=T.small(10), fill=T.TEXT_DIM, anchor="ls")
    return img


def _seconds_word(n: int) -> str:
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return "секунда"
    if 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        return "секунды"
    return "секунд"


def shutting_down() -> Image.Image:
    return message("Выключаюсь", "Подожди пару секунд")


def rebooting() -> Image.Image:
    return message("Перезагружаюсь", "Подожди полминуты")


def safe_to_switch_off() -> Image.Image:
    img = P.canvas()
    fnt, lines = P.poster_lines("Можно сдвигать ползунок", GIANT, box_w=124, max_lines=3,
                                sizes=(30, 26, 24, 22, 20), bleed=1.0)
    for i, line in enumerate(lines):
        m = P.text_mask(line, fnt, (2, 46 + i * int(fnt.size * 1.1)))
        img = P.screen(img, P.layer(m, (200, 200, 200)))
    return img


def splash() -> Image.Image:
    img = P.canvas()
    m = P.text_mask("♪", T.font("Golos-600", 12), (0, 0))   # warm the font cache cheaply
    del m
    fnt = T.font(GIANT, 44)
    d = ImageDraw.Draw(img)
    d.text((-2, 80), "Звук", font=fnt, fill=P.dim(T.INK_PAIRS[0][0], 0.6), anchor="ls")
    return img


def _wrap(text: str, fnt, max_w: int) -> list[str]:
    if not text:
        return []
    out, cur = [], ""
    for w in text.split():
        trial = (cur + " " + w).strip()
        if cur and P.width(trial, fnt) > max_w:
            out.append(cur)
            cur = w
        else:
            cur = trial
    if cur:
        out.append(cur)
    return out
