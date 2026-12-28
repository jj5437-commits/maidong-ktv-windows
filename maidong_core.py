#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""麦动KTV Windows版 核心协议层。

复刻安卓开源版（ktv668899/maidong-ktv V1.5.10）的三套协议：
  1. 曲库同步：mconn.cherryonline.cn/mls-api（RSA 登录 → cookie → sqlite/sync → gz 曲库）
  2. 歌曲取址：源站 i.php 取 token → music/do.php 取播放地址（MD5 签名，裸 HTTP 干净请求）
  3. 设备心跳：hbeat.ktvsky.com/whoami（维持歌曲源「合法设备」判定）

纪律：token / cookie / 带签名完整 URL 一律不写日志，只记 host 与状态码。
"""
import base64
import gzip
import hashlib
import http.client
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from urllib.parse import quote, urlparse

import requests

APP_NAME = "MaidongKTVWin"
APP_VERSION = "1.5.8"

# ── 曲库同步（MuseDbSync.kt 镜像） ──────────────────────────────
RSA_PUB_B64 = (
    "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAucL0oFErd7REM6TSNa3EZdN1YaOs4J1eCybLPyoQ9ru3q1HU67agC9FzhrCG/RvAQUya5iPmQ8Caed05vqcCVcyJChmkSOGQ7DVShe2rGuTMNlpoRV6UzfcraaVS++7m2K/+kSZJ8OAhhhVuqPruMjsFYpdtstAwvyZT28b+eENwzpp9UHqsooZc7FZ0H8kTbs6XMkw4nIWo+4HoPAhNLEY+xdHvwY6drF/3WDTvsaoMrs73TVQCEEHzZNIz2H/is9VLMnIyOfnfcJi9br78Fj2xHzxu3sAySBOTVLmUMxqYh/g1ox5OXGcW93HJkQLkBi42tFAEkWYlYyl93+jbbQIDAQAB"
)
LOGIN_URL = "https://mconn.cherryonline.cn/mls-api/v1/login"
SYNC_URL = "https://mconn.cherryonline.cn/mls-api/v1/sqlite/sync"
CATALOG_DEVICE_ID = "s00e04b021b2d"
CATALOG_UA = {"User-Agent": "MaidongKTV/1.2", "Accept": "*/*"}
SYNC_TTL_MS = 30 * 24 * 3600 * 1000  # 与安卓版一致：30 天时效

# ── 歌曲取址（SongUrlResolver.kt / ktv_api.js CONFIG 镜像） ─────
APP_ID = "d4eeacc6cec3434fbc8c41608a3056a0"
APP_KEY = "024210cba40d4385a93e6c2d3249bfb5"
SDK_KEY = "19042303a8374f67ae3fe1e25c97936f"
VER = "2.0"
VN = "4.1.3.03281430"
DEVICE_SN = "2d7bb4a7d7f8"
FALLBACK_MAC = "ae60e9547958"
# v1.5.6（2026-12-13 公告事故）：旧 7 源已陆续失效——w.w345.my 取 token
# 403、mm.kk456.top 与 w.w345.my:66 把任何歌都换成「版本停用公告」文件、
# z.w345.my / b.sktv.top 明确封禁、w345.my 时好时坏（几分钟内由真歌变
# 公告）；只有 desktok.top 三首实测全是真歌。主源改电视版当前使用的
# zk.ktv1.top:6677（实测三首真歌），desktok.top 留作后备；其余旧源全部
# 去掉。取址结果另加 URL 校验（见 validate_song_url），后备源日后若也
# 发公告会被校验挡下、自动换源，不会再把公告当真歌缓存。
# 2026-12-27 复测：zk.ktv1.top:6677 开始把任何歌都换成 demo 文件
# （sk.ai679.cn:6677/.../1085.ts，校验可挡但取不到真歌），desktok.top
# do.php 返回 code=-1；同后台入口 e.ac19.cn 三首实测全真歌、全量下载
# 解密正常，升为主源；w345.my 当日实测真歌作后备；zk 留第三位
# （恢复后自动可用，公告/demo 地址有 validate_song_url 挡着）。
# 2026-12-27 晚源池衰竭（v1.5.8）：e.ac19.cn 中午正常、晚上风控 403
# （飞牛/台式机两网一致）；w345.my 飞牛取址+真歌正常、台式机超时/公告；
# zk 取址成功但文件 404；desktok.top 超时；旧源 w.w345.my 403、
# mm.kk456.top 公告。电视版 JS 热更新（Gitee weishilong / gitea
# zijunchiang 两份现行 ktv_api.js）HOSTS 仍只有 zk.ktv1.top:6677，
# 无新源。源站对出口 IP 有「试用窗口」（电视版 Eac19WindowGuard 实测
# 约 10 分钟，额度记在出口 IP 上），窗口轮转时各源时好时坏——v1.5.8
# 把历史上出过真歌的源全放回池里快速轮转：w345.my 升主源，e.ac19.cn
# 降后备（风控自愈后成功置顶机制让它自动回来），desktok.top、zk、
# w.w345.my、mm.kk456.top 依次沉底后备（失败都快：403/公告校验即拒/
# 文件 404 换源不耗尝试次数，见 Controller._download_worker）。
DEFAULT_HOSTS = [
    "http://w345.my",
    "http://e.ac19.cn",
    "http://desktok.top",
    "http://zk.ktv1.top:6677",
    "http://w.w345.my",
    "http://mm.kk456.top",
]
RESOLVE_TIMEOUT_S = 5          # i.php 取 token 超时（v1.5.8 由 8 秒收紧，死源更快轮转）
RESOLVE_DO_TIMEOUT_S = 12      # do.php 取址超时（源站慢时 do.php 可达十几秒，给足）
RESOLVE_BUDGET_S = 60          # 取址总预算下限；实际预算保证轮完整个源池一遍

# 「版本停用公告」文件特征（2026-12-13 实测）：无论点哪首歌都返回同一
# 文件，大小恒为 18,248,220 字节、明文 TS。缓存清理与下载后校验都按
# 这个精确大小识别，只删/拒这个大小，绝不误删真歌。
ANNOUNCE_FILE_SIZE = 18248220
ANNOUNCE_URL_HOSTS = ("wb66.cn", "ai679.cn", "ac16.vip")

# ── 心跳（MainActivity.sendDeviceHeartbeat 镜像） ────────────────
LEGACY_PACKAGE = "com.origjoy.local.ktv"
LEGACY_KTV_ID = "10006789"
HEARTBEAT_INTERVAL_S = 3600


def log_line(logger, msg):
    if logger:
        logger(msg)


def direct_session():
    """直连 Session：不读系统代理（serpro 上系统代理 Clash 会杀 cherryonline 的 TLS，与安卓版直连行为一致）。"""
    s = requests.Session()
    s.trust_env = False
    return s


def device_mac():
    """本机 MAC（12 位小写十六进制）；读不到回退历史抓包值（与安卓版 DeviceMac 一致）。"""
    try:
        node = uuid.getnode()
        mac = "%012x" % node
        if mac in ("000000000000", "020000000000"):
            return FALLBACK_MAC
        return mac
    except Exception:
        return FALLBACK_MAC


def md5hex(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def rsa_encrypt_b64(plaintext):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    der = base64.b64decode(RSA_PUB_B64)
    pub = serialization.load_der_public_key(der)
    ct = pub.encrypt(plaintext.encode("utf-8"), padding.PKCS1v15())
    return base64.b64encode(ct).decode("ascii")


# ────────────────────────── 曲库同步 ──────────────────────────

class CatalogDownloadError(RuntimeError):
    """曲库下载失败（大白话文案，可直接给用户看）。"""


class CatalogSync:
    """官方曲库同步：login → cookie → sync → 下载 gz → md5 校验 → 解压安装。"""

    def __init__(self, data_dir, logger=None):
        self.data_dir = data_dir
        self.logger = logger
        self.db_path = os.path.join(data_dir, "muse.db")
        self.version_path = os.path.join(data_dir, "db_version.txt")
        self.stamp_path = os.path.join(data_dir, "db_sync_at.txt")

    def local_version(self):
        try:
            with open(self.version_path, "r", encoding="utf-8") as f:
                v = f.read().strip()
                return v or None
        except OSError:
            return None

    def last_sync_at(self):
        try:
            with open(self.stamp_path, "r", encoding="utf-8") as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            return 0

    def is_sync_due(self, now_ms=None):
        now_ms = now_ms or int(time.time() * 1000)
        last = self.last_sync_at()
        return last <= 0 or (now_ms - last) >= SYNC_TTL_MS

    def _login(self, session):
        enc = rsa_encrypt_b64(json.dumps({"device_id": CATALOG_DEVICE_ID}, separators=(",", ":")))
        body = {
            "encrypted_data": enc,
            "ip": "172.16.32.15",
            "dns": "",
            "router": "",
            "subnet_mask": "255.255.255.0",
            "channel": "common",
            "mode": "ott",
        }
        r = session.post(LOGIN_URL, json=body, headers=CATALOG_UA, timeout=20)
        log_line(self.logger, f"[catalog] login HTTP {r.status_code}")
        if r.status_code not in range(200, 300):
            return None
        for c in session.cookies:
            if c.name == "muse-portal-connector":
                return f"{c.name}={c.value}"
        sc = r.headers.get("Set-Cookie", "")
        if sc.startswith("muse-portal-connector="):
            return sc.split(";")[0]
        return None

    def _sync_meta(self, session, cookie):
        r = session.post(
            SYNC_URL,
            json={"last_sync_at": 0, "music_file_type": 214},
            headers={**CATALOG_UA, "Cookie": cookie},
            timeout=20,
        )
        log_line(self.logger, f"[catalog] sync HTTP {r.status_code}")
        if r.status_code not in range(200, 300):
            return None
        try:
            data = r.json()
        except ValueError:
            return None
        files = data.get("files") or []
        if not files:
            return None
        f = files[0]
        url = f.get("url") or ""
        if not url:
            return None
        version = str(f.get("date") or f.get("day") or f.get("db_vc") or "0")
        return {"url": url, "md5": (f.get("md5") or "").upper(), "version": version}

    def fetch_remote_meta(self):
        """只取远端版本信息（不下载曲库）。失败返回 None。"""
        try:
            s = direct_session()
            cookie = self._login(s)
            if not cookie:
                return None
            return self._sync_meta(s, cookie)
        except Exception as e:
            log_line(self.logger, f"[catalog] fetch meta failed: {type(e).__name__}: {e}")
            return None

    # v1.5.7：曲库下载断点续传。部分文件（.gz.download）+ 元信息侧车
    # （.gz.download.meta.json，记 version/md5）保留在数据目录：网络中断
    # 自动重试（退避）、软件重启后接着下（Range）；服务器不支持 Range
    # （回 200 全量）自动降级整下；MD5 不符删部分文件整下重来一次。
    # 失败一律抛 CatalogDownloadError 大白话，不把 requests 原文给用户。
    MAX_DOWNLOAD_ATTEMPTS = 6

    def _partial_paths(self):
        gz_path = self.db_path + ".gz.download"
        return gz_path, gz_path + ".meta.json"

    def _clear_partial(self):
        for p in self._partial_paths():
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass

    def _partial_size(self):
        gz_path, _ = self._partial_paths()
        try:
            return os.path.getsize(gz_path)
        except OSError:
            return 0

    def _check_partial_meta(self, meta):
        """部分文件与本次远端 version/md5 对得上才续传，对不上清掉重下。"""
        gz_path, meta_path = self._partial_paths()
        if not os.path.exists(gz_path):
            return
        saved = None
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = None
        if not saved or str(saved.get("version")) != str(meta["version"]) \
                or (saved.get("md5") or "").upper() != (meta.get("md5") or "").upper():
            log_line(self.logger, "[catalog] partial meta mismatch, restart download")
            self._clear_partial()
            return
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump({"version": meta["version"], "md5": meta.get("md5") or ""}, f)
        except OSError:
            pass

    def _save_partial_meta(self, meta):
        _gz, meta_path = self._partial_paths()
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump({"version": meta["version"], "md5": meta.get("md5") or ""}, f)
        except OSError:
            pass

    def _stream_gz_once(self, session, meta, on_progress):
        """单次流式下载（带 Range 续传）。返回完整大小；中断抛异常由上层重试。"""
        gz_path, _ = self._partial_paths()
        offset = self._partial_size()
        headers = dict(CATALOG_UA)
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        with session.get(meta["url"], headers=headers, stream=True, timeout=(30, 60)) as r:
            if r.status_code == 416 and offset > 0:
                # 服务器说已无可续内容：多半已下完整，交 MD5 校验裁决
                log_line(self.logger, f"[catalog] range not satisfiable at {offset}, treat as complete")
                return offset
            r.raise_for_status()
            total = 0
            if r.status_code == 206:
                # Content-Range: bytes start-end/total
                cr = r.headers.get("Content-Range", "")
                m = re.search(r"/(\d+)\s*$", cr)
                if m:
                    total = int(m.group(1))
                if not total:
                    cl = int(r.headers.get("Content-Length") or 0)
                    total = offset + cl if cl else 0
                mode = "ab"
                done = offset
                log_line(self.logger, f"[catalog] resume at {offset} total={total}")
            else:
                # 200：服务器不支持 Range（或从零下），整下覆盖
                if offset > 0:
                    log_line(self.logger, "[catalog] server ignored Range, restart full download")
                total = int(r.headers.get("Content-Length") or 0)
                mode = "wb"
                done = 0
            last_pct = -1
            with open(gz_path, mode) as out:
                # 64KB 分块：连接中断时已收数据尽量已落盘，续传少丢进度
                for chunk in r.iter_content(64 * 1024):
                    if not chunk:
                        continue
                    out.write(chunk)
                    out.flush()
                    done += len(chunk)
                    if total > 0 and on_progress:
                        pct = min(80, done * 80 // total)
                        if pct != last_pct:
                            last_pct = pct
                            on_progress(pct, f"正在下载曲库 {done * 100 // total}%"
                                              f"（{done // 1048576}/{total // 1048576}MB）")
            if total > 0 and done < total:
                raise ConnectionError(f"catalog stream ended early {done}/{total}")
            return done

    def download_and_install(self, on_progress=None):
        """下载并安装曲库（断点续传+自动重试）。成功返回 (db_path, version)。"""
        t0 = time.time()
        tmp_path = self.db_path + ".download"
        retry_sleep = getattr(self, "retry_sleep", time.sleep)
        _last_pct = [0]
        _orig_progress = on_progress
        def on_progress(pct, detail=None):
            _last_pct[0] = pct
            if _orig_progress:
                _orig_progress(pct, detail)
        try:
            for cycle in range(2):  # 第 2 轮仅用于 MD5 不符后整下重来
                s = direct_session()
                cookie = self._login(s)
                if not cookie:
                    raise CatalogDownloadError(
                        "连不上曲库服务，请检查网络后点「检查曲库更新」重试")
                meta = self._sync_meta(s, cookie)
                if not meta:
                    raise CatalogDownloadError(
                        "曲库服务暂时不可用，请稍后点「检查曲库更新」重试")
                version = meta["version"]
                self._check_partial_meta(meta)
                self._save_partial_meta(meta)
                log_line(self.logger,
                         f"[catalog] downloading db gz host={urlparse(meta['url']).netloc} "
                         f"version={version} partial={self._partial_size()}")
                done = 0
                last_exc = None
                for attempt in range(1, self.MAX_DOWNLOAD_ATTEMPTS + 1):
                    try:
                        if attempt > 1:
                            # 重试前刷新登录与下载地址（旧地址可能已过期）
                            s = direct_session()
                            cookie = self._login(s)
                            fresh = self._sync_meta(s, cookie) if cookie else None
                            if fresh:
                                if str(fresh["version"]) != str(meta["version"]) \
                                        or (fresh.get("md5") or "").upper() != (meta.get("md5") or "").upper():
                                    log_line(self.logger, "[catalog] remote changed during retry, restart")
                                    self._clear_partial()
                                    meta = fresh
                                    version = meta["version"]
                                    self._save_partial_meta(meta)
                                else:
                                    meta = fresh
                        done = self._stream_gz_once(s, meta, on_progress)
                        last_exc = None
                        break
                    except Exception as e:
                        last_exc = e
                        have = self._partial_size()
                        log_line(self.logger,
                                 f"[catalog] attempt {attempt}/{self.MAX_DOWNLOAD_ATTEMPTS} "
                                 f"failed have={have} {type(e).__name__}: {e}")
                        if attempt >= self.MAX_DOWNLOAD_ATTEMPTS:
                            break
                        if on_progress:
                            on_progress(_last_pct[0], "网络中断，正在自动重试，"
                                                     "已下载的进度已保存")
                        retry_sleep(min(30, 2 ** attempt))
                if last_exc is not None:
                    have_mb = self._partial_size() // 1048576
                    raise CatalogDownloadError(
                        f"曲库下载中断（已下 {have_mb}MB，进度已保存），"
                        "请检查网络后点「检查曲库更新」，会接着上次的进度继续下载")
                gz_path, _ = self._partial_paths()
                log_line(self.logger,
                         f"[catalog] gz downloaded bytes={done} elapsed={time.time()-t0:.1f}s")
                if on_progress:
                    on_progress(80, "正在校验曲库文件")
                if meta["md5"]:
                    h = hashlib.md5()
                    with open(gz_path, "rb") as f:
                        for chunk in iter(lambda: f.read(256 * 1024), b""):
                            h.update(chunk)
                    if h.hexdigest().upper() != meta["md5"]:
                        log_line(self.logger, "[catalog] md5 mismatch, discard partial")
                        self._clear_partial()
                        if cycle == 0:
                            if on_progress:
                                on_progress(0, "曲库文件校验没通过，正在重新下载")
                            continue
                        raise CatalogDownloadError(
                            "曲库文件校验没通过，请点「检查曲库更新」重新下载")
                if on_progress:
                    on_progress(84, "正在解压曲库")
                try:
                    with gzip.open(gz_path, "rb") as gz, open(tmp_path, "wb") as out:
                        shutil.copyfileobj(gz, out, 256 * 1024)
                except (OSError, EOFError) as e:
                    log_line(self.logger, f"[catalog] gunzip failed {type(e).__name__}: {e}")
                    self._clear_partial()
                    if cycle == 0:
                        continue
                    raise CatalogDownloadError(
                        "曲库文件解压失败，请点「检查曲库更新」重新下载")
                if on_progress:
                    on_progress(96, "正在安装曲库")
                backup = self.db_path + ".backup"
                if os.path.exists(backup):
                    os.remove(backup)
                if os.path.exists(self.db_path):
                    os.rename(self.db_path, backup)
                try:
                    os.rename(tmp_path, self.db_path)
                except OSError:
                    if os.path.exists(backup):
                        os.rename(backup, self.db_path)
                    raise
                if os.path.exists(backup):
                    os.remove(backup)
                with open(self.version_path, "w", encoding="utf-8") as f:
                    f.write(version)
                with open(self.stamp_path, "w", encoding="utf-8") as f:
                    f.write(str(int(time.time() * 1000)))
                self._clear_partial()
                if on_progress:
                    on_progress(100, "曲库就绪")
                log_line(self.logger,
                         f"[catalog] installed db version={version} elapsed={time.time()-t0:.1f}s")
                return self.db_path, version
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass


# ────────────────────────── 歌曲取址 ──────────────────────────

class ResolveError(Exception):
    def __init__(self, message, risk_blocked=False):
        super().__init__(message)
        self.risk_blocked = risk_blocked


class AnnouncementFileError(Exception):
    """下载回来的文件是源站下发的「版本停用公告」（精确大小命中），不是真歌。"""


def is_source_dead_error(exc):
    """下载阶段「源已死」类失败：公告文件，或文件 HTTP 403/404/410。

    v1.5.8：这类失败说明刚用的源给不出真歌文件（如 zk 取址成功但文件
    404），应立即沉底换源重试，且不消耗每首歌的尝试次数——死源不该
    把活源的尝试机会吃掉。超时/断连等网络类失败仍计次数。
    """
    if isinstance(exc, AnnouncementFileError):
        return True
    resp = getattr(exc, "response", None)
    return getattr(resp, "status_code", None) in (403, 404, 410)


def validate_song_url(url, musicno):
    """校验取址结果真是所点歌曲（v1.5.6 公告事故修复）。

    真歌 URL 的文件名恒为 <musicno>.ts；公告/demo 地址文件名与歌曲编号
    无关（如 10188555.ts），且落在已知公告域名下。两条任一不合即拒绝，
    调用方继续试下一源，且不把该源提升为成功源。
    """
    if not url or not musicno:
        return False
    try:
        u = urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    for bad in ANNOUNCE_URL_HOSTS:
        if host == bad or host.endswith("." + bad):
            return False
    filename = (u.path or "").rsplit("/", 1)[-1]
    return filename == f"{musicno}.ts"


def cleanup_announcement_cache(cache_dir, logger=None):
    """删除缓存目录里被公告污染的 .ts（大小恰好 ANNOUNCE_FILE_SIZE）。

    只扫缓存目录顶层、只删精确大小命中的 .ts 文件，删前逐个记日志；
    返回已删除文件路径列表。目录不存在/读不了时返回空列表，不抛错。
    """
    removed = []
    if not cache_dir or not os.path.isdir(cache_dir):
        return removed
    try:
        names = os.listdir(cache_dir)
    except OSError as e:
        log_line(logger, f"[cache-clean] listdir failed dir={cache_dir} {type(e).__name__}")
        return removed
    for name in names:
        if not name.lower().endswith(".ts"):
            continue
        path = os.path.join(cache_dir, name)
        try:
            if not os.path.isfile(path) or os.path.getsize(path) != ANNOUNCE_FILE_SIZE:
                continue
        except OSError:
            continue
        log_line(logger, f"[cache-clean] removing announcement cache file={name} bytes={ANNOUNCE_FILE_SIZE}")
        try:
            os.remove(path)
            removed.append(path)
        except OSError as e:
            log_line(logger, f"[cache-clean] remove failed file={name} {type(e).__name__}")
    if removed:
        log_line(logger, f"[cache-clean] removed {len(removed)} announcement file(s) from {cache_dir}")
    return removed


def clean_get(url, timeout=RESOLVE_TIMEOUT_S):
    """裸 HTTP GET：只发 Host + Accept（与安卓版 rawCleanGet 一致，避开源站风控）。返回 (status, body)。"""
    u = urlparse(url)
    host = u.hostname
    port = u.port or 80
    path = u.path or "/"
    if u.query:
        path += "?" + u.query
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", u.netloc)
        conn.putheader("Accept", "*/*")
        conn.endheaders()
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", "replace")
        return resp.status, body
    finally:
        conn.close()


class SongUrlResolver:
    """源站依次取址：i.php 取 token → do.php 取播放地址；成功源置顶、失败源沉底。

    v1.5.6：取址结果必须过 validate_song_url（文件名=<musicno>.ts 且非
    公告域名）才算成功；公告地址按失败处理、该源沉底、继续试下一源。
    """

    def __init__(self, logger=None):
        self.logger = logger
        self.hosts = list(DEFAULT_HOSTS)
        self.mac = device_mac()
        self.sn = DEVICE_SN
        self.last_host = ""
        self.saw_risk_403 = False

    def _demote(self, host):
        if host in self.hosts:
            self.hosts.remove(host)
            self.hosts.append(host)

    def demote(self, host):
        """下载阶段失败（超时/公告文件）时把刚用的源沉底，下次取址换源重试。"""
        if host:
            self._demote(host)

    def _promote(self, host):
        if host in self.hosts:
            self.hosts.remove(host)
            self.hosts.insert(0, host)

    def _fetch_token(self, host):
        ts = int(time.time())
        params = f"appid={APP_ID}&mac={self.mac}_{self.sn}&sn={self.sn}&time={ts}&ver={VER}&vn={VN}"
        sign = md5hex(params + APP_KEY)
        status, body = clean_get(f"{host}/i.php?{params}&sign={sign}")
        if status == 403:
            # 单源 403 不停链（与安卓版一致：该源沉底，继续试下一源）；全源 403 才报试用窗口
            self.saw_risk_403 = True
            log_line(self.logger, f"[resolve] token HTTP 403 (risk) host={host}")
            return None
        if status not in range(200, 300):
            log_line(self.logger, f"[resolve] token HTTP {status} host={host}")
            return None
        try:
            j = json.loads(body)
        except ValueError:
            return None
        if j.get("code") != 200:
            log_line(self.logger, f"[resolve] token code={j.get('code')} host={host}")
            return None
        return j.get("token") or None

    def _fetch_song_url(self, host, token, musicno, resolution):
        ts = int(time.time())
        # token 原样拼接（含 "="），与安卓版一致
        params = (
            f"appid={APP_ID}&device={self.mac}_{self.sn}&ish265=0&ls=1"
            f"&musicno={musicno}&resolution={resolution}&sn={self.sn}&time={ts}&token={token}"
        )
        sign = md5hex(params + SDK_KEY)
        status, body = clean_get(
            f"{host}/music/do.php?{params}&sign={sign}",
            timeout=RESOLVE_DO_TIMEOUT_S)
        if status == 403:
            self.saw_risk_403 = True
            log_line(self.logger, f"[resolve] do.php HTTP 403 (risk) host={host}")
            return None
        if status not in range(200, 300):
            log_line(self.logger, f"[resolve] do.php HTTP {status} host={host}")
            return None
        try:
            j = json.loads(body)
        except ValueError:
            return None
        if j.get("code") != 200:
            log_line(self.logger, f"[resolve] do.php code={j.get('code')} host={host}")
            return None
        return j.get("data") or None

    def resolve(self, musicno, resolution="720"):
        """返回播放/下载 URL；全部失败抛 ResolveError。

        总预算至少保证轮完整个源池一遍（每源 token+do.php 两次请求、
        每次至多 RESOLVE_TIMEOUT_S），源池变大时预算自动放大，不会
        还没试到活源就因预算耗尽停链（v1.5.8）。
        """
        if not musicno:
            raise ResolveError("缺少歌曲编号")
        t0 = time.time()
        last_err = "no-source"
        self.saw_risk_403 = False
        self.last_host = ""
        budget = max(
            RESOLVE_BUDGET_S,
            len(self.hosts) * (RESOLVE_TIMEOUT_S + RESOLVE_DO_TIMEOUT_S) + 15)
        for host in list(self.hosts):
            if time.time() - t0 > budget:
                last_err = "budget-exceeded"
                break
            try:
                token = self._fetch_token(host)
            except Exception as e:
                log_line(self.logger, f"[resolve] token err host={host} {type(e).__name__}")
                self._demote(host)
                last_err = "token-fail"
                continue
            if not token:
                self._demote(host)
                last_err = "token-fail"
                continue
            try:
                url = self._fetch_song_url(host, token, musicno, resolution)
            except Exception as e:
                log_line(self.logger, f"[resolve] do.php err host={host} {type(e).__name__}")
                self._demote(host)
                last_err = "no-url"
                continue
            if url and not validate_song_url(url, musicno):
                # 公告/demo 地址：不是所点歌曲。按失败处理、沉底、换下一源，
                # 绝不提升为成功源（v1.5.6 公告事故根因之一就是无校验置顶）。
                log_line(
                    self.logger,
                    f"[resolve] rejected non-song url musicno={musicno} src={host} urlHost={urlparse(url).netloc}",
                )
                self._demote(host)
                last_err = "bad-url"
                continue
            if url:
                self._promote(host)
                self.last_host = host
                log_line(
                    self.logger,
                    f"[resolve] OK musicno={musicno} src={host} urlHost={urlparse(url).netloc} elapsed={time.time()-t0:.1f}s",
                )
                return url
            self._demote(host)
            last_err = "no-url"
        if self.saw_risk_403:
            raise ResolveError("歌曲源暂时限制了访问，请稍后再试", risk_blocked=True)
        raise ResolveError("歌曲源没有响应，请检查网络后重试")


# ────────────────────────── 设备心跳 ──────────────────────────

def send_heartbeat(boot=False, logger=None):
    """向 hbeat.ktvsky.com 上报设备身份（参数与安卓版 sendDeviceHeartbeat 一致，机型字段用固定值）。"""
    try:
        mac = device_mac()
        now = int(time.time() * 1000)
        q = (
            f"_src=600007&_src_at=600001&_m={quote('Windows PC')}&_mac={mac}"
            f"&_vc=4&_vn={VN}&_pkn={LEGACY_PACKAGE}&_player=0&_boot={1 if boot else 0}"
            f"&_ts={now}&_api=29&ktv_id={LEGACY_KTV_ID}&androidid={mac}"
            f"&_manuf={quote('Microsoft')}&_cid=A_{mac}&d_name={quote('Windows')}"
            f"&d_device={quote('windows')}&d_board={quote('windows')}&d_hardware={quote('windows')}"
            f"&d_fingerprint={quote('windows')}&d_incremental={quote('1.0')}"
            f"&d_release={quote('10')}&d_utc={now}&d_user=dpi"
        )
        r = direct_session().post(
            f"http://hbeat.ktvsky.com/whoami?{q}",
            data=b"",
            headers={"Content-Type": "text/plain; charset=utf-8"},
            timeout=8,
        )
        log_line(logger, f"[heartbeat] HTTP {r.status_code} boot={boot}")
        return r.status_code
    except Exception as e:
        log_line(logger, f"[heartbeat] failed {type(e).__name__}")
        return None


class HeartbeatThread(threading.Thread):
    def __init__(self, logger=None):
        super().__init__(daemon=True, name="ktv-heartbeat")
        self.logger = logger
        self._stop = threading.Event()

    def run(self):
        send_heartbeat(boot=True, logger=self.logger)
        while not self._stop.wait(HEARTBEAT_INTERVAL_S):
            send_heartbeat(boot=False, logger=self.logger)

    def stop(self):
        self._stop.set()


# ────────────────────────── 曲库查询 ──────────────────────────

SONG_SELECT = (
    "SELECT s.id, s.name, s.name_cap, s.name_full, s.lang, s.filename, "
    "s.path, s.accomp, s.hot_score, s.local_hot_score, s.lyrics, "
    "s.original, s.o_mode_channels_str, "
    "(SELECT group_concat(sg.name,'、') FROM song_singer_relations ssr "
    "INNER JOIN singers sg ON sg.id=ssr.singer_id WHERE ssr.song_id=s.id) AS singer_names "
    "FROM songs s "
)
RECOMMEND_ORDER = "ORDER BY s.rec_score DESC, s.local_hot_score DESC, s.hot_score DESC"


def _text_condition(query, alias, columns, args):
    """与安卓版 textKeywordCondition 一致：拉丁走 GLOB 前缀索引列，中文走 LIKE。"""
    if all(ord(c) < 128 for c in query):
        pattern = query.upper().replace("[", "[[]") + "*"
        indexed = [c for c in columns if c in ("name_cap", "name_full")] or columns
        args.extend([pattern] * len(indexed))
        return "(" + " OR ".join(f"{alias}{c} GLOB ?" for c in indexed) + ")"
    pattern = f"%{query}%"
    text_cols = [c for c in columns if c in ("name_trim", "name")] or columns
    args.extend([pattern] * len(text_cols))
    return "(" + " OR ".join(f"{alias}{c} LIKE ?" for c in text_cols) + ")"


def _row_to_song(row):
    (sid, name, name_cap, name_full, lang, filename, path, accomp,
     hot, local_hot, lyrics, original, omode, singers) = row
    try:
        accomp_i = int(str(accomp).strip())
    except (TypeError, ValueError):
        accomp_i = 0
    return {
        "id": sid,
        "title": name or "",
        "pinyin": name_cap or "",
        "pinyinFull": name_full or "",
        "language": lang or "",
        "filename": filename or "",
        "dbPath": path or "",
        "accomp": accomp_i,
        "hotScore": hot or 0,
        "localHotScore": local_hot or 0,
        "lyrics": lyrics or "",
        "original": original or "",
        "oModeChannels": omode or "",
        "singer": singers or "未知歌手",
        "musicno": (filename or "").rsplit(".", 1)[0] if filename else "",
    }


# ── 歌手分类（v1.5.5；v1.5.5.1 修热门排序脏数据） ─────────────
# 数据依据（2026-12-08 飞牛 muse.db 实测，138610 位歌手）：
# singers 表确有 area（地区）与 type（性别/组合）两个字段，可直接用作分类条件，
# 无需猜歌手籍贯。实测分布：area 大陆 98474 / 外国 24430 / 中国 5662（全是组合）
# / 港台 4788 / 空 5256；type 男 61131 / 女 42136 / 组合 10191 / 歌星 5380
# / 空 19772。tags_str 里没有任何含“网络/网红”的标签（LIKE 查询均为 0），
# 库里不存在“网络歌手”这个官方标签——因此“其他/未分类”一类按规则定义：
# 库里没给地区或性别的歌手（type 不在 男/女/组合，或 area 为空）；它不是
# 真正的“网络歌手”标签，分不出的绝不硬分。
# 各分类是独立筛选条件而非互斥分区（例如外国组合同时属于“组合”与“外国”，
# 外国歌星同时属于“外国”与“其他/未分类”），界面按分类名展示，不宣称分区。
#
# 热门排序修复（2026-12-08 serpro 真机 muse.db 实查）：
# 120 位歌手的 hot_score 是 INT_MAX（2147483647）异常满分，且这 120 行的
# local_hot_score / rec_score 全为 0，不能靠这两个字段区分真热门与脏行；
# 歌曲表里另有 545 首歌的 hot_score 也是 INT_MAX。非异常歌手热度与本人
# 非异常歌曲 hot_score 汇总同量级（卓依婷 59101587 vs 汇总 62186927，
# 张学友 20789865 vs 22602803），故定版“有效热度”：歌手 hot_score 非异常时
# 用原值；异常满分时改用本人全部未删除歌曲中、剔除 INT_MAX 歌曲后的
# hot_score 汇总。实查结果：邓丽君 32507400、刀郎 24777064、刘德华
# 22355975、伍佰 7735964，仍在前排；“一生有你”仅 17428（全部歌手第
# 5326 位）、“94836部队”仅 1349（第 28499 位）、“机务一中队”/“常欢”
# 为 0，自然沉底。热门分类也按有效热度 >=100000 判定（1904 -> 1881 位，
# 23 位靠异常满分混入且有效热度不足的歌手不再算热门）。
# 有效热度预计算进 muse.db 内的 maidong_singer_rank 派生表并建排序索引
# （见 ensure_perf_indexes），避免每页现算把 v1.5.4 的毫秒级翻页拖慢；
# 派生表尚未建好时，查询走同一公式的兜底表达式，结果一致、只是慢一些。
SINGER_HOT_SENTINEL = 2147483647
SINGER_HOT_THRESHOLD = 100000
SINGER_CATEGORIES = [
    ("all", "全部歌手", ""),
    ("hot", "热门歌手", "{eff} >= 100000"),
    ("hk_m", "港台男", "{p}area='港台' AND {p}type='男'"),
    ("hk_f", "港台女", "{p}area='港台' AND {p}type='女'"),
    ("cn_m", "内地男", "{p}area='大陆' AND {p}type='男'"),
    ("cn_f", "内地女", "{p}area='大陆' AND {p}type='女'"),
    ("group", "组合", "{p}type='组合'"),
    ("foreign", "外国歌手", "{p}area='外国'"),
    ("other", "其他·未分类", "({p}type NOT IN ('男','女','组合') OR {p}area='')"),
]
SINGER_CATEGORY_KEYS = [k for k, _l, _c in SINGER_CATEGORIES]

# 兜底查询用的有效热度表达式（歌手表别名固定 sg；只对异常满分行跑子查询）。
_SINGER_EFFECTIVE_HOT_EXPR = (
    "CASE WHEN sg.hot_score = 2147483647 THEN COALESCE(("
    "SELECT SUM(CASE WHEN s.hot_score < 2147483647 THEN s.hot_score ELSE 0 END) "
    "FROM song_singer_relations ssr "
    "INNER JOIN songs s ON s.id = ssr.song_id AND s.deleted_at IS NULL "
    "WHERE ssr.singer_id = sg.id), 0) ELSE sg.hot_score END"
)


def _singer_category_condition(category, prefix="", effective_expr="effective_hot"):
    """分类对应的 SQL 条件（拼在 WHERE 后，含前导 AND；未知分类按全部处理）。

    prefix：area/type 字段的表别名前缀（派生表查询为空，歌手表兜底查询为
    "sg."）；effective_expr：有效热度表达式（派生表为列名，兜底为公式）。
    """
    for _k, _l, _cond in SINGER_CATEGORIES:
        if _k == category and _cond:
            return " AND " + _cond.format(p=prefix, eff=effective_expr)
    return ""


class MuseDb:
    # v1.5.4：一次建好的查询索引（建在 muse.db 文件本身；曲库同步换新库后按
    # db_version 重新建一次，见 ensure_perf_indexes）。
    # v1.5.5.1：同一入口再建 maidong_singer_rank 派生表（歌手有效热度预计算
    # + 排序索引），修 120 位异常满分歌手整组顶到热门前排的问题。
    PERF_INDEXES = [
        ("idx_perf_singers_hot",
         "CREATE INDEX IF NOT EXISTS idx_perf_singers_hot "
         "ON singers(hot_score DESC, local_hot_score DESC, name ASC)"),
    ]
    PERF_INDEX_MARKER = "v1551-1"

    def __init__(self, db_path):
        self.db_path = db_path
        self._conn = None
        self._lock = threading.Lock()
        # v1.5.4：总数缓存。翻页每点一次就重算一次 COUNT 是慢的主因之一；
        # 同一关键词/分类的总数在库不变时不会变，缓存起来只算一次。
        self._count_cache = {}
        self._count_cache_stamp = None

    def open(self):
        if self._conn is not None:
            return True
        if not os.path.exists(self.db_path):
            return False
        try:
            self._conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False)
            # v1.5.4：读连接调优——等写锁（后台建索引时读操作等一等而不是
            # 直接报错）、64MB 页缓存、256MB mmap、临时表放内存。
            try:
                self._conn.execute("PRAGMA busy_timeout=15000")
                self._conn.execute("PRAGMA cache_size=-64000")
                self._conn.execute("PRAGMA mmap_size=268435456")
                self._conn.execute("PRAGMA temp_store=MEMORY")
            except sqlite3.Error:
                pass
            self._count_cache = {}
            self._count_cache_stamp = self._db_stamp()
            return True
        except sqlite3.Error:
            self._conn = None
            return False

    def close(self):
        with self._lock:
            if self._conn:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
        self._count_cache = {}
        self._count_cache_stamp = None

    def _db_stamp(self):
        """库文件指纹（mtime+大小）：文件被同步替换后缓存即失效。"""
        try:
            st = os.stat(self.db_path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _cached_count(self, key, sql, args=()):
        """带缓存的 COUNT：同一 key 在库不变时只查一次。"""
        if self._count_cache_stamp != self._db_stamp():
            self._count_cache = {}
            self._count_cache_stamp = self._db_stamp()
        if key in self._count_cache:
            return self._count_cache[key]
        n = self._count(sql, args)
        self._count_cache[key] = n
        return n

    def _has_singer_rank(self, conn=None):
        """maidong_singer_rank 派生表是否已建好（conn 给定时不另取锁）。"""
        try:
            if conn is not None:
                row = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='maidong_singer_rank'"
                ).fetchone()
                return row is not None
            if not self.open():
                return False
            with self._lock:
                row = self._conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='maidong_singer_rank'"
                ).fetchone()
                return row is not None
        except sqlite3.Error:
            return False

    def ensure_perf_indexes(self, logger=None):
        """一次建好 PERF_INDEXES 与歌手有效热度派生表（后台线程调用；失败只记日志）。

        曲库同步会整体替换 muse.db，所以按 db_version 做标记：版本变了
        就重建一次；已建好时直接跳过。派生表 maidong_singer_rank 只存
        歌手列表需要的字段与预计算 effective_hot（规则见 SINGER_CATEGORIES
        上方注释），不改官方 singers 表本身。"""
        try:
            data_dir = os.path.dirname(self.db_path)
            version = ""
            try:
                with open(os.path.join(data_dir, "db_version.txt"), "r", encoding="utf-8") as f:
                    version = f.read().strip()
            except OSError:
                version = str(self._db_stamp())
            marker_path = os.path.join(data_dir, "db_indexes_v1551.txt")
            try:
                with open(marker_path, "r", encoding="utf-8") as f:
                    if f.read().strip() == version + "|" + self.PERF_INDEX_MARKER and self._has_singer_rank():
                        return True
            except OSError:
                pass
            conn = sqlite3.connect(self.db_path, timeout=30)
            try:
                conn.execute("BEGIN IMMEDIATE")
                for _name, sql in self.PERF_INDEXES:
                    conn.execute(sql)
                # v1.5.5.1：歌手有效热度派生表。整表重建放在同一事务里，
                # 读连接要么看不到表（走兜底公式），要么看到完整新表，
                # 不会读到建一半的数据。
                conn.execute("DROP TABLE IF EXISTS maidong_singer_rank")
                conn.execute(
                    "CREATE TABLE maidong_singer_rank ("
                    "singer_id TEXT PRIMARY KEY, name TEXT, name_cap TEXT, "
                    "name_full TEXT, name_trim TEXT, area TEXT, type TEXT, "
                    "deleted_at INTEGER, hot_score INTEGER, "
                    "local_hot_score INTEGER, effective_hot INTEGER NOT NULL)"
                )
                conn.execute(
                    "INSERT INTO maidong_singer_rank "
                    "SELECT sg.id, sg.name, sg.name_cap, sg.name_full, sg.name_trim, "
                    "sg.area, sg.type, sg.deleted_at, sg.hot_score, sg.local_hot_score, "
                    "CASE WHEN sg.hot_score = 2147483647 "
                    "THEN COALESCE(clean.clean_sum, 0) ELSE sg.hot_score END "
                    "FROM singers sg LEFT JOIN ("
                    "SELECT ssr.singer_id, "
                    "SUM(CASE WHEN s.hot_score < 2147483647 THEN s.hot_score ELSE 0 END) AS clean_sum "
                    "FROM song_singer_relations ssr "
                    "INNER JOIN singers x ON x.id = ssr.singer_id "
                    "AND x.hot_score = 2147483647 "
                    "INNER JOIN songs s ON s.id = ssr.song_id AND s.deleted_at IS NULL "
                    "GROUP BY ssr.singer_id"
                    ") clean ON clean.singer_id = sg.id"
                )
                conn.execute(
                    "CREATE INDEX idx_maidong_singer_rank_hot "
                    "ON maidong_singer_rank(effective_hot DESC, local_hot_score DESC, "
                    "name ASC, singer_id ASC)"
                )
                n_rank = conn.execute("SELECT COUNT(*) FROM maidong_singer_rank").fetchone()[0]
                n_singers = conn.execute("SELECT COUNT(*) FROM singers").fetchone()[0]
                if n_rank != n_singers:
                    raise sqlite3.Error(f"singer rank rows {n_rank} != singers {n_singers}")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            try:
                with open(marker_path, "w", encoding="utf-8") as f:
                    f.write(version + "|" + self.PERF_INDEX_MARKER)
            except OSError:
                pass
            log_line(logger, "[db] perf indexes + singer rank ready")
            return True
        except Exception as e:
            log_line(logger, f"[db] perf indexes skipped: {type(e).__name__}: {e}")
            return False

    def is_available(self):
        return self._conn is not None

    def _songs(self, sql, args=()):
        if not self.open():
            return []
        with self._lock:
            try:
                rows = self._conn.execute(sql, args).fetchall()
            except sqlite3.Error:
                return []
        return [_row_to_song(r) for r in rows]

    def _count(self, sql, args=()):
        if not self.open():
            return 0
        with self._lock:
            try:
                row = self._conn.execute(sql, args).fetchone()
                return int(row[0]) if row else 0
            except sqlite3.Error:
                return 0

    def song_count(self):
        return self._cached_count(("total",), "SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL")

    # ── 分页总数（v1.4：界面显示「第 X 页 / 共 Y 页」；v1.5.4：结果缓存，
    # 翻页不再每次重算） ──
    def count_search_songs(self, keyword, language=None):
        q = (keyword or "").strip()
        if not q:
            return 0
        args = []
        cond = _text_condition(q, "s.", ["name", "name_cap", "name_full", "name_trim"], args)
        lang_cond = ""
        if language and language != "全部":
            args.append(language)
            lang_cond = " AND s.lang=?"
        return self._cached_count(
            ("search", q, language or ""),
            f"SELECT COUNT(*) FROM songs s WHERE s.deleted_at IS NULL AND {cond}{lang_cond}",
            args,
        )

    def count_search_songs_by_singer(self, keyword):
        # v1.5.4：旧写法是 EXISTS 关联子查询，逐首歌查歌手（serpro 实测 14 秒）。
        # 改成歌手驱动：先按名字找出歌手 id，再按歌手 id 反查歌（实测 44 毫秒，
        # 结果与旧写法逐行对照一致）。
        q = (keyword or "").strip()
        if not q:
            return 0
        args = []
        cond = _text_condition(q, "sg.", ["name", "name_cap", "name_full", "name_trim"], args)
        return self._cached_count(
            ("search_singer", q),
            "SELECT COUNT(*) FROM songs s WHERE s.deleted_at IS NULL AND s.id IN ("
            "SELECT ssr.song_id FROM song_singer_relations ssr WHERE ssr.singer_id IN ("
            f"SELECT sg.id FROM singers sg WHERE sg.deleted_at IS NULL AND {cond}))",
            args,
        )

    def count_songs_by_language(self, language):
        if not language or language == "全部":
            return self.song_count()
        return self._cached_count(
            ("lang", language),
            "SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL AND lang=?",
            (language,),
        )

    def count_songs_in_playlist(self, playlist_id):
        return self._cached_count(
            ("playlist", playlist_id),
            "SELECT COUNT(*) FROM songs s INNER JOIN playlist_songs ps ON s.id=ps.song_id "
            "WHERE ps.playlist_id=? AND s.deleted_at IS NULL",
            (playlist_id,),
        )

    def count_singers(self, keyword, category="all"):
        q = (keyword or "").strip()
        args = []
        if self._has_singer_rank():
            cond = ""
            if q:
                cond = " AND " + _text_condition(q, "", ["name", "name_cap", "name_full", "name_trim"], args)
            cond += _singer_category_condition(category)
            sql = (
                "SELECT COUNT(*) FROM maidong_singer_rank "
                "WHERE deleted_at IS NULL AND name IS NOT NULL AND name<>'' "
                f"{cond}"
            )
        else:
            # 派生表未建好（启动后台建表期间/建表失败）：同一有效热度公式兜底。
            cond = ""
            if q:
                cond = " AND " + _text_condition(q, "sg.", ["name", "name_cap", "name_full", "name_trim"], args)
            cond += _singer_category_condition(category, "sg.", _SINGER_EFFECTIVE_HOT_EXPR)
            sql = (
                "SELECT COUNT(*) FROM singers sg "
                "WHERE sg.deleted_at IS NULL AND sg.name IS NOT NULL AND sg.name<>'' "
                f"{cond}"
            )
        return self._cached_count(("singers", q, category), sql, args)

    def count_songs_by_singer_id(self, singer_id):
        # v1.5.4：同上，EXISTS 改 JOIN（serpro 实测 5.3 秒 → 0 毫秒）。
        return self._cached_count(
            ("singer_id", singer_id),
            "SELECT COUNT(*) FROM songs s INNER JOIN song_singer_relations ssr ON ssr.song_id=s.id "
            "WHERE ssr.singer_id=? AND s.deleted_at IS NULL",
            (singer_id,),
        )

    def search_songs(self, keyword, offset, limit, language=None):
        q = (keyword or "").strip()
        if not q:
            return []
        args = []
        cond = _text_condition(q, "s.", ["name", "name_cap", "name_full", "name_trim"], args)
        lang_cond = ""
        if language and language != "全部":
            args.append(language)
            lang_cond = " AND s.lang=?"
        args += [limit, offset]
        return self._songs(
            f"{SONG_SELECT} WHERE s.deleted_at IS NULL AND {cond}{lang_cond} "
            f"{RECOMMEND_ORDER}, s.name ASC LIMIT ? OFFSET ?",
            args,
        )

    def search_songs_by_singer(self, keyword, offset, limit):
        # v1.5.4：旧写法 EXISTS 逐首歌查歌手，serpro 实测 14 秒/页。改成歌手
        # 驱动 IN 查询（先找歌手 id 再反查歌），实测 44 毫秒，结果逐行一致。
        q = (keyword or "").strip()
        if not q:
            return []
        args = []
        cond = _text_condition(q, "sg.", ["name", "name_cap", "name_full", "name_trim"], args)
        args += [limit, offset]
        return self._songs(
            f"{SONG_SELECT} WHERE s.deleted_at IS NULL AND s.id IN ("
            f"SELECT ssr.song_id FROM song_singer_relations ssr WHERE ssr.singer_id IN ("
            f"SELECT sg.id FROM singers sg WHERE sg.deleted_at IS NULL AND {cond})) "
            f"{RECOMMEND_ORDER} LIMIT ? OFFSET ?",
            args,
        )

    def hot_songs(self, offset, limit):
        return self._songs(
            f"{SONG_SELECT} WHERE s.deleted_at IS NULL {RECOMMEND_ORDER} LIMIT ? OFFSET ?",
            (limit, offset),
        )

    def songs_by_language(self, language, offset, limit):
        if not language or language == "全部":
            return self.hot_songs(offset, limit)
        return self._songs(
            f"{SONG_SELECT} WHERE s.deleted_at IS NULL AND s.lang=? {RECOMMEND_ORDER} LIMIT ? OFFSET ?",
            (language, limit, offset),
        )

    def languages(self):
        if not self.open():
            return []
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT name FROM song_langs WHERE deleted_at IS NULL ORDER BY sort_no ASC"
                ).fetchall()
                return [r[0] for r in rows if r[0]]
            except sqlite3.Error:
                return []

    def playlists(self, offset=0, limit=200):
        if not self.open():
            return []
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT id, name, song_count FROM playlists WHERE deleted_at IS NULL "
                    "ORDER BY hot_score DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                ).fetchall()
                return [{"id": r[0], "name": r[1], "songCount": r[2]} for r in rows]
            except sqlite3.Error:
                return []

    def songs_in_playlist(self, playlist_id, offset, limit):
        return self._songs(
            f"{SONG_SELECT} INNER JOIN playlist_songs ps ON s.id=ps.song_id "
            f"WHERE ps.playlist_id=? AND s.deleted_at IS NULL {RECOMMEND_ORDER} LIMIT ? OFFSET ?",
            (playlist_id, limit, offset),
        )

    def song_by_id(self, song_id):
        rows = self._songs(
            f"{SONG_SELECT} WHERE s.id=? AND s.deleted_at IS NULL LIMIT 1", (song_id,)
        )
        return rows[0] if rows else None

    # ── 歌手列表（v1.1 新增；v1.5.5 加分类筛选；v1.5.5.1 有效热度排序） ──
    def singers(self, keyword, offset, limit, category="all"):
        """歌手列表：可按名字/拼音首字母/全拼搜索，空关键字按有效热度列全部。

        category 见 core.SINGER_CATEGORIES（全部/热门/港台男/港台女/内地男/
        内地女/组合/外国/其他·未分类）；所有分类下均按有效热度降序（异常
        满分歌手已按非异常歌曲热度汇总封顶，见 SINGER_CATEGORIES 上方注释），
        热门主流在前、脏行沉底。返回的 hotScore 即有效热度。"""
        if not self.open():
            return []
        q = (keyword or "").strip()
        args = []
        with self._lock:
            try:
                if self._has_singer_rank(self._conn):
                    cond = ""
                    if q:
                        cond = " AND " + _text_condition(
                            q, "", ["name", "name_cap", "name_full", "name_trim"], args
                        )
                    cond += _singer_category_condition(category)
                    args += [limit, offset]
                    rows = self._conn.execute(
                        "SELECT page.singer_id, page.name, page.name_cap, "
                        "page.effective_hot, page.local_hot_score, "
                        "(SELECT COUNT(*) FROM song_singer_relations ssr "
                        "INNER JOIN songs s ON s.id=ssr.song_id "
                        "WHERE ssr.singer_id=page.singer_id AND s.deleted_at IS NULL) AS song_count "
                        "FROM (SELECT singer_id, name, name_cap, effective_hot, local_hot_score "
                        "FROM maidong_singer_rank "
                        "WHERE deleted_at IS NULL AND name IS NOT NULL AND name<>'' "
                        f"{cond} "
                        "ORDER BY effective_hot DESC, local_hot_score DESC, name ASC, singer_id ASC "
                        "LIMIT ? OFFSET ?) page "
                        "ORDER BY page.effective_hot DESC, page.local_hot_score DESC, "
                        "page.name ASC, page.singer_id ASC",
                        args,
                    ).fetchall()
                else:
                    cond = ""
                    if q:
                        cond = " AND " + _text_condition(
                            q, "sg.", ["name", "name_cap", "name_full", "name_trim"], args
                        )
                    cond += _singer_category_condition(
                        category, "sg.", _SINGER_EFFECTIVE_HOT_EXPR
                    )
                    args += [limit, offset]
                    rows = self._conn.execute(
                        "SELECT page.id, page.name, page.name_cap, "
                        "page.effective_hot, page.local_hot_score, "
                        "(SELECT COUNT(*) FROM song_singer_relations ssr "
                        "INNER JOIN songs s ON s.id=ssr.song_id "
                        "WHERE ssr.singer_id=page.id AND s.deleted_at IS NULL) AS song_count "
                        "FROM (SELECT sg.id, sg.name, sg.name_cap, sg.local_hot_score, "
                        f"{_SINGER_EFFECTIVE_HOT_EXPR} AS effective_hot "
                        "FROM singers sg "
                        "WHERE sg.deleted_at IS NULL AND sg.name IS NOT NULL AND sg.name<>'' "
                        f"{cond} "
                        "ORDER BY effective_hot DESC, sg.local_hot_score DESC, sg.name ASC, sg.id ASC "
                        "LIMIT ? OFFSET ?) page "
                        "ORDER BY page.effective_hot DESC, page.local_hot_score DESC, "
                        "page.name ASC, page.id ASC",
                        args,
                    ).fetchall()
            except sqlite3.Error:
                return []
        return [
            {
                "id": r[0],
                "name": r[1] or "",
                "pinyin": r[2] or "",
                "hotScore": r[3] or 0,
                "songCount": r[5] or 0,
            }
            for r in rows
        ]

    def songs_by_singer_id(self, singer_id, offset, limit):
        # v1.5.4：旧写法 EXISTS 逐首歌查关联表，serpro 实测 5.3 秒/页。改成
        # JOIN（关联表有 singer_id 索引，按歌手直接定位），实测 1 毫秒，
        # 结果逐行一致（song_id+singer_id 唯一，不会重复）。
        return self._songs(
            f"{SONG_SELECT} INNER JOIN song_singer_relations ssr ON ssr.song_id=s.id "
            f"WHERE ssr.singer_id=? AND s.deleted_at IS NULL "
            f"{RECOMMEND_ORDER} LIMIT ? OFFSET ?",
            (singer_id, limit, offset),
        )


# ────────────────────────── 本地曲库（mac v1.1 新增） ──────────────────────────
# 独立存储 local.db，绝不动官方 muse.db（官方库每次同步整库覆盖，
# 本地歌没有官方编号也塞不进去）。Mac v1.1 首发，Windows v1.5.7 跟进
# （双端共用本类与 UI 逻辑）。

LOCAL_MEDIA_EXTS = {".mp4", ".mkv", ".avi", ".flv", ".mp3", ".flac", ".wav", ".m4v", ".mov"}
LOCAL_ID_PREFIX = "local:"


def local_song_id(path):
    return LOCAL_ID_PREFIX + hashlib.md5(os.path.abspath(path).encode("utf-8")).hexdigest()[:16]


def _parse_local_name(stem, default_singer="未知歌手"):
    """文件名拆歌手/歌名：'歌手 - 歌名' / '歌手－歌名' 拆分，否则默认歌手。"""
    for sep in (" - ", "－", "–"):
        if sep in stem:
            singer, title = stem.split(sep, 1)
            singer, title = singer.strip(), title.strip()
            if singer and title:
                return singer, title
    return default_singer, stem.strip()


class LocalLibrary:
    """本地歌曲库：扫描指定目录的媒体文件，存独立 local.db。"""

    def __init__(self, data_dir, logger=None):
        self.data_dir = data_dir
        self.logger = logger
        self.db_path = os.path.join(data_dir, "local.db")
        self._lock = threading.Lock()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS local_songs ("
            "id TEXT PRIMARY KEY, title TEXT, singer TEXT, lang TEXT, "
            "path TEXT UNIQUE, ext TEXT, size INTEGER, added_at INTEGER)"
        )
        conn.commit()
        return conn

    def scan(self, directory, default_singer="未知歌手"):
        """全量同步指定目录：新增入库、已删文件清掉。返回 (added, removed, total)。"""
        directory = os.path.abspath(directory or "")
        found = {}
        if directory and os.path.isdir(directory):
            for root, dirs, files in os.walk(directory, onerror=lambda _e: None):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in files:
                    if name.startswith(".") or name.startswith("._"):
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in LOCAL_MEDIA_EXTS:
                        continue
                    path = os.path.join(root, name)
                    try:
                        size = os.path.getsize(path)
                    except OSError:
                        continue
                    singer, title = _parse_local_name(os.path.splitext(name)[0], default_singer)
                    found[path] = {
                        "id": local_song_id(path),
                        "title": title,
                        "singer": singer,
                        "lang": "本地",
                        "path": path,
                        "ext": ext,
                        "size": size,
                    }
        with self._lock:
            conn = self._connect()
            try:
                old_paths = {r[0] for r in conn.execute("SELECT path FROM local_songs").fetchall()}
                new_paths = set(found)
                removed = len(old_paths - new_paths)
                if new_paths:
                    conn.execute(
                        "DELETE FROM local_songs WHERE path NOT IN (%s)" % ",".join("?" * len(new_paths)),
                        list(new_paths),
                    )
                else:
                    conn.execute("DELETE FROM local_songs")
                now = int(time.time())
                added = 0
                for path, row in found.items():
                    # upsert：同路径文件被替换（大小/歌名解析变化）也同步更新，
                    # added_at 保留首次入库时间。
                    conn.execute(
                        "INSERT INTO local_songs (id, title, singer, lang, path, ext, size, added_at) "
                        "VALUES (?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(path) DO UPDATE SET title=excluded.title, "
                        "singer=excluded.singer, ext=excluded.ext, size=excluded.size",
                        (row["id"], row["title"], row["singer"], row["lang"],
                         path, row["ext"], row["size"], now),
                    )
                    if path not in old_paths:
                        added += 1
                conn.commit()
                total = conn.execute("SELECT COUNT(*) FROM local_songs").fetchone()[0]
            finally:
                conn.close()
        log_line(self.logger, f"[local] scan dir={directory} added={added} removed={removed} total={total}")
        return added, removed, total

    @staticmethod
    def _row_to_song(row):
        _id, title, singer, lang, path, ext, size = row
        return {
            "id": _id,
            "title": title or "",
            "pinyin": "",
            "pinyinFull": "",
            "language": lang or "",
            "filename": os.path.basename(path or ""),
            "dbPath": "",
            "accomp": 0,
            "hotScore": 0,
            "localHotScore": 0,
            "lyrics": "",
            "original": "",
            "oModeChannels": "",
            "singer": singer or "",
            "musicno": "",
            "localPath": path or "",
        }

    def _query(self, sql, args=()):
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, args).fetchall()
            except sqlite3.Error:
                return []
            finally:
                conn.close()
        return [self._row_to_song(r) for r in rows]

    def _count(self, sql, args=()):
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(sql, args).fetchone()
                return int(row[0]) if row else 0
            except sqlite3.Error:
                return 0
            finally:
                conn.close()

    def count_all(self):
        return self._count("SELECT COUNT(*) FROM local_songs")

    def list_all(self, offset, limit):
        return self._query(
            "SELECT id, title, singer, lang, path, ext, size FROM local_songs "
            "ORDER BY title ASC LIMIT ? OFFSET ?",
            (limit, offset),
        )

    def count_search(self, keyword):
        q = (keyword or "").strip()
        if not q:
            return self.count_all()
        pat = f"%{q}%"
        return self._count(
            "SELECT COUNT(*) FROM local_songs WHERE title LIKE ? OR singer LIKE ?",
            (pat, pat),
        )

    def search(self, keyword, offset, limit):
        q = (keyword or "").strip()
        if not q:
            return self.list_all(offset, limit)
        pat = f"%{q}%"
        return self._query(
            "SELECT id, title, singer, lang, path, ext, size FROM local_songs "
            "WHERE title LIKE ? OR singer LIKE ? ORDER BY title ASC LIMIT ? OFFSET ?",
            (pat, pat, limit, offset),
        )

    def song_by_id(self, song_id):
        rows = self._query(
            "SELECT id, title, singer, lang, path, ext, size FROM local_songs WHERE id=? LIMIT 1",
            (song_id,),
        )
        return rows[0] if rows else None


# ────────────────────────── 歌曲下载 ──────────────────────────

def download_song(url, dest_path, on_progress=None, logger=None):
    """下载到 .part，完成后改名。返回最终大小。下载完成前绝不交给播放器。"""
    t0 = time.time()
    part = dest_path + ".part"
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    done = 0
    # 读超时 30 秒（v1.5.6 由 120 秒收紧）：数据块间隔超 30 秒即判源站
    # 已死，抛错让上层换源重试，不让用户对着黑屏等两分钟。
    with direct_session().get(url, stream=True, timeout=(15, 30)) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        if total == ANNOUNCE_FILE_SIZE:
            # 响应头大小已命中公告特征，不必把 18MB 公告下完再拒（v1.5.6）
            log_line(logger, f"[download] announcement size in header rejected file={os.path.basename(dest_path)} bytes={total}")
            raise AnnouncementFileError("源站返回的是停用公告，不是歌曲")
        with open(part, "wb") as out:
            for chunk in r.iter_content(256 * 1024):
                if not chunk:
                    continue
                out.write(chunk)
                done += len(chunk)
                if on_progress and total > 0:
                    on_progress(done, total)
    if done == ANNOUNCE_FILE_SIZE:
        # 下回来的正是「版本停用公告」文件（精确大小命中）：删掉、不入缓存，
        # 抛错让调用方换源重试（v1.5.6）。真歌大小恰好撞上这个数的概率
        # 可忽略，且公告文件明文未加密、特征恒定。
        try:
            os.remove(part)
        except OSError:
            pass
        log_line(logger, f"[download] announcement file rejected file={os.path.basename(dest_path)} bytes={done}")
        raise AnnouncementFileError("源站返回的是停用公告，不是歌曲")
    os.replace(part, dest_path)
    log_line(logger, f"[download] done file={os.path.basename(dest_path)} bytes={done} elapsed={time.time()-t0:.1f}s")
    # 源站下发的是加密 TS（512 字节头 + AES 分段加密），电视版下载后会解密；
    # 此前 Windows 版缺失此步，直接播放加密文件导致周期性花屏（v1.5 修复）。
    ensure_decrypted(dest_path, logger=logger)
    return done


# ────────────────────────── TS 解密（安卓版 TsDecryptor 移植） ──────────────────────────

_TS_HEADER_SIZE = 512
_TS_PACKET_SIZE = 188
_TS_MAX_VALIDATION_PACKETS = 32 * 1024
_TS_SIGNATURES = [b"THUNDERCRYP3", b"HHCMUSECRYP1", b"HHCMUSECRYP2"]
_TS_KEY_TABLES = [
    [
        "c6d3cdd0f1ebf5ded4d7d3cebbd3dad2cecdd0b8deaccbead2c5cac3c2dba6ac",
        "f5deebd8d3ced7b9dad2d3d8d0bcd9f6cbd7c9c2cab1d0f0a6f8d0afd0d3b9d4",
        "c3d4d7b2c2d5aaeecbd3b7dcbcc6b4f4b7d4b2b2fed5e0cbd3d5b2d7c6b7cef3",
        "b6bdaea7ced2d2b4aac1bbd3cbc8b7d6aacbbdaecbd4cbb5f9daddc0cecbe4d7",
        "d7d3d4dde8cedaf3c7b4cbddd2d3aee7f5d6d6b2d2aed0c9cbcddbb2ddf0e6c9",
        "b4d3d3b0d9d6cbe2e2aeaea2d6b8c7b2c3c9e5bbd6d9c7bcaee2d2dababac1b2",
        "d9d6cbe2e2aeaea2d6b2c7b2c3e0e5bbd6d9c7bcaee2d2dababad6b2d3d3b1bb",
        "e2aeaea2d69dc7b2c35fe5bbd6d9c7bcaee2d2dababac2b2d3d3d9bbd6cbe2f0",
        "97bbecd2fab782f0c1d0f6b3bab2c8a9dec7d0ec62fdf8b1d3d2cebccef5c4dd",
        "eadcd4eecad6d3bec7ae81fde6badcd7eecf98d3c1f6d1cefac8d4c2b6d2c4c6",
        "e7bed4c1b5fdd8bcbfd7d0c867d3cbcbd1d4d1d6d4d8e1c8c4c7d1d6eedee1c8",
        "f2b1c8bdbbd4cfeff1b0d0f0d3cbddd4cec492d8d3c2b3e1daedb5fdb1bcf0d0",
        "d3cdd2d6d2f5d1dc81c1b3ba90eec2ee81cecece90c5fdc4ceb2d4cdc4bbd5f5",
        "f5cbaee0b9c9e8cafafae5bfcdcebccef5acc3c4b9d6bccdfadcc3f5bfd6b6d2",
        "d6d3c3b7dcdad2f4b7d6b3c3fedca3f4baccd2c2eeecf3e3b7c3cabdfefcbfab",
        "e0b4e4f8b8c9c9d3a3a5cfdad2cab5d2f3a6dbf3d6bfd2bfaecbcba5cec5bcc3",
    ],
    [
        "d7cad2d3d3b1e0d0d4cfcbc5bbb0b5f3d1d6d4d7a7aec3d4b6b2bad4f8bbf5b6",
        "d3cfd2d0b2b6d5d2bbf8dfb2babacebec3c3b4fdb7d7d6d7b8f7aed3c9c2d3ce",
        "cec4babde1b1f5bbc9b6d3b6edf8ebf8ceb2c5b2aabbf3bbc8d6d3d0cbd2d1c5",
        "f6f8dad0d4d0b6d3f2c5f8d0b5b7c7d3dcbad7e0bdb0c8c1f7aecaa6b6d6d0d4",
        "d4b1d2d7bbd8d3d3ceced7b2b4bdd3bbd1d6d4d6a7aebbd8ced1bed4e1a7fdf2",
        "d3d3d3eec7b9d6d2ddb1c1b2ced4d3b1cabbdad8d3b7cacedaf2c7c5d7d7b0c6",
        "d6d7b9c3aed3dbbbc7d4c6b9f3bbe4dbd6b8d6c6aeb8bee4d3d4b8d0ebdab8d0",
        "d0aabbaecbbad2d2f9cdd4e0b2b6c0b2bbf8f1bbd0babdbfd0cddac9d6b2d6d0",
        "d7b1b0b6d3a5b2f8cabec3c9b3d3f4f7ceced3d3dededadac7c7cad1f3f3c2d4",
        "f8c3d3c6c0c0b9c8d6f1b1e7b8d5d4c7bbdfbbd0b6d2cac8f8b2abe7bad7d4b4",
        "d6bbd2d5aebcb2feb2b2d7d2bbbbd3d4bcd6d4b5baaabbc2d6c8cec6aacbaaa9",
        "aee2c0ebd2b6d6d6d4f8aeaed0ced2d2ccded4d4c3b3b5c0f1dcc2f1c3b5c6d3",
        "cbb4b2dcb3d3bbb2c6d0d3d7dfc4e2d3cacbbeceaef9d8cab6d3c3d0f8fbcfa2",
        "aee1c0cfd2d6d6ced4aeaee4c0d2d2b2f1d4d4aecbc0c0cec0f1f1cad4bcc3d0",
        "bebad0c4b4f5a2d1bad7d7d3ced3d3d0d2cfd4cad4c4bbc2b1cec9b5f0caabdc",
        "bda2dee4d2bbd7cbe0d8d3f9d7d2d4d2e3b2bbd4d2b2cab9d4bbd3dbb7d3c6c6",
    ],
    [
        "b1b4d6d6f8f3aeaed5cab5b5dfc2d8c0b9cbb4b2fac0e6bbd6c9cdbfaefaf6c9",
        "c0dac9c9d5c9d3d3dfcfebebc1cdd6d6eeacaeaec3d2cbc9f1e2c0fad3bfbfb6",
        "d5b5b7bddfc0b2abc7d6b4c4faf7cbaad6d3ceb2c6c3e5bbb9d2d5ced9b2dfc5",
        "a8f8bfcdc1d6d7b7eedae4a3cacacacaebebebebd0c7c1c3d0bfb7f7b1cac9ce",
        "ced7d5d6aaf4dfc6d6c6d2c8aee4f2a8cacdc0d2c6e2fbb2d2cab6b1d4c6f8f8",
        "f8f8f8f8c8b1b1c4a1b8dcd3d6d6d6d6aeaeaeaecac7c5b1b5bfadb0b6b6b6b6",
        "c3b5cecbedc3b4e3cbcbd5b2e3e3bdbbcab6b6caa4e0f8a4d5d2c3d5dfb2eddf",
        "e1cbf2b8b8b4c7d4eff8a7f2b3bcc0c4b5d7efdac7cac0cda7aea1e2b3cdc1d6",
        "b6b9c7d4dba5fcf2b1b3beb9f8c7c3fab4d4b1d3ecf2a9c3c8c1cab2f1a6a6bb",
        "d9aef8fbcebebed5b4c3c3dfb6d2b6cec3b2f8b4c7b7b9d6c9f2faaed6b1c0d3",
        "c8d2b9d7a1f2cae3d3c1bed2c3b8fcb2d3d3cab9dadab3fab9b5bfd6fad0c9ae",
        "a6dad9aec7d0d0c8fce9d5a5d6d3d6c6d0daaee4d4bcb7c6add2d1dfc4b0cab9",
        "d2b6b8cebbfed1e1d6cad2b6d3aebbfeb5d6cacab1d3afaecebdb5cae1d9b1af",
        "d3e4aed0b6c9cab6f8c6c7f8b3b6ced2cbf8bde6d6d1cac7aef8a4bfd7d6b5b9",
        "b9bebec2fafcfcc3b4ceb4ceceaaceaad6c9d6c9aecfaecfc8c6c8c6abc6abc6",
        "f8f8dff8c7c9d2b7fcc6b2a5c8d6b9c4cbaecab1d6c9c9c6aec6cfe4b1d5b1b4",
    ],
]


def is_encrypted_ts(path):
    """与安卓版 isEncrypted 一致：首字节非 0x47，或 500 处签名命中。"""
    try:
        if not path or not os.path.exists(path) or os.path.getsize(path) < _TS_HEADER_SIZE:
            return False
        with open(path, "rb") as f:
            first = f.read(1)
            if not first:
                return False
            if first[0] != 0x47:
                return True
            f.seek(500)
            return f.read(12) in _TS_SIGNATURES
    except Exception:
        return False


def _ts_resolve_key(header):
    sig = bytes(header[500:512])
    for i, s in enumerate(_TS_SIGNATURES):
        if sig == s:
            return bytes.fromhex(_TS_KEY_TABLES[i][header[53] & 0x0F])
    raise ValueError("Unknown Thunder encryption signature")


def _ts_should_decrypt(segment_index, first_encrypted_segment, interval):
    if interval == 0:
        return True
    return segment_index == first_encrypted_segment or (
        segment_index > first_encrypted_segment and segment_index % interval == 1
    )


def _ts_is_valid(path):
    size = os.path.getsize(path)
    packet_count = min(size // _TS_PACKET_SIZE, _TS_MAX_VALIDATION_PACKETS)
    if packet_count == 0:
        return False
    with open(path, "rb") as f:
        for _ in range(packet_count):
            packet = f.read(_TS_PACKET_SIZE)
            if len(packet) < _TS_PACKET_SIZE or packet[0] != 0x47:
                return False
    return True


def decrypt_ts_file(input_path, output_path):
    """解密到 output_path，成功返回 True（与安卓版 decryptFile 行为一致）。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    if not os.path.exists(input_path) or os.path.getsize(input_path) <= _TS_HEADER_SIZE:
        return False
    try:
        with open(input_path, "rb") as fin:
            header = fin.read(_TS_HEADER_SIZE)
            if len(header) < _TS_HEADER_SIZE:
                return False
            key = _ts_resolve_key(header)
            segment_size = header[452] * 1024
            mode = header[453]
            interval = header[454]
            first_encrypted = header[457]
            if segment_size <= 0:
                raise ValueError("Invalid encrypted segment size")
            if mode != 0:
                raise ValueError(f"Unsupported Thunder encryption mode: {mode}")
            decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
            os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
            segment_index = 0
            with open(output_path, "wb") as fout:
                while True:
                    segment = fin.read(segment_size)
                    if not segment:
                        break
                    if _ts_should_decrypt(segment_index, first_encrypted, interval):
                        enc_len = len(segment) - (len(segment) % 16)
                        if enc_len > 0:
                            fout.write(decryptor.update(segment[:enc_len]))
                            if enc_len < len(segment):
                                fout.write(segment[enc_len:])
                        else:
                            fout.write(segment)
                    else:
                        fout.write(segment)
                    segment_index += 1
                fout.write(decryptor.finalize())
        if os.path.getsize(output_path) != os.path.getsize(input_path) - _TS_HEADER_SIZE:
            raise ValueError("Decrypted file length mismatch")
        if not _ts_is_valid(output_path):
            raise ValueError("Decrypted TS validation failed")
        return True
    except Exception:
        try:
            if os.path.exists(output_path):
                os.remove(output_path)
        except Exception:
            pass
        return False


