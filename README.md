<div align="center">

# 🎤 麦动KTV 桌面版

**同云端曲库（71 万首）的桌面点歌播放器，Windows / macOS 双平台**

[![Release](https://img.shields.io/github/v/release/jj5437-commits/maidong-ktv-windows?label=%E6%9C%80%E6%96%B0%E7%89%88)](https://github.com/jj5437-commits/maidong-ktv-windows/releases/latest)
[![下载](https://img.shields.io/github/downloads/jj5437-commits/maidong-ktv-windows/total?label=%E4%B8%8B%E8%BD%BD%E9%87%8F)](https://github.com/jj5437-commits/maidong-ktv-windows/releases)

[⬇️ 下载 Windows 版](https://github.com/jj5437-commits/maidong-ktv-windows/releases/tag/1.5.7) · [⬇️ 下载 macOS 版](https://github.com/jj5437-commits/maidong-ktv-windows/releases/tag/Mac-1.2) · [原项目（安卓电视版）](https://github.com/ktv668899/maidong-ktv)

</div>

安卓开源版「麦动KTV」的桌面衍生版：同一套云端曲库、同一套歌曲源，
在 Windows 与 macOS 电脑上搜歌、点歌、切原唱/伴唱，和电视版体验一致。
**个人非商用，免费开源。**

## 📸 软件截图

### 主界面与播放

![麦动KTV主界面与播放](docs/screenshots/01-main-playing.svg)

### 歌手分类筛选

![麦动KTV歌手分类筛选](docs/screenshots/02-singer-categories.svg)

### 四套皮肤

![麦动KTV四套皮肤](docs/screenshots/03-skins.svg)

### 播放画面分离

![麦动KTV播放画面分离](docs/screenshots/04-detached-video.svg)

## ✨ 功能

- **71 万首云端曲库**：首次启动自动下载曲库索引，之后搜歌点歌即下即唱
- **搜歌**：歌名 / 歌手 / 拼音首字母（如 `PA`）；歌手页签可搜歌手、按歌手列歌点歌
- **原唱 / 伴唱切换**：双音轨歌曲自动切轨；单音轨按声道切换（设置里可改声道模式）
- **全屏播放**：控制条「全屏」按钮 / F11 / 双击画面切换，Esc 退出；控制条鼠标静止自动隐藏
- **续播**：已点列表与播放进度自动保存，每次打开从上次歌曲和进度继续
- **闲置自动随机播放**：没人点歌、当前也没在播时，闲置 60 秒后自动从已点过的歌曲里随机播一首（设置里可关；一点歌立刻切过去，不抢正在播的歌）
- **皮肤**：深色金 / 浅色 / 护眼绿 / 深蓝四套，设置里切换，立即生效
- **歌手分类**：歌手页签可按港台男 / 港台女 / 内地男 / 内地女 / 组合 / 外国 / 热门 / 其他·未分类筛选，热门主流按热度排在前面
- **播放画面分离**：控制条「分离画面」可把视频画面独立成悬浮窗口（可拖动、改大小），关掉即合回主窗口
- **本地曲库**：设置里填一个本地 MV 文件夹（外接硬盘也行），
  程序自动扫描入库（独立 `local.db`，不动云端曲库），「本地」页签里
  搜歌点歌、连播、续播和云端歌一样；本地文件多为单音轨，伴唱按钮
  自动置灰；无同名 `.lrc` 时歌词区显示「暂无歌词」
- **历史记录**：「历史」页签按播放时间倒序显示播过的歌（云端/本地都记），
  双击或点「点歌」直接加入已点，可一键清空
- **软件自动更新**（Windows 版）：启动时后台检查 GitHub 新版，有新版弹窗
  提示，确认后自动下载（带进度、可取消、校验完整性）并启动新版；
  设置里可关自动检查，也可手动「检查软件更新」
- **曲库下载断点续传**：首次下载曲库（约 430MB）中断后自动重试，
  关掉软件重开也会接着上次进度下，不用从头来
- **歌词同步**：同名 `.lrc` 文件放进歌曲缓存目录即可同步显示（MV 画面自带字幕）
- **深色 KTV 风界面**：仿安卓电视版布局，大字号列表，右侧歌词 + 已点列表常驻

## 🚀 使用

### Windows

1. 到 [Windows v1.5.7 发布页](https://github.com/jj5437-commits/maidong-ktv-windows/releases/tag/1.5.7) 下载 `KTV-Windows.-v1.5.7.exe`
2. 双击运行。首次启动会提示下载曲库（约 430MB，解压后约 1GB，
   存 `%LOCALAPPDATA%\MaidongKTVWin\`）
3. 搜歌 → 点歌 → 开唱

> 歌曲缓存默认在 `%LOCALAPPDATA%\MaidongKTVWin\cloud-song\`，设置里可改目录。
> 本地曲库：在「设置」里填本地 MV 文件夹路径（保存后自动扫描），
> 之后在「本地」页签点歌；文件夹内容变化后点「重新扫描」即可。
> 自测：`KTV-Windows.-v1.5.7.exe --selftest`，日志在 `%LOCALAPPDATA%\MaidongKTVWin\logs\selftest.log`

### macOS（Apple Silicon）

1. 到 [Mac v1.2 发布页](https://github.com/jj5437-commits/maidong-ktv-windows/releases/tag/Mac-1.2) 下载 `MaidongKTV-Mac-v1.2.zip`，解压后把 `MaidongKTV-Mac-v1.2.app` 拖到“应用程序”
2. 双击运行。首次启动会提示下载曲库（约 430MB，解压后约 1GB，
   存 `~/Library/Application Support/MaidongKTVWin/`）
3. 搜歌 → 点歌 → 开唱

> 歌曲缓存默认在 `~/Movies/MaidongKTV/`，设置里可改目录。
> 本地曲库：在「设置」里填本地 MV 文件夹路径，点「重新扫描」入库，
> 之后在「本地」页签点歌；文件夹内容变化后再扫一次即可（新增入库、
> 已删清掉）。

> ⚠️ 歌曲源有按出口 IP 的试用窗口风控，取址失败时程序会明确提示，稍后再试即可；
> 源站协议变更时需更新取址配置（见 `maidong_core.py` 顶部常量）。

## 📝 更新记录

**v1.5.7**：新增本地曲库（Windows 版跟进 Mac 版：设置里填本地 MV
文件夹自动扫描入库，「本地」页签搜歌点歌连播，单音轨伴唱置灰）；
新增历史记录页签（按播放时间倒序，云端/本地都记，双击点歌，可清空，
旧历史自动兼容）；新增软件自动更新（启动后台查 GitHub 新版，弹窗确认
后下载新 EXE 并启动新版，下载带进度可取消、校验大小，设置里可关）；
曲库下载支持断点续传（中断自动重试、重启软件接着下、MD5 校验不过
自动重下，失败提示改大白话）。另：歌曲源主源 2026-12-27 起把任何歌
换成 demo 文件，换同后台入口为新主源并保留后备，取址校验继续挡
公告/demo 地址。

**v1.2（macOS 版）**：与 Windows v1.5.6 同步修复「版本停用公告」
（换新源站、取址校验拒公告、启动清公告污染缓存、下载失败大白话+
自动换源重试+失败跳歌）。另：本地曲库功能首次随 Mac 版公开——
扫描本地 MV 文件夹入库（独立 `local.db`），「本地」页签点歌连播，
单音轨文件伴唱置灰。

**v1.5.6**：修复点歌播出「版本停用公告」。根因：旧歌曲源站陆续失效，
部分源把任何歌曲都换成同一段停用公告文件，取址层又不校验返回地址，
把公告当真歌下载、播放并缓存。修复：主源改电视版当前使用的新源站，
只保留一个实测仍返回真歌的旧源作后备，其余失效/封禁/发公告的旧源
全部去掉；取址结果加校验（文件名必须与歌曲编号一致、拒绝公告域名），
校验不过自动换源且不把该源当成功源；下载回来的文件若正是公告文件
（精确大小命中）直接拒绝并换源重试；启动时自动清理缓存里已被公告
污染的文件。另：下载超时自动换源站重试（最多 3 次），失败提示改
大白话（不再弹技术报错原文），当前歌最终下载不了时自动跳到下一首，
不再弹模态框打断唱歌。

**v1.5.5.1**：修复热门歌手前排脏数据。曲库里 120 位歌手的热度分是
异常满分值，其中既有邓丽君、刀郎、刘德华、伍佰等真热门，也混着
“94836部队”“一生有你”等脏名字，原排序会把这 120 行整组顶在
热门/全部歌手最前面。现改为有效热度排序：普通歌手用原热度分，
异常满分歌手改用本人非异常歌曲的热度汇总封顶；真热门仍在前排，
脏行沉底，有效热度不足的歌手也不再混进“热门歌手”分类。所有歌手
分类下都生效，搜歌和翻页速度不受影响。

**v1.5.5**：闲置自动随机播放已点歌曲（无人点歌时 60 秒后随机播一首已点过的歌，
一点歌立刻切过去）；界面加四套皮肤（深色金/浅色/护眼绿/深蓝，设置里切换）；
歌手页签加分类筛选（港台男/港台女/内地男/内地女/组合/外国/热门/其他·未分类，
按 singers 表真实的 area/type 字段分，热门按热度排前面，库里没有“网络歌手”
标签、分不出的进“其他·未分类”）；播放画面可分离成独立悬浮窗口（可拖动、
改大小，关掉即合回）。只加功能，解密 / 打包 / 大屏布局 / 搜歌提速逻辑未改。

**v1.0（macOS 版）**：macOS 版（Apple Silicon，M4 实测），独立编号从 v1.0 起
（功能与 Windows v1.5.4 对齐）。数据目录改为
`~/Library/Application Support/MaidongKTVWin`，歌曲缓存默认
`~/Movies/MaidongKTV`；mpv 用 Homebrew 的 libmpv（`brew install mpv`），
用 `build_mac.sh` 打 `.app`（onedir）。macOS 专属修复：mpv 的 Cocoa
视频输出在创建/重配置视频链时，VO 线程 `dispatch_sync` 等主线程跑
runloop，而核心线程等 VO 线程，此时主线程再调任何 mpv API 会永久死
锁——改为主线程只读属性观察者缓存，所有 mpv 调用走专用线程执行；
另修冻结包内 libmpv 符号链接重复导致的 ObjC 类重复、构建后重签名。
GUI 冒烟全过：搜歌、点歌播放、切原唱/伴唱、全屏、自动连播、关窗重开
续播（`smoke_test.py`，`SMOKE PASS`）。

**v1.5.4**：搜歌与翻页提速。根因：歌手模式搜索用 EXISTS 关联子查询逐首歌
查歌手（serpro 实测 14 秒/页），某歌手歌曲同理（5.3 秒/页），歌手列表逐行
COUNT（首屏约 1 秒、翻到 50 页 7.6 秒），且每次翻页都重算一次 COUNT（歌名
搜索约 0.2–0.3 秒、分类总数 3.6 秒）。修复：歌手搜歌改歌手驱动 IN 查询
（14 秒→20 毫秒），某歌手歌曲改 JOIN（5.3 秒→0 毫秒），歌手列表加
(hot_score, local_hot_score, name) 索引（首屏 18 毫秒、50 页 4 毫秒），总数
按关键词/分类缓存（翻页不再重算，之后 0 毫秒）；读连接加 64MB 页缓存 +
256MB mmap。索引建在 muse.db 文件本身，启动时后台建一次（约 0.2 秒），
曲库同步换新库后按版本重建；结果与改前逐行对照一致。只动查询层，播放 /
连播 / 解密 / 同步逻辑未改。

**v1.5.3**：修复 4K 大屏（300% 缩放、逻辑尺寸 1280x720）下搜索列表只显示
1 行。根因：行高 42px + 各区固定开销在 720 高窗口里把列表区挤死，与缩放
本身无关。行高 42->34、收紧各区内边距、主分隔条改为视频:列表 2:3（高窗口
初始再按 40%:60% 分）、视频最小高度 270->180、右侧标题与按钮并成一行。
300% 下 6 行、1920x1080 下 12 行。只动布局，播放/连播/解密逻辑未改。

**v1.5.2**：修复干净 Windows 上「mpv 播放器初始化失败」。根因：mpv-2.dll
（shinchiro mingw/UCRT 构建）唯一非系统直接导入是 vulkan-1.dll（显卡驱动 /
Vulkan Runtime 提供，Windows 不自带），干净系统或精简学校镜像上缺失会
导致加载失败。现随 EXE 内置 vulkan-1.dll（与 mpv-2.dll 同目录，干净
Windows 也能直接运行），另补 MSVCP140(_1).dll 到根目录作兜底；mpv 初始化
失败时弹窗改为友好提示（含官方 VC++ 运行库链接）。

**v1.5.1**：新增软件图标（金色话筒+音符，深底金色，与深色 KTV 界面同风格）；
窗口/任务栏图标同步生效。图标文件（icon.png / icon.ico）为二进制，未随源码
推送，本地构建时把 icon.ico、icon.png 放到源码目录即可自动嵌入，缺失也能构建。

**v1.5**：修复播放花屏——源站下发的是加密 TS（512 字节头 + AES-256-ECB
分段加密），安卓版下载后有解密步骤，Windows 版此前漏了解密直接播放加密
文件导致周期性花屏。现移植 TsDecryptor：下载完成后自动解密，旧缓存打开
时自动解密修复（无需重下）。v1.4「源站文件损坏」结论更正：文件本身完好。

**v1.4**：全部列表分页加「第 X 页 / 共 Y 页」（搜索另加总条数）；
播放日志加解码错误计数；保持 v1.3 软解参数（硬解回拷实测更差）。

**v1.3**：修复进度条量程错误（0–99 按 0–1000 赋值，显示与拖动都准了）；
修复歌曲不能连播（播完信号类型比对恒假）；
全屏卡顿改软解 + gpu-api=d3d11 + framedrop=vo（720 源软解 CPU 约 9%）；
界面按电视版深色 KTV 风重做。

**v1.2**：修复播放卡顿——硬解改 d3d11va 零拷贝 + framedrop=no
（三首实播歌 90 秒实测：修复前丢 17/47/34 帧，修复后 0 帧）；
播放日志指标修复；续播状态写盘改后台线程节流。

**v1.1**：去掉手机扫码遥控；窗口可缩放并记住大小位置；歌曲全屏；
分类新增歌手列表；已点列表持久化 + 续播；点歌界面改深色 KTV 风。

## 🔨 从源码构建（Windows）

需要 Python 3.11+、mpv-2.dll（shinchiro/mpv-winbuild-cmake 的
mpv-dev-x86_64 包内 libmpv-2.dll 改名），以及 `bundled_dlls\` 里的
vulkan-1.dll、msvcp140.dll、msvcp140_1.dll（见 `build_exe.bat` 顶部说明；
缺失会明确报错，不静默打包）。运行 `build_exe.bat`
（纯 ASCII + CRLF）一键装依赖、打包、自测。

> PyInstaller onefile 必须带 `--runtime-tmpdir C:\ProgramData\MaidongKTVWin`
> （中文用户名 TEMP 路径会让内嵌原生 DLL 失效，已实测）。

源码结构：

- `maidong_core.py` — 协议 / 曲库同步 / 取址 / 心跳 / 下载 / 歌手查询
- `maidong_win.py` — 界面 / 播放 / 状态持久化 / 自测
- `smoke_test.py` — GUI 冒烟测试
- `test_core.py` — 核心逻辑测试
- `build_mac.sh` — macOS 构建脚本（见下）

## 🍎 从源码构建（macOS，Apple Silicon）

需要 Homebrew：`brew install python@3.11 mpv`，然后在 Mac 本机运行
`build_mac.sh`（建 venv、装依赖、PyInstaller 打 `.app`、去重 libmpv、
重签名、自测）。产物 `dist/MaidongKTV-Mac-v1.2.app`，拷到
`/Applications` 即可从启动台打开。首次启动自动下载曲库，数据在
`~/Library/Application Support/MaidongKTVWin`。

## 🙏 致谢与许可证

- 原作者：杨家三郎（麦动开发者）
- 原项目：[GitHub](https://github.com/ktv668899/maidong-ktv) · [Gitee](https://gitee.com/weishilong/maidong-ktv)
- 许可证：见 [LICENSE.txt](LICENSE.txt)（衍生版须继续免费、开源、禁止商用，并注明原作者）
