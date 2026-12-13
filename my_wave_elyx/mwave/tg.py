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
from .core import *
from .storage import *
from .net import *
from .engine import *


class TgError(Exception):
    def __init__(self, text, code=0):
        Exception.__init__(self, text)
        self.text = text or ""
        self.code = code
def extract_meta(msg):
    try:
        media = msg.media
        if media is None or not isinstance(media, TLRPC.TL_messageMediaDocument):
            return None
        doc = media.document
        if doc is None:
            return None
        performer = title = fname = ""
        dur = 0
        is_audio = False
        for attr in to_list(doc.attributes):
            if isinstance(attr, TLRPC.TL_documentAttributeAudio):
                if attr.voice:
                    return None
                is_audio = True
                performer = attr.performer or ""
                title = attr.title or ""
                dur = int(attr.duration or 0)
            elif isinstance(attr, TLRPC.TL_documentAttributeFilename):
                fname = attr.file_name or ""
        mime = str(doc.mime_type or "").lower()
        if not is_audio and not mime.startswith("audio/"):
            return None
        if not performer or not title:
            fa, ft = parse_filename(fname)
            performer = performer or fa
            title = title or ft
        if not title:
            return None
        return {"a": performer.strip(), "t": title.strip(), "d": dur,
                "v": int(getattr(msg, "views", 0) or 0), "dt": int(msg.date or 0)}
    except Exception:
        return None
SAVED_PEER = "saved"
def saved_cid(acc):
    return -(int(acc) + 1)
def is_saved_ch(ch):
    return bool(ch) and int(ch.get("id", 0)) < 0 and ch.get("kind") != PROFILE_KIND
PROFILE_KIND = "profile"
def profile_cid(acc):
    return -(int(acc) + 1001)
def is_profile_ch(ch):
    return bool(ch) and ch.get("kind") == PROFILE_KIND
def profile_msg(acc, doc, uid=None):
    uid = int(uid or self_user_id(acc))
    peer = TLRPC.TL_peerUser()
    peer.user_id = uid
    msg = TLRPC.TL_message()
    msg.id = int(SharedConfig.getLastLocalId())
    msg.peer_id = peer
    msg.from_id = peer
    msg.dialog_id = uid
    msg.date = int(time.time())
    msg.media = TLRPC.TL_messageMediaDocument()
    msg.media.document = doc
    return msg
def self_user_id(acc):
    try:
        return int(UserConfig.getInstance(int(acc)).getClientUserId())
    except Exception:
        return 0
def mo_key(mo):
    try:
        did = int(mo.getDialogId())
        mid = int(mo.getId())
    except Exception:
        return None
    if did < 0:
        return "%d:%d" % (-did, mid)
    try:
        acc = int(mo.currentAccount)
    except Exception:
        acc = UserConfig.selectedAccount
    if did and did == self_user_id(acc):
        if mid < 0:
            try:
                doc = mo.getDocument()
                if doc is not None:
                    return "%d:%d" % (profile_cid(acc), int(doc.id))
            except Exception:
                pass
        return "%d:%d" % (saved_cid(acc), mid)
    return "d%d:%d" % (did, mid)
def mo_meta(mo):
    try:
        return extract_meta(mo.messageOwner)
    except Exception:
        return None