def ensure_decrypted(path, logger=None):
    """若文件是加密 TS 则原地解密（写 .decrypted 后替换），返回是否已是可播状态。"""
    if not is_encrypted_ts(path):
        return True
    tmp = path + ".decrypted"
    if os.path.exists(tmp):
        os.remove(tmp)
    ok = decrypt_ts_file(path, tmp)
    if ok:
        os.replace(tmp, path)
        log_line(logger, f"[decrypt] ok file={os.path.basename(path)}")
        return True
    log_line(logger, f"[decrypt] FAILED file={os.path.basename(path)}")
    return False


# ────────────────────────── 软件自动更新（v1.5.7 / Mac v1.3） ──────────────────────────
# 启动后台查 GitHub Releases，有新版弹窗提示，用户确认后下载（带进度、
# 可取消、校验大小），启动新版退出旧版。Windows 只认 Windows 资产：
# 本地文件名是「麦动KTV-Windows版-vX.Y.Z.exe」，但 GitHub 会把中文字符
# 剥掉，实际资产名形如「KTV-Windows.-v1.5.6.exe」（实测），两种都认。
# Mac 只认「MaidongKTV-Mac-vX.Y.zip」资产，下载后解压去隔离属性装到
# /Applications（无权限退 ~/Downloads）。两平台资产互不当更新。
# 访问走直连（direct_session），连不上静默跳过（自动检查）/大白话
# 提示（手动检查）。

