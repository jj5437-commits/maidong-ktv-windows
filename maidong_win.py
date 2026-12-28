#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""麦动KTV Windows版（同云端曲库）。

基于安卓开源版 ktv668899/maidong-ktv（作者：杨家三郎）协议复刻的 Windows 衍生版。
个人非商用，免费开源，许可全文见 LICENSE.txt / 关于页。
v1.1：去掉手机遥控、窗口自适应+全屏、播放稳定性调优、歌手列表、已点持久化续播、界面模仿 APK。
"""
import json
import os
import re
import shutil
import sys
import threading
import time

# ── PyInstaller 冻结时让 mpv 可被找到（必须在 import mpv 前） ──
# Windows：mpv-2.dll 在 _MEIPASS 根目录，加进 PATH / DLL 目录。
# macOS：libmpv.2.dylib 由 --add-binary 打进包内（.app 的 Contents/MacOS
# 或 Contents/Frameworks），python-mpv 靠 ctypes.util.find_library 找它，
# 需先把所在目录写进 DYLD_LIBRARY_PATH 并预加载一次；开发态（未冻结）
# 则用 brew 的 /opt/homebrew/opt/mpv/lib。找不到也不在这里报错，
# 留给 Player 初始化时报（带平台指引）。
_IS_DARWIN = sys.platform == "darwin"
# macOS 版独立编号：从 v1.0 起（功能与 Windows 版对齐，版本号不跟 Windows 走）。
# v1.1：新增本地曲库（本地 MV 文件夹）。v1.2：与 Windows v1.5.6 同步公告修复。
# v1.3：与 Windows v1.5.8 同步（历史记录/曲库断点续传/源池快速轮转/
# 扫码点歌/全屏顶部滚动字幕）+ Mac 版自动更新。
MAC_VERSION = "1.3"


def _preload_libmpv(base):
    import ctypes

    _cands = [os.path.join(base, "libmpv.2.dylib")]
    if _IS_DARWIN:
        _cands += [
            os.path.join(base, "Contents", "Frameworks", "libmpv.2.dylib"),
            os.path.join(base, "Contents", "Resources", "libmpv.2.dylib"),
            "/opt/homebrew/opt/mpv/lib/libmpv.2.dylib",
            "/opt/homebrew/lib/libmpv.2.dylib",
            "/usr/local/opt/mpv/lib/libmpv.2.dylib",
        ]
    for _p in _cands:
        if os.path.exists(_p):
            _d = os.path.dirname(_p)
            _old = os.environ.get("DYLD_LIBRARY_PATH", "")
            if _d not in _old.split(os.pathsep):
                os.environ["DYLD_LIBRARY_PATH"] = _d + (os.pathsep + _old if _old else "")
            try:
                ctypes.CDLL(_p, mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass
            return _p
    return None


if getattr(sys, "frozen", False):
    _BASE = sys._MEIPASS  # noqa: SLF001
    os.environ["PATH"] = _BASE + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(_BASE)
        except OSError:
            pass
    if _IS_DARWIN:
        _preload_libmpv(_BASE)
else:
    _BASE = os.path.dirname(os.path.abspath(__file__))
    if _IS_DARWIN:
        _preload_libmpv(_BASE)

sys.path.insert(0, _BASE)

import maidong_core as core

APP_TITLE = "麦动KTV macOS版" if _IS_DARWIN else "麦动KTV Windows版"
VERSION = MAC_VERSION if _IS_DARWIN else core.APP_VERSION


def data_dir():
    if _IS_DARWIN:
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "MaidongKTVWin")
    os.makedirs(d, exist_ok=True)
    os.makedirs(os.path.join(d, "logs"), exist_ok=True)
    return d


DATA_DIR = data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
LOG_PATH = os.path.join(DATA_DIR, "logs", "maidong.log")

_log_lock = threading.Lock()


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    with _log_lock:
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
    try:
        print(line, flush=True)
    except Exception:
        pass


def load_config():
    # macOS 默认缓存目录：~/Movies/MaidongKTV（Windows：数据目录下 cloud-song）
    _default_cache = (
        os.path.join(os.path.expanduser("~"), "Movies", "MaidongKTV")
        if _IS_DARWIN
        else os.path.join(DATA_DIR, "cloud-song")
    )
    cfg = {
        "cache_dir": _default_cache,
        "resolution": "720",
        "channel_mode": "自动",  # 自动/左伴右原/右伴左原/立体声
        "music_volume": 85,
        "vocal_original": True,
        "window_geometry": "",   # 上次窗口大小/位置（saveGeometry 的 base64）
        # v1.5.5：界面皮肤（深色金/浅色/护眼绿/深蓝）与闲置自动随机播放开关
        "skin": "深色金",
        "auto_random": True,
        # 本地歌曲目录（mac v1.1 / Windows v1.5.7：设置里填自己的 MV 文件夹）
        "local_dir": "",
        # v1.5.7：启动时自动检查软件更新（GitHub Releases，仅 Windows 版）
        "auto_update_check": True,
        # v1.5.8：扫码点歌（局域网 HTTP 服务，手机扫码搜歌/点歌）。
        # v1.1 曾按用户要求去掉手机遥控，v1.5.8 应网友要求加回；
        # 默认开（只绑局域网地址），设置里可关。
        "remote_enabled": True,
    }
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    # 清掉已废弃的旧配置键（remote_enabled 是 v1.5.8 扫码点歌开关，保留）
    for k in ("remote_port", "mic_volume"):
        cfg.pop(k, None)
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def license_text():
    for p in (os.path.join(_BASE, "LICENSE.txt"), os.path.join(_BASE, "LICENSE")):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            continue
    return "（许可证文件缺失）"


# ─────────────────────── 皮肤（v1.5.5） ───────────────────────
# 只改颜色/样式，不动布局与功能。深色金 = v1.3 以来的默认深色 KTV 风。
# 样式表用 @TOKEN@ 占位替换（不用 str.format，避免 QSS 的 {} 冲突）。
SKINS = {
    "深色金": {
        "BG": "#0f1117", "PANEL": "#1b1e2b", "SIDE": "#151824", "BORDER": "#2c3049",
        "ACCENT": "#e6b800", "ACCENT_TEXT": "#ffd94d", "TEXT": "#eef0f6", "MUTED": "#9aa1b8",
        "BTN": "#252a3f", "BTN_HOVER": "#323a58", "BTN_BORDER": "#3d4364", "BTN_DISABLED": "#1a1d29",
        "INPUT": "#171a26", "TABLE": "#141724", "TABLE_ALT": "#1a1e2e", "HEAD_BG": "#20243a",
        "PANE": "#12141f", "TAB": "#1c2033", "TAB_TEXT": "#c9cede", "TAB_HOVER": "#262c47",
        "SEL_BG": "#e6b800", "SEL_TEXT": "#14161c", "STATUS_BG": "#151824", "SPLITTER": "#23273e",
    },
    "浅色": {
        "BG": "#eef0f2", "PANEL": "#ffffff", "SIDE": "#f7f8fa", "BORDER": "#d3d7de",
        "ACCENT": "#c8a415", "ACCENT_TEXT": "#8a6d00", "TEXT": "#1c1e24", "MUTED": "#6b7280",
        "BTN": "#e9ebef", "BTN_HOVER": "#dde1e7", "BTN_BORDER": "#c9ced6", "BTN_DISABLED": "#e2e4e8",
        "INPUT": "#ffffff", "TABLE": "#ffffff", "TABLE_ALT": "#f3f4f6", "HEAD_BG": "#e8ebf0",
        "PANE": "#e9ebee", "TAB": "#e4e7ec", "TAB_TEXT": "#4b5563", "TAB_HOVER": "#d5d9e0",
        "SEL_BG": "#e6b800", "SEL_TEXT": "#14161c", "STATUS_BG": "#e2e5ea", "SPLITTER": "#c9ced6",
    },
    "护眼绿": {
        "BG": "#dfe9dc", "PANEL": "#eef5ea", "SIDE": "#e6f0e1", "BORDER": "#b7cdb2",
        "ACCENT": "#2e7d32", "ACCENT_TEXT": "#1b5e20", "TEXT": "#1d2b1a", "MUTED": "#5d6f59",
        "BTN": "#d3e4cf", "BTN_HOVER": "#c2d8bc", "BTN_BORDER": "#a9c4a2", "BTN_DISABLED": "#cfdcc9",
        "INPUT": "#f4f9f2", "TABLE": "#f2f8ef", "TABLE_ALT": "#e7f0e2", "HEAD_BG": "#d5e5cf",
        "PANE": "#e2ecdd", "TAB": "#dcead6", "TAB_TEXT": "#3c4f38", "TAB_HOVER": "#cfdfc8",
        "SEL_BG": "#2e7d32", "SEL_TEXT": "#ffffff", "STATUS_BG": "#d8e6d2", "SPLITTER": "#b7cdb2",
    },
    "深蓝": {
        "BG": "#0b1424", "PANEL": "#16233d", "SIDE": "#121e33", "BORDER": "#2a3c5e",
        "ACCENT": "#4da3ff", "ACCENT_TEXT": "#7db8ff", "TEXT": "#e8eefc", "MUTED": "#8ba0c4",
        "BTN": "#1c2c4a", "BTN_HOVER": "#27395c", "BTN_BORDER": "#35507e", "BTN_DISABLED": "#152238",
        "INPUT": "#101c30", "TABLE": "#111c30", "TABLE_ALT": "#16233d", "HEAD_BG": "#1b2c49",
        "PANE": "#0e1930", "TAB": "#18263f", "TAB_TEXT": "#b9c8e4", "TAB_HOVER": "#22345a",
        "SEL_BG": "#4da3ff", "SEL_TEXT": "#0b1424", "STATUS_BG": "#121e33", "SPLITTER": "#2a3c5e",
    },
}
SKIN_NAMES = list(SKINS.keys())

_SKIN_QSS_TEMPLATE = (
    "QMainWindow, QWidget { background:@BG@; color:@TEXT@; }"
    "QLabel { color:@TEXT@; background:transparent; }"
    "QFrame#headerBar { background:@PANEL@; border:1px solid @BORDER@; border-radius:10px; }"
    "QFrame#sidePanel { background:@SIDE@; border:1px solid @BORDER@; border-radius:10px; }"
    "QPushButton { background:@BTN@; color:@TEXT@; border:1px solid @BTN_BORDER@;"
    " border-radius:9px; padding:6px 14px; font-size:15px; min-height:20px; }"
    "QPushButton:hover { background:@BTN_HOVER@; border-color:@ACCENT@; }"
    "QPushButton:pressed { background:@ACCENT@; color:@SEL_TEXT@; font-weight:bold; }"
    "QPushButton:disabled { background:@BTN_DISABLED@; color:@MUTED@; border-color:@BORDER@; }"
    "QLineEdit, QComboBox, QSpinBox { background:@INPUT@; color:@TEXT@;"
    " border:1px solid @BTN_BORDER@; border-radius:8px; padding:5px 10px; font-size:14px; }"
    "QLineEdit:focus, QComboBox:focus { border-color:@ACCENT@; }"
    "QTableWidget, QListWidget { background:@TABLE@; color:@TEXT@;"
    " border:1px solid @BORDER@; border-radius:8px; font-size:15px;"
    " alternate-background-color:@TABLE_ALT@; outline:none; }"
    "QTableWidget::item, QListWidget::item { padding:4px 10px; border:none; }"
    "QTableWidget::item:selected, QListWidget::item:selected { background:@SEL_BG@; color:@SEL_TEXT@; font-weight:bold; }"
    "QHeaderView::section { background:@HEAD_BG@; color:@ACCENT_TEXT@; border:none;"
    " border-bottom:2px solid @ACCENT@; padding:6px; font-size:14px; font-weight:bold; }"
    "QTabWidget::pane { border:1px solid @BORDER@; border-radius:8px; background:@PANE@; }"
    "QTabBar::tab { background:@TAB@; color:@TAB_TEXT@; padding:7px 20px; font-size:15px;"
    " border:1px solid @BORDER@; border-bottom:none;"
    " border-top-left-radius:9px; border-top-right-radius:9px; margin-right:4px; }"
    "QTabBar::tab:hover { background:@TAB_HOVER@; color:@TEXT@; }"
    "QTabBar::tab:selected { background:@ACCENT@; color:@SEL_TEXT@; font-weight:bold; }"
    "QSlider::groove:horizontal { height:8px; background:@BORDER@; border-radius:4px; }"
    "QSlider::sub-page:horizontal { background:@ACCENT@; border-radius:4px; }"
    "QSlider::handle:horizontal { width:18px; height:18px; background:@ACCENT_TEXT@;"
    " border:2px solid @SEL_TEXT@; border-radius:10px; margin:-6px 0; }"
    "QProgressBar { background:@INPUT@; border:1px solid @BTN_BORDER@; border-radius:6px;"
    " text-align:center; color:@ACCENT_TEXT@; font-size:13px; }"
    "QProgressBar::chunk { background:@ACCENT@; border-radius:5px; }"
    "QStatusBar { background:@STATUS_BG@; color:@ACCENT_TEXT@; font-size:14px; }"
    "QStatusBar::item { border:none; }"
    "QSplitter::handle { background:@SPLITTER@; }"
    "QSplitter::handle:horizontal { width:6px; }"
    "QSplitter::handle:vertical { height:6px; }"
    "QScrollBar:vertical { background:@INPUT@; width:12px; border:none; }"
    "QScrollBar::handle:vertical { background:@BTN_BORDER@; border-radius:6px; min-height:32px; }"
    "QScrollBar::handle:vertical:hover { background:@ACCENT@; }"
    "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }"
    "QRadioButton { font-size:15px; spacing:6px; }"
    "QTextEdit { background:@TABLE@; color:@TEXT@; border:1px solid @BORDER@; border-radius:8px; font-size:14px; }"
)


def skin_tokens(name):
    return SKINS.get(name) or SKINS["深色金"]


def skin_stylesheet(name):
    s = _SKIN_QSS_TEMPLATE
    for k, v in skin_tokens(name).items():
        s = s.replace("@" + k + "@", v)
    return s


# ─────────────────────── 控制器（状态+队列+持久化） ───────────────────────

from PySide6.QtCore import QObject, Signal

STATE_PATH = os.path.join(DATA_DIR, "state.json")

# v1.5.5：已点历史（闲置自动随机播放的歌单来源）。单独文件 played_history.json，
# 与 state.json 分开——state 是“当前队列+进度”，history 是“点过的所有歌”。
HISTORY_PATH = os.path.join(DATA_DIR, "played_history.json")
HISTORY_MAX = 200
# v1.5.5：闲置多久后自动随机播一首（秒）。无点歌、当前无歌、队列空、未在播时才触发。
IDLE_AUTOPLAY_SECONDS = 60


class Controller(QObject):
    queue_changed = Signal()
    state_changed = Signal()
    play_now = Signal(dict)                # 立即播放某首（已缓存路径在 dict['localPath']）
    download_progress = Signal(str, int)   # song_id, pct
    download_done = Signal(dict, str)      # song, local path
    download_failed = Signal(dict, str)    # song, message（大白话，状态栏显示）
    skip_failed = Signal(dict)             # 当前歌下载最终失败，请 GUI 线程切下一首（v1.5.6）
    catalog_progress = Signal(int, str)    # pct, detail
    catalog_done = Signal(bool, str)       # ok, message
    status_msg = Signal(str)
    local_changed = Signal()               # 本地扫描完成（mac v1.1 / Win v1.5.7）
    history_changed = Signal()             # v1.5.7：历史记录变化
    update_available = Signal(dict, bool)  # v1.5.7：发现新版 (info, 是否手动检查)
    update_status = Signal(str)            # v1.5.7：手动检查结果大白话
    update_progress = Signal(int)          # v1.5.7：更新下载进度 pct
    update_downloaded = Signal(str, dict)  # v1.5.7：新版已下载 (path, info)
    update_failed = Signal(str)            # v1.5.7：更新下载失败大白话
    update_installed = Signal(str, dict, bool)  # Mac v1.3：新版已安装 (app路径, info, 是否在/Applications)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.db = core.MuseDb(os.path.join(DATA_DIR, "muse.db"))
        self.local_lib = core.LocalLibrary(DATA_DIR, logger=log)
        self.catalog = core.CatalogSync(DATA_DIR, logger=log)
        self.resolver = core.SongUrlResolver(logger=log)
        self._lock = threading.Lock()
        self.queue = []            # 待播队列（不含当前）
        self.current = None        # 当前歌曲 dict
        self.playing = False
        self.position = 0.0        # 当前歌曲播放进度（秒），持久化续播用
        self._state_version = 0
        self._song_cache = {}      # id -> song（点歌缓存，上限 500）
        self._downloading = set()
        self._last_state_save = 0.0
        self.shutting_down = False   # 关窗时置位，阻止 end-file 误触发切歌写坏续播状态
        self.played_history = self._load_history()  # v1.5.5：已点历史（持久化）
        self._update_cancel = threading.Event()     # v1.5.7：更新下载取消开关
        self._update_downloading = False

    # ── 已点历史（v1.5.5：闲置自动随机播放的来源） ──
    def _load_history(self):
        # v1.5.7：旧格式（无 played_at 时间戳）兼容迁移——保留原条目，
        # 时间显示为「—」，新播放的歌带时间戳排在前面，不丢用户现有历史。
        try:
            with open(HISTORY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            out = []
            for s in data or []:
                if isinstance(s, dict) and s.get("id"):
                    s.setdefault("played_at", 0)
                    out.append(s)
            return out[:HISTORY_MAX]
        except (OSError, ValueError):
            return []

    def _save_history(self):
        try:
            tmp = HISTORY_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.played_history, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, HISTORY_PATH)
        except OSError as e:
            log(f"[history] save failed {type(e).__name__}: {e}")

    def record_played(self, song):
        """一首歌开始播放时记入历史（去重、最近的在前、上限 200 首、落盘）。

        v1.5.7：带 played_at 时间戳，历史页签按时间倒序展示；本地歌与
        云端歌都记（本地歌保留 localPath，历史里点歌可直接播原文件）。
        """
        if not song or not song.get("id"):
            return
        entry = dict(song)
        entry["played_at"] = int(time.time())
        with self._lock:
            self.played_history = [s for s in self.played_history if s.get("id") != song["id"]]
            self.played_history.insert(0, entry)
            self.played_history = self.played_history[:HISTORY_MAX]
        self._save_history()
        self.history_changed.emit()

    def clear_history(self):
        """清空历史记录（v1.5.7 历史页签）。"""
        with self._lock:
            self.played_history = []
        self._save_history()
        self.history_changed.emit()
        log("[history] cleared")

    def pick_random_history(self, exclude_id=None):
        """从已点历史里随机挑一首（尽量不重复刚播完的那首；历史为空返回 None）。"""
        import random

        pool = [s for s in self.played_history if s.get("id") != exclude_id]
        if not pool and self.played_history:
            pool = list(self.played_history)
        if not pool:
            return None
        return random.choice(pool)

    # ── 基础 ──
    def state_version(self):
        return self._state_version

    def _bump(self):
        self._state_version += 1

    # ── 状态持久化（v1.1：已点列表+当前歌曲+进度，变更即写盘） ──
    # v1.2：播放中节流写盘改后台线程 + 10 秒节流，避免主线程周期性 fsync；
    # force（切歌/暂停/关窗/队列变更）仍同步写，保证关键时刻落盘。
    _state_write_lock = threading.Lock()

    def save_state(self, force=False):
        now = time.time()
        if not force and now - self._last_state_save < 10.0:
            return
        self._last_state_save = now
        with self._lock:
            data = {
                "queue": list(self.queue),
                "current": self.current,
                "position": float(self.position or 0),
                "vocal_original": bool(self.cfg.get("vocal_original", True)),
            }
        if force:
            self._write_state_file(data)
        else:
            threading.Thread(target=self._write_state_file, args=(data,), daemon=True).start()

    def _write_state_file(self, data):
        with self._state_write_lock:
            try:
                tmp = STATE_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, STATE_PATH)
            except OSError as e:
                log(f"[state] save failed {type(e).__name__}: {e}")

    def load_state(self):
        """恢复上次状态。返回 (queue, current, position)。"""
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return [], None, 0.0
        queue = [s for s in (data.get("queue") or []) if isinstance(s, dict) and s.get("id")]
        current = data.get("current")
        if not (isinstance(current, dict) and current.get("id")):
            current = None
        try:
            position = float(data.get("position") or 0)
        except (TypeError, ValueError):
            position = 0.0
        return queue, current, position

    def restore_state(self):
        """把持久化状态装回控制器；有当前歌曲时返回 (song, position) 供续播。"""
        queue, current, position = self.load_state()
        with self._lock:
            self.queue = queue
            self.current = current
            self.position = position
            self._bump()
        self._cache_songs(queue)
        if current:
            self._cache_songs([current])
        self.queue_changed.emit()
        self.state_changed.emit()
        log(f"[state] restored queue={len(queue)} current={current.get('title') if current else None} pos={position:.1f}")
        return current, position

    def cache_path(self, song):
        # mac v1.1：本地歌的“缓存路径”就是它自己的文件路径（原文件直读）
        if (song.get("id") or "").startswith("local:"):
            return song.get("localPath") or ""
        return os.path.join(self.cfg["cache_dir"], song.get("filename") or "")

    def is_cached(self, song):
        # 本地歌：原文件在即视为可播；绝不能走下面公告清理（用户自己的
        # 文件大小恰好命中公告特征时会被误删）。
        if (song.get("id") or "").startswith("local:"):
            p = song.get("localPath") or ""
            return bool(p and os.path.isfile(p))
        p = self.cache_path(song)
        if not (song.get("filename") and os.path.isfile(p) and os.path.getsize(p) > 0):
            return False
        if os.path.getsize(p) == core.ANNOUNCE_FILE_SIZE:
            # 缓存里躺着公告污染文件（v1.5.6 前下载的）：删掉按未缓存处理，
            # 重新下载真歌。启动时已全目录清理一遍，这里兜底中途换缓存目录。
            log(f"[cache-clean] removing announcement cache file={os.path.basename(p)}")
            try:
                os.remove(p)
            except OSError:
                pass
            return False
        return True

    def song_json(self, song):
        if not song:
            return None
        lrc = os.path.splitext(self.cache_path(song))[0] + ".lrc"
        return {
            "id": song["id"],
            "title": song.get("title", ""),
            "singer": song.get("singer", ""),
            "category": song.get("language", ""),
            "language": song.get("language", ""),
            "remote": False,
            "favorite": False,
            "playCount": song.get("localHotScore") or song.get("hotScore") or 0,
            "hasOriginal": True,
            "hasAccompany": (song.get("accomp") or 0) > 0,
            "hasLyric": os.path.isfile(lrc),
        }

    def _cache_songs(self, songs):
        for s in songs:
            self._song_cache[s["id"]] = s
        while len(self._song_cache) > 500:
            self._song_cache.pop(next(iter(self._song_cache)))

    # ── 队列操作（GUI 线程调用） ──
    def _local_missing_msg(self, song):
        """本地歌文件已不在时的大白话提示；文件在/非本地歌返回 None。"""
        if (song.get("id") or "").startswith("local:"):
            path = song.get("localPath") or ""
            if not path or not os.path.isfile(path):
                return (f"本地文件已经不在了：《{song.get('title', '')}》，"
                        "请确认硬盘已接上，或在设置里重新扫描本地曲库")
        return None

    def add_to_queue(self, song):
        """返回 (ok, message)。重复点歌拒绝（与安卓版一致）。"""
        missing = self._local_missing_msg(song)
        if missing:
            return False, missing
        with self._lock:
            if self.current and self.current["id"] == song["id"]:
                return False, "歌曲正在播放"
            if any(s["id"] == song["id"] for s in self.queue):
                return False, "歌曲已在已点列表中"
            self.queue.append(song)
            self._bump()
            need_start = self.current is None
        self.queue_changed.emit()
        self.save_state(force=True)
        if need_start:
            self.play_next()
        return True, "点歌成功"

    def play_next(self):
        if self.shutting_down:
            return
        with self._lock:
            if not self.queue:
                self.current = None
                self.position = 0.0
                self._bump()
                self.state_changed.emit()
                return
            nxt = self.queue.pop(0)
            self.current = nxt
            self.position = 0.0
            self._bump()
        self.queue_changed.emit()
        self.save_state(force=True)
        self.state_changed.emit()
        self.ensure_and_play(nxt)

    def play_immediately(self, song):
        missing = self._local_missing_msg(song)
        if missing:
            self.status_msg.emit(missing)
            return False
        with self._lock:
            self.queue = [s for s in self.queue if s["id"] != song["id"]]
            self.current = song
            self.position = 0.0
            self._bump()
        self.queue_changed.emit()
        self.save_state(force=True)
        self.state_changed.emit()
        self.ensure_and_play(song)
        return True

    def move_to_next(self, song_id):
        with self._lock:
            for i, s in enumerate(self.queue):
                if s["id"] == song_id:
                    self.queue.insert(0, self.queue.pop(i))
                    self._bump()
                    break
        self.queue_changed.emit()
        self.save_state(force=True)

    def remove_from_queue(self, song_id):
        with self._lock:
            self.queue = [s for s in self.queue if s["id"] != song_id]
            self._bump()
        self.queue_changed.emit()
        self.save_state(force=True)

    def clear_queue(self):
        with self._lock:
            self.queue = []
            self._bump()
        self.queue_changed.emit()
        self.save_state(force=True)

    # ── 下载后播放（下载完成才交给播放器） ──
    def ensure_and_play(self, song):
        # mac v1.1：本地歌不走下载，直接播原文件；外接盘没接上时只报状态不崩
        if (song.get("id") or "").startswith("local:"):
            path = song.get("localPath") or ""
            if not path or not os.path.isfile(path):
                msg = self._local_missing_msg(song) or "本地文件已经不在了"
                self.status_msg.emit(msg)
                with self._lock:
                    still_current = bool(self.current and self.current["id"] == song["id"])
                if still_current:
                    # 当前歌文件没了：大白话提示后自动切下一首，不卡死
                    self.download_failed.emit(song, msg)
                    self.skip_failed.emit(song)
                return
            self.play_now.emit({**song, "localPath": path})
            return
        if self.is_cached(song):
            path = self.cache_path(song)
            if core.is_encrypted_ts(path):
                # 旧缓存是加密 TS（v1.5 前下载未解密），后台解密后再播，避免卡界面
                self.status_msg.emit(f"正在解密：{song.get('title', '')}")
                threading.Thread(target=self._decrypt_and_play, args=(song,), daemon=True).start()
                return
            self.play_now.emit({**song, "localPath": path})
            self._predownload_next()
            return
        self.status_msg.emit(f"正在下载：{song.get('title', '')}")
        threading.Thread(target=self._download_worker, args=(song, True), daemon=True).start()

    def _decrypt_and_play(self, song):
        path = self.cache_path(song)
        ok = core.ensure_decrypted(path, logger=log)
        if not ok:
            self.download_failed.emit(song, "歌曲解密失败，请删除缓存后重试")
            return
        with self._lock:
            still_current = self.current and self.current["id"] == song["id"]
        if still_current:
            self.play_now.emit({**song, "localPath": path})
            self._predownload_next()

    def _predownload_next(self):
        with self._lock:
            nxt = self.queue[0] if self.queue else None
        # mac v1.1：本地歌不用预下载（原文件就在磁盘上）
        if nxt and (nxt.get("id") or "").startswith("local:"):
            return
        if nxt and not self.is_cached(nxt) and nxt["id"] not in self._downloading:
            threading.Thread(target=self._download_worker, args=(nxt, False), daemon=True).start()

    def _download_worker(self, song, play_after):
        sid = song["id"]
        if sid in self._downloading:
            return
        self._downloading.add(sid)
        try:
            if self.is_cached(song):
                core.ensure_decrypted(self.cache_path(song), logger=log)
                if play_after:
                    self.play_now.emit({**song, "localPath": self.cache_path(song)})
                return
            dest = self.cache_path(song)

            def prog(done, total):
                self.download_progress.emit(sid, int(done * 100 / total) if total else 0)

            # v1.5.6：下载超时/源站发公告等失败自动换源站重试，提示一律
            # 大白话，技术细节只进日志，不再弹 HTTPConnectionPool 原文。
            # v1.5.8：尝试次数按源池大小给（至少轮完整个源池一遍）；
            # 取址成功但文件 404/公告/403（源已死）时该源沉底、立即换源，
            # 且不消耗尝试次数——死源不吃活源的机会。总轮次另设上限防死循环。
            last_exc = None
            max_attempts = max(3, len(self.resolver.hosts))
            max_rounds = max_attempts + len(self.resolver.hosts) + 2
            attempt = 0
            rounds = 0
            while attempt < max_attempts and rounds < max_rounds:
                rounds += 1
                try:
                    url = self.resolver.resolve(song.get("musicno", ""), self.cfg.get("resolution", "720"))
                    core.download_song(url, dest, on_progress=prog, logger=log)
                    last_exc = None
                    break
                except Exception as e:
                    last_exc = e
                    dead = core.is_source_dead_error(e)
                    if not dead:
                        # 整池取址失败（ResolveError）已轮完所有源，
                        # 重试收益低、耗时长，计 3 次尝试，至多整池重试两轮
                        attempt += 3 if isinstance(e, core.ResolveError) else 1
                    log(f"[download] round {rounds} attempt {attempt}/{max_attempts} "
                        f"{'source-dead, free retry' if dead else 'failed'} "
                        f"song={song.get('title')} {type(e).__name__}: {e}")
                    # 把刚失败的源沉底，下一次取址优先试别的源
                    self.resolver.demote(self.resolver.last_host)
                    if attempt < max_attempts and rounds < max_rounds:
                        self.status_msg.emit(
                            f"这首歌下载超时，已自动换个源站重试：《{song.get('title', '')}》")
            if last_exc is not None:
                with self._lock:
                    still_current = bool(self.current and self.current["id"] == sid)
                    has_next = bool(self.queue)
                if play_after and still_current:
                    msg = ("这首歌暂时下载不了，已跳到下一首" if has_next
                           else "这首歌暂时下载不了，请换一首歌试试")
                    self.download_failed.emit(song, msg)
                    self.skip_failed.emit(song)
                else:
                    self.download_failed.emit(song, "这首歌暂时下载不了，稍后再点一次试试")
                return
            self.download_done.emit(song, dest)
            if play_after:
                with self._lock:
                    still_current = self.current and self.current["id"] == sid
                if still_current:
                    self.play_now.emit({**song, "localPath": dest})
                    self._predownload_next()
        finally:
            self._downloading.discard(sid)

    # ── 曲库同步 ──
    def start_catalog_download(self):
        threading.Thread(target=self._catalog_worker, daemon=True).start()

    def _catalog_worker(self):
        try:
            def prog(pct, detail):
                self.catalog_progress.emit(pct, detail or "")

            _path, version = self.catalog.download_and_install(on_progress=prog)
            # v1.5.4：新库装好就地建查询索引（一次，失败也不影响使用）
            try:
                prog(97, "正在建立查询索引")
            except Exception:
                pass
            self.db.ensure_perf_indexes()
            self.db.close()
            self.db.open()
            self.catalog_done.emit(True, f"曲库已更新（版本 {version}，共 {self.db.song_count()} 首）")
        except core.CatalogDownloadError as e:
            log(f"[catalog] download failed (plain): {e}")
            self.catalog_done.emit(False, str(e))
        except Exception as e:
            log(f"[catalog] download failed {type(e).__name__}: {e}")
            self.catalog_done.emit(
                False,
                "曲库下载失败：网络或服务器暂时不可用，已下载的进度已保存，"
                "请检查网络后点「检查曲库更新」，会接着上次的进度继续下载")

    # ── 本地曲库扫描（mac v1.1 / Win v1.5.7：后台线程，不卡界面） ──
    def start_local_scan(self, quiet_if_unset=False):
        def _work():
            d = (self.cfg.get("local_dir") or "").strip()
            if not d:
                if not quiet_if_unset:
                    self.status_msg.emit("未设置本地歌曲目录，请先在「设置」里填本地 MV 文件夹")
                return
            if not os.path.isdir(d):
                self.status_msg.emit(f"本地歌曲目录不存在：{d}，请确认硬盘已接上")
                return
            try:
                # Mac 老用户本地库以周杰伦 MV 为主，无歌手名前缀默认周杰伦
                # （保持既有行为）；Windows 新功能默认「未知歌手」不乱认。
                added, removed, total = self.local_lib.scan(
                    d, default_singer="周杰伦" if _IS_DARWIN else "未知歌手")
                self.status_msg.emit(f"本地曲库已更新：共 {total} 首（新增 {added}，移除 {removed}）")
            except Exception as e:
                log(f"[local] scan failed {type(e).__name__}: {e}")
                self.status_msg.emit(f"本地扫描失败：{e}")
                return
            self.local_changed.emit()

        threading.Thread(target=_work, daemon=True).start()

    def check_catalog_update_async(self):
        threading.Thread(target=self._catalog_check_worker, daemon=True).start()

    def _catalog_check_worker(self):
        if not self.catalog.is_sync_due():
            return
        meta = self.catalog.fetch_remote_meta()
        if not meta:
            return
        local = self.catalog.local_version()
        if local is None or str(meta["version"]) != str(local):
            log(f"[catalog] update available local={local} remote={meta['version']}")
            self._catalog_worker()
        else:
            # 已是最新，重置时效
            try:
                with open(self.catalog.stamp_path, "w", encoding="utf-8") as f:
                    f.write(str(int(time.time() * 1000)))
            except OSError:
                pass

    # ── 软件自动更新（v1.5.7 Windows / Mac v1.3） ──
    def check_update_async(self, manual=False):
        """后台查 GitHub 新版。自动检查连不上静默；手动检查给大白话结果。"""
        threading.Thread(target=self._update_check_worker, args=(manual,),
                         daemon=True).start()

    def _update_check_worker(self, manual):
        if _IS_DARWIN:
            status, info = core.check_mac_update(MAC_VERSION, logger=log)
        else:
            status, info = core.check_windows_update(core.APP_VERSION, logger=log)
        if status == "update":
            self.update_available.emit(info, manual)
        elif manual:
            self.update_status.emit(
                f"已是最新版（v{VERSION}）" if status == "latest"
                else str(info))
        # 自动检查失败/已是最新：静默，不打扰唱歌

    def start_update_download(self, info, dest_dir):
        if self._update_downloading:
            return
        self._update_downloading = True
        self._update_cancel.clear()
        threading.Thread(target=self._update_download_worker,
                         args=(info, dest_dir), daemon=True).start()

    def cancel_update_download(self):
        self._update_cancel.set()

    def _update_download_worker(self, info, dest_dir):
        try:
            path = core.download_update(
                info, dest_dir,
                on_progress=lambda pct: self.update_progress.emit(pct),
                cancel_event=self._update_cancel, logger=log)
            self.update_downloaded.emit(path, info)
        except core.UpdateDownloadError as e:
            self.update_failed.emit(str(e))
        except Exception as e:
            log(f"[update] download worker failed {type(e).__name__}: {e}")
            self.update_failed.emit(
                "新版下载失败，请检查网络后重试，也可以到发布页手动下载")
        finally:
            self._update_downloading = False

    def install_mac_update_async(self, zip_path, info):
        """Mac 版：后台解压安装新版 .app（去隔离属性，装 /Applications）。"""
        threading.Thread(target=self._mac_install_worker,
                         args=(zip_path, info), daemon=True).start()

    def _mac_install_worker(self, zip_path, info):
        try:
            app_path, to_apps = core.install_mac_update(zip_path, logger=log)
            # 装好后删掉下载的 zip，不留垃圾
            try:
                os.remove(zip_path)
            except OSError:
                pass
            self.update_installed.emit(app_path, info, to_apps)
        except core.UpdateDownloadError as e:
            self.update_failed.emit(str(e))
        except Exception as e:
            log(f"[update] mac install failed {type(e).__name__}: {e}")
            self.update_failed.emit(
                "新版安装失败，请到发布页手动下载安装")


# ─────────────────────── 歌词（sidecar .lrc） ───────────────────────

_LRC_RE = re.compile(r"\[(\d+):(\d+)(?:[.:](\d+))?\]")


def parse_lrc(path):
    lines = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                stamps = _LRC_RE.findall(raw)
                text = _LRC_RE.sub("", raw).strip()
                for m, s, frac in stamps:
                    ms = int(m) * 60000 + int(s) * 1000
                    if frac:
                        ms += int((frac + "000")[:3])
                    lines.append((ms, text))
    except OSError:
        return []
    lines.sort(key=lambda x: x[0])
    return lines


# ─────────────────────── mpv 播放器 ───────────────────────

PAN_LEFT = "pan=[stereo|c0=c0|c1=c0]"    # 左声道 → 双声道
PAN_RIGHT = "pan=[stereo|c0=c1|c1=c1]"   # 右声道 → 双声道


class Player:
    """python-mpv 封装：双音轨切换 / 声道 pan 切换（逻辑与安卓版 applyPlaybackMode 一致）。"""

    def __init__(self, widget, controller, on_end_file, on_file_loaded):
        import mpv  # 延迟导入：--selftest 与 GUI 共用，但 DLL 路径已在模块头处理

        self.controller = controller
        self.on_end_file = on_end_file
        self.on_file_loaded = on_file_loaded
        # v1.3 播放稳定性定版（serpro 全屏四组参数各 90s 实测，数据见
        # BUILD_STATUS.md）：四组丢帧均为 0，差异在呈现层——d3d11va 零拷贝在
        # AMD 核显上有互操作花屏风险、OpenGL 呈现路径弱；720×480 H.264 软解
        # 成本极低（CPU ~9%），故定版 hwdec=no + vo=gpu(gpu-api=d3d11) +
        # framedrop=vo（默认，晚帧在 VO 丢弃，吸收源 TS 不规则时间戳）。
        # 创建失败时逐级回退，保证任何机器都能起播。
        # v1.4：收集 mpv 解码/解复用错误计数写入 [stats]，供花屏问题留证
        # （源 TS 损坏时会出现 mpegts Packet corrupt / 解码错误，计数随之增长）。
        self._mpv_err_count = 0

        def _mpv_log(lvl, comp, msg):
            try:
                low = str(msg).lower()
                if str(lvl) in ("fatal", "error") or "corrupt" in low or "error while decoding" in low or "conceal" in low:
                    self._mpv_err_count += 1
            except Exception:
                pass

        # mac v1.1 冒烟用：SSH 会话拿不到 Screen 时 vo=gpu 会卡在
        # DisplayLink 上（mpv 报 no Screen or DisplayLink available，
        # time-pos 停在 0、同步调用全堵住；vo=null 下同一文件正常播，
        # 官方 .ts 也一样卡——与文件无关，是环境）。测逻辑时可设
        # MAIDONG_MPV_VO=null；默认 gpu，正常使用不受影响。
        _vo = os.environ.get("MAIDONG_MPV_VO", "gpu")
        _base_opts = dict(
            wid=str(int(widget.winId())),
            vo=_vo,
            cache="yes",
            demuxer_max_bytes="256MiB",
            demuxer_max_back_bytes="64MiB",
            audio_buffer=1.0,
            hr_seek="yes",
            framedrop="vo",
            input_default_bindings=False,
            input_vo_keyboard=False,
            osc=False,
            keep_open=False,
            log_handler=_mpv_log,
        )
        # macOS 没有 d3d11：gpu-api 走默认（auto），只分软解/自动拷贝两档。
        if _IS_DARWIN:
            _attempts = [
                {"hwdec": "no"},
                {"hwdec": "auto-copy-safe"},
            ]
        else:
            _attempts = [
                {"hwdec": "no", "gpu_api": "d3d11"},
                {"hwdec": "no"},
                {"hwdec": "auto-copy-safe"},
            ]
        self.mpv = None
        _last_err = None
        for _extra in _attempts:
            try:
                self.mpv = mpv.MPV(**{**_base_opts, **_extra})
                log(f"[player] mpv created opts={{'vo': '{_vo}', **_extra}}")
                break
            except Exception as e:  # noqa: BLE001
                _last_err = e
                log(f"[player] mpv create failed opts={_extra}: {type(e).__name__}: {e}")
        if self.mpv is None:
            raise RuntimeError(f"mpv 创建失败：{_last_err}")
        self.mpv.volume_max = 100
        # macOS 属性观察者缓存（mac v1.0）：vo=gpu 的 Cocoa 输出在（重）建
        # 视频链时核心线程等主线程（mp_rendezvous），此时主线程再调同步的
        # mpv_get_property 会死锁（_on_tick 每 250ms 读 time-pos，2026-12-07
        # 冒烟实测卡死于此，sample 见 vo_create → mp_rendezvous）。
        # 故 macOS 上高频属性改走异步观察者缓存，UI 只读缓存；写操作改走
        # 异步 mpv.command。Windows 保持原样（d3d11 路径无此问题）。
        self._obs_cache = {}
        # macOS：所有 mpv 调用走专用线程（mac v1.0 续）：vo=gpu 的 Cocoa
        # 输出在创建/重配置视频链时，VO 线程 dispatch_sync 等主线程跑
        # runloop（mac_vk_init / mac_vk_reconfig → MacCommon），核心线程
        # 在 vo_create/vo_reconfig 等 VO 线程；此时主线程再调任何 mpv API
        # （连异步 command 也会在 dispatch lock 上等）就永久死锁。实测冒
        # 烟两次卡死于此（一次 VO 创建、一次重配置）。修法：主线程只读观察
        # 者缓存，所有 mpv 调用发往专用线程执行；工作线程阻塞无害，主线程
        # 保持空闲跑 runloop，死锁链就断了。Windows 直接执行（d3d11 无此问题）。
        self._cmd_queue = None
        if _IS_DARWIN:
            import queue as _queue

            self._cmd_queue = _queue.Queue()
            threading.Thread(target=self._cmd_loop, name="mpv-cmd", daemon=True).start()
            for _name in (
                "time-pos", "duration", "percent-pos", "pause", "path",
                "track-list", "frame-drop-count", "decoder-frame-drop-count",
                "vo-delayed-frame-count", "avsync", "audio-speed-correction",
                "hwdec-current",
            ):
                try:
                    self.mpv.observe_property(_name, self._on_obs_property)
                except Exception as e:  # noqa: BLE001
                    log(f"[player] observe {_name} failed {type(e).__name__}: {e}")
            # 种子值：注册后直接读一次填缓存（此时未加载文件、无 VO、无死锁
            # 风险），避免 stats 等在首个变化通知到达前读到 -1/空值。
            for _name in (
                "time-pos", "duration", "percent-pos", "pause", "path",
                "track-list", "frame-drop-count", "decoder-frame-drop-count",
                "vo-delayed-frame-count", "avsync", "audio-speed-correction",
                "hwdec-current",
            ):
                try:
                    _v = getattr(self.mpv, _name.replace("-", "_"), None)
                    if _v is not None:
                        self._obs_cache[_name] = _v
                except Exception:
                    pass
        self._expect_stop = False  # 主动 load/stop 触发的 end-file 不算自然播完

        @self.mpv.event_callback("end-file")
        def _end(event):
            if self._expect_stop:
                self._expect_stop = False
                return
            # v1.3 修复连播：python-mpv 的 reason 是 bytes 字符串（如 b'eof'），
            # 旧代码拿它和整数 (0,4) 比对恒不成立，自然播完永远不切歌。
            reason = None
            try:
                d = event.as_dict() if hasattr(event, "as_dict") else event
                if isinstance(d, dict):
                    reason = d.get("reason")
            except Exception:
                reason = None
            if isinstance(reason, bytes):
                reason = reason.decode("utf-8", "replace")
            if isinstance(reason, int):
                reason = {0: "eof", 2: "stop", 3: "quit", 4: "error"}.get(reason, str(reason))
            log(f"[player] end-file reason={reason!r}")
            if reason is None or reason in ("eof", "error"):
                on_end_file()

        @self.mpv.event_callback("file-loaded")
        def _loaded(event):
            self._expect_stop = False
            on_file_loaded()

    def _on_obs_property(self, name, value):
        # python-mpv 事件线程回调：只写普通属性（GIL 下赋值是原子的），
        # 绝不在此调 mpv 属性或 Qt。
        self._obs_cache[name] = value

    def _cmd_loop(self):
        # mac v1.1：命令带名字+起止日志——命令线程一旦卡住（如 seek 在 VO
        # 重配置期阻塞），日志里只剩 start 没有 end，能直接定位是哪条命令。
        while True:
            fn = self._cmd_queue.get()
            if fn is None:
                return
            _name = getattr(fn, "_mpv_name", "?")
            _t0 = time.time()
            log(f"[player] mpv cmd start {_name}")
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                log(f"[player] mpv cmd {_name} failed {type(e).__name__}: {e} elapsed={time.time()-_t0:.1f}s")
            else:
                _el = time.time() - _t0
                if _el > 1.0:
                    log(f"[player] mpv cmd {_name} slow elapsed={_el:.1f}s")
                else:
                    log(f"[player] mpv cmd end {_name} elapsed={_el:.2f}s")

    def _mpv_call(self, fn, name="?"):
        """macOS：mpv 调用发往专用线程（见上）；Windows 直接执行。"""
        if _IS_DARWIN:
            fn._mpv_name = name
            self._cmd_queue.put(fn)
        else:
            fn()

    # ── 基本控制 ──
    def load(self, path):
        # v1.3：仅当已有文件在播时，load 才会为旧文件发出 end-file(stop)，
        # 这时才需要吞掉它；无文件时置位会误吞新文件的自然播完（连播 bug）。
        if _IS_DARWIN:
            self._expect_stop = self._obs_cache.get("path") is not None
            self._mpv_call(lambda: self.mpv.play(path), "play")
        else:
            try:
                self._expect_stop = self.mpv.path is not None
            except Exception:
                self._expect_stop = False
            self.mpv.play(path)

    def set_video_widget(self, widget):
        """把视频画面切换到另一个窗口部件（v1.5.5：播放窗口分离/合回）。

        mpv 的 wid 选项运行时可改，改后 VO 重建、音频与播放位置不受影响；
        新窗口部件须已创建原生句柄（调用前先 show）。返回 True=切换成功。
        """
        try:
            wid = int(widget.winId())
        except Exception:
            return False
        try:
            if _IS_DARWIN:
                self._mpv_call(lambda: setattr(self.mpv, "wid", wid), "set wid")
            else:
                self.mpv.wid = wid
            log(f"[player] wid -> {wid}")
            return True
        except Exception as e:  # noqa: BLE001
            log(f"[player] wid switch failed {type(e).__name__}: {e}")
            return False

    def stop(self):
        self._expect_stop = True
        try:
            self._mpv_call(lambda: self.mpv.stop(), "stop")
        except Exception:
            pass

    def toggle_pause(self):
        if _IS_DARWIN:
            try:
                self._mpv_call(lambda: self.mpv.command("cycle", "pause"), "cycle pause")
            except Exception:
                pass
        else:
            self.mpv.pause = not self.mpv.pause

    def set_pause(self, paused):
        if _IS_DARWIN:
            try:
                self._mpv_call(lambda: self.mpv.command("set", "pause", "yes" if paused else "no"), "set pause")
            except Exception:
                pass
        else:
            self.mpv.pause = bool(paused)

    @property
    def paused(self):
        if _IS_DARWIN:
            return bool(self._obs_cache.get("pause", True))
        try:
            return bool(self.mpv.pause)
        except Exception:
            return True

    @property
    def playing(self):
        if _IS_DARWIN:
            return (not bool(self._obs_cache.get("pause", True))
                    and self._obs_cache.get("path") is not None)
        try:
            return not bool(self.mpv.pause) and self.mpv.path is not None
        except Exception:
            return False

    def seek(self, seconds):
        try:
            if _IS_DARWIN:
                self._mpv_call(lambda: self.mpv.command("seek", float(seconds), "absolute"), "seek")
            else:
                self.mpv.time_pos = float(seconds)
        except Exception:
            pass

    def replay(self):
        self.seek(0)
        self.set_pause(False)

    @property
    def time_pos(self):
        if _IS_DARWIN:
            try:
                return float(self._obs_cache.get("time-pos") or 0)
            except (TypeError, ValueError):
                return 0.0
        try:
            return float(self.mpv.time_pos or 0)
        except Exception:
            return 0.0

    @property
    def duration(self):
        if _IS_DARWIN:
            try:
                return float(self._obs_cache.get("duration") or 0)
            except (TypeError, ValueError):
                return 0.0
        try:
            return float(self.mpv.duration or 0)
        except Exception:
            return 0.0

    @property
    def percent_pos(self):
        """mpv 内部按 PTS 计算的播放百分比（0-100），与 seek 百分比同源。"""
        if _IS_DARWIN:
            v = self._obs_cache.get("percent-pos")
            try:
                return float(v) if v is not None else None
            except (TypeError, ValueError):
                return None
        try:
            v = self.mpv.percent_pos
            return float(v) if v is not None else None
        except Exception:
            return None

    def seek_percent(self, pct):
        # mac v1.1：之前这里绕过命令线程直接调 mpv（主线程调 API，正是
        # v1.0 死锁的根源），改走 _mpv_call。
        try:
            if _IS_DARWIN:
                self._mpv_call(lambda: self.mpv.command("seek", float(pct), "absolute-percent"), "seek-percent")
            else:
                self.mpv.command("seek", float(pct), "absolute-percent")
        except Exception:
            pass

    def set_volume(self, volume_0_100):
        try:
            if _IS_DARWIN:
                _v = max(0, min(100, int(volume_0_100)))
                self._mpv_call(lambda: self.mpv.command("set", "volume", _v), "set volume")
            else:
                self.mpv.volume = max(0, min(100, int(volume_0_100)))
        except Exception:
            pass

    def terminate(self):
        self._expect_stop = True
        try:
            self._mpv_call(lambda: self.mpv.terminate(), "terminate")
        except Exception:
            pass

    def stats(self):
        """播放稳定性指标（丢帧/A-V 偏差），供日志诊断。

        属性名经 serpro 探针实测（python-mpv 用下划线 getattr）：
        frame_drop_count / decoder_frame_drop_count / vo_delayed_frame_count /
        avsync / hwdec_current 可用；mistimed_frame_count 恒为 None、
        video_pts/delayed_frame_count 不存在（v1.1 误用，v1.2 已改）。
        """
        if _IS_DARWIN:
            # macOS：同步读属性会撞 VO 创建期的死锁，读观察者缓存。
            c = self._obs_cache

            def cprop(name, default=-1):
                v = c.get(name)
                return default if v is None else v

            avsync = cprop("avsync", None)
            asc = cprop("audio-speed-correction", None)
            return {
                "drops": cprop("frame-drop-count"),
                "dec_drops": cprop("decoder-frame-drop-count"),
                "delayed": cprop("vo-delayed-frame-count"),
                "avsync": float(avsync) if isinstance(avsync, (int, float)) else 0.0,
                "asc": float(asc) if isinstance(asc, (int, float)) else 1.0,
                "hwdec": cprop("hwdec-current", "?"),
                "mpv_err": self._mpv_err_count,
            }

        def prop(name, default=-1):
            try:
                v = getattr(self.mpv, name)
                return default if v is None else v
            except Exception:
                return default

        avsync = prop("avsync", None)
        asc = prop("audio_speed_correction", None)
        return {
            "drops": prop("frame_drop_count"),
            "dec_drops": prop("decoder_frame_drop_count"),
            "delayed": prop("vo_delayed_frame_count"),
            "avsync": float(avsync) if isinstance(avsync, (int, float)) else 0.0,
            "asc": float(asc) if isinstance(asc, (int, float)) else 1.0,
            "hwdec": prop("hwdec_current", "?"),
            "mpv_err": self._mpv_err_count,
        }

    # ── 原唱/伴唱 ──
    def apply_vocal(self, song):
        """按安卓版逻辑：双音轨优先切轨，单音轨按 accomp/手动声道模式切声道。"""
        # mac v1.1：本地 MV 只有单条音轨（实测伊斯坦堡(KTV版) 仅 1 条 mp3
        # 单声道），原唱/伴唱切换无效，强制立体声直通，避免声道模式误 pan。
        if (song or {}).get("id", "").startswith("local:"):
            try:
                if _IS_DARWIN:
                    self._mpv_call(lambda: self.mpv.command("set", "af", ""), "set af (local)")
                else:
                    self.mpv.af = ""
            except Exception:
                pass
            log("[player] local song: vocal switch N/A, stereo passthrough")
            return
        cfg = self.controller.cfg
        original = bool(cfg.get("vocal_original", True))
        mode = cfg.get("channel_mode", "自动")
        if _IS_DARWIN:
            tracks = list(self._obs_cache.get("track-list") or [])
        else:
            try:
                tracks = self.mpv.track_list or []
            except Exception:
                tracks = []
        audio_tracks = [t for t in tracks if t.get("type") == "audio"]

        if mode == "自动" and len(audio_tracks) >= 2:
            # 与安卓版 selectAudioTrack 一致：第 1 条音轨=原唱，第 2 条=伴唱
            target = audio_tracks[0] if original else audio_tracks[1]
            try:
                if _IS_DARWIN:
                    _aid = target.get("id")
                    self._mpv_call(lambda: self.mpv.command("set", "aid", _aid), "set aid")
                    self._mpv_call(lambda: self.mpv.command("set", "af", ""), "set af")
                else:
                    self.mpv.aid = target.get("id")
                    self.mpv.af = ""
                log(f"[player] vocal by track original={original} aid={target.get('id')}")
                return
            except Exception as e:
                log(f"[player] track switch failed {type(e).__name__}: {e}")

        # 声道模式
        if mode == "左伴右原":
            pan = PAN_RIGHT if original else PAN_LEFT
        elif mode == "右伴左原":
            pan = PAN_LEFT if original else PAN_RIGHT
        elif mode == "立体声":
            pan = ""
        else:  # 自动 + 单音轨：按 accomp（1=左伴右原，2=左原右伴）
            accomp = (song or {}).get("accomp") or 0
            if accomp == 1:
                pan = PAN_RIGHT if original else PAN_LEFT
            elif accomp == 2:
                pan = PAN_LEFT if original else PAN_RIGHT
            else:
                pan = ""
        try:
            if _IS_DARWIN:
                self._mpv_call(lambda: self.mpv.command("set", "af", pan), "set af")
            else:
                self.mpv.af = pan
            log(f"[player] vocal by channel original={original} pan={pan or 'stereo'}")
        except Exception as e:
            log(f"[player] channel switch failed {type(e).__name__}: {e}")


# ─────────────────────── GUI ───────────────────────

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QRadioButton, QSlider, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

PAGE_SIZE = 50


def page_label_text(page, total):
    """分页标签（v1.4）：「第 X 页 / 共 Y 页」，total 为过滤后总数。"""
    pages = max(1, -(-int(total or 0) // PAGE_SIZE))
    return f"第 {page + 1} 页 / 共 {pages} 页"


def fmt_time(sec):
    sec = max(0, int(sec or 0))
    return f"{sec // 60:02d}:{sec % 60:02d}"


class SongTable(QTableWidget):
    def __init__(self, on_order, on_play):
        super().__init__(0, 3)
        self.setHorizontalHeaderLabels(["歌名", "歌手", "语种"])
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        # v1.5.3：行高 42->34——4K 屏 300% 缩放（逻辑 1280x720）下
        # 42px 行高 + 各区固定开销会把列表区挤到只剩 1 行（2026-12-07
        # 大屏实测复现）。34px 在 300% 下仍有约 100 设备像素高，可读性不受影响。
        self.verticalHeader().setDefaultSectionSize(34)
        self.verticalHeader().setFixedWidth(36)
        hh = self.horizontalHeader()
        hh.setStretchLastSection(False)
        from PySide6.QtWidgets import QHeaderView

        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.Fixed)
        self.setColumnWidth(1, 210)
        self.setColumnWidth(2, 90)
        self.songs = []
        self.on_order = on_order
        self.on_play = on_play
        self.cellDoubleClicked.connect(lambda r, c: self._act(r, self.on_order))

    def _act(self, row, fn):
        if 0 <= row < len(self.songs):
            fn(self.songs[row])

    def set_songs(self, songs):
        self.songs = list(songs)
        self.setRowCount(len(self.songs))
        for i, s in enumerate(self.songs):
            self.setItem(i, 0, QTableWidgetItem(s.get("title", "")))
            self.setItem(i, 1, QTableWidgetItem(s.get("singer", "")))
            self.setItem(i, 2, QTableWidgetItem(s.get("language", "")))

    def selected_song(self):
        r = self.currentRow()
        return self.songs[r] if 0 <= r < len(self.songs) else None


class DetachedVideoWindow(QWidget):
    """分离出来的播放画面窗口（v1.5.5）：可拖动、改大小；关闭 = 合回主窗口。"""

    def __init__(self, on_close):
        super().__init__()
        self._on_close = on_close
        self.setWindowTitle("麦动KTV - 播放画面")
        self.resize(960, 540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.video = QWidget()
        self.video.setStyleSheet("background:#000;")
        lay.addWidget(self.video)

    def closeEvent(self, event):
        try:
            self._on_close()
        except Exception:
            pass
        super().closeEvent(event)


# ─────────────────────── 扫码点歌（v1.5.8） ───────────────────────
# 局域网 HTTP 服务：手机扫码打开点歌页，搜歌/点歌进已点队列/看已点列表。
# 只绑局域网地址（不绑 0.0.0.0、不做公网映射），端口被占自动顺延，
# 二维码内容就是实际地址。v1.1 曾去掉手机遥控，本次应网友要求加回，
# 设置里可关（remote_enabled，默认开）。

REMOTE_BASE_PORT = 8899


def lan_ip():
    """本机局域网 IPv4（私网段，排除回环/链路本地/Tailscale CGNAT 段）。"""
    import socket

    cands = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in cands:
                cands.append(ip)
    except OSError:
        pass
    if not cands:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            cands.append(s.getsockname()[0])
            s.close()
        except OSError:
            pass

    def is_lan(ip):
        p = ip.split(".")
        if len(p) != 4:
            return False
        try:
            a, b = int(p[0]), int(p[1])
        except ValueError:
            return False
        return a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)

    for ip in cands:
        if is_lan(ip):
            return ip
    return None


_REMOTE_PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>麦动KTV 手机点歌</title>
<style>
body{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;background:#14161c;color:#eef0f6;margin:0;padding:14px}
h1{font-size:22px;color:#ffd94d;margin:4px 0 12px}
.row{display:flex;gap:8px}
input{flex:1;font-size:18px;padding:12px;border-radius:10px;border:1px solid #3d4364;background:#1b1e2b;color:#fff}
button{font-size:17px;padding:12px 18px;border-radius:10px;border:none;background:#e6b800;color:#14161c;font-weight:bold}
button.ghost{background:#252a3f;color:#eef0f6}
.tabs{display:flex;gap:8px;margin:14px 0}
.tabs button{flex:1}
.song{display:flex;align-items:center;gap:10px;background:#1b1e2b;border-radius:12px;padding:12px;margin-bottom:10px}
.song .t{flex:1;font-size:18px}
.song .s{color:#9aa1b8;font-size:15px}
#msg{position:fixed;left:14px;right:14px;bottom:16px;background:#e6b800;color:#14161c;
font-size:17px;font-weight:bold;text-align:center;padding:14px;border-radius:12px;display:none}
.empty{color:#9aa1b8;text-align:center;padding:30px 0;font-size:16px}
</style></head><body>
<h1>🎤 麦动KTV 手机点歌</h1>
<div class="row"><input id="q" placeholder="输入歌名或歌手" enterkeyhint="search">
<button onclick="search()">搜索</button></div>
<div class="tabs"><button class="ghost" onclick="hot()">热门歌曲</button>
<button class="ghost" onclick="queue()">已点列表</button></div>
<div id="list"></div><div id="msg"></div>
<script>
var list=document.getElementById('list'),msg=document.getElementById('msg');
function toast(t){msg.textContent=t;msg.style.display='block';
setTimeout(function(){msg.style.display='none'},2200)}
function esc(s){return String(s||'').replace(/[&<>"']/g,function(c){
return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
function render(songs,ordered){
 if(!songs.length){list.innerHTML='<div class="empty">没有找到歌曲</div>';return}
 list.innerHTML=songs.map(function(s,i){
  var btn=ordered?'':'<button onclick="order(\\''+s.id+'\\')">点歌</button>';
  var tag=s.now?'<span class="s">▶ 正在播放</span> ':'';
  return '<div class="song"><div class="t">'+tag+esc(s.title)+
   '<div class="s">'+esc(s.singer)+'</div></div>'+btn+'</div>'}).join('')}
function get(u,cb){fetch(u).then(function(r){return r.json()}).then(cb)
 .catch(function(){toast('连接电脑失败，请确认手机和电脑在同一 WiFi')})}
function search(){var q=document.getElementById('q').value.trim();
 if(!q){toast('先输入歌名或歌手');return}
 get('/api/search?q='+encodeURIComponent(q),function(d){render(d.songs||[])})}
function hot(){get('/api/hot',function(d){render(d.songs||[])})}
function queue(){get('/api/queue',function(d){
 var all=(d.current?[Object.assign({now:true},d.current)]:[]).concat(d.queue||[]);
 if(!all.length){list.innerHTML='<div class="empty">已点列表是空的</div>';return}
 render(all,true)})}
function order(id){fetch('/api/order',{method:'POST',
 headers:{'Content-Type':'application/json'},body:JSON.stringify({id:id})})
 .then(function(r){return r.json()}).then(function(d){toast(d.message||'点歌成功')})
 .catch(function(){toast('点歌失败，请重试')})}
document.getElementById('q').addEventListener('keydown',function(e){
 if(e.key==='Enter')search()});
hot();
</script></body></html>"""


