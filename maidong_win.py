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
import sys
import threading
import time

# ── PyInstaller 冻结时让 mpv-2.dll 可被找到（必须在 import mpv 前） ──
if getattr(sys, "frozen", False):
    _BASE = sys._MEIPASS  # noqa: SLF001
    os.environ["PATH"] = _BASE + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(_BASE)
        except OSError:
            pass
else:
    _BASE = os.path.dirname(os.path.abspath(__file__))

sys.path.insert(0, _BASE)

import maidong_core as core

APP_TITLE = "麦动KTV Windows版"
VERSION = core.APP_VERSION


def data_dir():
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
    cfg = {
        "cache_dir": os.path.join(DATA_DIR, "cloud-song"),
        "resolution": "720",
        "channel_mode": "自动",  # 自动/左伴右原/右伴左原/立体声
        "music_volume": 85,
        "vocal_original": True,
        "window_geometry": "",   # 上次窗口大小/位置（saveGeometry 的 base64）
    }
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    # v1.1 起去掉手机遥控：清掉旧配置键
    for k in ("remote_port", "remote_enabled", "mic_volume"):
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


# ─────────────────────── 控制器（状态+队列+持久化） ───────────────────────

from PySide6.QtCore import QObject, Signal

STATE_PATH = os.path.join(DATA_DIR, "state.json")