GITHUB_REPO = "jj5437-commits/maidong-ktv-windows"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=20"
GITHUB_RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
_WINDOWS_ASSET_RE = re.compile(
    r"(?:麦动KTV-Windows版|KTV-Windows\.?|MaidongKTV-Win)-v(\d+(?:\.\d+){2,3})\.exe$",
    re.IGNORECASE,
)
_MAC_ASSET_RE = re.compile(
    r"MaidongKTV-Mac-v(\d+(?:\.\d+){1,3})\.zip$",
    re.IGNORECASE,
)


class UpdateDownloadError(RuntimeError):
    """更新下载失败（大白话文案，可直接给用户看）。"""


def parse_version(text):
    """'v1.5.7' / '1.5.7' -> (1,5,7)；解析不了返回 ()。"""
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in nums[:4])


def version_newer(candidate, current):
    a, b = parse_version(candidate), parse_version(current)
    if not a:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _select_update(releases, current_version, asset_re):
    """从 GitHub releases 列表里挑最高的、比当前新的指定平台资产。

    跳过 draft/prerelease；没有更新返回 None。
    返回 dict：version/name/size/url/notes/page_url/tag。
    """
    best = None
    for rel in releases or []:
        if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
            continue
        for asset in rel.get("assets") or []:
            name = asset.get("name") or ""
            m = asset_re.search(name)
            if not m:
                continue
            ver = m.group(1)
            if not version_newer(ver, current_version):
                continue
            if best is None or version_newer(ver, best["version"]):
                best = {
                    "version": ver,
                    "name": name,
                    "size": int(asset.get("size") or 0),
                    "url": asset.get("browser_download_url") or "",
                    "notes": (rel.get("body") or "").strip()[:3000],
                    "page_url": rel.get("html_url") or GITHUB_RELEASES_PAGE,
                    "tag": rel.get("tag_name") or "",
                }
    if best and not best["url"]:
        return None
    return best


