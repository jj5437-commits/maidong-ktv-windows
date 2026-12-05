#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""麦动KTV Windows版 核心协议层。

复刻安卓开源版（ktv668899/maidong-ktv V1.5.10）的三套协议：
  1. 曲库同步：mconn.cherryonline.cn/mls-api（RSA 登录 → cookie → sqlite/sync → gz 曲库）
  2. 歌曲取址：7 个源站 i.php 取 token → music/do.php 取播放地址（MD5 签名，裸 HTTP 干净请求）
  3. 设备心跳：hbeat.ktvsky.com/whoami（维持歌曲源「合法设备」判定）

纪律：token / cookie / 带签名完整 URL 一律不写日志，只记 host 与状态码。
"""
import base64
import gzip
import hashlib
import http.client
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from urllib.parse import quote, urlparse

import requests

APP_NAME = "MaidongKTVWin"
APP_VERSION = "1.4.0"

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
DEFAULT_HOSTS = [
    "http://w.w345.my",
    "http://desktok.top",
    "http://mm.kk456.top",
    "http://w.w345.my:66",
    "http://z.w345.my",
    "http://b.sktv.top",
    "http://w345.my",
]
RESOLVE_TIMEOUT_S = 8          # 单次请求超时（与安卓版一致）
RESOLVE_BUDGET_S = 60          # 取址总预算：7 源 × 2 请求，超预算停链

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

    def download_and_install(self, on_progress=None):
        """下载并安装曲库。on_progress(pct:int, detail:str|None)。成功返回 (db_path, version)。"""
        t0 = time.time()
        s = direct_session()
        cookie = self._login(s)
        if not cookie:
            raise RuntimeError("登录曲库服务失败")
        meta = self._sync_meta(s, cookie)
        if not meta:
            raise RuntimeError("曲库同步失败或无可用文件")
        version = meta["version"]
        gz_path = self.db_path + ".gz.download"
        tmp_path = self.db_path + ".download"
        try:
            log_line(self.logger, f"[catalog] downloading db gz from host={urlparse(meta['url']).netloc} version={version}")
            with s.get(meta["url"], headers=CATALOG_UA, stream=True, timeout=(30, 120)) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                last_pct = -1
                with open(gz_path, "wb") as out:
                    for chunk in r.iter_content(256 * 1024):
                        if not chunk:
                            continue
                        out.write(chunk)
                        done += len(chunk)
                        if total > 0 and on_progress:
                            pct = min(80, done * 80 // total)
                            if pct != last_pct:
                                last_pct = pct
                                on_progress(pct, None)
            log_line(self.logger, f"[catalog] gz downloaded bytes={done} elapsed={time.time()-t0:.1f}s")
            if on_progress:
                on_progress(80, "正在校验曲库文件")
            if meta["md5"]:
                h = hashlib.md5()
                with open(gz_path, "rb") as f:
                    for chunk in iter(lambda: f.read(256 * 1024), b""):
                        h.update(chunk)
                if h.hexdigest().upper() != meta["md5"]:
                    raise RuntimeError("曲库文件校验失败（md5 不符）")
            if on_progress:
                on_progress(84, "正在解压曲库")
            with gzip.open(gz_path, "rb") as gz, open(tmp_path, "wb") as out:
                shutil.copyfileobj(gz, out, 256 * 1024)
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
            if on_progress:
                on_progress(100, "曲库就绪")
            log_line(self.logger, f"[catalog] installed db version={version} elapsed={time.time()-t0:.1f}s")
            return self.db_path, version
        finally:
            for p in (gz_path, tmp_path):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass


# ────────────────────────── 歌曲取址 ──────────────────────────

class ResolveError(Exception):
    def __init__(self, message, risk_blocked=False):
        super().__init__(message)
        self.risk_blocked = risk_blocked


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
    """7 源依次取址：i.php 取 token → do.php 取播放地址；成功源置顶、失败源沉底。"""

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
        status, body = clean_get(f"{host}/music/do.php?{params}&sign={sign}")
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
        """返回播放/下载 URL；全部失败抛 ResolveError。总预算 RESOLVE_BUDGET_S 秒。"""
        if not musicno:
            raise ResolveError("缺少歌曲编号")
        t0 = time.time()
        last_err = "no-source"
        self.saw_risk_403 = False
        for host in list(self.hosts):
            if time.time() - t0 > RESOLVE_BUDGET_S:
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
            raise ResolveError("歌曲源试用窗口到期（403），请稍后再试", risk_blocked=True)
        raise ResolveError(f"全部歌曲源取址失败（{last_err}），请检查网络后重试")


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


class MuseDb:
    def __init__(self, db_path):
        self.db_path = db_path
        self._conn = None
        self._lock = threading.Lock()

    def open(self):
        if self._conn is not None:
            return True
        if not os.path.exists(self.db_path):
            return False
        try:
            self._conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False)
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
        return self._count("SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL")

    # ── 分页总数（v1.4：界面显示「第 X 页 / 共 Y 页」） ──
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
        return self._count(
            f"SELECT COUNT(*) FROM songs s WHERE s.deleted_at IS NULL AND {cond}{lang_cond}",
            args,
        )

    def count_search_songs_by_singer(self, keyword):
        q = (keyword or "").strip()
        if not q:
            return 0
        args = []
        cond = _text_condition(q, "sg.", ["name", "name_cap", "name_full", "name_trim"], args)
        return self._count(
            "SELECT COUNT(*) FROM songs s WHERE s.deleted_at IS NULL AND EXISTS ("
            "SELECT 1 FROM song_singer_relations ssr "
            "INNER JOIN singers sg ON sg.id=ssr.singer_id "
            f"WHERE ssr.song_id=s.id AND sg.deleted_at IS NULL AND {cond})",
            args,
        )

    def count_songs_by_language(self, language):
        if not language or language == "全部":
            return self.song_count()
        return self._count(
            "SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL AND lang=?",
            (language,),
        )

    def count_songs_in_playlist(self, playlist_id):
        return self._count(
            "SELECT COUNT(*) FROM songs s INNER JOIN playlist_songs ps ON s.id=ps.song_id "
            "WHERE ps.playlist_id=? AND s.deleted_at IS NULL",
            (playlist_id,),
        )

    def count_singers(self, keyword):
        q = (keyword or "").strip()
        args = []
        cond = ""
        if q:
            cond = " AND " + _text_condition(q, "sg.", ["name", "name_cap", "name_full", "name_trim"], args)
        return self._count(
            "SELECT COUNT(*) FROM singers sg "
            "WHERE sg.deleted_at IS NULL AND sg.name IS NOT NULL AND sg.name<>'' "
            f"{cond}",
            args,
        )

    def count_songs_by_singer_id(self, singer_id):
        return self._count(
            "SELECT COUNT(*) FROM songs s WHERE s.deleted_at IS NULL AND EXISTS ("
            "SELECT 1 FROM song_singer_relations ssr "
            "WHERE ssr.song_id=s.id AND ssr.singer_id=?)",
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
        q = (keyword or "").strip()
        if not q:
            return []
        args = []
        cond = _text_condition(q, "sg.", ["name", "name_cap", "name_full", "name_trim"], args)
        args += [limit, offset]
        return self._songs(
            f"{SONG_SELECT} WHERE s.deleted_at IS NULL AND EXISTS ("
            f"SELECT 1 FROM song_singer_relations ssr "
            f"INNER JOIN singers sg ON sg.id=ssr.singer_id "
            f"WHERE ssr.song_id=s.id AND sg.deleted_at IS NULL AND {cond}) "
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

    # ── 歌手列表（v1.1 新增） ──
    def singers(self, keyword, offset, limit):
        """歌手列表：可按名字/拼音首字母/全拼搜索，空关键字按热度列全部（过滤空名）。"""
        if not self.open():
            return []
        q = (keyword or "").strip()
        args = []
        cond = ""
        if q:
            cond = " AND " + _text_condition(q, "sg.", ["name", "name_cap", "name_full", "name_trim"], args)
        args += [limit, offset]
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT sg.id, sg.name, sg.name_cap, sg.hot_score, sg.local_hot_score, "
                    "(SELECT COUNT(*) FROM song_singer_relations ssr "
                    "INNER JOIN songs s ON s.id=ssr.song_id "
                    "WHERE ssr.singer_id=sg.id AND s.deleted_at IS NULL) AS song_count "
                    "FROM singers sg "
                    "WHERE sg.deleted_at IS NULL AND sg.name IS NOT NULL AND sg.name<>'' "
                    f"{cond} "
                    "ORDER BY sg.hot_score DESC, sg.local_hot_score DESC, sg.name ASC "
                    "LIMIT ? OFFSET ?",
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
        return self._songs(
            f"{SONG_SELECT} WHERE s.deleted_at IS NULL AND EXISTS ("
            f"SELECT 1 FROM song_singer_relations ssr "
            f"WHERE ssr.song_id=s.id AND ssr.singer_id=?) "
            f"{RECOMMEND_ORDER} LIMIT ? OFFSET ?",
            (singer_id, limit, offset),
        )


# ────────────────────────── 歌曲下载 ──────────────────────────

def download_song(url, dest_path, on_progress=None, logger=None):
    """下载到 .part，完成后改名。返回最终大小。下载完成前绝不交给播放器。"""
    t0 = time.time()
    part = dest_path + ".part"
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    done = 0
    with direct_session().get(url, stream=True, timeout=(15, 120)) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        with open(part, "wb") as out:
            for chunk in r.iter_content(256 * 1024):
                if not chunk:
                    continue
                out.write(chunk)
                done += len(chunk)
                if on_progress and total > 0:
                    on_progress(done, total)
    os.replace(part, dest_path)
    log_line(logger, f"[download] done file={os.path.basename(dest_path)} bytes={done} elapsed={time.time()-t0:.1f}s")
    return done