TG_STATS = {"timeout": 0, "flood": 0}
class TgApi:
    def call(self, req, account, timeout=15.0):
        try:
            req.getObjectSize()
        except Exception as e:
            raise TgError("BAD_REQUEST " + str(e)[:100]) from None
        ev = threading.Event()
        box = {}
        def cb(res, err):
            box["r"] = res
            box["e"] = err
            ev.set()
        try:
            send_request(req, cb, account=account)
        except TypeError:
            send_request(req, cb)
        if not ev.wait(timeout):
            raise TgError("TIMEOUT")
        err = box.get("e")
        if err is not None:
            raise TgError(str(getattr(err, "text", "") or "ERROR"), getattr(err, "code", 0))
        return box.get("r")
    def call_retry(self, req, account, tries=3):
        timeouts = 0
        for i in range(tries):
            try:
                return self.call(req, account)
            except TgError as e:
                m = re.match(r"FLOOD_WAIT_(\d+)", e.text)
                if m:
                    TG_STATS["flood"] += 1
                    if i < tries - 1:
                        time.sleep(min(int(m.group(1)) + 1, 60))
                        continue
                if e.text == "TIMEOUT":
                    TG_STATS["timeout"] += 1
                    timeouts += 1
                    if timeouts < 2 and i < tries - 1:
                        continue
                raise
    def put_entities(self, account, res):
        users = getattr(res, "users", None)
        chats = getattr(res, "chats", None)
        def _put():
            mc = MessagesController.getInstance(account)
            if users is not None:
                mc.putUsers(users, False)
            if chats is not None:
                mc.putChats(chats, False)
        ui(_put)
        try:
            MessagesStorage.getInstance(account).putUsersAndChats(users, chats, True, True)
        except Exception:
            pass
    def resolve_username(self, account, username):
        req = TLRPC.TL_contacts_resolveUsername()
        req.username = username
        res = self.call_retry(req, account)
        self.put_entities(account, res)
        chats = to_list(res.chats)
        return chats[0] if chats else None
    def get_chat(self, account, ch):
        if is_saved_ch(ch):
            return SAVED_PEER
        mc = MessagesController.getInstance(account)
        chat = None
        try:
            chat = mc.getChat(Long.valueOf(int(ch["id"])))
        except Exception:
            chat = None
        if chat is None:
            try:
                chat = MessagesStorage.getInstance(account).getChatSync(int(ch["id"]))
                if chat is not None:
                    ui(lambda: mc.putChat(chat, True))
            except Exception:
                chat = None
        if chat is None and ch.get("username"):
            chat = self.resolve_username(account, ch["username"])
        return chat
    @staticmethod
    def input_peer(chat):
        if chat == SAVED_PEER:
            return TLRPC.TL_inputPeerSelf()
        p = TLRPC.TL_inputPeerChannel()
        p.channel_id = chat.id
        p.access_hash = chat.access_hash
        return p
    @staticmethod
    def input_channel(chat):
        c = TLRPC.TL_inputChannel()
        c.channel_id = chat.id
        c.access_hash = chat.access_hash
        return c
    def search_music(self, account, peer, offset_id=0, min_id=0, limit=100):
        req = TLRPC.TL_messages_search()
        req.peer = peer
        req.q = ""
        req.filter = TLRPC.TL_inputMessagesFilterMusic()
        req.min_date = 0
        req.max_date = 0
        req.offset_id = int(offset_id)
        req.add_offset = 0
        req.limit = int(limit)
        req.max_id = 0
        req.min_id = int(min_id)
        req.hash = 0
        res = self.call_retry(req, account)
        self.put_entities(account, res)
        return to_list(res.messages), getattr(res, "count", 0)
    def saved_music(self, account, state=None, limit=100):
        cls = getattr(TLRPC, "TL_getSavedMusic", None)
        if cls is None:
            raise TgError("музыка профиля не поддерживается")
        docs = []
        seen = set()
        total = None
        for _ in range(50):
            req = cls()
            req.id = TLRPC.TL_inputUserSelf()
            req.offset = len(docs)
            req.limit = limit
            req.hash = 0
            res = self.call_retry(req, account)
            got = list(to_list(getattr(res, "documents", None) or []))
            if total is None or getattr(res, "count", None) is not None:
                total = int(getattr(res, "count", 0) or 0)
            if state is not None:
                state["total"] = total
                state["pages"] = state.get("pages", 0) + 1
            fresh = 0
            for doc in got:
                if doc is None or int(doc.id) in seen:
                    continue
                seen.add(int(doc.id))
                docs.append(doc)
                fresh += 1
            if not got or not fresh or len(docs) >= total:
                break
        return docs
    def refetch_message(self, account, mo):
        did = int(mo.getDialogId())
        if did >= 0:
            req = TLRPC.TL_messages_getMessages()
        else:
            req = TLRPC.TL_channels_getMessages()
            req.channel = MessagesController.getInstance(account).getInputChannel(-did)
        req.id.add(Integer(int(mo.getId())))
        res = self.call(req, account, timeout=10.0)
        self.put_entities(account, res)
        msgs = to_list(getattr(res, "messages", None))
        return msgs[0] if msgs else None
    def save_music(self, account, mo, save):
        doc = mo.getDocument()
        refetched = False
        while True:
            req = TLRPC.TL_account_saveMusic()
            req.unsave = not save
            req.id = TLRPC.TL_inputDocument()
            req.id.id = doc.id
            req.id.access_hash = doc.access_hash
            ref = doc.file_reference
            req.id.file_reference = ref if ref is not None else b""
            try:
                self.call(req, account)
                return doc
            except TgError as e:
                if refetched or not e.text.startswith("FILE_REFERENCE_") or int(mo.getId()) <= 0:
                    raise
                refetched = True
                msg = self.refetch_message(account, mo)
                media = getattr(msg, "media", None) if msg is not None else None
                fresh = getattr(media, "document", None) if media is not None else None
                if fresh is None:
                    raise
                doc = fresh
    def get_messages(self, account, chat, mids):
        req = TLRPC.TL_channels_getMessages()
        req.channel = self.input_channel(chat)
        for mid in mids[:100]:
            req.id.add(Integer(int(mid)))
        res = self.call(req, account, timeout=8.0)
        self.put_entities(account, res)
        return to_list(res.messages)