def select_windows_update(releases, current_version):
    """挑最高的、比当前新的 Windows 版资产（Mac .zip 不算）。"""
    return _select_update(releases, current_version, _WINDOWS_ASSET_RE)


def select_mac_update(releases, current_version):
    """挑最高的、比当前新的 Mac 版资产（Windows EXE 不算）。"""
    return _select_update(releases, current_version, _MAC_ASSET_RE)


def _check_update(current_version, select_fn, session=None, logger=None):
    """查 GitHub 有无新版。返回 (status, info)。

    status: "update"（info 为更新信息）/ "latest"（已是最新）/
    "error"（连不上或接口异常，info 为大白话原因）。不抛异常。
    """
    try:
        s = session or direct_session()
        r = s.get(
            GITHUB_RELEASES_API,
            headers={"User-Agent": f"MaidongKTV/{current_version}",
                     "Accept": "application/vnd.github+json"},
            timeout=15,
        )
        if r.status_code != 200:
            log_line(logger, f"[update] check HTTP {r.status_code}")
            return "error", "检查更新失败：连不上 GitHub，请检查网络后重试"
        info = select_fn(r.json(), current_version)
        if info:
            log_line(logger, f"[update] new version {info['version']} asset={info['name']}")
            return "update", info
        return "latest", None
    except Exception as e:
        log_line(logger, f"[update] check failed {type(e).__name__}: {e}")
        return "error", "检查更新失败：连不上 GitHub，请检查网络后重试"


