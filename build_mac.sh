#!/bin/bash
# MaidongKTV macOS build (run ON the Mac mini, in the folder with maidong_win.py).
# Produces dist/MaidongKTV-Mac-v1.2.app (onedir, windowed).
# Requires: Homebrew python@3.11 + mpv (brew install python@3.11 mpv).
set -e
cd "$(dirname "$0")"
export PATH=/opt/homebrew/bin:/opt/homebrew/sbin:$PATH

PY=/opt/homebrew/opt/python@3.11/bin/python3.11
if [ ! -x "$PY" ]; then PY=$(command -v python3.11); fi
if [ ! -x "$PY" ]; then echo "ERROR: python3.11 not found (brew install python@3.11)"; exit 1; fi
echo "Python: $($PY --version)"

if [ ! -d venv ]; then "$PY" -m venv venv; fi
./venv/bin/pip install -q -U pip
./venv/bin/pip install -q -r requirements.txt

# libmpv for bundling
LIBMPV=""
for p in /opt/homebrew/opt/mpv/lib/libmpv.2.dylib /opt/homebrew/lib/libmpv.2.dylib /usr/local/opt/mpv/lib/libmpv.2.dylib; do
  if [ -f "$p" ]; then LIBMPV="$p"; break; fi
done
if [ -z "$LIBMPV" ]; then echo "ERROR: libmpv.2.dylib not found (brew install mpv)"; exit 1; fi
echo "libmpv: $LIBMPV"

# .icns from icon.png (macOS sips + iconutil); skip silently if it fails.
ICONARGS=""
if [ -f icon.png ]; then
  rm -rf MaidongKTV.iconset
  mkdir -p MaidongKTV.iconset
  for s in 16 32 128 256 512; do
    sips -z $s $s icon.png --out MaidongKTV.iconset/icon_${s}x${s}.png >/dev/null 2>&1 || true
  done
  sips -z 32 32 icon.png --out MaidongKTV.iconset/icon_16x16@2x.png >/dev/null 2>&1 || true
  sips -z 64 64 icon.png --out MaidongKTV.iconset/icon_32x32@2x.png >/dev/null 2>&1 || true
  sips -z 256 256 icon.png --out MaidongKTV.iconset/icon_128x128@2x.png >/dev/null 2>&1 || true
  sips -z 512 512 icon.png --out MaidongKTV.iconset/icon_256x256@2x.png >/dev/null 2>&1 || true
  sips -z 1024 1024 icon.png --out MaidongKTV.iconset/icon_512x512@2x.png >/dev/null 2>&1 || true
  sips -z 1024 1024 icon.png --out MaidongKTV.iconset/icon_512x512.png >/dev/null 2>&1 || true
  if iconutil -c icns MaidongKTV.iconset -o icon.icns 2>/dev/null; then
    ICONARGS="--icon icon.icns"
    echo "icon.icns OK"
  else
    echo "NOTE: icon.icns failed, building without app icon"
  fi
fi

ADDARGS="--add-binary $LIBMPV:."
[ -f icon.png ] && ADDARGS="$ADDARGS --add-data icon.png:."
[ -f LICENSE.txt ] && ADDARGS="$ADDARGS --add-data LICENSE.txt:."

echo "[build] PyInstaller..."
./venv/bin/python -m PyInstaller --noconfirm --windowed --onedir \
  --name "MaidongKTV-Mac-v1.2" \
  $ADDARGS $ICONARGS \
  --hidden-import mpv maidong_win.py

APP="dist/MaidongKTV-Mac-v1.2.app"

# PyInstaller 会把 brew 的 libmpv.dylib（符号链接）和 libmpv.2.dylib（实体）
# 各复制一份进 Contents/Frameworks，两个文件同时加载会报 ObjC 类重复、
# 可能随机崩溃。修法：libmpv.dylib 改成指向 libmpv.2.dylib 的符号链接
# （同一文件只加载一次），然后重新 ad-hoc 签名（改包会使原签名失效）。
echo "[fixup] dedup libmpv..."
rm -f "$APP/Contents/Frameworks/libmpv.dylib"
ln -s libmpv.2.dylib "$APP/Contents/Frameworks/libmpv.dylib"
codesign --force --deep --sign - "$APP"
codesign --verify --deep "$APP" && echo "sign OK"

# selftest 用隔离 HOME 跑（SELFTEST_HOME 由调用方预置 muse.db 副本），
# 不碰真实数据目录——旧版可能正在运行，队列/state 不能动。
if [ -n "$SELFTEST_HOME" ]; then
  echo "[selftest] $APP (HOME=$SELFTEST_HOME)"
  HOME="$SELFTEST_HOME" "$APP/Contents/MacOS/MaidongKTV-Mac-v1.2" --selftest
  echo "SELFTEST exit: $?"
else
  echo "[selftest] skipped (SELFTEST_HOME not set)"
fi
