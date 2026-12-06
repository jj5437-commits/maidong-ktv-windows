@echo off
REM MaidongKTV Windows build script. Pure ASCII + CRLF required (GBK console).
REM Run from the source folder that contains maidong_win.py and mpv-2.dll / libmpv-2.dll.
setlocal
cd /d %~dp0

echo [1/3] Installing Python dependencies...
python -m pip install -r requirements.txt
if errorlevel 1 goto :fail

echo [2/3] Building EXE with PyInstaller (onefile, runtime-tmpdir under ProgramData)...
python -m PyInstaller --noconfirm --onefile --windowed --name MaidongKTV-Win-v1.5 --runtime-tmpdir C:\ProgramData\MaidongKTVWin --add-binary mpv-2.dll;. --add-data LICENSE.txt;. --hidden-import mpv maidong_win.py
if errorlevel 1 goto :fail

echo [3/3] Running selftest...
dist\MaidongKTV-Win-v1.5.exe --selftest
echo Selftest exit code: %ERRORLEVEL%
echo Log: %LOCALAPPDATA%\MaidongKTVWin\logs\selftest.log
goto :eof

:fail
echo BUILD FAILED with error %ERRORLEVEL%
exit /b 1
