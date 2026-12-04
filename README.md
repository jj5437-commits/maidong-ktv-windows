# 麦动KTV Windows版 v1.2.0

安卓开源版「麦动KTV」的 Windows 衍生版：同一套云端曲库（71 万首）、同一套歌曲源。
个人非商用，免费开源。

v1.2 变化：修复播放卡顿——硬解改 d3d11va 零拷贝 + framedrop=no（用户三首
实播歌 90 秒实测：修复前丢 17/47/34 帧，修复后 0 帧，数据见 BUILD_STATUS.md）；
播放日志 [stats] 指标修复（真实丢帧/A-V 偏差，仅播放中打点）；续播状态播放中
写盘改后台线程 10 秒节流。

v1.1 变化：去掉手机扫码遥控；窗口可缩放并记住大小位置；歌曲全屏
（全屏按钮 / F11 / 双击画面，Esc 退出，控制条鼠标静止自动隐藏）；
分类新增歌手列表（可搜歌手、按歌手选歌）；已点列表持久化，打开自动从
上次歌曲及进度续播；点歌界面改深色 KTV 风模仿安卓电视版。

- 原作者：杨家三郎（麦动开发者）
- 原项目：https://github.com/ktv668899/maidong-ktv 、 https://gitee.com/weishilong/maidong-ktv
- 许可证：见 LICENSE.txt（衍生版须继续免费、开源、禁止商用，并注明原作者）

## 使用

双击 `麦动KTV-Windows版-v1.2.exe` 即可。首次启动会提示下载曲库（约 430MB，
解压后约 1GB，存 `%LOCALAPPDATA%\MaidongKTVWin\`），之后搜歌点歌与电视版一致。

- 搜歌：歌名 / 歌手 / 拼音首字母（如 PA）；歌手页签可搜歌手、按歌手列歌点歌
- 原唱/伴唱：双音轨歌曲自动切轨；单音轨按声道切换（设置里可改声道模式）
- 全屏：控制条「全屏」按钮 / F11 / 双击画面切换，Esc 退出；全屏时控制条
  鼠标静止 3 秒自动隐藏，动一下鼠标再出现
- 续播：已点列表与播放进度存在 `%LOCALAPPDATA%\MaidongKTVWin\state.json`，
  每次打开自动恢复并从上次进度继续播
- 歌曲缓存：默认 `%LOCALAPPDATA%\MaidongKTVWin\cloud-song\`，设置里可改目录；
  同名 `.lrc` 歌词文件放缓存目录即可同步显示（无则显示「暂无歌词」，MV 画面自带字幕）
- 自测：`麦动KTV-Windows版-v1.2.exe --selftest`，日志在 `%LOCALAPPDATA%\MaidongKTVWin\logs\selftest.log`

注意：歌曲源有按出口 IP 的试用窗口风控，取址失败时程序会明确提示，稍后再试即可；
源站协议变更时需更新取址配置（见 maidong_core.py 顶部常量）。

## 从源码构建（Windows）

需要 Python 3.11+、mpv-2.dll（shinchiro/mpv-winbuild-cmake 的 mpv-dev-x86_64 包内
libmpv-2.dll 改名）。运行 `build_exe.bat`（纯 ASCII + CRLF）一键装依赖、打包、自测。
PyInstaller onefile 必须带 `--runtime-tmpdir C:\ProgramData\MaidongKTVWin`
（中文用户名 TEMP 路径会让内嵌原生 DLL 失效，已实测）。

源码：maidong_core.py（协议/曲库/取址/心跳/下载/歌手查询）、
maidong_win.py（界面/播放/状态持久化/自测）、smoke_test.py（GUI 冒烟）。
