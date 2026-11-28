<div align="center">

<img src="docs/icon.png" width="110" alt="PhoneMic icon">

<h1>PhoneMic</h1>

<p><b>把安卓手机变成 Windows 的无线麦克风</b></p>

<p>局域网直连 · 低延迟 · 协议公开 · 一键安装虚拟声卡</p>

<p>
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Android-1565C0">
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%2B-3776AB">
  <img alt="Android" src="https://img.shields.io/badge/Android-7.0%2B%20(API%2024)-3DDC84">
  <img alt="Version" src="https://img.shields.io/badge/version-1.1.0-blue">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-green"></a>
</p>

</div>

---

## 这是什么

**PhoneMic** 把安卓手机麦克风采集到的声音，经局域网实时送到电脑，再由电脑播放到任意音频设备。
选一个虚拟声卡（VB-Cable）作为输出，微信、QQ、OBS、腾讯会议、剪映、语音识别软件就能**把手机当成麦克风**。

它类似 SoundWire，但完全开源、协议公开、可自行编译，也没有账号和云端。

```
┌──────────────┐    UDP 47777 / TCP 47778    ┌───────────────┐         ┌──────────────────┐
│   Android    │ ──────────────────────────▶ │  PhoneMic PC  │ ──────▶ │   CABLE Input    │
│  AudioRecord │   10 ms / 帧 · S16LE 单声道  │ 抖动缓冲 + 播放 │         │ (VB-Audio Cable) │
└──────────────┘                             └───────────────┘         └────────┬─────────┘
                                                                                │
                                                                   ┌────────────▼─────────────┐
                                                                   │ 微信 / OBS / 会议 / 语音识别 │
                                                                   │ 麦克风选「CABLE Output」    │
                                                                   └──────────────────────────┘
```

## 特性

- 🎙 **真·无线麦克风** —— 手机放哪都行，不用买无线麦，不用 root。
- ⚡ **低延迟** —— 10 ms 定长帧 + UDP 主通道，低延迟档实测端到端约 **60–80 ms**。
- 🔌 **一键装虚拟声卡** —— 电脑端检测不到虚拟声卡时，界面直接提供「一键安装」：
  自动下载官方 VB-Cable → 校验数字签名 → 静默安装 → 自动选中 `CABLE Input`。
- 🧠 **抗抖动 / 抗丢包** —— 抖动缓冲、序号重排、迟到包丢弃、丢包隐藏（PLC）。
- 📱 **息屏继续发送** —— 前台服务 + Wi-Fi Lock + 唤醒锁，锁屏不断流。
- 🔁 **断线自动重连** —— 指数退避（0.5s → 1 → 2 → 4s，最多 5 次）。
- 🎚 **设备列表去重** —— 同一块声卡被 MME / DirectSound / WASAPI / WDM-KS 各列一遍时只保留最合适的一条。
- 🛡 **纯局域网** —— 不上传云端、无账号、无遥测；装虚拟声卡之外不访问外网。

