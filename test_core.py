#!/usr/bin/env python3
"""核心层自测（飞牛侧跑）：DB 搜索 + 取址 + 下载探活。日志不含 token/签名 URL。"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import maidong_core as core
import requests

def log(m):
    print(m, flush=True)

DB = sys.argv[1] if len(sys.argv) > 1 else "/vol1/1000/麦动KTV歌曲/muse.db"
t0 = time.time()
db = core.MuseDb(DB)
ok = db.open()
log(f"[test] db open={ok} count={db.song_count()}")
log(f"[test] langs={db.languages()}")
r = db.search_songs("偏爱", 0, 5)
log(f"[test] search 偏爱 -> {len(r)} first={r[0]['title'] if r else None}/{r[0]['singer'] if r else None} musicno={r[0]['musicno'] if r else None}")
r2 = db.search_songs("PA", 0, 5)
log(f"[test] search PA(pinyin) -> {len(r2)} first={r2[0]['title'] if r2 else None}")
r3 = db.search_songs_by_singer("刘若英", 0, 5)
log(f"[test] search singer 刘若英 -> {len(r3)} first={r3[0]['title'] if r3 else None}")
hot = db.hot_songs(0, 5)
log(f"[test] hot -> {len(hot)} first={hot[0]['title'] if hot else None}")
pl = db.playlists(0, 3)
log(f"[test] playlists -> {pl}")
if pl:
    ps = db.songs_in_playlist(pl[0]["id"], 0, 3)
    log(f"[test] playlist songs -> {len(ps)} first={ps[0]['title'] if ps else None}")

meta = core.CatalogSync("/tmp", logger=log).fetch_remote_meta()
log(f"[test] catalog meta version={meta['version'] if meta else None}")

resolver = core.SongUrlResolver(logger=log)
musicno = r[0]["musicno"] if r else "7405033"
url = resolver.resolve(musicno, "720")
from urllib.parse import urlparse
log(f"[test] resolve OK host={urlparse(url).netloc}")
with requests.get(url, stream=True, timeout=30) as resp:
    chunk = next(resp.iter_content(65536), b"")
    log(f"[test] download probe HTTP {resp.status_code} content-length={resp.headers.get('Content-Length')} got={len(chunk)}")
log(f"[test] ALL DONE elapsed={time.time()-t0:.1f}s")