def check_windows_update(current_version=APP_VERSION, session=None, logger=None):
    """查 GitHub 有无新 Windows 版。返回 (status, info)，见 _check_update。"""
    return _check_update(current_version, select_windows_update, session, logger)


def check_mac_update(current_version, session=None, logger=None):
    """查 GitHub 有无新 Mac 版。返回 (status, info)，见 _check_update。"""
    return _check_update(current_version, select_mac_update, session, logger)


def download_update(info, dest_dir, on_progress=None, cancel_event=None,
                    session=None, logger=None):
    """下载新版到 dest_dir（Windows 新 EXE 文件名不覆盖运行中的 exe；
    Mac 用资产原名 MaidongKTV-Mac-vX.Y.zip）。

    on_progress(pct:int)。cancel_event 置位即取消。下载完校验大小与
    Release 资产一致才改名落盘；失败/取消删 .part 并抛
    UpdateDownloadError 大白话。成功返回最终文件路径。
    """
    os.makedirs(dest_dir, exist_ok=True)
    asset_name = info.get("name") or ""
    final_name = asset_name if asset_name.lower().endswith(".zip") \
        else f"麦动KTV-Windows版-v{info['version']}.exe"
    final_path = os.path.join(dest_dir, final_name)
    expected = int(info.get("size") or 0)
    if expected > 0 and os.path.isfile(final_path) \
            and os.path.getsize(final_path) == expected:
        log_line(logger, f"[update] already downloaded {final_name}")
        if on_progress:
            on_progress(100)
        return final_path
    part = final_path + ".part"
    s = session or direct_session()
    done = 0
    try:
        with s.get(info["url"], stream=True, timeout=(30, 60),
                   headers={"User-Agent": f"MaidongKTV/{APP_VERSION}"}) as r:
            r.raise_for_status()
            total = expected or int(r.headers.get("Content-Length") or 0)
            last_pct = -1
            with open(part, "wb") as out:
                for chunk in r.iter_content(64 * 1024):
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateDownloadError("已取消更新下载")
                    if not chunk:
                        continue
                    out.write(chunk)
                    done += len(chunk)
                    if total > 0 and on_progress:
                        pct = min(100, done * 100 // total)
                        if pct != last_pct:
                            last_pct = pct
                            on_progress(pct)
    except UpdateDownloadError:
        _remove_quiet(part)
        raise
    except Exception as e:
        log_line(logger, f"[update] download failed {type(e).__name__}: {e}")
        _remove_quiet(part)
        raise UpdateDownloadError(
            "新版下载失败（网络中断或服务器不可用），请检查网络后重试，"
            "也可以到发布页手动下载")
    if expected > 0 and done != expected:
        log_line(logger, f"[update] size mismatch got={done} expected={expected}")
        _remove_quiet(part)
        raise UpdateDownloadError(
            "新版文件下载不完整（大小对不上），已丢弃，请重新下载")
    os.replace(part, final_path)
    log_line(logger, f"[update] downloaded {final_name} bytes={done}")
    if on_progress:
        on_progress(100)
    return final_path


def install_mac_update(zip_path, apps_dir="/Applications", fallback_dir=None,
                       logger=None):
    """Mac 版：解压新版 zip 并安装 .app（Mac v1.3 自动更新）。

    用 ditto 解压/拷贝（保 .app 内的符号链接与执行权限，zipfile 会
    弄坏包结构），装好后去掉 com.apple.quarantine 隔离属性免
    Gatekeeper 拦截。新版 .app 名带版本号、与旧版并排，不覆盖正在
    运行的旧版。/Applications 无写权限时退到 fallback_dir（默认
    ~/Downloads），由用户手动拖到「应用程序」。
    返回 (app 路径, 是否装进 apps_dir)；失败抛 UpdateDownloadError。
    """
    import subprocess
    import tempfile

    tmpd = tempfile.mkdtemp(prefix="maidong_update_")
    try:
        r = subprocess.run(["ditto", "-x", "-k", zip_path, tmpd],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            log_line(logger, f"[update] unzip failed rc={r.returncode} "
                             f"{(r.stderr or '').strip()[:200]}")
            raise UpdateDownloadError(
                "新版解压失败，请重新下载，或到发布页手动下载")
        apps = [os.path.join(tmpd, n) for n in sorted(os.listdir(tmpd))
                if n.endswith(".app")]
        if not apps:
            raise UpdateDownloadError(
                "新版安装包里没找到程序，请到发布页手动下载")
        src = apps[0]
        name = os.path.basename(src)
        targets = [(apps_dir, True),
                   (fallback_dir or os.path.expanduser("~/Downloads"), False)]
        last_err = None
        for dest_dir, to_apps in targets:
            dest = os.path.join(dest_dir, name)
            try:
                os.makedirs(dest_dir, exist_ok=True)
                if os.path.exists(dest):
                    shutil.rmtree(dest)
                r = subprocess.run(["ditto", src, dest],
                                   capture_output=True, text=True, timeout=600)
                if r.returncode != 0:
                    raise OSError((r.stderr or "ditto failed").strip()[:200])
                # 去隔离属性（失败不致命：至多首次打开时系统多问一句）
                subprocess.run(["xattr", "-dr", "com.apple.quarantine", dest],
                               capture_output=True, timeout=120)
                log_line(logger, f"[update] installed {dest} to_apps={to_apps}")
                return dest, to_apps
            except Exception as e:
                last_err = e
                log_line(logger, f"[update] install to {dest_dir} failed "
                                 f"{type(e).__name__}: {e}")
                shutil.rmtree(dest, ignore_errors=True)
        raise UpdateDownloadError(
            f"新版安装失败（{last_err}），请到发布页手动下载安装")
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)


def _remove_quiet(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
