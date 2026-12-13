"""Player Skins: skin_base."""
import bisect
import colorsys
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import traceback
from base_plugin import BasePlugin
from android_utils import run_on_ui_thread, OnClickListener, R as JRunnable
from ui.settings import Header, Divider, Switch, Selector, Text
from ui.bulletin import BulletinHelper
from hook_utils import find_class, get_private_field
from file_utils import get_plugins_dir
from java import jfloat, jint, jlong, jarray, dynamic_proxy
from java.util import Locale
from org.telegram.messenger import ApplicationLoader, AndroidUtilities, MediaController, UserConfig, LocaleController, SharedConfig
from .core import *  # noqa
from .util import *  # noqa
from .icons import *  # noqa
from .media import *  # noqa
from .services import *  # noqa
from .widgets import *  # noqa


# ---------------------------------------------------------------- skins

class Skin:
    key = "base"
    FONT = None
    TITLE = (20, 700)
    ARTIST = (15, 400)
    SOURCE = (13, 600)
    TIME = (12, 400)
    always_dark = False
    cover_hidden = False
    hide = ()
    menu_items = ("speed",)
    fade_main = ()
    like_icons = ("heart", "icon", "heart_fill", "accent", False)
    back_to_main = False
    canvas_video = False

    @_t("Skin.__init__")
    def __init__(self, ctrl):
        self.c = ctrl

    @_t("Skin.release")
    def release(self):
        pass

    @_t("Skin.active_changed")
    def active_changed(self, active):
        pass

    @_t("Skin.palette")
    def palette(self, stats, dark):
        raise NotImplementedError

    @_t("Skin.build")
    def build(self):
        raise NotImplementedError

    @_t("Skin.geometry")
    def geometry(self, e):
        raise NotImplementedError

    @_t("Skin.cover_rect")
    def cover_rect(self, g):
        return g["cover"]

    @_t("Skin.title_shift")
    def title_shift(self):
        return 0.0

    @_t("Skin.moving")
    def moving(self, g):
        """Elements that move to another place in the lyrics/queue modes: name -> (main rect, compact rect)."""
        return {}

    @_t("Skin.colors")
    def colors(self, pal, pc):
        pass

    @_t("Skin.dynamic")
    def dynamic(self):
        pass

    @_t("Skin.progress", True)
    def progress(self):
        pass

    @_t("Skin.transitions")
    def transitions(self, g, f):
        pass

    @_t("Skin.canvas_layout", True)
    def canvas_layout(self, rect, f):
        """Where exteraGram's track video background (13.2.2+) shrinks the cover to. Only skins with canvas_video use it."""
        pass

    @_t("Skin.force_dark", True)
    def force_dark(self):
        """True while the skin needs its dark palette whatever the theme, e.g. over a video background."""
        return False

    @_t("Skin.track_changed")
    def track_changed(self, mo):
        pass

    @_t("Skin.cover_loaded")
    def cover_loaded(self, mo, bmp):
        pass


__all__ = [
    'Skin',
]