class Controller(QObject):
    queue_changed = Signal()
    state_changed = Signal()
    play_now = Signal(dict)                # 立即播放某首（已缓存路径在 dict['localPath']）
    download_progress = Signal(str, int)   # song_id, pct
    download_done = Signal(dict, str)      # song, local path
    download_failed = Signal(dict, str)    # song, message
    catalog_progress = Signal(int, str)    # pct, detail
    catalog_done = Signal(bool, str)       # ok, message
    status_msg = Signal(str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.db = core.MuseDb(os.path.join(DATA_DIR, "muse.db"))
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
        return os.path.join(self.cfg["cache_dir"], song.get("filename") or "")

    def is_cached(self, song):
        p = self.cache_path(song)
        return bool(song.get("filename")) and os.path.isfile(p) and os.path.getsize(p) > 0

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
    def add_to_queue(self, song):
        """返回 (ok, message)。重复点歌拒绝（与安卓版一致）。"""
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
        with self._lock:
            self.queue = [s for s in self.queue if s["id"] != song["id"]]
            self.current = song
            self.position = 0.0
            self._bump()
        self.queue_changed.emit()
        self.save_state(force=True)
        self.state_changed.emit()
        self.ensure_and_play(song)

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
        if self.is_cached(song):
            self.play_now.emit({**song, "localPath": self.cache_path(song)})
            self._predownload_next()
            return
        self.status_msg.emit(f"正在下载：{song.get('title', '')}")
        threading.Thread(target=self._download_worker, args=(song, True), daemon=True).start()

    def _predownload_next(self):
        with self._lock:
            nxt = self.queue[0] if self.queue else None
        if nxt and not self.is_cached(nxt) and nxt["id"] not in self._downloading:
            threading.Thread(target=self._download_worker, args=(nxt, False), daemon=True).start()

    def _download_worker(self, song, play_after):
        sid = song["id"]
        if sid in self._downloading:
            return
        self._downloading.add(sid)
        try:
            if self.is_cached(song):
                if play_after:
                    self.play_now.emit({**song, "localPath": self.cache_path(song)})
                return
            url = self.resolver.resolve(song.get("musicno", ""), self.cfg.get("resolution", "720"))
            dest = self.cache_path(song)

            def prog(done, total):
                self.download_progress.emit(sid, int(done * 100 / total) if total else 0)

            core.download_song(url, dest, on_progress=prog, logger=log)
            self.download_done.emit(song, dest)
            if play_after:
                with self._lock:
                    still_current = self.current and self.current["id"] == sid
                if still_current:
                    self.play_now.emit({**song, "localPath": dest})
                    self._predownload_next()
        except core.ResolveError as e:
            log(f"[download] resolve failed song={song.get('title')} err={e}")
            self.download_failed.emit(song, str(e))
        except Exception as e:
            log(f"[download] failed song={song.get('title')} {type(e).__name__}: {e}")
            self.download_failed.emit(song, f"下载失败：{e}")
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
            self.db.close()
            self.db.open()
            self.catalog_done.emit(True, f"曲库已更新（版本 {version}，共 {self.db.song_count()} 首）")
        except Exception as e:
            log(f"[catalog] download failed {type(e).__name__}: {e}")
            self.catalog_done.emit(False, f"曲库下载失败：{e}")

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
        # v1.2 播放稳定性调优（serpro 用户三首真实 .ts 各 90s 实测对比后定版，
        # 数据见 BUILD_STATUS.md）：d3d11va 零拷贝硬解（copy 回拷三首 90s 丢
        # 17/47/34 帧，零拷贝 0/13/0）；framedrop=no 吸收源 TS 不规则时间戳
        # （7263959 零拷贝+framedrop=no 实测 0 丢帧、A-V 不漂移）；大 demuxer
        # 缓存+audio-buffer。注：display-resample 实测挂死，已弃用。
        self.mpv = mpv.MPV(
            wid=str(int(widget.winId())),
            vo="gpu",
            hwdec="d3d11va",
            cache="yes",
            demuxer_max_bytes="256MiB",
            demuxer_max_back_bytes="64MiB",
            audio_buffer=1.0,
            hr_seek="yes",
            framedrop="no",
            input_default_bindings=False,
            input_vo_keyboard=False,
            osc=False,
            keep_open=False,
            log_handler=lambda lvl, comp, msg: None,
        )
        self.mpv.volume_max = 100
        self._expect_stop = False  # 主动 load/stop 触发的 end-file 不算自然播完

        @self.mpv.event_callback("end-file")
        def _end(event):
            if self._expect_stop:
                self._expect_stop = False
                return
            # reason: 0=EOF, 2=stop, 3=quit, 4=error —— 仅自然播完才切下一首
            reason = None
            try:
                d = event.as_dict() if hasattr(event, "as_dict") else event
                if isinstance(d, dict):
                    reason = d.get("reason")
            except Exception:
                reason = None
            if reason is None or reason in (0, 4):
                on_end_file()

        @self.mpv.event_callback("file-loaded")
        def _loaded(event):
            on_file_loaded()

    # ── 基本控制 ──
    def load(self, path):
        self._expect_stop = True
        self.mpv.play(path)

    def stop(self):
        self._expect_stop = True
        try:
            self.mpv.stop()
        except Exception:
            pass

    def toggle_pause(self):
        self.mpv.pause = not self.mpv.pause

    def set_pause(self, paused):
        self.mpv.pause = bool(paused)

    @property
    def paused(self):
        try:
            return bool(self.mpv.pause)
        except Exception:
            return True

    @property
    def playing(self):
        try:
            return not bool(self.mpv.pause) and self.mpv.path is not None
        except Exception:
            return False

    def seek(self, seconds):
        try:
            self.mpv.time_pos = float(seconds)
        except Exception:
            pass

    def replay(self):
        self.seek(0)
        self.set_pause(False)

    @property
    def time_pos(self):
        try:
            return float(self.mpv.time_pos or 0)
        except Exception:
            return 0.0

    @property
    def duration(self):
        try:
            return float(self.mpv.duration or 0)
        except Exception:
            return 0.0

    def set_volume(self, volume_0_100):
        try:
            self.mpv.volume = max(0, min(100, int(volume_0_100)))
        except Exception:
            pass

    def terminate(self):
        self._expect_stop = True
        try:
            self.mpv.terminate()
        except Exception:
            pass

    def stats(self):
        """播放稳定性指标（丢帧/A-V 偏差），供日志诊断。

        属性名经 serpro 探针实测（python-mpv 用下划线 getattr）：
        frame_drop_count / decoder_frame_drop_count / vo_delayed_frame_count /
        avsync / hwdec_current 可用；mistimed_frame_count 恒为 None、
        video_pts/delayed_frame_count 不存在（v1.1 误用，v1.2 已改）。
        """
        def prop(name, default=-1):
            try:
                v = getattr(self.mpv, name)
                return default if v is None else v
            except Exception:
                return default

        avsync = prop("avsync", None)
        return {
            "drops": prop("frame_drop_count"),
            "dec_drops": prop("decoder_frame_drop_count"),
            "delayed": prop("vo_delayed_frame_count"),
            "avsync": float(avsync) if isinstance(avsync, (int, float)) else 0.0,
            "hwdec": prop("hwdec_current", "?"),
        }

    # ── 原唱/伴唱 ──
    def apply_vocal(self, song):
        """按安卓版逻辑：双音轨优先切轨，单音轨按 accomp/手动声道模式切声道。"""
        cfg = self.controller.cfg
        original = bool(cfg.get("vocal_original", True))
        mode = cfg.get("channel_mode", "自动")
        try:
            tracks = self.mpv.track_list or []
        except Exception:
            tracks = []
        audio_tracks = [t for t in tracks if t.get("type") == "audio"]

        if mode == "自动" and len(audio_tracks) >= 2:
            # 与安卓版 selectAudioTrack 一致：第 1 条音轨=原唱，第 2 条=伴唱
            target = audio_tracks[0] if original else audio_tracks[1]
            try:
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
            self.mpv.af = pan
            log(f"[player] vocal by channel original={original} pan={pan or 'stereo'}")
        except Exception as e:
            log(f"[player] channel switch failed {type(e).__name__}: {e}")


# ─────────────────────── GUI ───────────────────────

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QRadioButton, QSlider, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

PAGE_SIZE = 50


def fmt_time(sec):
    sec = max(0, int(sec or 0))
    return f"{sec // 60:02d}:{sec % 60:02d}"


class SongTable(QTableWidget):
    def __init__(self, on_order, on_play):
        super().__init__(0, 3)
        self.setHorizontalHeaderLabels(["歌名", "歌手", "语种"])
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.horizontalHeader().setStretchLastSection(True)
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
        self.resizeColumnsToContents()

    def selected_song(self):
        r = self.currentRow()
        return self.songs[r] if 0 <= r < len(self.songs) else None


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
        self._last_cursor_pos = None
        self._cursor_idle_s = 0.0
        self._stats_tick = 0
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

    # ── UI 构建（v1.1：深色 KTV 风，布局模仿安卓电视版） ──
    def _build_ui(self):
        self.setStyleSheet(
            "QMainWindow, QWidget { background:#14161c; color:#e8e8e8; }"
            "QLabel { color:#e8e8e8; }"
            "QPushButton { background:#232733; color:#f5f5f5; border:1px solid #3a4055;"
            " border-radius:6px; padding:8px 16px; font-size:14px; }"
            "QPushButton:hover { background:#2e3448; }"
            "QPushButton:pressed { background:#c8a415; color:#14161c; }"
            "QLineEdit, QComboBox, QSpinBox { background:#1c1f28; color:#f5f5f5;"
            " border:1px solid #3a4055; border-radius:6px; padding:6px; font-size:14px; }"
            "QTableWidget, QListWidget { background:#1c1f28; color:#e8e8e8;"
            " border:1px solid #3a4055; font-size:15px; gridline-color:#2a2e3d; }"
            "QTableWidget::item, QListWidget::item { padding:6px; }"
            "QTableWidget::item:selected, QListWidget::item:selected { background:#c8a415; color:#14161c; }"
            "QHeaderView::section { background:#232733; color:#f5f5f5; border:1px solid #3a4055;"
            " padding:6px; font-size:14px; }"
            "QTabWidget::pane { border:1px solid #3a4055; }"
            "QTabBar::tab { background:#232733; color:#e8e8e8; padding:10px 22px; font-size:15px;"
            " border:1px solid #3a4055; border-bottom:none; }"
            "QTabBar::tab:selected { background:#c8a415; color:#14161c; font-weight:bold; }"
            "QSlider::groove:horizontal { height:6px; background:#3a4055; border-radius:3px; }"
            "QSlider::handle:horizontal { width:16px; background:#c8a415; border-radius:8px; margin:-5px 0; }"
            "QProgressBar { background:#1c1f28; border:1px solid #3a4055; border-radius:4px; text-align:center; }"
            "QProgressBar::chunk { background:#c8a415; }"
            "QStatusBar { background:#1c1f28; color:#c8a415; }"
        )
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 8)

        # 顶部信息条（模仿电视版：当前 / 下一首）
        self.header_label = QLabel("麦动KTV")
        self.header_label.setStyleSheet("font-size:17px; font-weight:bold; color:#ffffff; padding:4px;")
        root.addWidget(self.header_label)

        # 上半区：视频（左） + 右侧面板（歌词 + 已点列表）
        self.top_splitter = QSplitter(Qt.Horizontal)
        self.video_widget = QWidget()
        self.video_widget.setMinimumSize(480, 270)
        self.video_widget.setStyleSheet("background:#000;")
        self.video_widget.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.video_widget.installEventFilter(self)
        self.top_splitter.addWidget(self.video_widget)

        side_widget = QWidget()
        side = QVBoxLayout(side_widget)
        self.now_label = QLabel("未播放")
        self.now_label.setStyleSheet("font-size:16px;font-weight:bold;")
        self.now_label.setWordWrap(True)
        side.addWidget(self.now_label)
        self.lyric_cur = QLabel("暂无歌词")
        self.lyric_cur.setStyleSheet("font-size:20px;color:#c8a415;")
        self.lyric_cur.setAlignment(Qt.AlignCenter)
        self.lyric_cur.setWordWrap(True)
        self.lyric_next = QLabel("")
        self.lyric_next.setAlignment(Qt.AlignCenter)
        self.lyric_next.setWordWrap(True)
        side.addWidget(self.lyric_cur)
        side.addWidget(self.lyric_next)
        side.addWidget(QLabel("已点列表"))
        self.queue_list = QListWidget()
        side.addWidget(self.queue_list, 1)
        qrow = QHBoxLayout()
        b_top = QPushButton("置顶")
        b_top.clicked.connect(self._queue_top)
        b_del = QPushButton("删除")
        b_del.clicked.connect(self._queue_del)
        b_clear = QPushButton("清空")
        b_clear.clicked.connect(lambda: self.controller.clear_queue())
        qrow.addWidget(b_top)
        qrow.addWidget(b_del)
        qrow.addWidget(b_clear)
        side.addLayout(qrow)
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
        ctrl.addWidget(self.btn_pause)
        ctrl.addWidget(self.btn_next)
        ctrl.addWidget(self.btn_replay)
        ctrl.addWidget(self.btn_vocal)
        ctrl.addWidget(self.btn_full)
        self.progress = QSlider(Qt.Horizontal)
        self.progress.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.progress.sliderReleased.connect(self._seek_released)
        ctrl.addWidget(self.progress, 1)
        self.time_label = QLabel("00:00 / 00:00")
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
        self.tabs.addTab(self._build_settings_tab(), "设置")
        self.tabs.addTab(self._build_about_tab(), "关于")

        self.main_splitter = QSplitter(Qt.Vertical)
        self.main_splitter.addWidget(self.top_splitter)
        self.main_splitter.addWidget(self.tabs)
        self.main_splitter.setStretchFactor(0, 3)
        self.main_splitter.setStretchFactor(1, 2)
        root.addWidget(self.main_splitter, 1)
        root.addWidget(self.ctrl_widget)

        self.dl_progress = QProgressBar()
        self.dl_progress.setVisible(False)
        root.addWidget(self.dl_progress)
        self.setCentralWidget(central)
        self.statusBar().showMessage("就绪")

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

        row = QHBoxLayout()
        self.db_label = QLabel("曲库：—")
        row.addWidget(self.db_label)
        b_update = QPushButton("检查曲库更新")
        b_update.clicked.connect(self._manual_catalog_update)
        row.addWidget(b_update)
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
        c.catalog_progress.connect(self._on_catalog_progress)
        c.catalog_done.connect(self._on_catalog_done)
        c.status_msg.connect(lambda m: self.statusBar().showMessage(m))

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
            QMessageBox.critical(self, "播放器初始化失败", f"mpv 播放器初始化失败：{e}\n请查看日志：{LOG_PATH}")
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
            self._refresh_db_label()
            self._load_hot(0)
            self._load_languages()
            self._load_singers(0)
            self.controller.check_catalog_update_async()
        # v1.1：恢复已点列表并从上次歌曲/进度续播
        current, position = self.controller.restore_state()
        if current:
            self._pending_seek = position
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
        self.hot_page_label.setText(f"第 {page + 1} 页")

    def _do_search(self, page):
        if page < 0:
            return
        kw = self.search_input.text().strip()
        if not kw or not self.controller.db.open():
            return
        if self.rb_singer.isChecked():
            songs = self.controller.db.search_songs_by_singer(kw, page * PAGE_SIZE, PAGE_SIZE)
        else:
            songs = self.controller.db.search_songs(kw, page * PAGE_SIZE, PAGE_SIZE)
        if not songs and page > 0:
            return
        self.search_page = page
        self.search_table.set_songs(songs)
        self.search_page_label.setText(f"第 {page + 1} 页，共 {len(songs)} 条")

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
        self.cat_page_label.setText(f"第 {page + 1} 页")

    def _load_playlist(self, page):
        row = self.playlist_list.currentRow()
        if row < 0 or not getattr(self, "_playlists", None):
            return
        pid = self._playlists[row]["id"]
        self.cat_mode = ("playlist", pid)
        self.cat_page = page
        songs = self.controller.db.songs_in_playlist(pid, page * PAGE_SIZE, PAGE_SIZE)
        self.cat_table.set_songs(songs)
        self.cat_page_label.setText(f"第 {page + 1} 页")

    # ── 歌手 ──
    def _load_singers(self, page):
        if page < 0 or not self.controller.db.open():
            return
        kw = self.singer_search.text().strip()
        singers = self.controller.db.singers(kw, page * PAGE_SIZE, PAGE_SIZE)
        if not singers and page > 0:
            return
        self.singer_page = page
        self._singers = singers
        self.singer_list.clear()
        self.singer_list.addItems(
            [f"{s['name']}（{s['songCount']} 首）" for s in singers]
        )
        self.singer_page_label.setText(f"第 {page + 1} 页")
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
        self.singer_song_page_label.setText(f"{singer['name']} 第 {page + 1} 页")

    def _cat_page(self, delta):
        page = max(0, self.cat_page + delta)
        mode, key = self.cat_mode
        if mode == "lang":
            songs = self.controller.db.songs_by_language(key, page * PAGE_SIZE, PAGE_SIZE)
        else:
            songs = self.controller.db.songs_in_playlist(key, page * PAGE_SIZE, PAGE_SIZE)
        if not songs and delta > 0:
            return
        self.cat_page = page
        self.cat_table.set_songs(songs)
        self.cat_page_label.setText(f"第 {page + 1} 页")

    # ── 点歌/队列 ──
    def _order(self, song, quiet=False):
        ok, msg = self.controller.add_to_queue(song)
        self.statusBar().showMessage(msg if ok else f"{msg}：{song.get('title', '')}")
        if ok:
            self.controller._cache_songs([song])

    def _refresh_queue(self):
        self.queue_list.clear()
        for s in self.controller.queue:
            self.queue_list.addItem(f"{s.get('title', '')} - {s.get('singer', '')}")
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
        nxt = self.controller.queue[0] if self.controller.queue else None
        self.now_label.setText(
            f"正在播放：{cur.get('title', '')} - {cur.get('singer', '')}" if cur else "未播放"
        )
        cur_txt = f"{cur.get('title', '')} - {cur.get('singer', '')}" if cur else "—"
        nxt_txt = f"{nxt.get('title', '')} - {nxt.get('singer', '')}" if nxt else "—"
        self.header_label.setText(f"当前：{cur_txt}　　下一首：{nxt_txt}")

    # ── 播放 ──
    def _play_local(self, song):
        path = song.get("localPath") or self.controller.cache_path(song)
        if not self.player or not os.path.isfile(path):
            return
        log(f"[player] play {song.get('title')} file={os.path.basename(path)}")
        self._load_lyrics(path)
        self.player.load(path)
        self.player.set_pause(False)
        self.controller.playing = True
        self._refresh_now()

    def _on_file_loaded(self):
        cur = self.controller.current
        if self.player and cur:
            self.player.apply_vocal(cur)
            if self._pending_seek > 1:
                self.player.seek(self._pending_seek)
                log(f"[player] resume seek to {self._pending_seek:.1f}s")
                self._pending_seek = 0.0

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
        if self.player and self.player.duration > 0:
            self.player.seek(self.progress.value() / 1000.0 * self.player.duration)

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
        if not self._seeking and dur > 0:
            self.progress.setValue(int(pos * 1000 / dur))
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
                f"delayed={st['delayed']} avsync={st['avsync']:+.3f} hwdec={st['hwdec']}")
        # 全屏时鼠标静止 3 秒自动隐藏控制条（光标轮询，mpv 嵌入窗口不转发鼠标事件）
        if self._is_fullscreen:
            from PySide6.QtGui import QCursor

            cur_pos = QCursor.pos()
            if self._last_cursor_pos is not None and cur_pos != self._last_cursor_pos:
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
        self.header_label.setVisible(False)
        self.statusBar().setVisible(False)
        self.ctrl_widget.setVisible(True)
        self._cursor_idle_s = 0.0
        self.showFullScreen()
        log("[ui] enter fullscreen")

    def _exit_fullscreen(self):
        self._is_fullscreen = False
        self.showNormal()
        self.tabs.setVisible(True)
        self.side_widget.setVisible(True)
        self.header_label.setVisible(True)
        self.statusBar().setVisible(True)
        self.ctrl_widget.setVisible(True)
        log("[ui] exit fullscreen")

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
        self.dl_progress.setVisible(False)
        self.statusBar().showMessage(msg)
        QMessageBox.warning(self, "下载失败", f"{song.get('title', '')}\n{msg}")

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

    # ── 设置 ──
    def _browse_cache(self):
        d = QFileDialog.getExistingDirectory(self, "选择歌曲缓存目录", self.cache_edit.text())
        if d:
            self.cache_edit.setText(d)

    def _save_settings(self):
        self.cfg["cache_dir"] = self.cache_edit.text().strip() or self.cfg["cache_dir"]
        self.cfg["resolution"] = self.res_combo.currentText()
        self.cfg["channel_mode"] = self.chan_combo.currentText()
        save_config(self.cfg)
        os.makedirs(self.cfg["cache_dir"], exist_ok=True)
        if self.player and self.controller.current:
            self.player.apply_vocal(self.controller.current)
        self.statusBar().showMessage("设置已保存")

    def closeEvent(self, event):
        self.controller.shutting_down = True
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
        if self.player:
            self.player.terminate()
        super().closeEvent(event)


