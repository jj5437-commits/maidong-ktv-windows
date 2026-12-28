#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mac v1.3 冒烟（与 Windows v1.5.8 同步 + Mac 自动更新）：
必须以隔离 HOME 运行（预置 muse.db 副本），不碰真实数据目录/队列。
1) 源池顺序/公告守卫 + 404/公告免费换源轮转（模拟）
2) 历史记录：记入/时间倒序/清空；GUI 页签含本地/历史，标题 v1.3
3) 本地曲库扫描入库、搜索命中、mpv(vo=null) 播放时间推进
4) 扫码点歌：服务起停、手机页/搜歌/点歌进队列/已点接口、二维码一致
5) 全屏顶部功能栏 + 滚动字幕文本/渲染，退出恢复
6) Mac 自动更新：假新版命中（只认 Mac zip）、假资产下载校验、
   取消不留残文件、解压安装+去隔离属性模拟（装临时目录，不动真旧版）
7) 真歌整池取址+下载+解密（源站窗口未开记 WARN，不判失败）
结果写 smoke_mac13.log，退出码 0=PASS。
"""
import json
import os
import shutil
import sys
import tempfile
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MAIDONG_MPV_VO", "null")

LOG_PATH = os.path.join(BASE, "smoke_mac13.log")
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
    import requests
    from PySide6.QtWidgets import QApplication

    import maidong_core as core
    import maidong_win as mw

    assert mw.MAC_VERSION == "1.3" and mw.VERSION == "1.3", mw.VERSION
    assert core.APP_VERSION == "1.5.8", core.APP_VERSION  # 基线已发布版，不带 1.5.9
    assert "/tmp/" in mw.DATA_DIR or "maidong" in mw.DATA_DIR.lower(), mw.DATA_DIR
    slog(f"version={mw.VERSION} data_dir={mw.DATA_DIR}")

    app = QApplication(sys.argv)
    cfg = mw.load_config()
    tmpd = tempfile.mkdtemp(prefix="smoke_mac13_")
    win = None
    ok = True
    try:
        db = core.MuseDb(os.path.join(mw.DATA_DIR, "muse.db"))
        assert db.open() and db.song_count() > 0, "db open failed"
        song = (db.search_songs("偏爱", 0, 5) or db.search_songs("后来", 0, 5))[0]

        # ── 1) 源池/公告守卫 + 404 换源轮转 ──
        assert core.DEFAULT_HOSTS[0] == "http://w345.my", core.DEFAULT_HOSTS
        mno = song["musicno"]
        assert core.validate_song_url(
            f"http://cdn.example.com/cloud-song/{mno}.ts?x=1", mno)
        assert not core.validate_song_url("http://wb66.cn/abc/10188555.ts", mno)
        assert not core.validate_song_url(
            "http://cdn.example.com/cloud-song/99999999.ts", mno)

        test_cfg = dict(cfg)
        test_cfg.update({
            "cache_dir": os.path.join(tmpd, "cache"),
            "auto_random": False, "auto_update_check": False,
            "remote_enabled": True, "local_dir": "",
        })
        os.makedirs(test_cfg["cache_dir"], exist_ok=True)
        ctl = mw.Controller(test_cfg)
        ctl.resolver.hosts = ["http://dead.example", "http://good.example"]
        calls = {"resolve": 0, "download": 0}

        def fake_resolve(musicno, resolution="720"):
            calls["resolve"] += 1
            ctl.resolver.last_host = ctl.resolver.hosts[0]
            return f"http://cdn.example/{musicno}.ts"

        def fake_download(url, dest, on_progress=None, logger=None):
            calls["download"] += 1
            if calls["download"] == 1:
                resp = requests.Response()
                resp.status_code = 404
                raise requests.HTTPError("404", response=resp)
            if calls["download"] == 2:
                raise core.AnnouncementFileError("announce")
            with open(dest, "wb") as f:
                f.write(b"\x47" * 4096)
            return 4096

        ctl.resolver.resolve = fake_resolve
        orig_download = core.download_song
        core.download_song = fake_download
        try:
            fake_song = {"id": "smoke13fake", "musicno": "1234567",
                         "filename": "1234567.ts", "title": "模拟歌",
                         "singer": "模拟"}
            ctl._download_worker(fake_song, False)
        finally:
            core.download_song = orig_download
        assert calls == {"resolve": 3, "download": 3}, calls
        assert os.path.exists(os.path.join(test_cfg["cache_dir"], "1234567.ts"))
        slog("1) source pool/announce guard/404 free-retry rotation OK")

        # ── 2) 历史记录 ──
        ctl.clear_history()
        ctl.record_played({"id": "h1", "title": "第一首", "singer": "甲"})
        time.sleep(1.1)
        ctl.record_played({"id": "h2", "title": "第二首", "singer": "乙",
                           "localPath": "/tmp/x.mp4"})
        hist = ctl.played_history
        assert [s["id"] for s in hist] == ["h2", "h1"], hist
        assert hist[0]["played_at"] >= hist[1]["played_at"] > 0
        with open(mw.HISTORY_PATH, encoding="utf-8") as f:
            assert [s["id"] for s in json.load(f)] == ["h2", "h1"]
        ctl.clear_history()
        assert ctl.played_history == []
        slog("2) history record/order/persist/clear OK")

        # ── 3) 本地曲库 ──
        local_dir = cfg.get("local_dir") or "/Volumes/T7/周杰伦MV全集"
        if os.path.isdir(local_dir):
            lib = core.LocalLibrary(mw.DATA_DIR, logger=mw.log)
            added, removed_n, total = lib.scan(local_dir)
            slog(f"3) local scan added={added} removed={removed_n} total={total}")
            assert total >= 100, total
            hits = lib.search("东风破", 0, 5)
            assert hits, "东风破 not found in local library"
            play_path = hits[0].get("localPath") or hits[0].get("path")
            assert play_path and os.path.exists(play_path), play_path
            import mpv
            player = mpv.MPV(vo="null", ao="null", idle=True)
            player.play(play_path)
            t0 = time.time()
            pos = None
            while time.time() - t0 < 20:
                pos = player.time_pos
                if pos and pos > 2:
                    break
                time.sleep(0.5)
            player.terminate()
            assert pos and pos > 2, f"local play time_pos={pos}"
            slog(f"3) local search+play OK {os.path.basename(play_path)} "
                 f"time_pos={pos:.1f}")
        else:
            slog(f"3) WARN local dir missing ({local_dir}), skipped")

        # ── 4) GUI + 扫码点歌 ──
        with open(mw.STATE_PATH, "w", encoding="utf-8") as f:
            json.dump({"queue": [], "current": None, "position": 0}, f)
        controller = mw.Controller(test_cfg)
        win = mw.MainWindow(controller)
        win.show()
        assert wait_until(app, lambda: win.player is not None, 15), \
            "player not created"
        assert "v1.3" in win.windowTitle(), win.windowTitle()
        tab_names = [win.tabs.tabText(i) for i in range(win.tabs.count())]
        assert "本地" in tab_names and "历史" in tab_names, tab_names
        assert hasattr(win, "btn_remote") and hasattr(win, "remote_check")
        assert hasattr(win, "auto_update_check")
        url = win.remote.url
        assert url and url.startswith("http://"), f"remote url={url}"
        assert str(win.remote.port) in url and win.remote.ip in url
        pix = mw.qr_pixmap(url, 320)
        assert not pix.isNull() and pix.width() == 320
        slog(f"4a) gui tabs={tab_names} remote url={url} qr OK")

        sess = requests.Session()
        sess.trust_env = False
        r = sess.get(url, timeout=10)
        assert r.status_code == 200 and "手机点歌" in r.text
        r = sess.get(url + "api/search", params={"q": "偏爱"}, timeout=15)
        assert r.status_code == 200 and r.json()["songs"], r.text[:200]
        target = r.json()["songs"][0]
        r = sess.post(url + "api/order", json={"id": target["id"]}, timeout=15)
        assert r.status_code == 200 and r.json()["ok"], r.text[:200]
        app.processEvents()
        in_queue = any(s["id"] == target["id"] for s in controller.queue)
        is_current = bool(controller.current
                          and controller.current["id"] == target["id"])
        assert in_queue or is_current, (controller.queue, controller.current)
        r = sess.get(url + "api/queue", timeout=10)
        q = r.json()
        assert q["current"] or q["queue"], q
        slog(f"4b) remote page/search/order/queue OK ordered={target['title']}")

        win.remote.stop()
        assert win.remote.url is None
        try:
            sess.get(url, timeout=3)
            raise AssertionError("remote still up after stop")
        except requests.RequestException:
            pass
        url2 = win.remote.start()
        assert url2 and sess.get(url2, timeout=10).status_code == 200
        slog(f"4c) remote stop/start OK url={url2}")

        # ── 5) 全屏顶部栏 + 滚动字幕 ──
        controller.current = {"id": "x1", "title": "正在唱的歌", "singer": "歌手甲"}
        controller.queue = [{"id": "x2", "title": "下一首歌", "singer": "歌手乙"}]
        win._refresh_queue()
        win._enter_fullscreen()
        app.processEvents()
        assert win._is_fullscreen
        assert win._root_layout.indexOf(win.ctrl_widget) == 0
        assert win.marquee.isVisible()
        assert "正在播放：正在唱的歌 - 歌手甲" in win.marquee._text
        assert "下一曲：下一首歌 - 歌手乙" in win.marquee._text
        shot = win.marquee.grab()
        assert not shot.isNull() and shot.width() > 100
        slog(f"5a) fullscreen top bar + marquee OK text={win.marquee._text}")
        win._exit_fullscreen()
        app.processEvents()
        assert not win.marquee.isVisible()
        assert win.tabs.isVisible() and win.header_bar.isVisible()
        slog("5b) exit fullscreen layout restored OK")
        controller.current = None
        controller.queue = []

        # ── 6) Mac 自动更新 ──
        import subprocess
        import threading
        import zipfile
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        fake_releases = [
            {"tag_name": "1.5.8", "draft": False, "prerelease": False,
             "html_url": "https://example.com/win", "body": "win notes",
             "assets": [{"name": "KTV-Windows.-v1.5.8.exe", "size": 10,
                         "browser_download_url": "https://example.com/w.exe"}]},
            {"tag_name": "Mac-9.10", "draft": False, "prerelease": True,
             "html_url": "https://example.com/pre", "body": "pre",
             "assets": [{"name": "MaidongKTV-Mac-v9.10.zip", "size": 10,
                         "browser_download_url": "https://example.com/pre.zip"}]},
            {"tag_name": "Mac-9.9", "draft": False, "prerelease": False,
             "html_url": "https://example.com/mac", "body": "mac notes",
             "assets": [{"name": "MaidongKTV-Mac-v9.9.zip", "size": 123,
                         "browser_download_url": "https://example.com/m.zip"}]},
        ]
        info = core.select_mac_update(fake_releases, "1.3")
        assert info and info["version"] == "9.9" and info["size"] == 123, info
        assert core.select_mac_update(fake_releases, "9.9") is None
        assert core.select_windows_update(fake_releases, "1.5.7")["version"] == "1.5.8"
        slog("6a) mac update select OK (mac zip only, prerelease skipped)")

        # 手动检查走 Mac 分支（打桩 check_mac_update，不真连 GitHub）。
        # 用未挂主窗口的 ctl，避免假新版触发更新弹窗模态阻塞。
        got = []
        orig_check = core.check_mac_update
        core.check_mac_update = lambda v, logger=None: ("update", dict(info))
        try:
            ctl.update_available.connect(
                lambda i, manual: got.append((i["version"], manual)))
            ctl.check_update_async(manual=True)
            assert wait_until(app, lambda: got, 10), "manual check no signal"
            assert got[0] == ("9.9", True), got
        finally:
            core.check_mac_update = orig_check
        slog("6b) manual check (mac branch) OK")

        # 假资产下载校验 + 取消不留残文件
        blob = b"PK" + os.urandom(50000)

        class _UpdHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)

        server = ThreadingHTTPServer(("127.0.0.1", 0), _UpdHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            sess2 = requests.Session()
            sess2.trust_env = False
            good = {"version": "9.9", "name": "MaidongKTV-Mac-v9.9.zip",
                    "size": len(blob),
                    "url": f"http://127.0.0.1:{server.server_address[1]}/m.zip"}
            pcts = []
            path = core.download_update(good, tmpd, on_progress=pcts.append,
                                        session=sess2, logger=mw.log)
            assert os.path.basename(path) == "MaidongKTV-Mac-v9.9.zip"
            assert os.path.getsize(path) == len(blob) and pcts[-1] == 100
            cancel = threading.Event()
            cancel.set()
            try:
                core.download_update(dict(good, version="9.11",
                                          name="MaidongKTV-Mac-v9.11.zip"),
                                     tmpd, cancel_event=cancel,
                                     session=sess2, logger=mw.log)
                raise AssertionError("cancel not honored")
            except core.UpdateDownloadError as e:
                assert "取消" in str(e)
            assert not os.path.exists(
                os.path.join(tmpd, "MaidongKTV-Mac-v9.11.zip"))
            assert not os.path.exists(
                os.path.join(tmpd, "MaidongKTV-Mac-v9.11.zip.part"))
        finally:
            server.shutdown()
        slog("6c) mac zip download verify/cancel OK")

        # 解压安装 + 去隔离属性模拟（装临时目录，不动真 /Applications）
        app_src = os.path.join(tmpd, "MaidongKTV-Mac-v9.9.app",
                               "Contents", "MacOS")
        os.makedirs(app_src)
        exe_src = os.path.join(app_src, "MaidongKTV-Mac-v9.9")
        with open(exe_src, "w") as f:
            f.write("#!/bin/sh\necho fake\n")
        os.chmod(exe_src, 0o755)
        link_src = os.path.join(tmpd, "MaidongKTV-Mac-v9.9.app",
                                "Contents", "Frameworks")
        os.makedirs(link_src)
        with open(os.path.join(link_src, "libx.2.dylib"), "wb") as f:
            f.write(b"fake")
        os.symlink("libx.2.dylib", os.path.join(link_src, "libx.dylib"))
        zip_path = os.path.join(tmpd, "fake-mac.zip")
        subprocess.run(["ditto", "-c", "-k", "--keepParent",
                        os.path.join(tmpd, "MaidongKTV-Mac-v9.9.app"),
                        zip_path], check=True, capture_output=True)
        apps_dir = os.path.join(tmpd, "Applications")
        dest, to_apps = core.install_mac_update(zip_path, apps_dir=apps_dir,
                                                logger=mw.log)
        assert to_apps and dest == os.path.join(
            apps_dir, "MaidongKTV-Mac-v9.9.app"), dest
        exe = os.path.join(dest, "Contents", "MacOS", "MaidongKTV-Mac-v9.9")
        assert os.path.isfile(exe) and os.access(exe, os.X_OK), exe
        assert os.path.islink(os.path.join(
            dest, "Contents", "Frameworks", "libx.dylib")), "symlink lost"
        subprocess.run(["xattr", "-w", "com.apple.quarantine",
                        "0081;00000000;Test;", dest], capture_output=True)
        dest2, _ = core.install_mac_update(zip_path, apps_dir=apps_dir,
                                           logger=mw.log)
        q = subprocess.run(["xattr", "-p", "com.apple.quarantine", dest2],
                           capture_output=True, text=True)
        assert q.returncode != 0, "quarantine not removed"
        # /Applications 不可写时退 fallback 目录
        dest3, to_apps3 = core.install_mac_update(
            zip_path, apps_dir="/nonexistent-root-xyz/Applications",
            fallback_dir=os.path.join(tmpd, "Downloads"), logger=mw.log)
        assert not to_apps3 and dest3.startswith(
            os.path.join(tmpd, "Downloads")), dest3
        slog("6d) mac install/unzip/symlink/quarantine/fallback OK")

        # ── 7) 真歌下载（窗口未开记 WARN） ──
        resolver = core.SongUrlResolver(logger=mw.log)
        real_ok = False
        for cand in db.hot_songs(0, 2):
            try:
                url_r = resolver.resolve(cand["musicno"], "720")
                dest_r = os.path.join(tmpd, f"real_{cand['musicno']}.ts")
                size = core.download_song(url_r, dest_r, logger=mw.log)
                with open(dest_r, "rb") as f:
                    first = f.read(1)
                assert first == b"\x47" and size != core.ANNOUNCE_FILE_SIZE
                slog(f"7) real song download+decrypt OK title={cand['title']} "
                     f"bytes={size} src={resolver.last_host}")
                real_ok = True
                break
            except Exception as e:
                slog(f"7) candidate {cand['title']} failed "
                     f"{type(e).__name__}: {e}")
                resolver.demote(resolver.last_host)
        if not real_ok:
            slog("7) WARN real song unavailable now (source trial window)")

        win.remote.stop()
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
                win.remote.stop()
                win.close()
                app.processEvents()
            except Exception:
                pass
        shutil.rmtree(tmpd, ignore_errors=True)

    slog("SMOKE PASS" if ok else "SMOKE FAIL")
    return finish(0 if ok else 1)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        import traceback

        slog("FAIL " + traceback.format_exc())
        sys.exit(finish(1))