class RemoteServer:
    """扫码点歌 HTTP 服务（线程内运行；点歌走 Controller 队列，界面实时刷新）。"""

    def __init__(self, controller):
        self.controller = controller
        self.httpd = None
        self.thread = None
        self.ip = None
        self.port = None

    @property
    def url(self):
        if self.ip and self.port:
            return f"http://{self.ip}:{self.port}/"
        return None

    def start(self):
        """启动服务；成功返回 url，失败（无局域网/端口全占）返回 None。"""
        if self.httpd is not None:
            return self.url
        ip = lan_ip()
        if not ip:
            log("[remote] no LAN ip found, scan-to-order unavailable")
            return None
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        controller = self.controller

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, status=200):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            @staticmethod
            def _brief(song):
                return {
                    "id": song.get("id", ""),
                    "title": song.get("title", ""),
                    "singer": song.get("singer", ""),
                }

            def do_GET(self):
                from urllib.parse import parse_qs, urlparse

                u = urlparse(self.path)
                try:
                    if u.path in ("/", "/index.html"):
                        body = _REMOTE_PAGE.encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    elif u.path == "/api/hot":
                        songs = []
                        if controller.db.open():
                            songs = controller.db.hot_songs(0, 50)
                        self._json({"songs": [self._brief(s) for s in songs]})
                    elif u.path == "/api/search":
                        q = (parse_qs(u.query).get("q") or [""])[0].strip()
                        songs = []
                        if q and controller.db.open():
                            songs = controller.db.search_songs(q, 0, 50)
                            if len(songs) < 10:
                                seen = {s["id"] for s in songs}
                                for s in controller.db.search_songs_by_singer(q, 0, 50):
                                    if s["id"] not in seen:
                                        songs.append(s)
                        if q:
                            try:
                                songs = songs + controller.local_lib.search(q, 0, 20)
                            except Exception:
                                pass
                        self._json({"songs": [self._brief(s) for s in songs[:60]]})
                    elif u.path == "/api/queue":
                        with controller._lock:
                            cur = controller.current
                            queue = list(controller.queue)
                        self._json({
                            "current": self._brief(cur) if cur else None,
                            "queue": [self._brief(s) for s in queue],
                        })
                    else:
                        self._json({"error": "not found"}, 404)
                except Exception as e:
                    log(f"[remote] GET {u.path} failed {type(e).__name__}: {e}")
                    try:
                        self._json({"error": "server error"}, 500)
                    except Exception:
                        pass

            def do_POST(self):
                from urllib.parse import urlparse

                u = urlparse(self.path)
                if u.path != "/api/order":
                    self._json({"ok": False, "message": "接口不存在"}, 404)
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0 or n > 65536:
                        raise ValueError("bad length")
                    data = json.loads(self.rfile.read(n).decode("utf-8"))
                    song_id = str(data.get("id") or "")
                except Exception:
                    self._json({"ok": False, "message": "请求格式不对"}, 400)
                    return
                song = None
                if song_id.startswith("local:"):
                    song = controller.local_lib.song_by_id(song_id)
                elif controller.db.open():
                    song = controller.db.song_by_id(song_id)
                if not song:
                    self._json({"ok": False, "message": "没有找到这首歌"}, 404)
                    return
                ok, message = controller.add_to_queue(song)
                if ok:
                    controller.status_msg.emit(
                        f"手机点歌：《{song.get('title', '')}》")
                    log(f"[remote] ordered title={song.get('title')}")
                self._json({"ok": ok, "message": message})

        last_err = None
        for port in range(REMOTE_BASE_PORT, REMOTE_BASE_PORT + 11):
            try:
                self.httpd = ThreadingHTTPServer((ip, port), Handler)
                self.ip, self.port = ip, port
                break
            except OSError as e:
                last_err = e
                self.httpd = None
        if self.httpd is None:
            log(f"[remote] bind failed ip={ip} {type(last_err).__name__}: {last_err}")
            return None
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.5},
            daemon=True)
        self.thread.start()
        log(f"[remote] scan-to-order serving at {self.url}")
        return self.url

    def stop(self):
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
            self.ip = self.port = None
            log("[remote] stopped")


