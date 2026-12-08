#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.5.5 GUI 冒烟（serpro 交互会话内进程驱动真实界面代码）：
1) 闲置自动随机播放已点歌曲  2) 换皮肤  3) 歌手分类筛选  4) 播放窗口分离/合回
另验：点歌后闲置计时重置（不抢正在播的歌）。
结果写 smoke_v155.log，退出码 0=PASS。
跑前备份用户 state.json / config.json / played_history.json，跑完原样恢复。
"""
import json
import os
import shutil
import sqlite3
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

LOG_PATH = os.path.join(BASE, "smoke_v155.log")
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


def pick_history_songs(controller):
    """挑 2 首已缓存的歌做历史种子（优先 E:\\MVs 缓存里已有的，避免下载等太久）。"""
    cache_dir = controller.cfg.get("cache_dir") or ""
    cands = []
    try:
        for name in sorted(os.listdir(cache_dir)):
            if name.lower().endswith(".ts"):
                rows = controller.db._songs(
                    __import__("maidong_core").SONG_SELECT
                    + " WHERE s.filename=? AND s.deleted_at IS NULL LIMIT 1",
                    (name,),
                )
                if rows:
                    cands.append(rows[0])
            if len(cands) >= 2:
                break
    except OSError:
        pass
    if len(cands) < 2:
        for kw in ("偏爱", "后来"):
            rows = controller.db.search_songs(kw, 0, 1)
            if rows and all(r["id"] != rows[0]["id"] for r in cands):
                cands.append(rows[0])
    return cands[:2]


def main():
    from PySide6.QtWidgets import QApplication

    import maidong_core as core
    import maidong_win as mw

    app = QApplication(sys.argv)
    cfg = mw.load_config()
    os.makedirs(cfg["cache_dir"], exist_ok=True)
    data_dir = mw.DATA_DIR

    # ── 备份用户状态（state/config/history），跑完恢复 ──
    bak = {}
    for name in ("state.json", "config.json", "played_history.json"):
        p = os.path.join(data_dir, name)
        if os.path.exists(p):
            bak[name] = p + ".bak155"
            shutil.copy2(p, bak[name])
    # 空状态启动：无当前、无队列，让闲置计时能跑起来
    with open(os.path.join(data_dir, "state.json"), "w", encoding="utf-8") as f:
        json.dump({"queue": [], "current": None, "position": 0.0, "vocal_original": True}, f)

    # 冒烟用短闲置超时（5 秒代替 60 秒）
    mw.IDLE_AUTOPLAY_SECONDS = 5

    controller = mw.Controller(cfg)
    win = mw.MainWindow(controller)
    win.show()

    ok = True
    try:
        if not wait_for(app, lambda: win.player is not None, 30, "player created"):
            return finish(1)
        if not wait_for(app, lambda: controller.db.open() and controller.db.song_count() > 0, 30, "db open"):
            return finish(1)
        slog(f"db songs={controller.db.song_count()}")

        # ── 1) 已点历史 + 闲置自动随机播放 ──
        seeds = pick_history_songs(controller)
        if len(seeds) < 2:
            slog(f"FAIL history seeds only {len(seeds)}")
            return finish(1)
        slog(f"history seeds: {seeds[0]['title']}/{seeds[0]['singer']} , {seeds[1]['title']}/{seeds[1]['singer']}")
        controller.record_played(seeds[0])
        controller.record_played(seeds[1])
        assert len(controller.played_history) == 2, "history len"
        other = controller.pick_random_history(exclude_id=seeds[1]["id"])
        assert other and other["id"] == seeds[0]["id"], f"pick exclude failed: {other}"
        slog("history record/pick OK")
        # 清空当前与队列，等闲置超时触发自动随机播
        controller.queue = []
        controller.current = None
        controller.playing = False
        win._idle_since = None
        if not wait_for(app, lambda: controller.current is not None, 60, "idle autoplay started"):
            return finish(1)
        auto_song = controller.current
        assert auto_song["id"] in (seeds[0]["id"], seeds[1]["id"]), f"autoplay song not from history: {auto_song}"
        slog(f"autoplay OK current={auto_song['title']} - {auto_song.get('singer', '')}")
        if not wait_for(app, lambda: win.player.playing and win.player.time_pos > 0, 60, "autoplay song playing"):
            return finish(1)
        slog(f"autoplay playing pos={win.player.time_pos:.1f}s")
        # 用户点歌不抢正在播的歌：点一首进队列，当前仍是自动播的那首
        controller.add_to_queue(seeds[1] if auto_song["id"] != seeds[1]["id"] else seeds[0])
        time.sleep(1)
        app.processEvents()
        assert controller.current is not None and controller.current["id"] == auto_song["id"], "order stole current song"
        assert len(controller.queue) == 1, "ordered song not queued"
        slog("order-while-autoplay OK (current kept, ordered song queued)")
        # 切歌到用户点的那首，确认立即切过去
        controller.play_next()
        if not wait_for(app, lambda: controller.current is not None and controller.current["id"] != auto_song["id"], 60, "play_next to ordered song"):
            return finish(1)
        slog(f"play_next OK now={controller.current['title']}")

        # ── 2) 换皮肤（4 套，样式表含对应强调色；切回深色金） ──
        for name in mw.SKIN_NAMES:
            win._apply_skin(name)
            app.processEvents()
            css = win.styleSheet()
            accent = mw.skin_tokens(name)["ACCENT"]
            assert accent in css, f"skin {name} accent {accent} not in stylesheet"
            slog(f"skin OK {name} accent={accent}")
        win._apply_skin("深色金")
        app.processEvents()
        assert win._skin_name == "深色金"
        slog("skin switch back OK")

        # ── 3) 歌手分类筛选 ──
        db = controller.db
        for key, expect_min in (("hot", 1000), ("hk_m", 1000), ("hk_f", 1000), ("cn_m", 10000), ("other", 1000)):
            n = db.count_singers("", key)
            assert n >= expect_min, f"category {key} count {n} < {expect_min}"
            slog(f"category {key} count={n}")
        # 原始 SQL 复核：港台男返回的歌手确实 area=港台 type=男
        rows = db.singers("", 0, 3, "hk_m")
        assert rows, "hk_m empty"
        conn = sqlite3.connect(f"file:{os.path.join(data_dir, 'muse.db')}?mode=ro", uri=True)
        for r in rows:
            a, t = conn.execute("SELECT area, type FROM singers WHERE id=?", (r["id"],)).fetchone()
            assert a == "港台" and t == "男", f"singer {r['name']} area={a} type={t}"
        conn.close()
        slog(f"hk_m raw-SQL check OK first={rows[0]['name']}")
        # 界面：下拉框切到港台男，列表有内容、分页标签正常
        idx = [k for k, _l, _c in core.SINGER_CATEGORIES].index("hk_m")
        win.singer_cat_combo.setCurrentIndex(idx)
        app.processEvents()
        assert win.singer_list.count() > 0, "singer list empty after category"
        assert "/ 共" in win.singer_page_label.text(), f"page label {win.singer_page_label.text()}"
        slog(f"singer UI OK category=港台男 list={win.singer_list.count()} label={win.singer_page_label.text()}")
        # 点第一位歌手，右表有歌（前 3 位里找一位有歌的）
        got_songs = False
        for r in range(min(3, win.singer_list.count())):
            win.singer_list.setCurrentRow(r)
            win._load_singer_songs(0)
            app.processEvents()
            if win.singer_table.rowCount() > 0:
                got_songs = True
                slog(f"singer songs OK singer={win._singers[r]['name']} rows={win.singer_table.rowCount()}")
                break
        assert got_songs, "no singer among first 3 has songs"

        # ── 4) 播放窗口分离 / 合回 ──
        assert controller.current is not None, "need a playing song for detach test"
        # 等当前歌曲稳定播放（下载/解密完成、进度在走），再分离——否则切歌
        # 与分离同时发生，进度读数会被切歌重置，断言误判。
        if not wait_for(app, lambda: win.player.playing and win.player.time_pos > 1.0 and not controller._downloading, 60, "stable playback before detach"):
            return finish(1)
        time.sleep(1)
        app.processEvents()
        pos1 = win.player.time_pos
        win._toggle_detach()
        app.processEvents()
        assert win._video_detached and win._video_window is not None, "detach failed"
        slog(f"detach OK window visible={win._video_window.isVisible()}")
        time.sleep(3)
        app.processEvents()
        pos2 = win.player.time_pos
        assert win.player.playing and pos2 > pos1, f"not playing after detach pos {pos1}->{pos2}"
        slog(f"detach still playing pos {pos1:.1f}->{pos2:.1f}s")
        win._toggle_detach()
        app.processEvents()
        assert not win._video_detached and win._video_window is None, "reattach failed"
        time.sleep(2)
        app.processEvents()
        pos3 = win.player.time_pos
        assert win.player.playing and pos3 > pos2, f"not playing after reattach pos {pos2}->{pos3}"
        slog(f"reattach OK still playing pos {pos2:.1f}->{pos3:.1f}s")

        # ── 关窗落盘 ──
        win.close()
        app.processEvents()
        with open(os.path.join(data_dir, "state.json"), "r", encoding="utf-8") as f:
            st = json.load(f)
        assert st.get("current") and st["current"]["id"] == controller.current["id"], "state not saved on close"
        slog(f"close state OK current={st['current']['title']} pos={st.get('position', 0):.1f}")
        slog("SMOKE PASS")
        return finish(0)
    finally:
        # 恢复用户状态文件
        try:
            win.close()
        except Exception:
            pass
        for name, b in bak.items():
            try:
                shutil.copy2(b, os.path.join(data_dir, name))
                os.remove(b)
            except OSError:
                pass
        # 冒烟新建的 history 若用户原本没有，删掉
        if "played_history.json" not in bak:
            try:
                os.remove(os.path.join(data_dir, "played_history.json"))
            except OSError:
                pass
        # 冒烟新建的 state 若用户原本没有，删掉
        if "state.json" not in bak:
            try:
                os.remove(os.path.join(data_dir, "state.json"))
            except OSError:
                pass
        slog("user state restored")


if __name__ == "__main__":
    sys.exit(main())
