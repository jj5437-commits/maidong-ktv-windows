#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.5.7 冒烟：本地曲库（Windows）/ 历史记录 / 软件自动更新 / 曲库断点续传。

1) GUI 页签含「本地」「历史」，设置含本地目录与自动更新开关
2) 本地目录（中文路径）扫描入库，点歌播放，历史记录出现且可从历史点歌、清空
3) 自动更新：假新版检查命中、假资产下载校验落盘、取消生效（不真替换软件）
4) 曲库断点续传：本地服务器模拟中断 -> Range 续传 -> MD5 安装
跑前备份用户 state/config/history，跑完原样恢复。结果写 smoke_v157.log。
"""
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
os.environ["PATH"] = BASE + os.pathsep + os.environ.get("PATH", "")
os.environ.setdefault("MAIDONG_MPV_VO", "null")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if hasattr(os, "add_dll_directory"):
    try:
        os.add_dll_directory(BASE)
    except OSError:
        pass
sys.path.insert(0, BASE)

LOG_PATH = os.path.join(BASE, "smoke_v157.log")
lines = []


def slog(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    lines.append(line)
    print(line, flush=True)


def finish(code):
    with open(LOG_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + f"\nEXIT={code}\n")
    return code


def wait_until(app, cond, timeout=30.0, step=0.1):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(step)
    app.processEvents()
    return cond()


def main():
    from PySide6.QtWidgets import QApplication

    import maidong_core as core
    import maidong_win as mw

    app = QApplication(sys.argv)
    assert core.APP_VERSION == "1.5.7", core.APP_VERSION
    cfg = mw.load_config()

    backups = {}
    _user_files = (mw.STATE_PATH, mw.CONFIG_PATH, mw.HISTORY_PATH,
                   os.path.join(mw.DATA_DIR, "local.db"))
    for p in _user_files:
        if os.path.exists(p):
            bak = p + ".smoke157bak"
            shutil.copy2(p, bak)
            backups[p] = bak
    slog(f"backed up {len(backups)} user file(s)")

    ok = True
    tmpd = tempfile.mkdtemp(prefix="smoke157_")
    win = None
    try:
        # ── 准备本地媒体：真实下载一首歌，改名进中文目录当本地 MV ──
        db = core.MuseDb(os.path.join(mw.DATA_DIR, "muse.db"))
        assert db.open() and db.song_count() > 0, "db open failed"
        song = (db.search_songs("偏爱", 0, 5) or db.search_songs("后来", 0, 5))[0]
        resolver = core.SongUrlResolver(logger=mw.log)
        url = resolver.resolve(song["musicno"], cfg.get("resolution", "720"))
        dl_dest = os.path.join(tmpd, "dl.ts")
        size = core.download_song(url, dl_dest, logger=mw.log)
        assert size > 1024 * 1024 and size != core.ANNOUNCE_FILE_SIZE
        local_dir = os.path.join(tmpd, "本地 MV 文件夹")
        os.makedirs(local_dir)
        shutil.copy2(dl_dest, os.path.join(local_dir, "测试歌手 - 本地测试歌.mkv"))
        with open(os.path.join(local_dir, "无歌手名歌曲.mp4"), "wb") as f:
            f.write(b"\x00" * 2048)
        slog(f"prepared local media from real song {song['title']} bytes={size}")

        # 干净状态启动（不续播用户队列；跑完恢复）
        with open(mw.STATE_PATH, "w", encoding="utf-8") as f:
            json.dump({"queue": [], "current": None, "position": 0}, f)
        with open(mw.HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump([], f)
        test_cfg = dict(cfg)
        test_cfg["local_dir"] = local_dir
        test_cfg["auto_random"] = False
        test_cfg["auto_update_check"] = False
        controller = mw.Controller(test_cfg)
        win = mw.MainWindow(controller)
        win.show()

        # ── 1) 页签与设置 ──
        assert wait_until(app, lambda: win.player is not None, 15), "player not created"
        tabs = [win.tabs.tabText(i) for i in range(win.tabs.count())]
        assert "本地" in tabs and "历史" in tabs, f"tabs={tabs}"
        assert hasattr(win, "local_edit") and hasattr(win, "auto_update_check")
        assert "v1.5.7" in win.windowTitle(), win.windowTitle()
        slog(f"1) GUI tabs/settings OK tabs={tabs} title={win.windowTitle()}")

        # ── 2) 本地扫描 + 点歌播放 + 历史 ──
        assert wait_until(app, lambda: controller.local_lib.count_all() >= 2, 20), \
            f"local scan count={controller.local_lib.count_all()}"
        win._do_local_search(0)
        assert win.local_table.rowCount() >= 2
        hits = controller.local_lib.search("本地测试歌", 0, 5)
        assert len(hits) == 1 and hits[0]["singer"] == "测试歌手", hits
        hits2 = controller.local_lib.search("无歌手名歌曲", 0, 5)
        assert hits2 and hits2[0]["singer"] == "未知歌手", hits2
        win._order(hits[0])
        assert wait_until(
            app,
            lambda: controller.current
            and str(controller.current.get("id", "")).startswith("local:")
            and win.player is not None and win.player.time_pos > 0.5,
            30), f"local play failed current={controller.current} pos={win.player.time_pos if win.player else None}"
        assert not win.btn_vocal.isEnabled(), "vocal button must be disabled for local song"
        slog(f"2a) local scan/order/play OK pos={win.player.time_pos:.1f} vocal disabled")

        # 历史：当前本地歌已记录，带时间戳、来源本地
        assert wait_until(app, lambda: len(controller.played_history) >= 1, 10)
        win._refresh_history()
        assert win.history_table.rowCount() >= 1
        assert win.history_table.item(0, 0).text() == "本地测试歌"
        assert win.history_table.item(0, 3).text() == "本地"
        assert int(controller.played_history[0].get("played_at") or 0) > 0
        # 从历史点云端歌进队列
        controller.record_played(song)
        win._refresh_history()
        assert win.history_table.item(0, 0).text() == song["title"]
        win._history_order(0)
        app.processEvents()
        assert any(s["id"] == song["id"] for s in controller.queue), controller.queue
        # 本地文件已删：历史点歌大白话拒绝，不进队列
        ghost = dict(hits[0])
        ghost["id"] = "local:ghost0000000000"
        ghost["localPath"] = os.path.join(local_dir, "已删除.mkv")
        ok_ghost, msg_ghost = controller.add_to_queue(ghost)
        assert not ok_ghost and "本地文件已经不在了" in msg_ghost, msg_ghost
        # 清空历史（控制器层；UI 确认框逻辑同路）
        controller.clear_history()
        win._refresh_history()
        assert controller.played_history == [] and win.history_table.rowCount() == 0
        slog("2b) history OK (record/time/source/order-from-history/missing-local/clear)")

        # ── 3) 自动更新：假新版检查 + 假资产下载 + 取消 ──
        blob = b"MZ" + os.urandom(200000)

        class UpdHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                # 分片慢发，给取消留窗口
                for i in range(0, len(blob), 16384):
                    self.wfile.write(blob[i:i + 16384])
                    self.wfile.flush()
                    time.sleep(0.02)

        server = ThreadingHTTPServer(("127.0.0.1", 0), UpdHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            fake_info = {
                "version": "9.9.9", "name": "KTV-Windows.-v9.9.9.exe",
                "size": len(blob),
                "url": f"http://127.0.0.1:{server.server_address[1]}/x.exe",
                "notes": "fake", "page_url": core.GITHUB_RELEASES_PAGE, "tag": "9.9.9",
            }
            ctl2 = mw.Controller(test_cfg)
            got = {}
            ctl2.update_available.connect(lambda info, manual: got.update(info=info, manual=manual))
            orig_check = core.check_windows_update
            core.check_windows_update = lambda cur, logger=None: ("update", fake_info)
            try:
                ctl2.check_update_async(manual=True)
                assert wait_until(app, lambda: got.get("info", {}).get("version") == "9.9.9", 10), got
            finally:
                core.check_windows_update = orig_check
            downloaded = {}
            ctl2.update_downloaded.connect(lambda p, i: downloaded.update(path=p))
            dest_dir = os.path.join(tmpd, "updates")
            ctl2.start_update_download(fake_info, dest_dir)
            assert wait_until(app, lambda: "path" in downloaded, 30), downloaded
            assert os.path.getsize(downloaded["path"]) == len(blob)
            assert os.path.basename(downloaded["path"]) == "麦动KTV-Windows版-v9.9.9.exe"
            # 取消：换版本号避免命中已下载缓存
            failed = []
            ctl2.update_failed.connect(lambda m: failed.append(m))
            ctl2.start_update_download(dict(fake_info, version="9.9.10"), dest_dir)
            time.sleep(0.15)
            ctl2.cancel_update_download()
            assert wait_until(app, lambda: bool(failed), 15), failed
            assert "取消" in failed[0], failed
            assert not os.path.exists(os.path.join(dest_dir, "麦动KTV-Windows版-v9.9.10.exe"))
            slog("3) software update OK (fake check/download verify/cancel)")
        finally:
            server.shutdown()

        # ── 4) 曲库断点续传 ──
        payload_db = b"FAKE-MUSE-DB-" + os.urandom(2000000)
        payload_gz = gzip.compress(payload_db)
        payload_md5 = hashlib.md5(payload_gz).hexdigest().upper()
        seen_ranges = []
        drops = {"n": 1}

        class CatHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                seen_ranges.append(rng)
                if drops["n"] > 0 and not rng:
                    drops["n"] -= 1
                    cut = len(payload_gz) * 2 // 5
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload_gz)))
                    self.end_headers()
                    self.wfile.write(payload_gz[:cut])
                    self.wfile.flush()
                    self.connection.close()
                    return
                if rng:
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

        server = ThreadingHTTPServer(("127.0.0.1", 0), CatHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        orig_direct = core.direct_session
        try:
            import requests as rq

            def local_session():
                sess = rq.Session()
                sess.trust_env = False
                return sess

            core.direct_session = local_session
            cat_dir = os.path.join(tmpd, "catalog")
            os.makedirs(cat_dir)
            cat = core.CatalogSync(cat_dir, logger=mw.log)
            cat.retry_sleep = lambda _s: None
            cat._login = lambda sess: "cookie"
            cat._sync_meta = lambda sess, cookie: {
                "url": f"http://127.0.0.1:{server.server_address[1]}/muse.db.gz",
                "md5": payload_md5, "version": "999"}
            cat.download_and_install()
            with open(os.path.join(cat_dir, "muse.db"), "rb") as f:
                assert f.read() == payload_db
            assert any(r and r.startswith("bytes=") for r in seen_ranges), seen_ranges
            slog(f"4) catalog resume OK ranges={seen_ranges}")
        finally:
            core.direct_session = orig_direct
            server.shutdown()

        win.close()
        app.processEvents()
        win = None
    except Exception as e:
        import traceback

        slog(f"FAIL {type(e).__name__}: {e}")
        slog(traceback.format_exc())
        ok = False
    finally:
        if win is not None:
            try:
                win.close()
                app.processEvents()
            except Exception:
                pass
        shutil.rmtree(tmpd, ignore_errors=True)
        for p, bak in backups.items():
            try:
                shutil.copy2(bak, p)
                os.remove(bak)
            except OSError as e:
                slog(f"restore failed {p}: {e}")
        # 原本不存在的文件（冒烟新建的）删掉，回到跑前状态
        for p in _user_files:
            if p not in backups and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        slog("user state restored")

    slog("SMOKE PASS" if ok else "SMOKE FAIL")
    return finish(0 if ok else 1)


if __name__ == "__main__":
    sys.exit(main())