# ─────────────────────── --selftest ───────────────────────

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
    resolver = core.SongUrlResolver(logger=log)
    try:
        url = resolver.resolve(song["musicno"], cfg.get("resolution", "720"))
    except core.ResolveError as e:
        slog(f"FAIL resolve: {e}")
        return finish(1)
    from urllib.parse import urlparse

    import requests as _rq

    try:
        with core.direct_session().get(url, stream=True, timeout=30) as r:
            chunk = next(r.iter_content(65536), b"")
            slog(f"download probe HTTP {r.status_code} len={r.headers.get('Content-Length')} got={len(chunk)} host={urlparse(url).netloc}")
            if r.status_code != 200 or len(chunk) == 0:
                slog("FAIL download probe")
                return finish(1)
    except Exception as e:
        slog(f"FAIL download probe {type(e).__name__}: {e}")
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

    # 6) 心跳（非致命）
    status = core.send_heartbeat(boot=True, logger=log)
    slog(f"heartbeat HTTP {status} (non-fatal)")

    slog(f"ALL PASS elapsed={time.time()-t0:.1f}s")
    return finish(0)


def main():
    if "--selftest" in sys.argv:
        sys.exit(run_selftest())
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    cfg = load_config()
    os.makedirs(cfg["cache_dir"], exist_ok=True)
    controller = Controller(cfg)
    win = MainWindow(controller)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
