"""``python -m pocketplayer --selftest``: can this copy of the player run here?

Imports every module (so a missing dependency shows up now, not on the next
boot), loads the fonts and draws two screens. Touches no hardware and no data.
Exit code 0 means fine.
"""

from __future__ import annotations

import importlib
import pkgutil

SKIP = {"pocketplayer.__main__"}      # importing it is harmless, but it is the caller


def run(out=print) -> int:
    import pocketplayer

    failed = []
    for m in pkgutil.walk_packages(pocketplayer.__path__, "pocketplayer."):
        if m.name in SKIP:
            continue
        try:
            importlib.import_module(m.name)
        except Exception as e:      # noqa: BLE001 - report every kind of failure
            failed.append(f"{m.name}: {type(e).__name__}: {e}")
    try:
        from .ui.screens import afisha as A
        from .ui import theme as T
        img = A.now_playing(A.Now("Проверка", "pocketplayer", 30, 200, False), T.INK_PAIRS[0],
                            A.Status(battery=50))
        A.list_screen("Меню", [A.Row("Музыка"), A.Row("Яндекс")], 0, T.INK_PAIRS[1], A.Status())
        if img.size != (128, 128):
            failed.append(f"render: size {img.size}")
    except Exception as e:          # noqa: BLE001
        failed.append(f"render: {type(e).__name__}: {e}")
    for f in failed:
        out(f)
    out(f"selftest: {len(failed)} problem(s)" if failed else "selftest ok")
    return 1 if failed else 0
