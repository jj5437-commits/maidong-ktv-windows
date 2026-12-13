#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.5.6 冒烟（公告事故修复）：
1) URL 校验拒公告地址、源列表已换新源、缓存清理只删公告大小 .ts
2) 新源真实取址+下载一首真歌（大小/解密校验，不是公告）
3) 下载失败自动换源重试（大白话状态提示）；最终失败大白话+自动跳下一首信号
4) GUI 主窗口离屏打开，标题为 v1.5.6
跑前备份用户 state.json / config.json / played_history.json，跑完原样恢复。
结果写 smoke_v156.log，退出码 0=PASS。
"""
import os
import shutil
import sys
import tempfile
import time

BASE = os.path.dirname(os.path.abspath(__file__))
os.environ["PATH"] = BASE + os.pathsep + os.environ.get("PATH", "")
if hasattr(os, "add_dll_directory"):
    try:
        os.add_dll_directory(BASE)
    except OSError:
        pass
sys.path.insert(0, BASE)

LOG_PATH = os.path.join(BASE, "smoke_v156.log")
lines = []


def slog(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    lines.append(line)
    print(line, flush=True)


def finish(code):
    with open(LOG_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + f"\nEXIT={code}\n")
    return code


def main():
    from PySide6.QtWidgets import QApplication

    import maidong_core as core
    import maidong_win as mw

    app = QApplication(sys.argv)
    cfg = mw.load_config()

    # 备份用户状态（跑完恢复）
    backups = {}
    for p in (mw.STATE_PATH, mw.CONFIG_PATH, mw.HISTORY_PATH):
        if os.path.exists(p):
            bak = p + ".smoke156bak"
            shutil.copy2(p, bak)
            backups[p] = bak
    slog(f"backed up {len(backups)} user file(s)")

    ok = True
    tmpd = tempfile.mkdtemp(prefix="smoke156_")
    try:
        # ── 1) 公告守卫单元 ──
        mno = "7300616"
        assert core.APP_VERSION == "1.5.6", core.APP_VERSION
        assert core.DEFAULT_HOSTS[0] == "http://zk.ktv1.top:6677", core.DEFAULT_HOSTS
        for bad in ("w.w345.my", "mm.kk456.top", "z.w345.my", "b.sktv.top"):
            assert not any(bad in h for h in core.DEFAULT_HOSTS), bad
        assert core.validate_song_url(f"http://cdn.example.com/cloud-song/{mno}.ts?x=1", mno)
        assert not core.validate_song_url("http://wb66.cn/abc/10188555.ts", mno)
        assert not core.validate_song_url(f"http://x.wb66.cn/{mno}.ts", mno)
        assert not core.validate_song_url("http://cdn.example.com/cloud-song/99999999.ts", mno)
        # 取址换源：第一源发公告被拒沉底，第二源真歌通过
        rsv = core.SongUrlResolver(logger=mw.log)
        hosts = list(rsv.hosts)
        rsv._fetch_token = lambda host: "tok"
        rsv._fetch_song_url = lambda host, token, musicno, resolution: (
            "http://wb66.cn/abc/10188555.ts" if host == hosts[0]
            else f"http://cdn.example.com/cloud-song/{musicno}.ts")
        got = rsv.resolve(mno, "720")
        assert got.endswith(f"/{mno}.ts") and rsv.hosts[-1] == hosts[0] and rsv.last_host == hosts[1]
        # 缓存清理：只删顶层精确大小 .ts
        cache_tmp = os.path.join(tmpd, "cache")
        os.makedirs(cache_tmp)
        for name, size in (("111.ts", core.ANNOUNCE_FILE_SIZE),
                           ("222.ts", core.ANNOUNCE_FILE_SIZE - 512),
                           ("333.mp4", core.ANNOUNCE_FILE_SIZE)):
            with open(os.path.join(cache_tmp, name), "wb") as f:
                f.truncate(size)
        removed = core.cleanup_announcement_cache(cache_tmp, logger=mw.log)
        assert [os.path.basename(p) for p in removed] == ["111.ts"], removed
        assert os.path.exists(os.path.join(cache_tmp, "222.ts"))
        assert os.path.exists(os.path.join(cache_tmp, "333.mp4"))
        slog("1) announcement guard OK (hosts / url validate / resolve fallback / cache cleanup)")

        # ── 2) 新源真实取址+下载真歌 ──
        db = core.MuseDb(os.path.join(mw.DATA_DIR, "muse.db"))
        assert db.open() and db.song_count() > 0, "db open failed"
        rows = db.search_songs("Last Christmas", 0, 5) or db.search_songs("偏爱", 0, 5)
        assert rows, "no test song found"
        song = rows[0]
        resolver = core.SongUrlResolver(logger=mw.log)
        url = resolver.resolve(song["musicno"], cfg.get("resolution", "720"))
        assert core.validate_song_url(url, song["musicno"]), "resolved url failed validation"
        dest = os.path.join(tmpd, song["filename"] or f"{song['musicno']}.ts")
        size = core.download_song(url, dest, logger=mw.log)
        assert size != core.ANNOUNCE_FILE_SIZE, "downloaded announcement file!"
        assert size > 1024 * 1024, f"suspiciously small download {size}"
        assert not core.is_encrypted_ts(dest), "still encrypted after download"
        with open(dest, "rb") as f:
            head = f.read(1)
        assert head == b"\x47", "not a TS stream (sync byte missing)"
        slog(f"2) real download OK song={song['title']}/{song['singer']} "
             f"src={resolver.last_host} bytes={size} decrypted TS")

        # ── 3) 下载重试 + 大白话 + 失败跳歌 ──
        test_cfg = dict(cfg)
        test_cfg["cache_dir"] = os.path.join(tmpd, "dlcache")
        os.makedirs(test_cfg["cache_dir"], exist_ok=True)
        ctl = mw.Controller(test_cfg)
        events = {"status": [], "failed": [], "skip": [], "play": []}
        ctl.status_msg.connect(lambda m: events["status"].append(m))
        ctl.download_failed.connect(lambda s, m: events["failed"].append(m))
        ctl.skip_failed.connect(lambda s: events["skip"].append(s["id"]))
        ctl.play_now.connect(lambda s: events["play"].append(s["id"]))
        real_download = core.download_song
        real_resolve = ctl.resolver.resolve
        ctl.resolver.resolve = lambda musicno, resolution="720": f"http://cdn.example.com/{musicno}.ts"
        try:
            # 前两次超时、第三次成功
            calls = {"n": 0}

            def flaky(url, dest_path, on_progress=None, logger=None):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise TimeoutError("HTTPConnectionPool(host='x', port=2280): Read timed out.")
                with open(dest_path, "wb") as f:
                    f.write(b"\x47" + b"\x00" * 2047)
                return 2048

            core.download_song = flaky
            ctl.current = song
            ctl.queue = []
            ctl._download_worker(song, True)
            app.processEvents()
            assert calls["n"] == 3, f"retry calls={calls['n']}"
            assert events["play"] == [song["id"]], events
            assert not events["failed"], events
            assert any("换个源站重试" in m for m in events["status"]), events["status"]
            assert not any("HTTPConnectionPool" in m for m in events["status"] + events["failed"])
            slog("3a) retry-then-success OK (plain-language status, no raw exception)")

            # 一直失败：大白话 + skip 信号
            events.update(status=[], failed=[], skip=[], play=[])
            core.download_song = lambda *a, **k: (_ for _ in ()).throw(
                TimeoutError("HTTPConnectionPool(host='x', port=2280): Read timed out."))
            song_b = dict(song)
            song_b["id"] = str(song["id"]) + "-b"
            song_b["filename"] = "99999998.ts"
            song_b["musicno"] = "99999998"
            nxt = dict(song)
            nxt["id"] = str(song["id"]) + "-next"
            ctl.current = song_b
            ctl.queue = [nxt]
            ctl._download_worker(song_b, True)
            app.processEvents()
            assert events["failed"] == ["这首歌暂时下载不了，已跳到下一首"], events
            assert events["skip"] == [song_b["id"]], events
            assert not events["play"], events
            slog("3b) final-failure OK (plain message + skip-to-next signal)")
        finally:
            core.download_song = real_download
            ctl.resolver.resolve = real_resolve

        # ── 4) GUI 主窗口 ──
        controller = mw.Controller(cfg)
        win = mw.MainWindow(controller)
        win.show()
        for _ in range(10):
            app.processEvents()
            time.sleep(0.1)
        title = win.windowTitle()
        assert "v1.5.6" in title, f"window title={title}"
        slog(f"4) GUI OK title={title}")
        win.close()
        app.processEvents()
    except Exception as e:
        import traceback

        slog(f"FAIL {type(e).__name__}: {e}")
        slog(traceback.format_exc())
        ok = False
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
        for p, bak in backups.items():
            try:
                shutil.copy2(bak, p)
                os.remove(bak)
            except OSError as e:
                slog(f"restore failed {p}: {e}")
        slog("user state restored")

    slog("SMOKE PASS" if ok else "SMOKE FAIL")
    return finish(0 if ok else 1)


if __name__ == "__main__":
    sys.exit(main())