class TaskRunner:
    def __init__(self, name):
        self.name = name
        self.q = queue.Queue()
        self.pending = set()
        self.lock = threading.Lock()
        self.stop_ev = threading.Event()
        self.thread = None
    def start(self):
        self.stop_ev.clear()
        self.thread = threading.Thread(target=self._loop, name="MyWave-" + self.name, daemon=True)
        self.thread.start()
    def stop(self):
        self.stop_ev.set()
    def submit(self, name, fn):
        with self.lock:
            if name in self.pending:
                return False
            self.pending.add(name)
        self.q.put((name, fn))
        return True
    def busy(self, name):
        with self.lock:
            return name in self.pending
    def _loop(self):
        while not self.stop_ev.is_set():
            try:
                name, fn = self.q.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                fn()
            except Exception:
                wlog_exc("task " + name)
            finally:
                with self.lock:
                    self.pending.discard(name)
_CLASS_CACHE = {}
_FIELD_CACHE = {}
def java_class(name):
    if name in _CLASS_CACHE:
        return _CLASS_CACHE[name]
    found = None
    try:
        c = find_class(name)
    except Exception:
        c = None
    if c is not None:
        try:
            if c.getName() == name:
                found = c
        except Exception:
            pass
        if found is None:
            try:
                k = c.getClass()
                if k.getName() == name:
                    found = k
            except Exception:
                pass
    if found is None:
        try:
            from java.lang import Class
            found = Class.forName(name, False, ApplicationLoader.applicationContext.getClassLoader())
        except Exception:
            found = None
    _CLASS_CACHE[name] = found
    return found
def _field(cls_name, field):
    key = cls_name + "#" + field
    f = _FIELD_CACHE.get(key)
    if f is None:
        cls = java_class(cls_name)
        f = cls.getDeclaredField(field)
        f.setAccessible(True)
        _FIELD_CACHE[key] = f
    return f
MC_CLASS = "org.telegram.messenger.MediaController"
def mc_get(name):
    return _field(MC_CLASS, name).get(MediaController.getInstance())
def mc_set_int(name, value):
    _field(MC_CLASS, name).setInt(MediaController.getInstance(), int(value))
def mc_set_bool(name, value):
    _field(MC_CLASS, name).setBoolean(MediaController.getInstance(), bool(value))
def icon_id(name):
    try:
        ctx = ApplicationLoader.applicationContext
        return ctx.getResources().getIdentifier(name, "drawable", ctx.getPackageName())
    except Exception:
        return 0
def _player_actions():
    try:
        from com.exteragram.messenger.player import PlayerActions
        return PlayerActions
    except Exception:
        return None
def _mo_acc(mo):
    try:
        return int(mo.currentAccount)
    except Exception:
        return UserConfig.selectedAccount
def _saved_ids(acc):
    return MessagesController.getInstance(acc).getSavedMusicIds()
def profile_doc(mo):
    try:
        doc = mo.getDocument() if mo is not None else None
        if doc is None or int(mo.eventId) != 0 or int(mo.getId()) <= -2000000000:
            return None
        acc = _mo_acc(mo)
        pa = _player_actions()
        if pa is not None:
            if pa.isNoForwards(acc, mo):
                return None
        else:
            own = mo.messageOwner
            if MessagesController.getInstance(acc).isPeerNoForwards(mo.getDialogId()) or (own is not None and own.noforwards):
                return None
        return doc
    except Exception:
        return None
def in_profile(mo):
    try:
        doc = mo.getDocument() if mo is not None else None
        return doc is not None and bool(_saved_ids(_mo_acc(mo)).ids.contains(Long(int(doc.id))))
    except Exception:
        return False
def profile_loading(acc):
    try:
        return bool(_saved_ids(acc).loading)
    except Exception:
        return False
def mark_in_profile(acc, doc, save):
    did = int(doc.id)
    _saved_ids(acc).update(did, bool(save))
    try:
        uid = UserConfig.getInstance(acc).getClientUserId()
        info = MessagesController.getInstance(acc).getUserFull(uid)
        if info is None:
            return
        if save:
            info.flags2 |= 1 << 21
            info.saved_music = doc
        elif info.saved_music is not None and int(info.saved_music.id) == did:
            info.flags2 &= ~(1 << 21)
            info.saved_music = None
        MessagesStorage.getInstance(acc).updateUserInfo(info, True)
        NotificationCenter.getInstance(acc).postNotificationName(NotificationCenter.profileMusicUpdated, Long(int(uid)))
    except Exception:
        wlog_exc("profile music mark")


__all__ = [
    'TgError',
    'extract_meta',
    'SAVED_PEER',
    'saved_cid',
    'is_saved_ch',
    'PROFILE_KIND',
    'profile_cid',
    'is_profile_ch',
    'profile_msg',
    'self_user_id',
    'mo_key',
    'mo_meta',
    'TG_STATS',
    'TgApi',
    'TaskRunner',
    '_CLASS_CACHE',
    '_FIELD_CACHE',
    'java_class',
    '_field',
    'MC_CLASS',
    'mc_get',
    'mc_set_int',
    'mc_set_bool',
    'icon_id',
    'profile_doc',
    'in_profile',
    'profile_loading',
    'mark_in_profile',
    '_mo_acc',
]