> **v1.1.0 变更**：手机端**移除了自动搜索**，改为手动填 IP；电脑端新增**一键安装虚拟声卡**。
> 原因见 [为什么没有自动搜索了](#为什么没有自动搜索了)。PC 端仍保留发现端口，兼容旧版 APK。

## 界面预览

检测不到虚拟声卡时，界面会直接把安装入口摆出来，不用再自己去官网找驱动：

![未检测到虚拟声卡时的一键安装入口](docs/screenshot-vbcable.png)

## 快速开始

### 1. 电脑端

**方式 A：直接运行（推荐）**

1. 在 **Releases** 页面下载构建好的 `PhoneMic-PC.zip`（还没发布的话，按下方「从源码构建」自行打包），解压后运行 `PhoneMic.exe`。
2. 首次启动会弹 **UAC**：程序以管理员身份运行，这样「一键安装虚拟声卡」时不需要再额外确认，
   也避免个别系统策略拦住入站监听。防火墙规则可用 `tools\firewall.ps1` 单独放行。
3. 点 **开始监听**，记下界面顶部显示的 **「手机要连的 IP」**。
4. 如果提示「未检测到虚拟声卡」，点 **一键安装虚拟声卡** 即可，无需手动找安装包。

**方式 B：从源码运行**

```powershell
cd pc
python -m venv ..\.venv
..\.venv\Scripts\python.exe -m pip install sounddevice numpy
..\.venv\Scripts\python.exe main.py
```

命令行也可以：

```powershell
# 查看所有输出设备（含虚拟声卡）
python main.py --list-devices

# 检测并一键安装虚拟声卡
python main.py --install-vbcable

# 无界面接收（适合开机自启 / 当服务）
python main.py --headless
```

### 2. 手机端

1. 安装 `PhoneMic.apk`（首次需允许「安装未知来源应用」）。
2. 确保手机和电脑在**同一个 Wi-Fi**（手机热点也可以，电脑连热点）。
3. 在 App 里填电脑 IP（PC 界面顶部会显示），端口默认即可。
4. 点 **开始发送**，电脑端状态变成「● 已连接」就通了。

### 3. 让其它软件把手机当麦克风

1. 电脑端输出设备选 **`CABLE Input (VB-Audio Virtual Cable)`**（一键安装成功后会自动选中）。
2. 在微信 / OBS / 会议软件里，把**麦克风**选成 **`CABLE Output (VB-Audio Virtual Cable)`**。
3. 部分游戏只认「默认通信设备」：到 *设置 → 系统 → 声音 → 更多声音设置 → 录制*，
   把 `CABLE Output` 设为**默认通信设备**。

> 只想自己听（不放给别的软件）？输出设备直接选扬声器 / 耳机即可。

## 延迟档位

界面上「延迟档位」三选一，改完下次开始监听生效。电平区会实时显示**估算延迟**。

| 档位 | 预缓冲 | 目标水位 | 声卡回调缓冲 | 实测端到端 | 适合 |
|---|---|---|---|---|---|
| **低延迟** | 50 ms | 40 ms | 12 ms | **约 60–80 ms** | 游戏开麦、实时对话 |
| **均衡**（默认） | 120 ms | 100 ms | 20 ms | 约 140–160 ms | 日常、语音消息 |
| **稳定** | 250 ms | 200 ms | 30 ms | 约 280–300 ms | 语音转文字、网络差 |

两个容易踩的坑，本版本已处理：

- **不要重复叠加缓冲。** 抖动缓冲负责吸收网络抖动，PortAudio 回调缓冲只吸收回调调度抖动。
  早期版本把两者设成同一个值，等于凭空多出 100 ms；现在两者解耦（回调缓冲 12–30 ms）。
- **预缓冲只在起始和断流后生效。** 稳定播放后实际延迟 ≈ 抖动缓冲水位 + 回调缓冲，
  而不是「预缓冲 + 水位」相加。

## 为什么没有自动搜索了

旧版手机端会向局域网广播 `HELLO`，再逐个探测 254 个地址来「自动找电脑」。实测这条路**经常不靠谱**：

- 很多路由器 / 手机热点直接拦截广播；
- 不持有 `MulticastLock` 时 Android 会过滤广播包；
- 开了移动数据后，广播可能从蜂窝网络发出；
- 公司 / 学校 Wi-Fi 常开 **AP 隔离**，扫再久也扫不到。

更麻烦的是：搜索失败时用户看到的是「搜不到」，而不是「IP 填错了」，反而增加了排查成本。
v1.1.0 起手机端**只保留手动填 IP**：

- 少一个网络权限（`CHANGE_WIFI_MULTICAST_STATE` 已移除），更省电；
- 不会在后台偷偷广播，行为可预期；
- PC 界面会**实时刷新本机 IP**，换 Wi-Fi 后照着新地址填就行。

PC 端的 47779 发现端口仍然保留，仅用于兼容旧版 APK 的自动发现；新版的心跳走音频端口。

## 项目结构

```
PhoneMic/
├─ pc/                          PC 端（Python + Tkinter）
│  ├─ main.py                   入口：界面 / --headless / --install-vbcable
│  ├─ phonemic/
│  │  ├─ protocol.py            协议编解码（与安卓端一致）
│  │  ├─ net_rx.py              UDP/TCP 接收线程 + 设备发现应答
│  │  ├─ audio_out.py           音频输出、重采样、设备去重
│  │  ├─ engine.py              引擎：抖动缓冲、播放线程、统计
│  │  ├─ vbcable.py             虚拟声卡检测 + 一键安装（下载/签名校验/静默安装）
│  │  └─ gui.py                 界面
│  ├─ tests/                    自测、体检、环回验证
│  ├─ build_exe.spec            PyInstaller 配置
│  └─ build_exe.ps1             一键打包 exe
├─ android/                     安卓端（Java + Gradle）
│  ├─ app/src/main/java/com/phonemic/app/
│  │  ├─ ControlProtocol.java   协议编解码
│  │  ├─ AudioCapture.java      AudioRecord 采集（10 ms 定长帧）
│  │  ├─ UdpAudioSender.java    UDP 发送
│  │  ├─ TcpAudioSender.java    TCP 发送
│  │  ├─ MicService.java        前台服务（息屏继续发）+ 心跳 + 重连
│  │  ├─ MainActivity.java      主界面（手动填 IP）
│  │  └─ PermissionsActivity.java 启动页（申请权限）
│  ├─ app/src/test/             Robolectric 启动测试（防闪退）
│  ├─ build_apk.ps1             一键打包 APK
│  └─ tools/                    工具链安装脚本
├─ docs/
│  ├─ PROTOCOL.md               协议规范
│  ├─ icon.png                  README 图标
│  └─ screenshot-vbcable.png    一键安装虚拟声卡界面截图
├─ tools/
│  ├─ install_vbcable.ps1       PowerShell 版虚拟声卡安装脚本
│  ├─ firewall.ps1              防火墙规则（放行 47777-47779）
│  ├─ make_icons.py             图标生成脚本（Pillow，含自适应图标）
│  └─ install_android_toolchain.ps1
├─ dist/                        本地构建产物（未入库：PhoneMic-PC / PhoneMic.apk）
├─ LICENSE                      MIT 许可证
└─ README.md
```

## 从源码构建

```powershell
# PC 端 exe（产物 pc\dist\PhoneMic\PhoneMic.exe）
cd pc
powershell -ExecutionPolicy Bypass -File build_exe.ps1

# 安卓 APK（产物 dist\PhoneMic.apk；首次会自动下载 JDK17 + SDK + Gradle）
cd ..\android
powershell -ExecutionPolicy Bypass -File build_apk.ps1
```

依赖：

- PC：Python 3.10+、`sounddevice`、`numpy`（打包需要 `pyinstaller`）。
- Android：JDK 17、Android SDK 34、Gradle 8.7（脚本会自动准备）。

> **改完 Python 源码记得重新打包。** `dist\PhoneMic-PC` 是 `pc\dist\PhoneMic` 的副本，
> 两次构建之间源码的改动不会自动反映到 exe 里。

## 测试

| 命令 | 覆盖范围 |
|---|---|
| `python pc\tests\selftest.py --audio --tcp` | 协议编解码、重采样、UDP/TCP 端到端、丢包统计 |
| `python pc\tests\test_dedupe.py` | 设备列表去重规则（含 MME 截断、跨设备误合并回归） |
| `python pc\tests\test_status.py` | 运行态快照与退出清理 |
| `python pc\tests\healthcheck.py --fix` | 装机自检（虚拟声卡 / 录音设备 / 防火墙 / 运行状态）并自动配置 |
| `python pc\tests\verify_cable_loop.py --self-run` | 虚拟声卡真实环回：从 `CABLE Output` 录到 440 Hz 才算通 |
| `cd android; gradle testReleaseUnitTest` | 安卓端 Robolectric 启动测试（主题 / 布局 / 服务） |

**不用手机也能自测**：

```powershell
cd pc
..\.venv\Scripts\python.exe tests\selftest.py --audio
```

它会模拟一台「手机」：按协议打包 440 Hz 正弦波发 UDP 到本机，PC 引擎接收、抖动缓冲、播放到声卡。
输出应全部为 `[PASS]`，并能听到 3 秒提示音。

## 装机自检

装完虚拟声卡、或者连不上电脑时，先跑自检：

```powershell
python pc\tests\healthcheck.py --fix
```

会逐项检查：音频后端、虚拟声卡是否安装、系统录音设备、默认录音设备是否指向虚拟声卡输出口、
PhoneMic 的输出设备是否指向虚拟声卡输入口、防火墙是否放行、PC 端是否在监听 / 手机是否已连上。

## 协议

见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。要点：

- 18 字节定长包头：magic `PMIC` + 版本 + 类型 + seq + 时间戳 + 采样率 + 声道 + 位深 + 样本数；
- 默认 10 ms 一帧、单声道 16 bit，48 kHz 时每包 978 字节；
- UDP 低延迟为主通道，TCP 为弱网备用通道；
- 手机每 2 s 发一次 `HELLO` 心跳，PC 回 `HELLO_ACK`。

| 端口 | 协议 | 用途 |
|---|---|---|
| 47777 | UDP | 音频流（主通道） |
| 47778 | TCP | 音频流（弱网） |
| 47779 | UDP | 设备发现（仅兼容旧版 APK 的自动搜索） |

## 常见问题

**搜不到电脑 / 连不上**

1. 手机和电脑必须在**同一个 Wi-Fi**（手机别开流量，电脑别连到别的网段）。
2. 电脑上 PhoneMic 必须已经在**监听中**。
3. 按 PC 界面显示的 **「手机要连的 IP」** 填，不要用旧地址。
4. 以**管理员**运行 `tools\firewall.ps1`，或在 Windows 弹窗里允许「专用网络」。
5. 路由器开了 **AP 隔离 / 客户端隔离** 会导致互相不可见，需在路由器里关掉；
   公司 / 学校 Wi-Fi 常禁止互访，建议用手机热点。

**有声音但卡顿 / 爆音**

- 往上调延迟档位：**低延迟 → 均衡 → 稳定**，这是最有效的一招。
- 换 5 GHz Wi-Fi 或离路由器近一点。
- 传输方式改用 **TCP**（牺牲一点延迟换不丢包）。

**有回声 / 电流声**

- 手机端「采集来源」换一个：`语音通话` 通常带硬件回声消除；`未处理` 最干净但部分机型不支持。
- 手机别放得离扬声器太近；游戏开麦**必须戴耳机**，否则会形成物理回声回路。

**手机息屏后断了**

- PhoneMic 已用前台服务 + 唤醒锁，但部分国产 ROM 仍会杀后台：
  到 *手机设置 → 应用 → PhoneMic → 电池* 选 **无限制 / 允许后台活动**，并允许**自启动**。

**电脑上没有 `CABLE Input`**

- 点界面上的 **一键安装虚拟声卡**（推荐），或运行 `python main.py --install-vbcable`。
- 手动安装也行：下载 [VB-Audio Virtual Cable](https://vb-audio.com/Cable/)，装完重启电脑。
- 装好后 `python main.py --list-devices` 应能看到 `CABLE Input`。

**为什么设备列表里同一块声卡只出现一次？**

- 默认按 WASAPI → WDM-KS → DirectSound → MME 的优先级合并重复项。
- 某个设备在 WASAPI 下不出声时，勾选「显示全部设备」换一个驱动试试。

## 权限与隐私

- **纯局域网**：音频只在手机和电脑之间传输，不经过任何服务器。
- 电脑端以管理员身份运行：便于安装虚拟声卡驱动、避免个别系统策略拦住入站监听；
  防火墙规则需运行 `tools\firewall.ps1` 或在 Windows 弹窗中允许（程序不会偷偷改防火墙）。
- 一键安装虚拟声卡时，唯一的外网访问是下载官方 VB-Cable 安装包
  （`download.vb-audio.com`），下载后会校验 Authenticode 数字签名，校验失败即中止。
- 安卓端权限：麦克风、网络、Wi-Fi 状态、前台服务、通知、唤醒锁。没有定位、没有存储权限。

## 第三方组件

| 组件 | 用途 | 许可 |
|---|---|---|
| [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) | Windows 虚拟声卡（需单独安装） | 官方免费软件 |
| [sounddevice](https://python-sounddevice.readthedocs.io/) / PortAudio | PC 音频输出 | MIT |
| [NumPy](https://numpy.org/) | 音频缓冲与重采样 | BSD-3-Clause |

## 许可

本项目以 [MIT License](LICENSE) 开源，欢迎 issue / PR。
VB-Cable 是 VB-Audio 的第三方免费软件，不包含在本仓库中，使用需遵守其自身许可。

---

<div align="center">

<p>如果 PhoneMic 帮到了你，点个 ⭐ Star 就是最大的支持。</p>

</div>
