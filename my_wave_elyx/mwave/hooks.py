"""My Wave: hooks."""
import hashlib
import json
import math
import os
import queue
import random
import re
import threading
import time
import traceback
import zipfile
from collections import OrderedDict
from base_plugin import BasePlugin, MethodHook, MenuItemData, MenuItemType
try:
    from base_plugin import AppEvent
except Exception:
    AppEvent = None
from android_utils import log as _sdk_log, run_on_ui_thread, R as JRunnable
from client_utils import send_request, get_last_fragment
from ui.settings import Header, Divider, Switch, Selector, Input, Text
from ui.bulletin import BulletinHelper
from ui.alert import AlertDialogBuilder
from hook_utils import find_class
from file_utils import get_plugins_dir, ensure_dir_exists
from java import jfloat, jint, jlong, jarray
from java.lang import Integer, Long, Boolean
from java.util import ArrayList, Locale
from org.telegram.tgnet import TLRPC
from org.telegram.messenger import (
    ApplicationLoader,
    ChatObject,
    LocaleController,
    MediaController,
    MessageObject,
    MessagesController,
    MessagesStorage,
    NotificationCenter,
    SharedConfig,
    UserConfig,
)
from .core import *  # noqa
from .storage import *  # noqa
from .net import *  # noqa
from .engine import *  # noqa
from .tg import *  # noqa


class _NextHook(MethodHook):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def before_hooked_method(self, param):
        try:
            if self.plugin.on_next(bool(param.args[0])):
                param.setResult(None)
        except Exception:
            wlog_exc("next hook")
class _PlayHook(MethodHook):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def after_hooked_method(self, param):
        try:
            if param.getResult():
                self.plugin.on_play_started(param.args[0])
        except Exception:
            wlog_exc("play hook")
class _AlertCtorHook(MethodHook):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def after_hooked_method(self, param):
        try:
            self.plugin.alert_attach(param.thisObject)
        except Exception:
            wlog_exc("alert ctor")
class _AlertTitleHook(MethodHook):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def after_hooked_method(self, param):
        try:
            self.plugin.alert_refresh(param.thisObject)
        except Exception:
            wlog_exc("alert title")
class _AlertClickHook(MethodHook):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def before_hooked_method(self, param):
        try:
            if self.plugin.alert_click(int(param.args[0])):
                param.setResult(None)
        except Exception:
            wlog_exc("alert click")
class _TabsHook(MethodHook):
    """MainTabsActivity.createView: adds the «Волна» tab to the app's bottom bar once the bar exists."""
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def after_hooked_method(self, param):
        try:
            self.plugin._tab_attach(param.thisObject)
        except Exception:
            wlog_exc("tab hook")
class _PagerAnimHook(MethodHook):
    """MainTabsActivity.onViewPagerTabAnimationUpdate(manual): every frame of a page swipe under the tabs."""
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def after_hooked_method(self, param):
        try:
            self.plugin._pager_anim(param.thisObject, bool(param.args[0]))
        except Exception:
            wlog_exc("pager anim")
class _PagerEndHook(MethodHook):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def after_hooked_method(self, param):
        try:
            self.plugin._pager_end(param.thisObject)
        except Exception:
            wlog_exc("pager end")
class _M3MenuHook(MethodHook):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
    def before_hooked_method(self, param):
        try:
            self.plugin.m3_menu(param.thisObject)
        except Exception:
            wlog_exc("m3 menu")


__all__ = [
    '_NextHook',
    '_PlayHook',
    '_AlertCtorHook',
    '_AlertTitleHook',
    '_AlertClickHook',
    '_TabsHook',
    '_PagerAnimHook',
    '_PagerEndHook',
    '_M3MenuHook',
]
