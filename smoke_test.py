#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.1 GUI 冒烟（serpro 交互会话内进程驱动真实界面代码）：
启动→搜歌→点歌→播放→切伴唱→全屏切换→关窗重开验队列恢复与续播。
结果写 smoke_v11.log，退出码 0=PASS。
"""
import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
os.environ["PATH"] = BASE + os.pathsep + os.environ.get("PATH", "")
if hasattr(os, "add_dll_directory"):
    try:
        os.add_dll_directory(BASE)
    except OSError:
        pass
sys.path.insert(0, BASE)

LOG_PATH = os.path.join(BASE, "smoke_v11.log")
lines = []


def slog(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    lines.append(line)
    print(line, flush=True)


def finish(code):
    with open(LOG_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + f"\nEXIT={code}\n")
    return code


def wait_for(app, cond, timeout_s, desc):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        app.processEvents()
        try:
            if cond():
                slog(f"OK {desc} ({time.time()-t0:.1f}s)")
                return True
        except Exception:
            pass
        time.sleep(0.2)
    slog(f"FAIL timeout waiting: {desc}")
    return False


def main():
    from PySide6.QtWidgets import QApplication

    import maidong_win as mw

    app = QApplication(sys.argv)
    cfg = mw.load_config()
    os.makedirs(cfg["cache_dir"], exist_ok=True)
    controller = mw.Controller(cfg)
    win = mw.MainWindow(controller)
    win.show()

    if not wait_for(app, lambda: win.player is not None, 30, "player created"):
        return finish(1)
    if not wait_for(app, lambda: controller.db.open() and controller.db.song_count() > 0, 30, "db open"):
        return finish(1)
    slog(f"db songs={controller.db.song_count()}")

    # 歌手接口
    singers = controller.db.singers("", 0, 3)
    if not singers:
        slog("FAIL singers empty")
        return finish(1)
    slog(f"singers OK first={singers[0]['name']}")

    # 用已缓存歌曲（7428386.ts）保证快速起播；找不到则搜偏爱
    song = None
    import sqlite3

    conn = sqlite3.connect(f"file:{controller.db.db_path}?mode=ro", uri=True)
    row = conn.execute("SELECT id FROM songs WHERE filename='7428386.ts' LIMIT 1").fetchone()
    conn.close()
    if row:
        song = controller.db.song_by_id(row[0])
    if not song:
        res = controller.db.search_songs("偏爱", 0, 1)
        song = res[0] if res else None
    if not song:
        slog("FAIL no song to order")
        return finish(1)
    slog(f"order song={song['title']}/{song['singer']} cached={controller.is_cached(song)}")
    win._order(song)
    if not wait_for(app, lambda: win.player and win.player.playing, 180, "playback started"):
        return finish(1)

    # 播放 10 秒看稳定性指标
    t0 = time.time()
    while time.time() - t0 < 10:
        app.processEvents()
        time.sleep(0.2)
    st = win.player.stats()
    slog(f"stats after 10s drops={st['drops']} dec_drops={st['dec_drops']} avsync={st['avsync']:+.3f} hwdec={st['hwdec']}")

    # 切伴唱
    before = bool(cfg.get("vocal_original", True))
    win._toggle_vocal()
    if bool(cfg.get("vocal_original", True)) == before:
        slog("FAIL vocal toggle")
        return finish(1)
    slog("OK vocal toggled")
    win._toggle_vocal()  # 切回

    # 全屏切换
    win._enter_fullscreen()
    app.processEvents()
    if not win._is_fullscreen:
        slog("FAIL enter fullscreen")
        return finish(1)
    slog("OK fullscreen entered")
    win._exit_fullscreen()
    app.processEvents()
    if win._is_fullscreen:
        slog("FAIL exit fullscreen")
        return finish(1)
    slog("OK fullscreen exited")

    # 再点一首进队列（验证持久化队列）
    res2 = controller.db.search_songs("后来", 0, 5)
    second = next((s for s in res2 if s["id"] != song["id"]), None)
    if second:
        win._order(second)
        slog(f"queued second={second['title']}")

    # seek 到 30 秒后关窗（触发状态保存）
    win.player.seek(30)
    t0 = time.time()
    while time.time() - t0 < 2:
        app.processEvents()
        time.sleep(0.2)
    cur_id = controller.current["id"] if controller.current else None
    q_len = len(controller.queue)
    win.close()
    app.processEvents()
    slog(f"closed cur={cur_id} queue={q_len}")

    # 验 state.json
    import json

    try:
        with open(mw.STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
    except Exception as e:
        slog(f"FAIL state.json read {type(e).__name__}: {e}")
        return finish(1)
    slog(f"state.json queue={len(state.get('queue') or [])} current={(state.get('current') or {}).get('title')} pos={state.get('position')}")
    if (state.get("current") or {}).get("id") != cur_id:
        slog("FAIL state current mismatch")
        return finish(1)
    if float(state.get("position") or 0) < 20:
        slog("FAIL state position not saved")
        return finish(1)
    slog("OK state persisted")

    # 重开：新窗口应恢复队列并从上次进度续播
    controller2 = mw.Controller(cfg)
    win2 = mw.MainWindow(controller2)
    win2.show()
    if not wait_for(app, lambda: win2.player is not None, 30, "player2 created"):
        return finish(1)
    if not wait_for(
        app,
        lambda: controller2.current and controller2.current["id"] == cur_id,
        30,
        "queue/current restored",
    ):
        return finish(1)
    slog(f"restored queue={len(controller2.queue)}")
    if not wait_for(
        app,
        lambda: win2.player and win2.player.playing and win2.player.time_pos > 20,
        180,
        "resume playback from saved position",
    ):
        return finish(1)
    slog(f"resume pos={win2.player.time_pos:.1f}")
    win2.close()
    app.processEvents()
    slog("SMOKE PASS")
    return finish(0)


if __name__ == "__main__":
    sys.exit(main())
