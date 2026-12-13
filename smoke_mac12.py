#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mac v1.2 冒烟（v1.5.6 公告修复移植 + 本地曲库回归）：
必须以隔离 HOME 运行（预置 muse.db 副本），不碰真实数据目录/队列。
1) URL 校验拒公告、源列表已换新源、缓存清理只删公告大小 .ts
2) 新源真实取址+下载一首真歌（大小/解密校验，不是公告）
3) 本地曲库扫描 T7 入库、搜索命中、mpv(vo=null) 播放本地 MV 时间推进
4) GUI 主窗口离屏打开，标题为 v1.2
结果写 smoke_mac12.log，退出码 0=PASS。
"""
import os
import sys
import tempfile
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MAIDONG_MPV_VO", "null")

LOG_PATH = os.path.join(BASE, "smoke_mac12.log")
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

    assert mw.VERSION == "1.2", mw.VERSION
    assert "/tmp/" in mw.DATA_DIR or "maidong" in mw.DATA_DIR.lower(), mw.DATA_DIR
    slog(f"version={mw.VERSION} data_dir={mw.DATA_DIR}")

    app = QApplication(sys.argv)
    cfg = mw.load_config()
    tmpd = tempfile.mkdtemp(prefix="smoke_mac12_")

    # ── 1) 公告守卫 ──
    mno = "7300616"
    assert core.DEFAULT_HOSTS[0] == "http://zk.ktv1.top:6677", core.DEFAULT_HOSTS
    for bad in ("w.w345.my", "mm.kk456.top", "z.w345.my", "b.sktv.top"):
        assert not any(bad in h for h in core.DEFAULT_HOSTS), bad
    assert core.validate_song_url(f"http://cdn.example.com/cloud-song/{mno}.ts?x=1", mno)
    assert not core.validate_song_url("http://wb66.cn/abc/10188555.ts", mno)
    assert not core.validate_song_url(f"http://x.wb66.cn/{mno}.ts", mno)
    assert not core.validate_song_url("http://cdn.example.com/cloud-song/99999999.ts", mno)
    rsv = core.SongUrlResolver(logger=mw.log)
    hosts = list(rsv.hosts)
    rsv._fetch_token = lambda host: "tok"
    rsv._fetch_song_url = lambda host, token, musicno, resolution: (
        "http://wb66.cn/abc/10188555.ts" if host == hosts[0]
        else f"http://cdn.example.com/cloud-song/{musicno}.ts")
    got = rsv.resolve(mno, "720")
    assert got.endswith(f"/{mno}.ts") and rsv.hosts[-1] == hosts[0] and rsv.last_host == hosts[1]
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
    slog("1) announcement guard OK")

    # ── 2) 新源真实下载真歌 ──
    db = core.MuseDb(os.path.join(mw.DATA_DIR, "muse.db"))
    assert db.open() and db.song_count() > 0, "db open failed"
    rows = db.search_songs("偏爱", 0, 5)
    assert rows, "no test song"
    song = rows[0]
    resolver = core.SongUrlResolver(logger=mw.log)
    url = resolver.resolve(song["musicno"], cfg.get("resolution", "720"))
    assert core.validate_song_url(url, song["musicno"])
    dest = os.path.join(tmpd, song["filename"] or f"{song['musicno']}.ts")
    size = core.download_song(url, dest, logger=mw.log)
    assert size != core.ANNOUNCE_FILE_SIZE and size > 1024 * 1024, size
    assert not core.is_encrypted_ts(dest), "still encrypted"
    with open(dest, "rb") as f:
        assert f.read(1) == b"\x47", "not TS"
    slog(f"2) real download OK {song['title']}/{song['singer']} src={resolver.last_host} bytes={size}")

    # ── 3) 本地曲库扫描+搜索+播放 ──
    local_dir = cfg.get("local_dir") or "/Volumes/T7/周杰伦MV全集"
    assert os.path.isdir(local_dir), f"local dir missing {local_dir}"
    lib = core.LocalLibrary(mw.DATA_DIR, logger=mw.log)
    added, removed_n, total = lib.scan(local_dir)
    slog(f"3) local scan added={added} removed={removed_n} total={total}")
    assert total >= 100, total
    hits = lib.search("东风破", 0, 5) if hasattr(lib, "search") else None
    if hits is None:
        import sqlite3
        conn = sqlite3.connect(lib.db_path)
        hits = conn.execute(
            "SELECT title,path FROM local_songs WHERE title LIKE ? LIMIT 5",
            ("%东风破%",)).fetchall()
        conn.close()
        assert hits, "东风破 not found in local.db"
        play_path = hits[0][1]
    else:
        assert hits, "东风破 not found"
        play_path = hits[0].get("localPath") or hits[0].get("path")
    assert os.path.exists(play_path), play_path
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
    slog(f"3) local search+play OK path={os.path.basename(play_path)} time_pos={pos:.1f}")

    # ── 4) GUI 标题 ──
    ctl = mw.Controller(cfg)
    win = mw.MainWindow(ctl)
    title = win.windowTitle()
    slog(f"4) gui title={title}")
    assert "1.2" in title, title
    win.close()
    app.processEvents()

    slog("SMOKE PASS")
    return finish(0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        import traceback
        slog("FAIL " + traceback.format_exc())
        sys.exit(finish(1))