def qr_pixmap(text, size=320):
    """生成二维码 QPixmap（qrcode 纯 Python 库，只取矩阵自己画，不依赖 PIL）。"""
    import qrcode
    from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

    qr = qrcode.QRCode(border=2)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    img = QImage(size, size, QImage.Format_RGB32)
    img.fill(QColor("#ffffff"))
    cell = size / n
    painter = QPainter(img)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#000000"))
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                painter.drawRect(int(x * cell), int(y * cell),
                                 int(cell) + 1, int(cell) + 1)
    painter.end()
    return QPixmap.fromImage(img)


class MarqueeBar(QWidget):
    """全屏滚动字幕（v1.5.8）：正在播放 / 下一曲跑马灯，配色跟随皮肤。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(46)
        self._text = ""
        self._offset = 0
        self._bg = "#1b1e2b"
        self._fg = "#ffd94d"
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)
        self._timer.start(30)

    def set_skin(self, tokens):
        self._bg = tokens["PANEL"]
        self._fg = tokens["ACCENT_TEXT"]
        self.update()

    def set_text(self, text):
        if text != self._text:
            self._text = text
            self._offset = 0
            self.update()

    def _step(self):
        if self.isVisible() and self._text:
            self._offset += 2
            self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter

        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._bg))
        if not self._text:
            return
        font = QFont("Microsoft YaHei UI", 20)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(self._fg))
        text_w = QFontMetrics(font).horizontalAdvance(self._text)
        cycle = text_w + 240
        x = self.width() - (self._offset % cycle)
        y = (self.height() + QFontMetrics(font).ascent()) // 2 - 2
        painter.drawText(x, y, self._text)
        if x + text_w < self.width():
            painter.drawText(x + cycle, y, self._text)


class MainWindow(QMainWindow):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.cfg = controller.cfg
        self.player = None
        self.lyric_lines = []
        self._seeking = False
        self._is_fullscreen = False
        self._pending_seek = 0.0      # 续播：文件加载后 seek 到上次进度
        self._pending_seek_song_id = None  # mac v1.1：续播 seek 只对恢复的那首歌生效
        self._last_cursor_pos = None
        self._cursor_idle_s = 0.0
        self._stats_tick = 0
        self._disp_pct = 0  # 进度条平滑显示值（0-1000），同文件内单调不回退
        self._skin_name = "深色金"   # v1.5.5：当前皮肤
        self._idle_since = None      # v1.5.5：闲置计时起点（None=未闲置）
        self._video_detached = False  # v1.5.5：播放画面是否已分离
        self._video_window = None
        self._detached_video = None
        self.remote = RemoteServer(controller)  # v1.5.8：扫码点歌服务
        self._root_layout = None
        self.setWindowTitle(f"{APP_TITLE} v{VERSION}")
        self.setMinimumSize(1024, 640)
        self.resize(1280, 800)
        # 恢复上次窗口大小/位置
        geo = self.cfg.get("window_geometry") or ""
        if geo:
            try:
                from PySide6.QtCore import QByteArray

                self.restoreGeometry(QByteArray.fromBase64(geo.encode("ascii")))
            except Exception:
                pass
        self._build_ui()
        self._connect_controller()
        self._heartbeat = core.HeartbeatThread(logger=log)
        self._heartbeat.start()
        # 播放状态轮询（进度/歌词/全屏自动隐藏/状态保存）
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start(250)
        QTimer.singleShot(300, self._init_player_and_db)

    # ── UI 构建（v1.3：深色 KTV 风重做，布局模仿安卓电视版） ──
    def _build_ui(self):
        self.setStyleSheet(skin_stylesheet(self.cfg.get("skin") or "深色金"))
        central = QWidget()
        root = QVBoxLayout(central)
        self._root_layout = root
        # v1.5.3：收紧边距/间距，给列表区省出纵向空间
        root.setContentsMargins(8, 8, 8, 6)
        root.setSpacing(8)

        # 顶部信息条（模仿电视版：当前 / 下一首）
        from PySide6.QtWidgets import QFrame

        header_bar = QFrame()
        header_bar.setObjectName("headerBar")
        hlay = QHBoxLayout(header_bar)
        hlay.setContentsMargins(16, 6, 16, 6)
        self.header_label = QLabel("麦动KTV")
        self.header_label.setStyleSheet("font-size:18px; font-weight:bold; color:#ffffff;")
        hlay.addWidget(self.header_label)
        hlay.addStretch(1)
        # v1.5.8：扫码点歌入口（弹窗显示二维码+地址）
        self.btn_remote = QPushButton("扫码点歌")
        self.btn_remote.clicked.connect(self._show_remote_dialog)
        hlay.addWidget(self.btn_remote)
        self.header_bar = header_bar
        root.addWidget(header_bar)

        # v1.5.8：全屏滚动字幕（窗口模式隐藏，全屏时在顶部功能栏下方）
        self.marquee = MarqueeBar()
        self.marquee.setVisible(False)
        root.addWidget(self.marquee)

        # 上半区：视频（左） + 右侧面板（歌词 + 已点列表）
        self.top_splitter = QSplitter(Qt.Horizontal)
        self.video_widget = QWidget()
        # v1.5.3：最小高度 270->180——小逻辑高度窗口下，视频最小高度会
        # 把主分隔条的上半区顶死，列表区拿不到空间（300% 缩放复现）。
        self.video_widget.setMinimumSize(480, 180)
        self.video_widget.setStyleSheet("background:#000;")
        self.video_widget.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.video_widget.installEventFilter(self)
        self.top_splitter.addWidget(self.video_widget)

        from PySide6.QtWidgets import QFrame as _QFrame

        side_widget = _QFrame()
        side_widget.setObjectName("sidePanel")
        side = QVBoxLayout(side_widget)
        side.setContentsMargins(10, 8, 10, 8)
        side.setSpacing(6)
        self.now_label = QLabel("未播放")
        self.now_label.setStyleSheet("font-size:17px;font-weight:bold;color:#ffd94d;")
        self.now_label.setWordWrap(True)
        side.addWidget(self.now_label)
        self.lyric_cur = QLabel("暂无歌词")
        self.lyric_cur.setStyleSheet("font-size:20px;font-weight:bold;color:#ffffff;")
        self.lyric_cur.setAlignment(Qt.AlignCenter)
        self.lyric_cur.setWordWrap(True)
        self.lyric_next = QLabel("")
        self.lyric_next.setStyleSheet("font-size:15px;color:#9aa1b8;")
        self.lyric_next.setAlignment(Qt.AlignCenter)
        self.lyric_next.setWordWrap(True)
        side.addWidget(self.lyric_cur)
        side.addWidget(self.lyric_next)
        # v1.5.3：标题与置顶/删除/清空并成一行，省出右侧面板约一行高度，
        # 降低上半区最小高度，列表区才能分到空间。
        qtitle_row = QHBoxLayout()
        self.queue_title = QLabel("已点列表")
        self.queue_title.setStyleSheet("font-size:15px;font-weight:bold;color:#ffd94d;")
        qtitle_row.addWidget(self.queue_title)
        qtitle_row.addStretch(1)
        b_top = QPushButton("置顶")
        b_top.clicked.connect(self._queue_top)
        b_del = QPushButton("删除")
        b_del.clicked.connect(self._queue_del)
        b_clear = QPushButton("清空")
        b_clear.clicked.connect(lambda: self.controller.clear_queue())
        qtitle_row.addWidget(b_top)
        qtitle_row.addWidget(b_del)
        qtitle_row.addWidget(b_clear)
        side.addLayout(qtitle_row)
        self.queue_list = QListWidget()
        self.queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.queue_list.setTextElideMode(Qt.ElideRight)
        side.addWidget(self.queue_list, 1)
        self.top_splitter.addWidget(side_widget)
        self.top_splitter.setStretchFactor(0, 3)
        self.top_splitter.setStretchFactor(1, 1)
        self.side_widget = side_widget

        # 播放控制条
        self.ctrl_widget = QWidget()
        ctrl = QHBoxLayout(self.ctrl_widget)
        ctrl.setContentsMargins(0, 0, 0, 0)
        self.btn_pause = QPushButton("播放/暂停")
        self.btn_pause.clicked.connect(self._toggle_pause)
        self.btn_next = QPushButton("切歌")
        self.btn_next.clicked.connect(lambda: self.controller.play_next())
        self.btn_replay = QPushButton("重唱")
        self.btn_replay.clicked.connect(self._replay)
        self.btn_vocal = QPushButton()
        self.btn_vocal.clicked.connect(self._toggle_vocal)
        self._refresh_vocal_btn()
        self.btn_full = QPushButton("全屏")
        self.btn_full.clicked.connect(self._toggle_fullscreen)
        # v1.5.5：播放画面分离/合回
        self.btn_detach = QPushButton("分离画面")
        self.btn_detach.clicked.connect(self._toggle_detach)
        ctrl.addWidget(self.btn_pause)
        ctrl.addWidget(self.btn_next)
        ctrl.addWidget(self.btn_replay)
        ctrl.addWidget(self.btn_vocal)
        ctrl.addWidget(self.btn_full)
        ctrl.addWidget(self.btn_detach)
        self.progress = QSlider(Qt.Horizontal)
        # v1.3 修复进度条：旧代码没设量程（默认 0-99）却按 0-1000 赋值，
        # 进度条 10% 后就顶满、拖动 seek 也只能跳到前 10%。
        self.progress.setRange(0, 1000)
        self.progress.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.progress.sliderReleased.connect(self._seek_released)
        ctrl.addWidget(self.progress, 1)
        self.time_label = QLabel("00:00 / 00:00")
        self.time_label.setStyleSheet("font-size:15px;font-weight:bold;color:#ffd94d;")
        ctrl.addWidget(self.time_label)
        ctrl.addWidget(QLabel("音量"))
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(int(self.cfg.get("music_volume", 85)))
        self.volume_slider.valueChanged.connect(self._volume_changed)
        self.volume_slider.setFixedWidth(120)
        ctrl.addWidget(self.volume_slider)

        # 页签（模仿 APK：推荐/分类/歌手/搜索/设置/关于）
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_hot_tab(), "推荐")
        self.tabs.addTab(self._build_category_tab(), "分类")
        self.tabs.addTab(self._build_singer_tab(), "歌手")
        self.tabs.addTab(self._build_search_tab(), "搜索")
        # 本地曲库页签（mac v1.1 / Windows v1.5.7 双端显示）
        self.tabs.addTab(self._build_local_tab(), "本地")
        # v1.5.7：历史歌曲记录页签
        self.tabs.addTab(self._build_history_tab(), "历史")
        self.tabs.addTab(self._build_settings_tab(), "设置")
        self.tabs.addTab(self._build_about_tab(), "关于")

        self.main_splitter = QSplitter(Qt.Vertical)
        self.main_splitter.addWidget(self.top_splitter)
        self.main_splitter.addWidget(self.tabs)
        # v1.5.3：视频:列表 3:2 -> 2:3——列表区多分空间，大屏上才能
        # 一屏看到多首歌；视频区仍有足够高度（小窗口时由最小高度兜底）。
        self.main_splitter.setStretchFactor(0, 2)
        self.main_splitter.setStretchFactor(1, 3)
        # 窗口够高时初始按 视频40%:列表60% 分（MV 不至于太小）；
        # 矮窗口（300% 缩放 720 高）不强制，上半区保持最小高度、
        # 列表拿剩余空间，否则 6 行会掉回 5 行。用户可随时拖动分隔条。
        QTimer.singleShot(0, self._apply_initial_split)
        root.addWidget(self.main_splitter, 1)
        root.addWidget(self.ctrl_widget)

        self.dl_progress = QProgressBar()
        self.dl_progress.setVisible(False)
        root.addWidget(self.dl_progress)
        self.setCentralWidget(central)
        self.statusBar().showMessage("就绪")
        # v1.5.5：按配置换皮肤（主样式表 + 带强调色的内联标签一起换）
        self._apply_skin(self.cfg.get("skin") or "深色金")

    def _apply_skin(self, name):
        """换皮肤：主样式表 + 带强调色的内联标签一起换；只改颜色，不动布局。"""
        tok = skin_tokens(name)
        self._skin_name = name
        self.setStyleSheet(skin_stylesheet(name))
        if hasattr(self, "header_label"):
            self.header_label.setStyleSheet(f"font-size:18px; font-weight:bold; color:{tok['TEXT']};")
        if hasattr(self, "now_label"):
            self.now_label.setStyleSheet(f"font-size:17px;font-weight:bold;color:{tok['ACCENT_TEXT']};")
        if hasattr(self, "lyric_cur"):
            self.lyric_cur.setStyleSheet(f"font-size:20px;font-weight:bold;color:{tok['TEXT']};")
        if hasattr(self, "lyric_next"):
            self.lyric_next.setStyleSheet(f"font-size:15px;color:{tok['MUTED']};")
        if hasattr(self, "queue_title"):
            self.queue_title.setStyleSheet(f"font-size:15px;font-weight:bold;color:{tok['ACCENT_TEXT']};")
        if hasattr(self, "time_label"):
            self.time_label.setStyleSheet(f"font-size:15px;font-weight:bold;color:{tok['ACCENT_TEXT']};")
        if hasattr(self, "marquee"):
            self.marquee.set_skin(tok)
        if hasattr(self, "queue_list"):
            self._refresh_queue()

    def _on_skin_changed(self, name):
        """设置页换皮肤：立即生效并保存（不用等点保存设置）。"""
        self.cfg["skin"] = name
        self._apply_skin(name)
        save_config(self.cfg)
        self.statusBar().showMessage(f"皮肤已切换：{name}")

    def _apply_initial_split(self):
        try:
            h = self.main_splitter.height()
            if h >= 800:
                self.main_splitter.setSizes([int(h * 0.4), h - int(h * 0.4)])
        except Exception:
            pass

    def _song_tab_common(self, table):
        box = QVBoxLayout()
        box.addWidget(table, 1)
        row = QHBoxLayout()
        b1 = QPushButton("点歌")
        b1.clicked.connect(lambda: table.selected_song() and self._order(table.selected_song()))
        b2 = QPushButton("立即播放")
        b2.clicked.connect(lambda: table.selected_song() and self.controller.play_immediately(table.selected_song()))
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch(1)
        return box, row

    def _build_hot_tab(self):
        w = QWidget()
        self.hot_table = SongTable(self._order, self.controller.play_immediately)
        box, row = self._song_tab_common(self.hot_table)
        self.hot_page = 0
        prev_b = QPushButton("上一页")
        prev_b.clicked.connect(lambda: self._load_hot(self.hot_page - 1))
        next_b = QPushButton("下一页")
        next_b.clicked.connect(lambda: self._load_hot(self.hot_page + 1))
        self.hot_page_label = QLabel("")
        row.addWidget(prev_b)
        row.addWidget(self.hot_page_label)
        row.addWidget(next_b)
        box.addLayout(row)
        w.setLayout(box)
        return w

    def _build_search_tab(self):
        w = QWidget()
        box = QVBoxLayout(w)
        row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("输入歌名 / 歌手 / 拼音首字母，回车搜索")
        self.search_input.returnPressed.connect(lambda: self._do_search(0))
        self.rb_song = QRadioButton("歌名")
        self.rb_singer = QRadioButton("歌手")
        self.rb_song.setChecked(True)
        b = QPushButton("搜索")
        b.clicked.connect(lambda: self._do_search(0))
        row.addWidget(self.search_input, 1)
        row.addWidget(self.rb_song)
        row.addWidget(self.rb_singer)
        row.addWidget(b)
        box.addLayout(row)
        self.search_table = SongTable(self._order, self.controller.play_immediately)
        box.addWidget(self.search_table, 1)
        row2 = QHBoxLayout()
        b1 = QPushButton("点歌")
        b1.clicked.connect(lambda: self.search_table.selected_song() and self._order(self.search_table.selected_song()))
        b2 = QPushButton("立即播放")
        b2.clicked.connect(lambda: self.search_table.selected_song() and self.controller.play_immediately(self.search_table.selected_song()))
        self.search_page = 0
        prev_b = QPushButton("上一页")
        prev_b.clicked.connect(lambda: self._do_search(self.search_page - 1))
        next_b = QPushButton("下一页")
        next_b.clicked.connect(lambda: self._do_search(self.search_page + 1))
        self.search_page_label = QLabel("")
        row2.addWidget(b1)
        row2.addWidget(b2)
        row2.addStretch(1)
        row2.addWidget(prev_b)
        row2.addWidget(self.search_page_label)
        row2.addWidget(next_b)
        box.addLayout(row2)
        return w

    # ── 本地曲库页签（mac v1.1 / Windows v1.5.7） ──
    def _build_local_tab(self):
        w = QWidget()
        box = QVBoxLayout(w)
        row = QHBoxLayout()
        self.local_search = QLineEdit()
        self.local_search.setPlaceholderText("在本地歌曲里搜歌名 / 歌手，回车搜索")
        self.local_search.returnPressed.connect(lambda: self._do_local_search(0))
        b = QPushButton("搜索")
        b.clicked.connect(lambda: self._do_local_search(0))
        b_scan = QPushButton("重新扫描")
        b_scan.clicked.connect(self._rescan_local)
        row.addWidget(self.local_search, 1)
        row.addWidget(b)
        row.addWidget(b_scan)
        box.addLayout(row)
        self.local_info_label = QLabel("本地曲库：—")
        box.addWidget(self.local_info_label)
        self.local_table = SongTable(self._order, self.controller.play_immediately)
        box.addWidget(self.local_table, 1)
        row2 = QHBoxLayout()
        b1 = QPushButton("点歌")
        b1.clicked.connect(lambda: self.local_table.selected_song() and self._order(self.local_table.selected_song()))
        b2 = QPushButton("立即播放")
        b2.clicked.connect(lambda: self.local_table.selected_song() and self.controller.play_immediately(self.local_table.selected_song()))
        self.local_page = 0
        prev_b = QPushButton("上一页")
        prev_b.clicked.connect(lambda: self._do_local_search(self.local_page - 1))
        next_b = QPushButton("下一页")
        next_b.clicked.connect(lambda: self._do_local_search(self.local_page + 1))
        self.local_page_label = QLabel("")
        row2.addWidget(b1)
        row2.addWidget(b2)
        row2.addStretch(1)
        row2.addWidget(prev_b)
        row2.addWidget(self.local_page_label)
        row2.addWidget(next_b)
        box.addLayout(row2)
        return w

    def _do_local_search(self, page):
        if page < 0:
            return
        kw = self.local_search.text().strip()
        if kw:
            songs = self.controller.local_lib.search(kw, page * PAGE_SIZE, PAGE_SIZE)
            total = self.controller.local_lib.count_search(kw)
        else:
            songs = self.controller.local_lib.list_all(page * PAGE_SIZE, PAGE_SIZE)
            total = self.controller.local_lib.count_all()
        if not songs and page > 0:
            return
        self.local_page = page
        self.local_table.set_songs(songs)
        self.local_page_label.setText(f"{page_label_text(page, total)}（共 {total} 首）")
        self._refresh_local_label()

    def _refresh_local_label(self):
        n = self.controller.local_lib.count_all()
        d = (self.cfg.get("local_dir") or "").strip()
        self.local_info_label.setText(f"本地曲库：{n} 首　目录：{d or '未设置'}")

    def _rescan_local(self):
        self.statusBar().showMessage("正在扫描本地歌曲…")
        self.controller.start_local_scan()

    def _on_local_changed(self):
        self._refresh_local_label()
        self._do_local_search(0)

    # ── 历史歌曲记录页签（v1.5.7） ──
    def _build_history_tab(self):
        w = QWidget()
        box = QVBoxLayout(w)
        self.history_info_label = QLabel("历史记录：—")
        box.addWidget(self.history_info_label)
        self.history_table = QTableWidget(0, 4)
        self.history_table.setHorizontalHeaderLabels(["歌名", "歌手", "播放时间", "来源"])
        self.history_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.history_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.history_table.setAlternatingRowColors(True)
        self.history_table.setShowGrid(False)
        self.history_table.verticalHeader().setDefaultSectionSize(34)
        self.history_table.verticalHeader().setFixedWidth(36)
        from PySide6.QtWidgets import QHeaderView

        hh = self.history_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.Fixed)
        hh.setSectionResizeMode(3, QHeaderView.Fixed)
        self.history_table.setColumnWidth(1, 210)
        self.history_table.setColumnWidth(2, 170)
        self.history_table.setColumnWidth(3, 80)
        self.history_table.cellDoubleClicked.connect(
            lambda r, c: self._history_order(r))
        box.addWidget(self.history_table, 1)
        row = QHBoxLayout()
        b1 = QPushButton("点歌")
        b1.clicked.connect(lambda: self._history_order(self.history_table.currentRow()))
        b2 = QPushButton("立即播放")
        b2.clicked.connect(lambda: self._history_play(self.history_table.currentRow()))
        b_clear = QPushButton("清空历史")
        b_clear.clicked.connect(self._clear_history)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch(1)
        row.addWidget(b_clear)
        box.addLayout(row)
        return w

    def _history_song_at(self, row):
        hist = self.controller.played_history
        if 0 <= row < len(hist):
            song = dict(hist[row])
            song.pop("played_at", None)
            return song
        return None

    def _refresh_history(self):
        if not hasattr(self, "history_table"):
            return
        hist = self.controller.played_history
        self.history_table.setRowCount(len(hist))
        for i, sng in enumerate(hist):
            ts = int(sng.get("played_at") or 0)
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "—"
            source = "本地" if str(sng.get("id", "")).startswith("local:") else "云端"
            self.history_table.setItem(i, 0, QTableWidgetItem(sng.get("title", "")))
            self.history_table.setItem(i, 1, QTableWidgetItem(sng.get("singer", "")))
            self.history_table.setItem(i, 2, QTableWidgetItem(when))
            self.history_table.setItem(i, 3, QTableWidgetItem(source))
        self.history_info_label.setText(
            f"历史记录：{len(hist)} 首（最近播放的在最上面，双击可点歌）")

    def _history_order(self, row):
        song = self._history_song_at(row)
        if song:
            self._order(song)

    def _history_play(self, row):
        song = self._history_song_at(row)
        if song:
            self.controller.play_immediately(song)

    def _clear_history(self):
        if not self.controller.played_history:
            self.statusBar().showMessage("历史记录已经是空的")
            return
        ret = QMessageBox.question(
            self, "清空历史", "确定要清空全部历史记录吗？清空后闲置自动随机播放将无歌可播。")
        if ret == QMessageBox.Yes:
            self.controller.clear_history()
            self.statusBar().showMessage("历史记录已清空")

    # ── 软件自动更新 UI（v1.5.7，仅 Windows 版） ──
    def _on_update_available(self, info, manual):
        # 同一版本本次运行只提示一次（自动检查不反复打扰）
        if getattr(self, "_update_prompted_version", None) == info.get("version"):
            return
        self._update_prompted_version = info.get("version")
        notes = (info.get("notes") or "").strip()
        if len(notes) > 1200:
            notes = notes[:1200] + "…"
        text = (f"发现新版 v{info['version']}（当前 v{VERSION}）。"
                f"\n\n{notes}" if notes else
                f"发现新版 v{info['version']}（当前 v{VERSION}）。")
        box = QMessageBox(self)
        box.setWindowTitle("软件更新")
        box.setText(text)
        b_now = box.addButton("现在更新", QMessageBox.AcceptRole)
        box.addButton("以后再说", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is b_now:
            self._start_update_download(info)

    def _update_dest_dir(self):
        """新版下载目录：Windows 放当前 exe 旁（新文件名不覆盖运行中的
        exe），不可写退临时目录；Mac 放数据目录 updates/（zip 装完即删）。
        返回 (目录, 是否临时目录)。"""
        if _IS_DARWIN:
            d = os.path.join(DATA_DIR, "updates")
            os.makedirs(d, exist_ok=True)
            return d, False
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            try:
                probe = os.path.join(exe_dir, ".maidong_write_probe")
                with open(probe, "w") as f:
                    f.write("x")
                os.remove(probe)
                return exe_dir, False
            except OSError:
                pass
            import tempfile

            d = os.path.join(tempfile.gettempdir(), "MaidongKTVUpdate")
            os.makedirs(d, exist_ok=True)
            return d, True
        d = os.path.join(DATA_DIR, "updates")
        os.makedirs(d, exist_ok=True)
        return d, False

    def _start_update_download(self, info):
        from PySide6.QtWidgets import QProgressDialog

        dest_dir, is_temp = self._update_dest_dir()
        self._update_dest_is_temp = is_temp
        dlg = QProgressDialog(
            f"正在下载新版 v{info['version']}…", "取消", 0, 100, self)
        dlg.setWindowTitle("软件更新")
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(self.controller.cancel_update_download)
        self._update_progress_dlg = dlg
        dlg.show()
        self.controller.start_update_download(info, dest_dir)

    def _on_update_progress(self, pct):
        dlg = getattr(self, "_update_progress_dlg", None)
        if dlg is not None:
            dlg.setValue(pct)

    def _close_update_progress(self):
        dlg = getattr(self, "_update_progress_dlg", None)
        if dlg is not None:
            dlg.close()
            self._update_progress_dlg = None

    def _on_update_downloaded(self, path, info):
        if _IS_DARWIN:
            # Mac 版：下载完直接解压安装（进度条转不确定模式，不可取消）
            dlg = getattr(self, "_update_progress_dlg", None)
            if dlg is not None:
                dlg.setLabelText(f"正在安装新版 v{info['version']}…")
                dlg.setRange(0, 0)
                dlg.setCancelButton(None)
            self.controller.install_mac_update_async(path, info)
            return
        self._close_update_progress()
        where = f"\n\n新版文件在：{path}" if getattr(
            self, "_update_dest_is_temp", False) else ""
        ret = QMessageBox.question(
            self, "软件更新",
            f"新版 v{info['version']} 已下载完成。{where}\n\n"
            "现在启动新版吗？（当前版本会退出，已点列表和进度会保留）")
        if ret == QMessageBox.Yes:
            try:
                import subprocess

                subprocess.Popen([path], cwd=os.path.dirname(path),
                                 close_fds=True)
            except OSError as e:
                log(f"[update] launch new version failed {type(e).__name__}: {e}")
                QMessageBox.warning(
                    self, "软件更新",
                    f"新版启动失败，请手动双击运行：\n{path}")
                return
            log(f"[update] launched new version {path}, exiting old")
            self.close()
        else:
            self.statusBar().showMessage(f"新版已下载：{path}")

    def _on_update_installed(self, app_path, info, to_apps):
        """Mac 版新版已安装：装进 /Applications 则问是否启动新版；
        退到 ~/Downloads 则大白话提示手动拖。"""
        self._close_update_progress()
        if not to_apps:
            QMessageBox.information(
                self, "软件更新",
                f"新版 v{info['version']} 已下载到：\n{app_path}\n\n"
                "没能直接装进「应用程序」（权限不足），"
                "请把这个程序拖到「应用程序」文件夹后再打开。")
            self.statusBar().showMessage(f"新版已下载：{app_path}")
            return
        ret = QMessageBox.question(
            self, "软件更新",
            f"新版 v{info['version']} 已安装到「应用程序」。\n\n"
            "现在启动新版吗？（当前版本会退出，已点列表和进度会保留）")
        if ret == QMessageBox.Yes:
            try:
                import subprocess

                # -n 强制新实例（新旧 bundle id 相同，普通 open 只会
                # 把正在运行的旧版带到前台）
                subprocess.Popen(["open", "-n", app_path], close_fds=True)
            except OSError as e:
                log(f"[update] launch new app failed {type(e).__name__}: {e}")
                QMessageBox.warning(
                    self, "软件更新",
                    f"新版启动失败，请到「应用程序」里手动打开：\n{app_path}")
                return
            log(f"[update] launched new app {app_path}, exiting old")
            self.close()
        else:
            self.statusBar().showMessage(f"新版已安装：{app_path}")

    def _on_update_failed(self, msg):
        self._close_update_progress()
        if "已取消" in msg:
            self.statusBar().showMessage(msg)
            return
        box = QMessageBox(self)
        box.setWindowTitle("软件更新")
        box.setIcon(QMessageBox.Warning)
        box.setText(msg)
        b_page = box.addButton("打开发布页", QMessageBox.AcceptRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is b_page:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl(core.GITHUB_RELEASES_PAGE))

    def _build_category_tab(self):
        w = QWidget()
        box = QHBoxLayout(w)
        left = QVBoxLayout()
        left.addWidget(QLabel("语种"))
        self.lang_list = QListWidget()
        self.lang_list.currentTextChanged.connect(lambda _t: self._load_category(0))
        left.addWidget(self.lang_list, 1)
        left.addWidget(QLabel("歌单"))
        self.playlist_list = QListWidget()
        self.playlist_list.currentRowChanged.connect(lambda _r: self._load_playlist(0))
        left.addWidget(self.playlist_list, 1)
        box.addLayout(left, 1)
        right = QVBoxLayout()
        self.cat_table = SongTable(self._order, self.controller.play_immediately)
        right.addWidget(self.cat_table, 1)
        row = QHBoxLayout()
        b1 = QPushButton("点歌")
        b1.clicked.connect(lambda: self.cat_table.selected_song() and self._order(self.cat_table.selected_song()))
        b2 = QPushButton("立即播放")
        b2.clicked.connect(lambda: self.cat_table.selected_song() and self.controller.play_immediately(self.cat_table.selected_song()))
        self.cat_page = 0
        self.cat_mode = ("lang", None)
        prev_b = QPushButton("上一页")
        prev_b.clicked.connect(lambda: self._cat_page(-1))
        next_b = QPushButton("下一页")
        next_b.clicked.connect(lambda: self._cat_page(1))
        self.cat_page_label = QLabel("")
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch(1)
        row.addWidget(prev_b)
        row.addWidget(self.cat_page_label)
        row.addWidget(next_b)
        right.addLayout(row)
        box.addLayout(right, 3)
        return w

    def _build_singer_tab(self):
        w = QWidget()
        box = QHBoxLayout(w)
        left = QVBoxLayout()
        # v1.5.5：歌手分类筛选（港台男/港台女/内地男/内地女/组合/外国/
        # 热门/其他·未分类；分类条件见 core.SINGER_CATEGORIES）
        crow = QHBoxLayout()
        crow.addWidget(QLabel("分类"))
        self.singer_cat_combo = QComboBox()
        self.singer_cat_combo.addItems([label for _k, label, _c in core.SINGER_CATEGORIES])
        self.singer_cat_combo.currentIndexChanged.connect(lambda _i: self._load_singers(0))
        crow.addWidget(self.singer_cat_combo, 1)
        left.addLayout(crow)
        srow = QHBoxLayout()
        self.singer_search = QLineEdit()
        self.singer_search.setPlaceholderText("搜歌手（名字/拼音首字母）")
        self.singer_search.returnPressed.connect(lambda: self._load_singers(0))
        sb = QPushButton("搜索")
        sb.clicked.connect(lambda: self._load_singers(0))
        srow.addWidget(self.singer_search, 1)
        srow.addWidget(sb)
        left.addLayout(srow)
        self.singer_list = QListWidget()
        self.singer_list.currentRowChanged.connect(lambda _r: self._load_singer_songs(0))
        left.addWidget(self.singer_list, 1)
        prow = QHBoxLayout()
        sprev = QPushButton("上一页")
        sprev.clicked.connect(lambda: self._load_singers(self.singer_page - 1))
        snext = QPushButton("下一页")
        snext.clicked.connect(lambda: self._load_singers(self.singer_page + 1))
        self.singer_page_label = QLabel("")
        prow.addWidget(sprev)
        prow.addWidget(self.singer_page_label)
        prow.addWidget(snext)
        left.addLayout(prow)
        box.addLayout(left, 1)
        right = QVBoxLayout()
        self.singer_table = SongTable(self._order, self.controller.play_immediately)
        right.addWidget(self.singer_table, 1)
        row = QHBoxLayout()
        b1 = QPushButton("点歌")
        b1.clicked.connect(lambda: self.singer_table.selected_song() and self._order(self.singer_table.selected_song()))
        b2 = QPushButton("立即播放")
        b2.clicked.connect(lambda: self.singer_table.selected_song() and self.controller.play_immediately(self.singer_table.selected_song()))
        self.singer_song_page = 0
        prev_b = QPushButton("上一页")
        prev_b.clicked.connect(lambda: self._load_singer_songs(self.singer_song_page - 1))
        next_b = QPushButton("下一页")
        next_b.clicked.connect(lambda: self._load_singer_songs(self.singer_song_page + 1))
        self.singer_song_page_label = QLabel("")
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch(1)
        row.addWidget(prev_b)
        row.addWidget(self.singer_song_page_label)
        row.addWidget(next_b)
        right.addLayout(row)
        box.addLayout(right, 3)
        self.singer_page = 0
        self._singers = []
        return w

    def _build_settings_tab(self):
        w = QWidget()
        box = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(QLabel("歌曲缓存目录"))
        self.cache_edit = QLineEdit(self.cfg.get("cache_dir", ""))
        row.addWidget(self.cache_edit, 1)
        b_browse = QPushButton("浏览…")
        b_browse.clicked.connect(self._browse_cache)
        row.addWidget(b_browse)
        box.addLayout(row)

        # 本地歌曲目录（mac v1.1 / Windows v1.5.7）
        row = QHBoxLayout()
        row.addWidget(QLabel("本地歌曲目录"))
        self.local_edit = QLineEdit(self.cfg.get("local_dir", ""))
        self.local_edit.setPlaceholderText("填本地 MV 文件夹路径，保存后自动扫描入库")
        row.addWidget(self.local_edit, 1)
        b_browse_local = QPushButton("浏览…")
        b_browse_local.clicked.connect(self._browse_local)
        row.addWidget(b_browse_local)
        b_rescan = QPushButton("重新扫描")
        b_rescan.clicked.connect(self._rescan_local)
        row.addWidget(b_rescan)
        box.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("取址分辨率"))
        self.res_combo = QComboBox()
        self.res_combo.addItems(["720", "1080"])
        self.res_combo.setCurrentText(str(self.cfg.get("resolution", "720")))
        row.addWidget(self.res_combo)
        row.addWidget(QLabel("声道模式"))
        self.chan_combo = QComboBox()
        self.chan_combo.addItems(["自动", "左伴右原", "右伴左原", "立体声"])
        self.chan_combo.setCurrentText(self.cfg.get("channel_mode", "自动"))
        row.addWidget(self.chan_combo)
        row.addStretch(1)
        box.addLayout(row)

        # v1.5.5：界面皮肤 + 闲置自动随机播放
        row = QHBoxLayout()
        row.addWidget(QLabel("界面皮肤"))
        self.skin_combo = QComboBox()
        self.skin_combo.addItems(SKIN_NAMES)
        self.skin_combo.setCurrentText(self.cfg.get("skin") or "深色金")
        self.skin_combo.currentTextChanged.connect(self._on_skin_changed)
        row.addWidget(self.skin_combo)
        self.auto_random_check = QCheckBox("无人点歌时自动随机播放已点歌曲")
        self.auto_random_check.setChecked(bool(self.cfg.get("auto_random", True)))
        row.addWidget(self.auto_random_check)
        row.addStretch(1)
        box.addLayout(row)

        row = QHBoxLayout()
        self.db_label = QLabel("曲库：—")
        row.addWidget(self.db_label)
        b_update = QPushButton("检查曲库更新")
        b_update.clicked.connect(self._manual_catalog_update)
        row.addWidget(b_update)
        row.addStretch(1)
        box.addLayout(row)

        # v1.5.7/Mac v1.3：软件自动更新（双平台检查 GitHub 新版）
        row = QHBoxLayout()
        row.addWidget(QLabel(f"软件版本：v{VERSION}"))
        self.auto_update_check = QCheckBox("启动时自动检查软件更新")
        self.auto_update_check.setChecked(bool(self.cfg.get("auto_update_check", True)))
        row.addWidget(self.auto_update_check)
        b_check_update = QPushButton("检查软件更新")
        b_check_update.clicked.connect(
            lambda: self.controller.check_update_async(manual=True))
        row.addWidget(b_check_update)
        row.addStretch(1)
        box.addLayout(row)

        # v1.5.8：扫码点歌开关（局域网服务；首次开防火墙弹窗请点允许）
        row = QHBoxLayout()
        self.remote_check = QCheckBox("开启扫码点歌（手机扫码搜歌、点歌）")
        self.remote_check.setChecked(bool(self.cfg.get("remote_enabled", True)))
        row.addWidget(self.remote_check)
        row.addWidget(QLabel(
            "手机和电脑需在同一局域网；首次使用若系统防火墙弹窗请点「允许」"
            if _IS_DARWIN else
            "手机和电脑需在同一局域网；首次使用防火墙弹窗请点「允许访问」"))
        row.addStretch(1)
        box.addLayout(row)

        b_save = QPushButton("保存设置")
        b_save.clicked.connect(self._save_settings)
        box.addWidget(b_save)
        box.addStretch(1)
        return w

    def _build_about_tab(self):
        w = QWidget()
        box = QVBoxLayout(w)
        info = QLabel(
            f"{APP_TITLE} v{VERSION}\n\n"
            "本程序是安卓开源版「麦动KTV」的 Windows 衍生版，协议与曲库来源与原版一致。\n"
            "原作者：杨家三郎（麦动开发者）\n"
            "原项目：https://github.com/ktv668899/maidong-ktv\n"
            "　　　　https://gitee.com/weishilong/maidong-ktv\n\n"
            "本衍生版免费、开源、禁止商用。许可证全文如下："
        )
        info.setWordWrap(True)
        box.addWidget(info)
        lic = QTextEdit()
        lic.setReadOnly(True)
        lic.setPlainText(license_text())
        box.addWidget(lic, 1)
        b_check_update = QPushButton("检查软件更新")
        b_check_update.clicked.connect(
            lambda: self.controller.check_update_async(manual=True))
        box.addWidget(b_check_update)
        return w

    # ── 控制器信号 ──
    def _connect_controller(self):
        c = self.controller
        c.queue_changed.connect(self._refresh_queue)
        c.state_changed.connect(self._refresh_now)
        c.play_now.connect(self._play_local)
        c.download_progress.connect(self._on_dl_progress)
        c.download_done.connect(lambda s, p: self.statusBar().showMessage(f"下载完成：{s.get('title', '')}"))
        c.download_failed.connect(self._on_dl_failed)
        c.skip_failed.connect(self._on_skip_failed)
        c.catalog_progress.connect(self._on_catalog_progress)
        c.catalog_done.connect(self._on_catalog_done)
        c.status_msg.connect(lambda m: self.statusBar().showMessage(m))
        c.local_changed.connect(self._on_local_changed)
        c.history_changed.connect(self._refresh_history)
        c.update_available.connect(self._on_update_available)
        c.update_status.connect(
            lambda m: QMessageBox.information(self, "检查软件更新", m))
        c.update_progress.connect(self._on_update_progress)
        c.update_downloaded.connect(self._on_update_downloaded)
        c.update_failed.connect(self._on_update_failed)
        c.update_installed.connect(self._on_update_installed)

    # ── 初始化 ──
    def _init_player_and_db(self):
        try:
            self.player = Player(
                self.video_widget, self.controller,
                on_end_file=lambda: self.controller.play_next(),
                on_file_loaded=self._on_file_loaded,
            )
            self.player.set_volume(int(self.cfg.get("music_volume", 85)))
            log("[player] mpv created")
        except Exception as e:
            log(f"[player] mpv create failed {type(e).__name__}: {e}")
            # v1.5.2：mpv-2.dll 是 shinchiro mingw/UCRT 构建，不依赖 VC++ 运行库；
            # 实测唯一非系统直接导入是 vulkan-1.dll（显卡驱动/Vulkan Runtime
            # 提供），干净 Windows 或精简学校镜像上缺失会导致加载失败；仍失败
            # 时给用户明确指引而非只贴 ctypes 原文。
            _err_txt = str(e)
            _hint = ""
            if _IS_DARWIN and any(
                k in _err_txt
                for k in ("libmpv", "could not load", "find_library", "mpv")
            ):
                _hint = (
                    "\n\n可能原因：本机缺少 mpv 播放器库 libmpv.2.dylib。"
                    "\n请在终端安装后重试：brew install mpv"
                )
            elif any(k in _err_txt for k in ("mpv-2.dll", "vulkan", "vcruntime", "msvcp", "concrt", "could not load")):
                _hint = (
                    "\n\n可能原因：本机缺少 mpv 播放器所需的系统组件"
                    "（Vulkan 加载器 vulkan-1.dll，或 Microsoft Visual C++ 运行库）。"
                    "\n请先更新显卡驱动；仍不行再安装官方运行库后重试：\n"
                    "https://aka.ms/vs/17/release/vc_redist.x64.exe\n"
                    "（Microsoft Visual C++ Redistributable，x64）"
                )
            QMessageBox.critical(self, "播放器初始化失败", f"mpv 播放器初始化失败：{e}{_hint}\n请查看日志：{LOG_PATH}")
            return
        if not os.path.exists(os.path.join(DATA_DIR, "muse.db")):
            ret = QMessageBox.question(
                self, "首次使用",
                "需要先下载曲库（约 430MB，解压后约 1GB），下载后才能搜歌点歌。现在下载吗？",
            )
            if ret == QMessageBox.Yes:
                self.dl_progress.setVisible(True)
                self.controller.start_catalog_download()
            else:
                self.statusBar().showMessage("未下载曲库，可在「设置」里检查更新下载")
        else:
            self.controller.db.open()
            # v1.5.4：旧库（同步换库前就已存在的那份）也需要补一次查询索引，
            # 后台建，不堵界面；建好后写标记，下次启动跳过。
            threading.Thread(target=self.controller.db.ensure_perf_indexes, daemon=True).start()
            self._refresh_db_label()
            self._load_hot(0)
            self._load_languages()
            self._load_singers(0)
            self.controller.check_catalog_update_async()
        # 本地曲库——先显示上次入库内容，再后台扫描同步（双端）
        self._do_local_search(0)
        self.controller.start_local_scan(quiet_if_unset=True)
        self._refresh_history()
        # v1.5.8：扫码点歌服务（默认开，设置可关；只绑局域网）
        self._start_remote()
        # v1.5.7：启动后台检查软件更新（可关；连不上静默，不打扰）
        if self.cfg.get("auto_update_check", True):
            QTimer.singleShot(
                5000, lambda: self.controller.check_update_async(manual=False))
        # v1.1：恢复已点列表并从上次歌曲/进度续播
        current, position = self.controller.restore_state()
        if current:
            self._pending_seek = position
            self._pending_seek_song_id = current.get("id")
            self.statusBar().showMessage(f"已恢复上次播放：{current.get('title', '')}")
            self.controller.ensure_and_play(current)

    def _refresh_db_label(self):
        v = self.controller.catalog.local_version() or "未知"
        n = self.controller.db.song_count() if self.controller.db.open() else 0
        self.db_label.setText(f"曲库：版本 {v}，共 {n} 首")

    # ── 数据加载 ──
    def _load_hot(self, page):
        if page < 0:
            return
        if not self.controller.db.open():
            return
        songs = self.controller.db.hot_songs(page * PAGE_SIZE, PAGE_SIZE)
        if not songs and page > 0:
            return
        self.hot_page = page
        self.hot_table.set_songs(songs)
        self.hot_page_label.setText(page_label_text(page, self.controller.db.song_count()))

    def _do_search(self, page):
        if page < 0:
            return
        kw = self.search_input.text().strip()
        if not kw or not self.controller.db.open():
            return
        if self.rb_singer.isChecked():
            songs = self.controller.db.search_songs_by_singer(kw, page * PAGE_SIZE, PAGE_SIZE)
            total = self.controller.db.count_search_songs_by_singer(kw)
        else:
            songs = self.controller.db.search_songs(kw, page * PAGE_SIZE, PAGE_SIZE)
            total = self.controller.db.count_search_songs(kw)
        if not songs and page > 0:
            return
        self.search_page = page
        self.search_table.set_songs(songs)
        self.search_page_label.setText(f"{page_label_text(page, total)}（共 {total} 条）")

    def _load_languages(self):
        langs = ["全部"] + self.controller.db.languages()
        self.lang_list.clear()
        self.lang_list.addItems(langs)
        pls = self.controller.db.playlists(0, 200)
        self._playlists = pls
        self.playlist_list.clear()
        self.playlist_list.addItems([p["name"] for p in pls])
        if langs:
            self.lang_list.setCurrentRow(0)

    def _load_category(self, page):
        lang = self.lang_list.currentItem().text() if self.lang_list.currentItem() else "全部"
        self.cat_mode = ("lang", lang)
        self.cat_page = page
        songs = self.controller.db.songs_by_language(lang, page * PAGE_SIZE, PAGE_SIZE)
        self.cat_table.set_songs(songs)
        self.cat_page_label.setText(page_label_text(page, self.controller.db.count_songs_by_language(lang)))

    def _load_playlist(self, page):
        row = self.playlist_list.currentRow()
        if row < 0 or not getattr(self, "_playlists", None):
            return
        pid = self._playlists[row]["id"]
        self.cat_mode = ("playlist", pid)
        self.cat_page = page
        songs = self.controller.db.songs_in_playlist(pid, page * PAGE_SIZE, PAGE_SIZE)
        self.cat_table.set_songs(songs)
        self.cat_page_label.setText(page_label_text(page, self.controller.db.count_songs_in_playlist(pid)))

    # ── 歌手 ──
    def _singer_category(self):
        idx = self.singer_cat_combo.currentIndex() if hasattr(self, "singer_cat_combo") else 0
        if 0 <= idx < len(core.SINGER_CATEGORIES):
            return core.SINGER_CATEGORIES[idx][0]
        return "all"

    def _load_singers(self, page):
        if page < 0 or not self.controller.db.open():
            return
        kw = self.singer_search.text().strip()
        cat = self._singer_category()
        singers = self.controller.db.singers(kw, page * PAGE_SIZE, PAGE_SIZE, cat)
        if not singers and page > 0:
            return
        self.singer_page = page
        self._singers = singers
        self.singer_list.clear()
        self.singer_list.addItems(
            [f"{s['name']}（{s['songCount']} 首）" for s in singers]
        )
        self.singer_page_label.setText(page_label_text(page, self.controller.db.count_singers(kw, cat)))
        if singers:
            self.singer_list.setCurrentRow(0)

    def _load_singer_songs(self, page):
        row = self.singer_list.currentRow()
        if row < 0 or not getattr(self, "_singers", None) or page < 0:
            return
        singer = self._singers[row]
        songs = self.controller.db.songs_by_singer_id(singer["id"], page * PAGE_SIZE, PAGE_SIZE)
        if not songs and page > 0:
            return
        self.singer_song_page = page
        self.singer_table.set_songs(songs)
        total = self.controller.db.count_songs_by_singer_id(singer["id"])
        self.singer_song_page_label.setText(f"{singer['name']} {page_label_text(page, total)}")

    def _cat_page(self, delta):
        page = max(0, self.cat_page + delta)
        mode, key = self.cat_mode
        if mode == "lang":
            songs = self.controller.db.songs_by_language(key, page * PAGE_SIZE, PAGE_SIZE)
            total = self.controller.db.count_songs_by_language(key)
        else:
            songs = self.controller.db.songs_in_playlist(key, page * PAGE_SIZE, PAGE_SIZE)
            total = self.controller.db.count_songs_in_playlist(key)
        if not songs and delta > 0:
            return
        self.cat_page = page
        self.cat_table.set_songs(songs)
        self.cat_page_label.setText(page_label_text(page, total))

    # ── 点歌/队列 ──
    def _order(self, song, quiet=False):
        ok, msg = self.controller.add_to_queue(song)
        self.statusBar().showMessage(msg if ok else f"{msg}：{song.get('title', '')}")
        if ok:
            self.controller._cache_songs([song])

    def _refresh_queue(self):
        self.queue_list.clear()
        for i, s in enumerate(self.controller.queue):
            prefix = "下一首 · " if i == 0 else f"{i + 1}. "
            item = self.queue_list.addItem(f"{prefix}{s.get('title', '')} - {s.get('singer', '')}")
            if i == 0:
                it = self.queue_list.item(0)
                if it is not None:
                    from PySide6.QtGui import QColor

                    # v1.5.5：下一首高亮色跟皮肤走
                    it.setForeground(QColor(skin_tokens(self._skin_name)["ACCENT_TEXT"]))
        self.queue_title.setText(f"已点列表（{len(self.controller.queue)} 首）")
        self._refresh_now()

    def _queue_top(self):
        row = self.queue_list.currentRow()
        if 0 <= row < len(self.controller.queue):
            self.controller.move_to_next(self.controller.queue[row]["id"])

    def _queue_del(self):
        row = self.queue_list.currentRow()
        if 0 <= row < len(self.controller.queue):
            self.controller.remove_from_queue(self.controller.queue[row]["id"])

    def _refresh_now(self):
        cur = self.controller.current
        # mac v1.1：本地歌单音轨无原唱/伴唱切换，按钮置灰并提示
        if hasattr(self, "btn_vocal"):
            is_local = bool(cur and str(cur.get("id", "")).startswith("local:"))
            self.btn_vocal.setEnabled(not is_local)
            self.btn_vocal.setToolTip("本地 MV 为单音轨，无原唱/伴唱切换" if is_local else "")
        nxt = self.controller.queue[0] if self.controller.queue else None
        self.now_label.setText(
            f"正在播放：{cur.get('title', '')} - {cur.get('singer', '')}" if cur else "未播放"
        )
        cur_txt = f"{cur.get('title', '')} - {cur.get('singer', '')}" if cur else "—"
        nxt_txt = f"{nxt.get('title', '')} - {nxt.get('singer', '')}" if nxt else "—"
        self.header_label.setText(f"当前：{cur_txt}　　下一首：{nxt_txt}")
        # v1.5.8：全屏滚动字幕文本（无下一曲时只显示正在播放）
        if hasattr(self, "marquee"):
            if cur and nxt:
                self.marquee.set_text(
                    f"正在播放：{cur_txt}　　下一曲：{nxt_txt}")
            elif cur:
                self.marquee.set_text(f"正在播放：{cur_txt}")
            else:
                self.marquee.set_text("")

    # ── 播放 ──
    def _play_local(self, song):
        path = song.get("localPath") or self.controller.cache_path(song)
        if not self.player or not os.path.isfile(path):
            return
        # v1.5.5：一首歌开始播就记入已点历史（闲置自动随机播放的来源）
        self.controller.record_played(song)
        log(f"[player] play {song.get('title')} file={os.path.basename(path)}")
        self._disp_pct = 0
        self.progress.setValue(0)
        self._load_lyrics(path)
        self.player.load(path)
        self.player.set_pause(False)
        self.controller.playing = True
        self._refresh_now()

    def _on_file_loaded(self):
        cur = self.controller.current
        # 关窗 teardown 期间文件刚好加载完：mpv 正在 terminate，此时再读
        # track-list/切音轨会撞 access violation——直接跳过（冒烟实测抓到）。
        if self.controller.shutting_down:
            return
        if self.player and cur:
            self.player.apply_vocal(cur)
            # 续播 seek 只对恢复的那首歌生效：恢复后用户又点了别的歌时，
            # 旧进度绝不能套到新歌头上（mac v1.1 冒烟实测：190.2s 被误用于
            # 新点的本地歌，随后一条 mpv 命令报 -12 失败、连播卡死）。
            if self._pending_seek > 1 and cur.get("id") == self._pending_seek_song_id:
                self.player.seek(self._pending_seek)
                log(f"[player] resume seek to {self._pending_seek:.1f}s")
            self._pending_seek = 0.0
            self._pending_seek_song_id = None

    def _toggle_pause(self):
        if not self.player:
            return
        if self.controller.current is None and self.controller.queue:
            self.controller.play_next()
            return
        self.player.toggle_pause()
        self.controller.playing = self.player.playing

    def _replay(self):
        if self.player:
            self.player.replay()

    def _toggle_vocal(self):
        self.cfg["vocal_original"] = not bool(self.cfg.get("vocal_original", True))
        save_config(self.cfg)
        self._refresh_vocal_btn()
        if self.player and self.controller.current:
            self.player.apply_vocal(self.controller.current)

    def _refresh_vocal_btn(self):
        self.btn_vocal.setText("原唱" if self.cfg.get("vocal_original", True) else "伴唱")

    def _volume_changed(self, v):
        self.cfg["music_volume"] = int(v)
        save_config(self.cfg)
        if self.player:
            self.player.set_volume(int(v))

    def _seek_released(self):
        self._seeking = False
        self._disp_pct = self.progress.value()
        if self.player:
            # 按百分比 seek，与进度条显示同源（percent-pos），不受 TS 时长估算误差影响
            self.player.seek_percent(self.progress.value() / 10.0)

    def _load_lyrics(self, media_path):
        lrc = os.path.splitext(media_path)[0] + ".lrc"
        self.lyric_lines = parse_lrc(lrc) if os.path.isfile(lrc) else []
        self.lyric_cur.setText("暂无歌词" if not self.lyric_lines else "")
        self.lyric_next.setText("")

    def _on_tick(self):
        if not self.player:
            return
        dur = self.player.duration
        pos = self.player.time_pos
        self.time_label.setText(f"{fmt_time(pos)} / {fmt_time(dur)}")
        if not self._seeking:
            # 进度以 mpv percent-pos 为准（与 seek 同源）；源 TS 时间戳不规则会让
            # 原始值小幅回跳，同文件内做单调钳制，seek/切歌时由 _disp_pct 重置放行。
            pct = self.player.percent_pos
            if pct is not None:
                val = max(0, min(1000, int(pct * 10)))
            elif dur > 0:
                val = max(0, min(1000, int(pos * 1000 / dur)))
            else:
                val = self._disp_pct
            if val < self._disp_pct - 30:  # 明显回退（seek/切歌）才跟随
                self._disp_pct = val
            elif val > self._disp_pct:
                self._disp_pct = val
            self.progress.setValue(self._disp_pct)
        self.controller.playing = self.player.playing
        # 续播状态：进度节流写盘（save_state 内部 2 秒节流）
        if self.controller.current:
            self.controller.position = pos
            self.controller.save_state()
        # 播放稳定性日志：播放中每 30 秒记一次丢帧/A-V 偏差（诊断卡顿用）
        self._stats_tick += 1
        if self._stats_tick >= 120 and self.controller.current and self.player.playing and pos > 0:
            self._stats_tick = 0
            st = self.player.stats()
            log(f"[stats] pos={pos:.1f} drops={st['drops']} dec_drops={st['dec_drops']} "
                f"delayed={st['delayed']} avsync={st['avsync']:+.3f} asc={st['asc']:.3f} hwdec={st['hwdec']} mpverr={st['mpv_err']}")
        # v1.5.5：闲置自动随机播放——无人点歌、当前无歌、队列空、未在播、
        # 且开关打开、历史非空时，闲置满 60 秒后随机播一首已点过的歌。
        # 用户一点歌（队列非空或正在播）立刻重置计时，绝不抢正在播的歌；
        # 自动播出的歌播完后重新进入闲置计时，下一首继续随机。
        if self.cfg.get("auto_random", True) and not self.controller.shutting_down:
            _idle = (
                self.controller.current is None
                and not self.controller.queue
                and not self.player.playing
                and not self.controller._downloading
            )
            if _idle:
                if self._idle_since is None:
                    self._idle_since = time.time()
                elif time.time() - self._idle_since >= IDLE_AUTOPLAY_SECONDS:
                    self._idle_since = None
                    _song = self.controller.pick_random_history()
                    if _song is not None:
                        log(f"[autoplay] idle {IDLE_AUTOPLAY_SECONDS}s, random play: {_song.get('title')} - {_song.get('singer', '')}")
                        self.controller.play_immediately(_song)
            else:
                self._idle_since = None
        # v1.5.8 全屏：功能栏在顶部，鼠标移到顶部唤出、闲置 3 秒自动隐藏
        # （光标轮询，mpv 嵌入窗口不转发鼠标事件；滚动字幕常驻显示）
        if self._is_fullscreen:
            from PySide6.QtGui import QCursor

            cur_pos = QCursor.pos()
            moved = self._last_cursor_pos is not None and cur_pos != self._last_cursor_pos
            in_top_zone = cur_pos.y() - self.geometry().top() <= 140
            if moved and in_top_zone:
                self._cursor_idle_s = 0.0
                if not self.ctrl_widget.isVisible():
                    self.ctrl_widget.setVisible(True)
            else:
                self._cursor_idle_s += 0.25
                if self._cursor_idle_s >= 3.0 and self.ctrl_widget.isVisible():
                    self.ctrl_widget.setVisible(False)
            self._last_cursor_pos = cur_pos
        if self.lyric_lines:
            ms = int(pos * 1000)
            cur_idx = -1
            for i, (t, _txt) in enumerate(self.lyric_lines):
                if t <= ms:
                    cur_idx = i
                else:
                    break
            if cur_idx >= 0:
                self.lyric_cur.setText(self.lyric_lines[cur_idx][1])
                nxt = self.lyric_lines[cur_idx + 1][1] if cur_idx + 1 < len(self.lyric_lines) else ""
                self.lyric_next.setText(nxt)

    # ── 全屏（v1.1） ──
    def _toggle_fullscreen(self):
        if self._is_fullscreen:
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self):
        self._is_fullscreen = True
        self.tabs.setVisible(False)
        self.side_widget.setVisible(False)
        self.header_bar.setVisible(False)
        self.statusBar().setVisible(False)
        self.dl_progress.setVisible(False)
        # v1.5.8：功能栏移到顶部（像安卓版），其下滚动字幕常驻
        if self._root_layout is not None:
            self._root_layout.removeWidget(self.ctrl_widget)
            self._root_layout.insertWidget(0, self.ctrl_widget)
        self.marquee.setVisible(True)
        self._refresh_now()
        self.ctrl_widget.setVisible(True)
        self._cursor_idle_s = 0.0
        self.showFullScreen()
        log("[ui] enter fullscreen")

    def _exit_fullscreen(self):
        self._is_fullscreen = False
        self.showNormal()
        self.tabs.setVisible(True)
        self.side_widget.setVisible(True)
        self.header_bar.setVisible(True)
        self.statusBar().setVisible(True)
        # v1.5.8：功能栏回到底部，滚动字幕隐藏（窗口模式布局不变）
        self.marquee.setVisible(False)
        if self._root_layout is not None:
            self._root_layout.removeWidget(self.ctrl_widget)
            self._root_layout.insertWidget(
                self._root_layout.count() - 1, self.ctrl_widget)
        self.ctrl_widget.setVisible(True)
        log("[ui] exit fullscreen")

    # ── 播放画面分离 / 合回（v1.5.5） ──
    def _toggle_detach(self):
        if self._video_detached:
            self._reattach_video()
        else:
            self._detach_video()

    def _detach_video(self):
        if not self.player:
            return
        win = DetachedVideoWindow(self._reattach_video)
        win.show()
        if not self.player.set_video_widget(win.video):
            win.close()
            self.statusBar().showMessage("分离画面失败（播放器不支持切换）")
            return
        self._video_window = win
        self._detached_video = win.video
        self._video_detached = True
        self.btn_detach.setText("合回画面")
        self.statusBar().showMessage("播放画面已分离，可拖动、改大小；关掉该窗口即合回")
        log("[ui] video detached")

    def _reattach_video(self):
        if not self._video_detached:
            return
        # 先改标志再关窗口：关窗口会回调本方法，标志已是 False 不会递归。
        self._video_detached = False
        if self.player:
            self.player.set_video_widget(self.video_widget)
        if self._video_window is not None:
            w, self._video_window = self._video_window, None
            try:
                w.close()
            except Exception:
                pass
        self._detached_video = None
        self.btn_detach.setText("分离画面")
        self.statusBar().showMessage("播放画面已合回主窗口")
        log("[ui] video reattached")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F11:
            self._toggle_fullscreen()
            event.accept()
            return
        if event.key() == Qt.Key_Escape and self._is_fullscreen:
            self._exit_fullscreen()
            event.accept()
            return
        if event.key() == Qt.Key_Space:
            self._toggle_pause()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event):
        if obj is self.video_widget and event.type() == event.Type.MouseButtonDblClick:
            self._toggle_fullscreen()
            return True
        return super().eventFilter(obj, event)

    # ── 下载/曲库进度 ──
    def _on_dl_progress(self, song_id, pct):
        self.dl_progress.setVisible(True)
        self.dl_progress.setValue(pct)
        cur = self.controller.current
        title = cur.get("title", "") if cur else ""
        self.statusBar().showMessage(f"正在下载：{title} {pct}%")
        if pct >= 100:
            self.dl_progress.setVisible(False)

    def _on_dl_failed(self, song, msg):
        # v1.5.6：下载失败只在状态栏大白话提示，不再弹模态框打断唱歌；
        # 当前歌最终失败时控制器另发 skip_failed 自动切下一首。
        self.dl_progress.setVisible(False)
        self.statusBar().showMessage(msg)

    def _on_skip_failed(self, song):
        cur = self.controller.current
        if cur and cur.get("id") == song.get("id"):
            self.controller.play_next()

    def _on_catalog_progress(self, pct, detail):
        self.dl_progress.setVisible(True)
        self.dl_progress.setValue(pct)
        self.statusBar().showMessage(detail or f"正在下载曲库 {pct}%")

    def _on_catalog_done(self, ok, msg):
        self.dl_progress.setVisible(False)
        self.statusBar().showMessage(msg)
        if ok:
            self._refresh_db_label()
            self._load_hot(0)
            self._load_languages()
            self._load_singers(0)
        else:
            QMessageBox.warning(self, "曲库下载失败", msg)

    def _manual_catalog_update(self):
        self.dl_progress.setVisible(True)
        self.controller.start_catalog_download()

    # ── 扫码点歌（v1.5.8） ──
    def _start_remote(self):
        if not self.cfg.get("remote_enabled", True):
            return
        url = self.remote.start()
        if url:
            self.statusBar().showMessage(f"扫码点歌已开启：{url}")
        else:
            self.statusBar().showMessage(
                "扫码点歌未能启动（没找到局域网地址或端口被占用）")

    def _show_remote_dialog(self):
        from PySide6.QtWidgets import QDialog, QDialogButtonBox

        if not self.cfg.get("remote_enabled", True):
            QMessageBox.information(
                self, "扫码点歌",
                "扫码点歌服务已关闭。\n请在「设置」里勾选「开启扫码点歌」并保存后重试。")
            return
        url = self.remote.url or self.remote.start()
        dlg = QDialog(self)
        dlg.setWindowTitle("扫码点歌")
        box = QVBoxLayout(dlg)
        if url:
            try:
                qr_label = QLabel()
                qr_label.setPixmap(qr_pixmap(url, 320))
                qr_label.setAlignment(Qt.AlignCenter)
                box.addWidget(qr_label)
            except Exception as e:
                log(f"[remote] qr render failed {type(e).__name__}: {e}")
            addr = QLabel(f"手机扫码，或在浏览器打开：\n{url}")
            addr.setAlignment(Qt.AlignCenter)
            addr.setStyleSheet("font-size:17px; font-weight:bold;")
            box.addWidget(addr)
            hint = QLabel(
                "手机和电脑要在同一个 WiFi/局域网。\n"
                + ("首次使用若 macOS 防火墙弹窗问是否允许接受传入连接，"
                   "请点「允许」。" if _IS_DARWIN else
                   "首次使用若 Windows 防火墙弹窗，请点「允许访问」。"))
            hint.setAlignment(Qt.AlignCenter)
            box.addWidget(hint)
        else:
            box.addWidget(QLabel(
                "扫码点歌未能启动：没找到局域网地址，或端口被占用。\n"
                "请确认电脑已连上局域网/WiFi 后重试。"))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dlg.reject)
        buttons.accepted.connect(dlg.accept)
        box.addWidget(buttons)
        dlg.exec()

    # ── 设置 ──
    def _browse_cache(self):
        d = QFileDialog.getExistingDirectory(self, "选择歌曲缓存目录", self.cache_edit.text())
        if d:
            self.cache_edit.setText(d)

    def _browse_local(self):
        d = QFileDialog.getExistingDirectory(self, "选择本地歌曲目录", self.local_edit.text())
        if d:
            self.local_edit.setText(d)

    def _save_settings(self):
        self.cfg["cache_dir"] = self.cache_edit.text().strip() or self.cfg["cache_dir"]
        _old_local_dir = (self.cfg.get("local_dir") or "").strip()
        if hasattr(self, "local_edit"):
            self.cfg["local_dir"] = self.local_edit.text().strip()
        if hasattr(self, "auto_update_check"):
            self.cfg["auto_update_check"] = bool(self.auto_update_check.isChecked())
        self.cfg["resolution"] = self.res_combo.currentText()
        self.cfg["channel_mode"] = self.chan_combo.currentText()
        # v1.5.5：皮肤与自动随机播放开关（皮肤换选时已立即生效+保存，这里再兜底存一次）
        if hasattr(self, "skin_combo"):
            self.cfg["skin"] = self.skin_combo.currentText()
            self._apply_skin(self.cfg["skin"])
        if hasattr(self, "auto_random_check"):
            self.cfg["auto_random"] = bool(self.auto_random_check.isChecked())
        if hasattr(self, "remote_check"):
            self.cfg["remote_enabled"] = bool(self.remote_check.isChecked())
        save_config(self.cfg)
        # v1.5.8：扫码点歌开关保存后立即生效
        if self.cfg.get("remote_enabled", True):
            self._start_remote()
        else:
            self.remote.stop()
        os.makedirs(self.cfg["cache_dir"], exist_ok=True)
        if self.player and self.controller.current:
            self.player.apply_vocal(self.controller.current)
        self.statusBar().showMessage("设置已保存")
        # 本地目录改了就自动重新扫描入库
        if (self.cfg.get("local_dir") or "").strip() != _old_local_dir:
            self._refresh_local_label()
            self.controller.start_local_scan()

    def closeEvent(self, event):
        self.controller.shutting_down = True
        # v1.5.5：分离的播放画面窗口随主窗口一起关掉
        if self._video_window is not None:
            try:
                self._video_window.close()
            except Exception:
                pass
            self._video_window = None
        # 保存窗口几何 + 续播状态（当前歌曲/进度/已点列表）
        try:
            if not self._is_fullscreen:
                self.cfg["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
        except Exception:
            pass
        save_config(self.cfg)
        if self.player:
            self.controller.position = self.player.time_pos
        self.controller.save_state(force=True)
        log(f"[ui] close: state saved queue={len(self.controller.queue)} pos={self.controller.position:.1f}")
        try:
            self._heartbeat.stop()
        except Exception:
            pass
        try:
            self.remote.stop()
        except Exception:
            pass
        if self.player:
            self.player.terminate()
        super().closeEvent(event)


# ─────────────────────── --selftest ───────────────────────

def _selftest_download_probe(url, slog):
    """取址成功后的文件探活（只读前 64KB）；True=真歌文件可达。"""
    from urllib.parse import urlparse

    try:
        with core.direct_session().get(url, stream=True, timeout=30) as r:
            chunk = next(r.iter_content(65536), b"")
            slog(f"download probe HTTP {r.status_code} len={r.headers.get('Content-Length')} got={len(chunk)} host={urlparse(url).netloc}")
            if r.status_code != 200 or len(chunk) == 0:
                slog("FAIL download probe")
                return False
    except Exception as e:
        slog(f"FAIL download probe {type(e).__name__}: {e}")
        return False
    return True


def run_selftest():
    """无界面自测：曲库版本/下载、DB 搜索、取址、下载探活、mpv 初始化。退出码 0=通过。"""
    slog_path = os.path.join(DATA_DIR, "logs", "selftest.log")
    lines = []

    def slog(msg):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        lines.append(line)
        log(f"[selftest] {msg}")

    def finish(code):
        try:
            with open(slog_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + f"\nEXIT={code}\n")
        except OSError:
            pass
        return code

    t0 = time.time()
    slog(f"start version={VERSION} data_dir={DATA_DIR}")
    cfg = load_config()

    # 1) 远端曲库版本
    catalog = core.CatalogSync(DATA_DIR, logger=log)
    meta = catalog.fetch_remote_meta()
    if not meta:
        slog("FAIL catalog meta (login/sync)")
        return finish(1)
    slog(f"catalog remote version={meta['version']}")

    # 2) 本地曲库（缺失则下载，验证首次下载链路）
    db_path = os.path.join(DATA_DIR, "muse.db")
    if not os.path.exists(db_path):
        slog("local db missing, downloading...")
        try:
            last = [-10]

            def prog(pct, detail):
                if pct - last[0] >= 10 or detail:
                    last[0] = pct
                    slog(f"catalog download {pct}% {detail or ''}")

            catalog.download_and_install(on_progress=prog)
        except Exception as e:
            slog(f"FAIL catalog download {type(e).__name__}: {e}")
            return finish(1)
    db = core.MuseDb(db_path)
    if not db.open() or db.song_count() <= 0:
        slog("FAIL db open/count")
        return finish(1)
    slog(f"db OK songs={db.song_count()}")

    # 3) 搜索
    results = db.search_songs("偏爱", 0, 5)
    if not results:
        slog("FAIL search 偏爱 empty")
        return finish(1)
    song = results[0]
    slog(f"search OK first={song['title']}/{song['singer']} musicno={song['musicno']}")

    # 3b) 歌手列表 + 按歌手查歌（v1.1）
    singers = db.singers("", 0, 5)
    if not singers:
        slog("FAIL singers empty")
        return finish(1)
    s0 = singers[0]
    slog(f"singers OK first={s0['name']} songs={s0['songCount']}")
    ssongs = db.songs_by_singer_id(s0["id"], 0, 5)
    if not ssongs:
        slog("FAIL songs_by_singer_id empty")
        return finish(1)
    slog(f"singer songs OK n={len(ssongs)} first={ssongs[0]['title']}")

    # 3d) 分页总数（v1.4：歌手/搜索/分类/歌单计数与列表一致）
    n_singers = db.count_singers("")
    n_search = db.count_search_songs("偏爱")
    n_singer_songs = db.count_songs_by_singer_id(s0["id"])
    if n_singers < len(singers) or n_search < len(results) or n_singer_songs < len(ssongs):
        slog(f"FAIL counts singers={n_singers} search={n_search} singer_songs={n_singer_songs}")
        return finish(1)
    slog(f"counts OK singers={n_singers} search={n_search} singer_songs={n_singer_songs}")

    # 3f) 歌手分类（v1.5.5）+ 热门排序脏数据修复（v1.5.5.1）：
    # 各分类有结果、总数与列表一致、未知分类回退到全部；异常满分歌手按
    # 有效热度排序，真热门在前排、脏行沉底且不再混进热门分类。
    try:
        assert db.ensure_perf_indexes(), "singer rank build failed"
        n_hot = db.count_singers("", "hot")
        n_hkm = db.count_singers("", "hk_m")
        n_hkf = db.count_singers("", "hk_f")
        n_other = db.count_singers("", "other")
        assert n_hot > 1000 and n_hkm > 1000 and n_hkf > 1000 and n_other > 1000, (
            f"cat counts hot={n_hot} hk_m={n_hkm} hk_f={n_hkf} other={n_other}"
        )
        hk = db.singers("", 0, 3, "hk_m")
        assert hk, "hk_m singers empty"
        assert db.count_singers("周杰伦", "hk_m") >= 1, "周杰伦不在港台男"
        assert db.count_singers("", "bogus") == db.count_singers(""), "unknown category must fall back to all"
        assert db.singers("", 0, 1, "bogus")[0]["id"] == db.singers("", 0, 1)[0]["id"]
        top_all = db.singers("", 0, 10)
        top_hot = db.singers("", 0, 10, "hot")
        top_names = [r["name"] for r in top_all]
        assert all(r["hotScore"] < core.SINGER_HOT_SENTINEL for r in top_all + top_hot), "sentinel hot leaked to top"
        assert "邓丽君" in top_names and "刘德华" in top_names, f"true hot missing from top10: {top_names}"
        assert not ({"94836部队", "一生有你", "机务一中队", "常欢"} & set(top_names)), f"dirty sentinel in top10: {top_names}"
        dirty = db.singers("94836部队", 0, 5)
        assert dirty and dirty[0]["name"] == "94836部队" and dirty[0]["hotScore"] < core.SINGER_HOT_THRESHOLD, f"dirty effective hot wrong: {dirty}"
        assert db.count_singers("94836部队", "hot") == 0, "dirty sentinel still in hot category"
        assert db.count_singers("一生有你", "hot") == 0, "一生有你 still in hot category"
        slog(f"singer categories OK hot={n_hot} hk_m={n_hkm} hk_f={n_hkf} other={n_other} first_hk_m={hk[0]['name']}")
        slog("singer rank OK top10=" + ",".join(top_names))
    except Exception as e:
        slog(f"FAIL singer categories {type(e).__name__}: {e}")
        return finish(1)

    # 3g) 已点历史往返（v1.5.5：临时 HISTORY_PATH，不动用户真实 history）
    try:
        import tempfile

        tmpd = tempfile.mkdtemp(prefix="hist_selftest_")
        _old_hist = HISTORY_PATH
        globals()["HISTORY_PATH"] = os.path.join(tmpd, "played_history.json")
        try:
            ctl = Controller(cfg)
            assert ctl.pick_random_history() is None, "empty history must pick None"
            ctl.record_played(song)
            song2 = db.search_songs("后来", 0, 1)[0]
            ctl.record_played(song2)
            ctl.record_played(song)  # 重复记一次：去重后仍 2 首，song 回到最前
            assert len(ctl.played_history) == 2, f"history len={len(ctl.played_history)}"
            assert ctl.played_history[0]["id"] == song["id"]
            assert ctl.pick_random_history(exclude_id=song["id"])["id"] == song2["id"]
            ctl2 = Controller(cfg)
            assert len(ctl2.played_history) == 2 and ctl2.played_history[0]["id"] == song["id"], "history not persisted"
            # v1.5.7：时间戳 + 清空 + 旧格式（无 played_at）兼容迁移
            assert all(int(h.get("played_at") or 0) > 0 for h in ctl2.played_history), "played_at missing"
            ctl2.clear_history()
            assert ctl2.played_history == [] and Controller(cfg).played_history == [], "clear history failed"
            with open(globals()["HISTORY_PATH"], "w", encoding="utf-8") as f:
                json.dump([{"id": "old1", "title": "旧歌", "singer": "旧歌手"}], f, ensure_ascii=False)
            ctl3 = Controller(cfg)
            assert len(ctl3.played_history) == 1 and ctl3.played_history[0]["played_at"] == 0, "old history migration failed"
        finally:
            globals()["HISTORY_PATH"] = _old_hist
            shutil.rmtree(tmpd, ignore_errors=True)
        slog("played history roundtrip OK")
    except Exception as e:
        slog(f"FAIL played history {type(e).__name__}: {e}")
        return finish(1)

    # 3h) 皮肤（v1.5.5：至少 3 套，样式表无残留占位符）
    try:
        assert len(SKIN_NAMES) >= 3, f"skins={SKIN_NAMES}"
        for _name in SKIN_NAMES:
            _css = skin_stylesheet(_name)
            assert "@" not in _css, f"skin {_name} has leftover placeholder"
            assert skin_tokens(_name)["ACCENT"] in _css
        slog(f"skins OK {SKIN_NAMES}")
    except Exception as e:
        slog(f"FAIL skins {type(e).__name__}: {e}")
        return finish(1)

    # 3e) 本地曲库（mac v1.1：临时目录建两个假文件扫一遍，不碰真实本地目录与 local.db）
    try:
        import tempfile

        tmpd = tempfile.mkdtemp(prefix="local_selftest_")
        scan_dir = os.path.join(tmpd, "本地 MV 文件夹")
        os.makedirs(scan_dir)
        for _name in ("一路向北.mkv", "周杰伦 - 东风破.mp4"):
            with open(os.path.join(scan_dir, _name), "wb") as f:
                f.write(b"\x00" * 1024)
        lib = core.LocalLibrary(tmpd, logger=log)
        added, removed, total = lib.scan(scan_dir)
        assert (added, removed, total) == (2, 0, 2), f"scan got {(added, removed, total)}"
        hits = lib.search("东风破", 0, 5)
        assert len(hits) == 1 and hits[0]["singer"] == "周杰伦" and hits[0]["id"].startswith("local:"), f"search got {hits}"
        # v1.5.7：无歌手名前缀默认「未知歌手」（Windows 不乱认周杰伦）
        hits2 = lib.search("一路向北", 0, 5)
        assert len(hits2) == 1 and hits2[0]["singer"] == "未知歌手", f"default singer got {hits2}"
        assert lib.count_all() == 2 and lib.count_search("向北") == 1
        shutil.rmtree(tmpd, ignore_errors=True)
        slog("local library scan/search OK")
    except Exception as e:
        slog(f"FAIL local library {type(e).__name__}: {e}")
        return finish(1)

    # 3i) 公告拦截（v1.5.6：URL 校验、源列表、缓存清理、取址换源）
    try:
        import tempfile

        mno = song["musicno"]
        assert core.validate_song_url(f"http://cdn.example.com/cloud-song/{mno}.ts?x=1", mno)
        assert not core.validate_song_url("http://wb66.cn/abc/10188555.ts", mno), "announcement url accepted"
        assert not core.validate_song_url(f"http://x.wb66.cn/{mno}.ts", mno), "announcement subdomain accepted"
        assert not core.validate_song_url("http://cdn.example.com/cloud-song/99999999.ts", mno), "wrong musicno accepted"
        # v1.5.8 源池：w345.my 主源，e.ac19.cn 后备，历史上出过真歌的
        # 源全在池里快速轮转（试用窗口轮转时靠轮转命中活源）
        assert core.DEFAULT_HOSTS[0] == "http://w345.my", f"hosts={core.DEFAULT_HOSTS}"
        assert core.DEFAULT_HOSTS[1] == "http://e.ac19.cn", f"hosts={core.DEFAULT_HOSTS}"
        assert len(core.DEFAULT_HOSTS) >= 5, f"hosts={core.DEFAULT_HOSTS}"
        assert not core.validate_song_url(f"http://gz.ac16.vip/{mno}.ts", mno), "ad url accepted"
        # v1.5.8：文件 404/公告判为源已死（换源不耗尝试次数），超时不算
        import requests as _rq2

        _resp = _rq2.Response()
        _resp.status_code = 404
        assert core.is_source_dead_error(_rq2.HTTPError(response=_resp))
        assert core.is_source_dead_error(core.AnnouncementFileError("x"))
        assert not core.is_source_dead_error(_rq2.Timeout("x"))
        assert core.RESOLVE_TIMEOUT_S <= 5
        # 取址换源：第一源发公告地址必须被拒并沉底，第二源真歌地址通过
        rsv = core.SongUrlResolver(logger=log)
        _hosts = list(rsv.hosts)
        rsv._fetch_token = lambda host: "tok"
        rsv._fetch_song_url = lambda host, token, musicno, resolution: (
            "http://wb66.cn/abc/10188555.ts" if host == _hosts[0]
            else f"http://cdn.example.com/cloud-song/{musicno}.ts")
        got = rsv.resolve(mno, "720")
        assert got.endswith(f"/{mno}.ts"), f"resolve returned {got}"
        assert rsv.hosts[-1] == _hosts[0] and rsv.last_host == _hosts[1], f"host order {rsv.hosts}"
        # 缓存清理：只删顶层精确大小的 .ts
        tmpd = tempfile.mkdtemp(prefix="announce_selftest_")
        try:
            def _mk(name, size):
                with open(os.path.join(tmpd, name), "wb") as f:
                    f.truncate(size)
            _mk("111.ts", core.ANNOUNCE_FILE_SIZE)       # 公告污染，应删
            _mk("222.ts", core.ANNOUNCE_FILE_SIZE - 512)  # 真歌大小，应留
            _mk("333.mp4", core.ANNOUNCE_FILE_SIZE)       # 非 .ts，应留
            os.makedirs(os.path.join(tmpd, "sub"))
            with open(os.path.join(tmpd, "sub", "444.ts"), "wb") as f:
                f.truncate(core.ANNOUNCE_FILE_SIZE)       # 子目录，不扫，应留
            removed = core.cleanup_announcement_cache(tmpd, logger=log)
            assert [os.path.basename(p) for p in removed] == ["111.ts"], f"removed={removed}"
            assert os.path.exists(os.path.join(tmpd, "222.ts"))
            assert os.path.exists(os.path.join(tmpd, "333.mp4"))
            assert os.path.exists(os.path.join(tmpd, "sub", "444.ts"))
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)
        slog("announcement guard OK (url validate / host list / resolve fallback / cache cleanup)")
    except Exception as e:
        slog(f"FAIL announcement guard {type(e).__name__}: {e}")
        return finish(1)

    # 3j) 曲库断点续传（v1.5.7：本地 HTTP 服务器模拟中断→Range 续传→
    # MD5 校验安装；服务器不支持 Range 时降级整下）
    try:
        import gzip as _gzip
        import hashlib as _hashlib
        import tempfile
        import threading as _threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        payload_db = b"FAKE-MUSE-DB-" + os.urandom(2000000)
        payload_gz = _gzip.compress(payload_db)
        payload_md5 = _hashlib.md5(payload_gz).hexdigest().upper()
        seen_ranges = []
        state = {"drops_left": 1, "support_range": True}

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                seen_ranges.append(rng)
                if state["drops_left"] > 0 and not rng:
                    state["drops_left"] -= 1
                    cut = len(payload_gz) * 2 // 5
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload_gz)))
                    self.end_headers()
                    self.wfile.write(payload_gz[:cut])
                    self.wfile.flush()
                    self.connection.close()
                    return
                if rng and state["support_range"]:
                    start = int(rng.split("=")[1].split("-")[0])
                    body = payload_gz[start:]
                    self.send_response(206)
                    self.send_header("Content-Range",
                                     f"bytes {start}-{len(payload_gz)-1}/{len(payload_gz)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload_gz)))
                self.end_headers()
                self.wfile.write(payload_gz)

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        _threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}/muse.db.gz"
        tmpd = tempfile.mkdtemp(prefix="catalog_resume_selftest_")
        _orig_direct = core.direct_session
        try:
            import requests as _rq

            def _local_session():
                sess = _rq.Session()
                sess.trust_env = False
                return sess

            core.direct_session = _local_session
            cat = core.CatalogSync(tmpd, logger=log)
            cat.retry_sleep = lambda _s: None
            cat._login = lambda sess: "cookie"
            cat._sync_meta = lambda sess, cookie: {
                "url": url, "md5": payload_md5, "version": "999"}
            _path, _ver = cat.download_and_install()
            assert _ver == "999"
            with open(os.path.join(tmpd, "muse.db"), "rb") as f:
                assert f.read() == payload_db, "resumed db content mismatch"
            assert any(r and r.startswith("bytes=") for r in seen_ranges), \
                f"no Range resume seen: {seen_ranges}"
            assert not os.path.exists(os.path.join(tmpd, "muse.db.gz.download")), \
                "partial not cleaned after install"
            # 服务器不支持 Range：预置部分文件，应降级整下成功
            state["support_range"] = False
            seen_ranges.clear()
            with open(os.path.join(tmpd, "muse.db.gz.download"), "wb") as f:
                f.write(payload_gz[:1000])
            with open(os.path.join(tmpd, "muse.db.gz.download.meta.json"), "w") as f:
                json.dump({"version": "999", "md5": payload_md5}, f)
            cat.download_and_install()
            with open(os.path.join(tmpd, "muse.db"), "rb") as f:
                assert f.read() == payload_db, "no-range fallback content mismatch"
        finally:
            core.direct_session = _orig_direct
            server.shutdown()
            shutil.rmtree(tmpd, ignore_errors=True)
        slog("catalog resume OK (drop -> Range resume -> md5 install; no-range fallback)")
    except Exception as e:
        slog(f"FAIL catalog resume {type(e).__name__}: {e}")
        return finish(1)

    # 3k) 软件自动更新（v1.5.7：版本比较/资产识别/下载校验/取消）
    try:
        import tempfile
        import threading as _threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        assert core.version_newer("1.5.7", "1.5.6")
        assert core.version_newer("v1.6.0", "1.5.9")
        assert not core.version_newer("1.5.6", "1.5.6")
        assert not core.version_newer("1.5.5.1", "1.5.6")
        fake_releases = [
            {"tag_name": "Mac-9.9", "draft": False, "prerelease": False,
             "html_url": "https://example.com/mac", "body": "mac notes",
             "assets": [{"name": "MaidongKTV-Mac-v9.9.zip", "size": 10,
                         "browser_download_url": "https://example.com/mac.zip"}]},
            {"tag_name": "9.9.9", "draft": False, "prerelease": True,
             "html_url": "https://example.com/pre", "body": "pre",
             "assets": [{"name": "KTV-Windows.-v9.9.9.exe", "size": 10,
                         "browser_download_url": "https://example.com/pre.exe"}]},
            {"tag_name": "1.5.7", "draft": False, "prerelease": False,
             "html_url": "https://example.com/157", "body": "v1.5.7 notes",
             "assets": [{"name": "KTV-Windows.-v1.5.7.exe", "size": 12345,
                         "browser_download_url": "https://example.com/win157.exe"},
                        {"name": "MaidongKTV-Mac-v1.3.zip", "size": 10,
                         "browser_download_url": "https://example.com/mac13.zip"}]},
        ]
        info = core.select_windows_update(fake_releases, "1.5.6")
        assert info and info["version"] == "1.5.7" and info["size"] == 12345, f"select got {info}"
        assert core.select_windows_update(fake_releases, "1.5.7") is None
        # 中文资产名也认
        fake_cn = [dict(fake_releases[2], assets=[{
            "name": "麦动KTV-Windows版-v1.5.8.exe", "size": 1,
            "browser_download_url": "https://example.com/win158.exe"}])]
        assert core.select_windows_update(fake_cn, "1.5.7")["version"] == "1.5.8"
        # Mac 版资产识别（Mac v1.3）：只认 MaidongKTV-Mac-vX.Y.zip，
        # Windows EXE 与 prerelease 不算，取最高版本
        minfo = core.select_mac_update(fake_releases, "1.2")
        assert minfo and minfo["version"] == "9.9" \
            and minfo["name"] == "MaidongKTV-Mac-v9.9.zip", f"mac select got {minfo}"
        assert core.select_mac_update(fake_releases, "9.9") is None
        assert core.select_mac_update(fake_cn, "1.2") is None
        # 下载校验：本地服务器发假 EXE，大小对得上落盘、对不上丢弃
        blob = b"MZ" + os.urandom(50000)

        class _UpdHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)

        server = ThreadingHTTPServer(("127.0.0.1", 0), _UpdHandler)
        _threading.Thread(target=server.serve_forever, daemon=True).start()
        tmpd = tempfile.mkdtemp(prefix="update_selftest_")
        try:
            import requests as _rq

            sess = _rq.Session()
            sess.trust_env = False
            good = {"version": "9.9.9", "size": len(blob),
                    "url": f"http://127.0.0.1:{server.server_address[1]}/x.exe"}
            pcts = []
            path = core.download_update(good, tmpd, on_progress=pcts.append,
                                        session=sess, logger=log)
            assert os.path.basename(path) == "麦动KTV-Windows版-v9.9.9.exe"
            assert os.path.getsize(path) == len(blob) and pcts and pcts[-1] == 100
            bad = dict(good, version="9.9.10", size=len(blob) + 1)
            try:
                core.download_update(bad, tmpd, session=sess, logger=log)
                raise AssertionError("size mismatch not rejected")
            except core.UpdateDownloadError:
                pass
            assert not os.path.exists(
                os.path.join(tmpd, "麦动KTV-Windows版-v9.9.10.exe"))
            cancel = _threading.Event()
            cancel.set()
            try:
                core.download_update(dict(good, version="9.9.11"), tmpd,
                                     cancel_event=cancel, session=sess, logger=log)
                raise AssertionError("cancel not honored")
            except core.UpdateDownloadError as e:
                assert "取消" in str(e)
            # Mac zip 下载落盘用资产原名
            mac_good = {"version": "9.9", "name": "MaidongKTV-Mac-v9.9.zip",
                        "size": len(blob),
                        "url": f"http://127.0.0.1:{server.server_address[1]}/x.zip"}
            mpath = core.download_update(mac_good, tmpd, session=sess, logger=log)
            assert os.path.basename(mpath) == "MaidongKTV-Mac-v9.9.zip"
            assert os.path.getsize(mpath) == len(blob)
        finally:
            server.shutdown()
            shutil.rmtree(tmpd, ignore_errors=True)
        # Mac 安装模拟（仅 macOS：ditto 解压/拷贝 + 去隔离属性）
        if _IS_DARWIN:
            import subprocess as _sp
            import zipfile as _zf

            tmpd = tempfile.mkdtemp(prefix="mac_install_selftest_")
            try:
                app_src = os.path.join(tmpd, "MaidongKTV-Mac-v9.9.app",
                                       "Contents", "MacOS")
                os.makedirs(app_src)
                with open(os.path.join(app_src, "MaidongKTV-Mac-v9.9"), "w") as f:
                    f.write("#!/bin/sh\necho fake\n")
                os.chmod(os.path.join(app_src, "MaidongKTV-Mac-v9.9"), 0o755)
                zip_path = os.path.join(tmpd, "MaidongKTV-Mac-v9.9.zip")
                with _zf.ZipFile(zip_path, "w") as z:
                    for root, _dirs, files in os.walk(
                            os.path.join(tmpd, "MaidongKTV-Mac-v9.9.app")):
                        for fn in files:
                            p = os.path.join(root, fn)
                            z.write(p, os.path.relpath(p, tmpd))
                apps_dir = os.path.join(tmpd, "Applications")
                dest, to_apps = core.install_mac_update(
                    zip_path, apps_dir=apps_dir, logger=log)
                assert to_apps and dest == os.path.join(
                    apps_dir, "MaidongKTV-Mac-v9.9.app"), dest
                exe = os.path.join(dest, "Contents", "MacOS",
                                   "MaidongKTV-Mac-v9.9")
                assert os.path.isfile(exe) and os.access(exe, os.X_OK), exe
                # 隔离属性：手动打上再走一遍安装，应被去掉
                _sp.run(["xattr", "-w", "com.apple.quarantine",
                         "0081;00000000;Test;", dest], capture_output=True)
                dest2, _ = core.install_mac_update(
                    zip_path, apps_dir=apps_dir, logger=log)
                q = _sp.run(["xattr", "-p", "com.apple.quarantine", dest2],
                            capture_output=True, text=True)
                assert q.returncode != 0, "quarantine not removed"
            finally:
                shutil.rmtree(tmpd, ignore_errors=True)
        slog("software update OK (version/asset select/download verify/cancel"
             + ("/mac install+quarantine" if _IS_DARWIN else "") + ")")
    except Exception as e:
        slog(f"FAIL software update {type(e).__name__}: {e}")
        return finish(1)

    # 3c) 状态持久化往返（v1.1：写 state.json 再读回比对，不动用户真实状态则用临时控制器逻辑）
    try:
        test_state = {"queue": [song], "current": song, "position": 12.5, "vocal_original": True}
        tmp_path = STATE_PATH + ".selftest"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(test_state, f, ensure_ascii=False)
        with open(tmp_path, "r", encoding="utf-8") as f:
            back = json.load(f)
        os.remove(tmp_path)
        assert back["current"]["id"] == song["id"] and back["position"] == 12.5
        slog("state roundtrip OK")
    except Exception as e:
        slog(f"FAIL state roundtrip {type(e).__name__}: {e}")
        return finish(1)

    # 4) 取址 + 下载探活（只读前 64KB）
    # v1.5.8：源站对出口 IP 有试用窗口，窗口到期时整池取址失败属外部
    # 环境问题（换 IP/等窗口轮转即恢复），记 WARN 不判自测失败；取址
    # 逻辑本身已由上面的公告守卫/换源模拟覆盖。取到地址但文件下不来
    # （如 zk 文件 404）仍判失败——那是源池质量问题，要暴露。
    resolver = core.SongUrlResolver(logger=log)
    url = None
    try:
        url = resolver.resolve(song["musicno"], cfg.get("resolution", "720"))
    except core.ResolveError as e:
        slog(f"WARN resolve unavailable (source pool exhausted, non-fatal): {e}")
    if url is None:
        pass
    else:
        _probe_ok = _selftest_download_probe(url, slog)
        if not _probe_ok:
            return finish(1)
    # 5) mpv 初始化（无头）
    try:
        import mpv

        m = mpv.MPV(vo="null", ao="null", log_handler=lambda *a: None)
        m.terminate()
        slog("mpv init OK")
    except Exception as e:
        slog(f"FAIL mpv init {type(e).__name__}: {e}")
        return finish(1)

    # 6) TS 解密往返（构造加密文件→解密→比对；v1.5 新增）
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        plain = (b"\x47\x40\x11\x10" + bytes(184)) * 64  # 64 个伪 TS 包
        header = bytearray(512)
        header[53] = 0  # key index 0
        header[452] = 8  # segmentSize = 8KB
        header[453] = 0  # mode
        header[454] = 0  # interval=0 → 每段都解密
        header[457] = 0
        header[500:512] = b"THUNDERCRYP3"
        key = bytes.fromhex(core._TS_KEY_TABLES[0][0])
        enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        enc_len = len(plain) - (len(plain) % 16)
        payload = enc.update(plain[:enc_len]) + enc.finalize() + plain[enc_len:]
        enc_path = os.path.join(DATA_DIR, "decrypt_selftest.ts")
        with open(enc_path, "wb") as f:
            f.write(bytes(header) + payload)
        assert core.is_encrypted_ts(enc_path)
        assert core.ensure_decrypted(enc_path, logger=log)
        with open(enc_path, "rb") as f:
            back = f.read()
        os.remove(enc_path)
        assert back == plain
        slog("ts decrypt roundtrip OK")
    except Exception as e:
        slog(f"FAIL ts decrypt roundtrip {type(e).__name__}: {e}")
        return finish(1)

    # 7) 心跳（非致命）
    status = core.send_heartbeat(boot=True, logger=log)
    slog(f"heartbeat HTTP {status} (non-fatal)")

    slog(f"ALL PASS elapsed={time.time()-t0:.1f}s")
    return finish(0)


def main():
    if "--selftest" in sys.argv:
        sys.exit(run_selftest())
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    try:
        from PySide6.QtGui import QIcon

        _icon_path = os.path.join(_BASE, "icon.png")
        if os.path.exists(_icon_path):
            app.setWindowIcon(QIcon(_icon_path))
    except Exception:
        pass
    try:
        from PySide6.QtGui import QFont

        app.setFont(QFont("Microsoft YaHei UI", 10))
    except Exception:
        pass
    cfg = load_config()
    os.makedirs(cfg["cache_dir"], exist_ok=True)
    # v1.5.6：启动先清理缓存里被「版本停用公告」污染的文件（精确大小
    # 命中才删），避免续播/点歌又播出公告。只列目录+stat，同步跑不卡启动。
    try:
        core.cleanup_announcement_cache(cfg["cache_dir"], logger=log)
    except Exception as e:
        log(f"[cache-clean] startup cleanup failed {type(e).__name__}: {e}")
    controller = Controller(cfg)
    win = MainWindow(controller)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
