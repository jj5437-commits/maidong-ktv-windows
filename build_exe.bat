@echo off
REM MaidongKTV Windows build script. Pure ASCII + CRLF required (GBK console).
REM Run from the source folder that contains maidong_win.py and mpv-2.dll / libmpv-2.dll.
REM Optional: icon.ico / icon.png in this folder are embedded when present;
REM the build still works without them (icon files are not in the GitHub repo).
REM v1.5.3: mpv-2.dll (shinchiro mingw/UCRT build, mpv v0.42.0) does NOT need
REM the MSVC runtime, but it directly imports vulkan-1.dll, which is NOT a
REM Windows system DLL (it comes with the GPU driver / Vulkan Runtime). On a
REM clean Windows or stripped school image without it, the loader fails to
REM load mpv-2.dll and python-mpv reports "CDLL could not load it" -- this is
REM what happened on the classroom screen (2026-12-07). Verified with pefile
REM against the mpv-2.dll extracted from the v1.5.1 EXE: vulkan-1.dll is the
REM ONLY non-system direct import; all other imports are in-box system DLLs
REM or api-ms-win-crt-* (UCRT, in-box on Win10+). MSVCP140(_1).dll is also
REM bundled at the archive root as a belt-and-braces copy (PySide6 already
REM ships the same files; nothing at the root imports concrt140.dll, so it
REM is intentionally NOT bundled).
REM The extra DLLs must sit in bundled_dlls\ next to this script:
REM   vulkan-1.dll  -- from the shinchiro mpv package, or from the local
REM                    C:\Windows\System32\vulkan-1.dll installed by the
REM                    GPU driver (Khronos loader, open source, redistributable)
REM   msvcp140.dll, msvcp140_1.dll -- from the local VC++ Redistributable
REM                    install (same version PySide6 ships).
REM The build FAILS loudly if any of them is missing (never silently ships
REM without them). Never download DLLs from untrusted sources.
setlocal EnableDelayedExpansion
cd /d %~dp0

python --version >nul 2>&1
if errorlevel 1 (
  echo ERROR: Python 3.11 not found on PATH. Install Python 3.11 and
  echo        make sure python.exe is on PATH, then rebuild.
  exit /b 1
)

if not exist mpv-2.dll (
  echo ERROR: mpv-2.dll not found in %CD%. Put the shinchiro mpv-2.dll here.
  exit /b 1
)

echo [1/4] Checking extra DLLs to bundle beside mpv-2.dll...
set BUNDLE_DLLS=vulkan-1.dll msvcp140.dll msvcp140_1.dll
set DLLBINARGS=
for %%D in (%BUNDLE_DLLS%) do (
  if not exist "bundled_dlls\%%D" (
    echo ERROR: bundled_dlls\%%D is missing.
    echo        vulkan-1.dll: copy it from the shinchiro mpv package or from
    echo        C:\Windows\System32\vulkan-1.dll ^(installed by GPU driver^).
    echo        msvcp140.dll / msvcp140_1.dll: copy them from the local VC++
    echo        Redistributable install ^(same version PySide6 ships^).
    echo        Building without vulkan-1.dll would reproduce the
    echo        "mpv player init failed" error on clean Windows.
    exit /b 1
  )
  set DLLBINARGS=!DLLBINARGS! --add-binary "bundled_dlls\%%D;."
)
echo Extra DLLs OK: %BUNDLE_DLLS%

echo [2/4] Installing Python dependencies...
python -m pip install -r requirements.txt
if errorlevel 1 goto :fail

set ICONARGS=
if exist icon.ico set ICONARGS=%ICONARGS% --icon icon.ico
if exist icon.png set ICONARGS=%ICONARGS% --add-data "icon.png;."
if not exist icon.ico echo NOTE: icon.ico not found, building without EXE icon.

echo [3/4] Building EXE with PyInstaller (onefile, runtime-tmpdir under ProgramData)...
python -m PyInstaller --noconfirm --onefile --windowed --name MaidongKTV-Win-v1.5.5 --runtime-tmpdir C:\ProgramData\MaidongKTVWin --add-binary mpv-2.dll;. %DLLBINARGS% --add-data LICENSE.txt;. %ICONARGS% --hidden-import mpv maidong_win.py
if errorlevel 1 goto :fail

echo [4/4] Running selftest...
dist\MaidongKTV-Win-v1.5.5.exe --selftest
echo Selftest exit code: %ERRORLEVEL%
echo Log: %LOCALAPPDATA%\MaidongKTVWin\logs\selftest.log
goto :eof

:fail
echo BUILD FAILED with error %ERRORLEVEL%
exit /b 1
