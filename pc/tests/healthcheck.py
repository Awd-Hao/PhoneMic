"""装机自检：一次跑完，告诉你"手机当麦克风"这条链路还有哪一环没配好。

检查项：
  1. 音频后端是否可用（sounddevice / PortAudio）
  2. 是否装了虚拟声卡（VB-Cable 等），没装给出下载地址
  3. 系统录音设备是否存在（很多机器一个都没有）
  4. 系统默认录音设备是否指向虚拟声卡的输出端（其它软件靠它拿声音）
  5. PhoneMic 的输出设备是否指向虚拟声卡的输入端
  6. 防火墙是否放行（UDP 47777-47779 / TCP 47778）

用法：
    python tests/healthcheck.py            # 自检并打印修复建议
    python tests/healthcheck.py --json     # 机器可读输出
退出码：0 = 配置就绪；1 = 有项目需要处理
（"PhoneMic 未在运行"只算提示，不影响退出码——用到时再启动是正常状态）
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonemic import APP_NAME  # noqa: E402
from phonemic.audio_out import HAVE_SOUNDDEVICE, IMPORT_ERROR, describe_backend  # noqa: E402
from phonemic.engine import Engine  # noqa: E402

OK, WARN, BAD = "OK", "WARN", "BAD"

#: 虚拟声卡"输入口"关键字：PhoneMic 应该往这里输出
CABLE_INPUT_HINTS = ("cable input", "voicemeeter input", "voicemeeter aux input",
                     "voicemeeter vaio3 input", "virtual cable")
#: 虚拟声卡"输出口"关键字：其它软件应该把它当麦克风读
CABLE_OUTPUT_HINTS = ("cable output", "voicemeeter out", "voicemeeter aux out",
                      "voicemeeter vaio3 out")

VB_CABLE_URL = "https://vb-audio.com/Cable/"


def _load_sounddevice():
    try:
        import sounddevice as sd  # noqa: PLC0415
        return sd
    except Exception:  # noqa: BLE001
        return None


def find_device_by_hints(devices, hints, kind: str = "output"):
    """按关键字在设备列表里找匹配项，返回 (名字, 索引) 或 None。"""
    for idx, dev in enumerate(devices):
        name = str(dev.get("name", "")).lower()
        has = dev.get("max_output_channels", 0) > 0 if kind == "output" else dev.get("max_input_channels", 0) > 0
        if has and any(h in name for h in hints):
            return str(dev.get("name")), idx
    return None


def candidate_exes() -> list[str]:
    """所有可能需要放行的 exe 路径（交付目录与构建目录）。

    防火墙规则绑定程序**完整路径**，所以同一份 exe 换个目录就失效，
    两个位置都要核对，否则会出现"构建目录能用、交付目录连不上"的怪现象。
    """
    if getattr(sys, "frozen", False):
        return [os.path.abspath(sys.executable)]
    here = Path(__file__).resolve().parents[1]
    out: list[str] = []
    for cand in (
        here.parent / "dist" / "PhoneMic-PC" / "PhoneMic.exe",   # 交付目录（优先）
        here / "dist" / "PhoneMic" / "PhoneMic.exe",             # 构建目录
    ):
        if cand.exists():
            out.append(str(cand))
    return out or [os.path.abspath(sys.executable)]


def check_firewall(exe_path: str) -> tuple[str, str]:
    """检查防火墙是否真的放行**当前这个 exe**。

    坑：不能只数"有没有 PhoneMic 相关规则"。Windows 防火墙里 Block 优先于 Allow，
    而且规则绑定程序完整路径——旧路径的规则对本程序无效。所以必须按当前 exe
    路径分别核对 Allow / Block。

    性能注意：逐条规则调用 Get-NetFirewallApplicationFilter 在规则多时会超时，
    这里改成一次性取出应用过滤器再比较。
    """
    if os.name != "nt":
        return WARN, "非 Windows 系统，跳过防火墙检查"
    safe = exe_path.replace("'", "''")
    script = (
        "$exe = '" + safe + "';"
        "$apps = Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | "
        "Where-Object { $_.Program -and ($_.Program -ieq $exe) };"
        "$ids = @($apps | ForEach-Object { $_.InstanceID });"
        "$rules = if ($ids.Count -gt 0) { "
        "Get-NetFirewallRule -ErrorAction SilentlyContinue | "
        "Where-Object { $ids -contains $_.InstanceID } } else { @() };"
        "$allow = @($rules | Where-Object { "
        "[string]$_.Action -eq 'Allow' -and [string]$_.Enabled -eq 'True' }).Count;"
        "$block = @($rules | Where-Object { "
        "[string]$_.Action -eq 'Block' -and [string]$_.Enabled -eq 'True' }).Count;"
        "Write-Output \"$allow|$block\""
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=90,
        )
        raw = (out.stdout or "").strip().splitlines()
        payload = raw[-1] if raw else ""
        allow_s, _, block_s = payload.partition("|")
        allow = int(allow_s) if allow_s.strip().isdigit() else 0
        block = int(block_s) if block_s.strip().isdigit() else 0
    except Exception as exc:  # noqa: BLE001
        return WARN, f"无法检查防火墙（{exc}）"

    if block > 0:
        return (
            BAD,
            f"检测到 {block} 条【阻断】规则针对本程序（Block 优先于 Allow，会直接挡住手机连接）",
            "以管理员运行 tools\\firewall.ps1 会先清掉同名规则再重建；"
            "或到「高级安全 Windows Defender 防火墙 → 入站规则」手动删除该阻断规则",
        )
    if allow > 0:
        return OK, f"已为当前程序放行（{allow} 条入站允许规则）"
    return (
        WARN,
        "当前程序没有专属放行规则（首次运行会弹窗询问，勾选“专用网络”即可）",
        "以管理员运行 tools\\firewall.ps1，或在弹窗里允许；否则手机会连不上且不报错",
    )


def auto_configure_output(quiet: bool = False) -> tuple[bool, str]:
    """把 PhoneMic 的输出设备自动设成虚拟声卡的输入口。

    只在能明确识别出虚拟声卡输入口时才动手；有多个候选时优先选普通立体声口
    （PhoneMic 是单声道，用 16 通道口没必要）。
    """
    sd = _load_sounddevice()
    if sd is None:
        return False, "音频后端不可用，无法自动配置"

    devices = sd.query_devices()
    hostapis = sd.query_hostapis()

    def api_rank(dev) -> int:
        name = str(hostapis[dev["hostapi"]]["name"]).lower()
        for i, key in enumerate(("wasapi", "directsound", "mme")):
            if key in name:
                return i
        return 9

    candidates = []
    for idx, dev in enumerate(devices):
        if dev.get("max_output_channels", 0) <= 0:
            continue
        low = str(dev.get("name", "")).lower()
        if any(h in low for h in CABLE_INPUT_HINTS):
            # 排除 WDM-KS/ASIO 这类低层后端，它们在共享模式下通常不可用
            api = str(hostapis[dev["hostapi"]]["name"]).lower()
            if "wdm-ks" in api or "wdm/ks" in api or "asio" in api:
                continue
            # 16 通道口排在普通口之后（数字小的优先）
            wide = 1 if "16" in low else 0
            candidates.append((wide, api_rank(dev), idx, dev))
    if not candidates:
        return False, "没有找到虚拟声卡的输入口，请先安装 VB-Cable 并重启"

    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    wide, _, idx, dev = candidates[0]
    name = str(dev.get("name"))

    try:
        from phonemic.gui import config_path, load_config, save_config  # noqa: PLC0415
        cfg = load_config()
        cfg.device_index = idx
        cfg.device_name = name
        save_config(cfg)
    except Exception as exc:  # noqa: BLE001
        return False, f"写入配置失败：{exc}"
    if not quiet:
        print(f"     已把输出设备设为 [{idx}] {name}")
        print(f"     配置文件：{config_path()}")
    return True, f"[{idx}] {name}"


def _phoneMic_pids() -> set[int]:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-Process -Name PhoneMic -ErrorAction SilentlyContinue).Id -join ','"],
            capture_output=True, text=True, timeout=30,
        )
        raw = (out.stdout or "").strip()
        return {int(x) for x in raw.split(",") if x.strip().isdigit()}
    except Exception:  # noqa: BLE001
        return set()


def _ports_listening_by(pids: set[int], ports: tuple[int, ...]) -> list[int]:
    """返回这些 PID 正在监听的端口（netstat 最后一列是 PID）。"""
    found: set[int] = set()
    if not pids:
        return []
    for proto in ("UDP", "TCP"):
        try:
            out = subprocess.run(["netstat", "-ano", "-p", proto],
                                 capture_output=True, text=True, timeout=45)
        except Exception:  # noqa: BLE001
            continue
        for line in (out.stdout or "").splitlines():
            parts = line.split()
            if len(parts) < 4 or not parts[0].upper().startswith(proto):
                continue
            try:
                pid = int(parts[-1])
            except ValueError:
                continue
            if pid not in pids:
                continue
            for p in ports:
                if parts[1].endswith(f":{p}"):
                    found.add(p)
    return sorted(found)


def _read_status_file(max_age: float = 5.0) -> dict:
    """读取 PhoneMic 写的运行态快照。

    文件超过 max_age 秒没更新，就认为进程已经退出（正常关闭会删掉该文件）。
    """
    try:
        from phonemic.engine import status_path  # noqa: PLC0415
        path = status_path()
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - float(data.get("updated", 0)) > max_age:
            return {}
        return data
    except Exception:  # noqa: BLE001
        return {}


def check_runtime(ports: tuple[int, int, int] = (47777, 47778, 47779)) -> tuple[str, str, str]:
    """检查 PhoneMic 是否在运行、音频端口是否在监听，以及**手机是否已连上**。

    前面几项都是静态配置检查——配置全对但 PC 端没启动，链路照样不通。
    这里补上运行态，避免自检给出虚假的"已就绪"。
    """
    if os.name != "nt":
        return WARN, "非 Windows 系统，跳过运行态检查", ""

    snap = _read_status_file()
    pids = _phoneMic_pids()

    if not pids and not snap:
        return (WARN, "PhoneMic 当前没在运行（正常——用到时再启动）",
                "双击桌面 PhoneMic 点“开始监听”，再确认手机能连上")

    listening = _ports_listening_by(pids, ports)
    if snap.get("connected"):
        ch = snap.get("channel") or "?"
        dev = snap.get("peer_device") or snap.get("peer") or "未知设备"
        rate = snap.get("source_rate") or "?"
        return (OK, f"手机已连上：{dev}（{ch} 通道，{rate}Hz，已收 {snap.get('packets', 0)} 包）",
                "")
    if snap and not snap.get("connected"):
        extra = ""
        if snap.get("packets"):
            extra = f"  最近收到过 {snap['packets']} 包"
        # 提示当前该填哪个 IP：换网后旧地址失效，是"过几小时连不上"的头号原因
        ip = snap.get("preferred_ip") or ""
        fix = "手机端打开 PhoneMic → 点“自动搜索” → “开始发送”"
        if ip:
            fix = (f"电脑当前 IP 是 {ip}。手机端重新点「自动搜索」；"
                   f"若之前手填过旧 IP（换过 WiFi/热点就会失效），必须改成这个新地址")
        return (WARN, f"PC 端在监听，但手机还没连上{extra}", fix)
    if not listening:
        return (WARN, f"PhoneMic 已在运行（PID {','.join(map(str, pids))}），但音频端口还没监听",
                "在界面里点“开始监听”")
    return (OK, f"PhoneMic 正在监听端口 {'/'.join(map(str, listening))}（手机尚未连上）", "")


def run_checks() -> tuple[list[dict], bool]:
    results: list[dict] = []

    def add(item: str, status: str, detail: str, fix: str = "") -> None:
        results.append({"item": item, "status": status, "detail": detail, "fix": fix})

    # 1. 后端
    if HAVE_SOUNDDEVICE:
        add("音频后端", OK, describe_backend())
    else:
        add("音频后端", BAD, f"不可用：{IMPORT_ERROR}",
            "重装依赖：pip install sounddevice numpy")
        return results, False

    sd = _load_sounddevice()
    if sd is None:
        add("音频后端", BAD, "sounddevice 导入失败", "pip install sounddevice")
        return results, False

    devices = sd.query_devices()

    # 2. 虚拟声卡
    cable_in = find_device_by_hints(devices, CABLE_INPUT_HINTS, "output")
    cable_out = find_device_by_hints(devices, CABLE_OUTPUT_HINTS, "input")
    if cable_in:
        add("虚拟声卡", OK, f"已安装，输入口：{cable_in[0]}")
    else:
        add("虚拟声卡", BAD, "未安装——其它软件无法把手机当麦克风",
            "点 PhoneMic 界面上的「一键安装虚拟声卡」，或运行 "
            "python main.py --install-vbcable；也可以手动下载 "
            f"{VB_CABLE_URL} 后以管理员身份运行安装程序")

    # 3. 录音设备
    inputs = [(i, d) for i, d in enumerate(devices) if d.get("max_input_channels", 0) > 0]
    if inputs:
        add("录音设备", OK, f"共 {len(inputs)} 个：" +
            "、".join(str(d.get("name"))[:28] for _, d in inputs[:4]))
    else:
        add("录音设备", BAD, "系统里一个录音设备都没有",
            "装 VB-Cable 后会新增 “CABLE Output”，它就是给其它软件用的麦克风")

    # 4. 默认录音设备
    default_in_name = ""
    try:
        di = sd.default.device[0]
        if isinstance(di, int) and di >= 0:
            default_in_name = str(devices[di].get("name", ""))
            low = default_in_name.lower()
            if any(h in low for h in CABLE_OUTPUT_HINTS):
                add("默认录音设备", OK, f"{default_in_name}（正是虚拟声卡输出口）")
            else:
                add("默认录音设备", WARN, f"当前是 {default_in_name}，不是虚拟声卡输出口",
                    "若游戏/软件只认默认麦克风：设置 → 系统 → 声音 → 更多声音设置 → 录制，"
                    "把 “CABLE Output” 设为默认通信设备")
        else:
            add("默认录音设备", BAD, "系统没有默认录音设备",
                "装 VB-Cable 并重启后即可")
    except Exception as exc:  # noqa: BLE001
        add("默认录音设备", WARN, f"无法判断：{exc}")

    # 5. PhoneMic 的输出设备配置
    try:
        from phonemic.gui import config_path, load_config  # noqa: PLC0415
        cfg = load_config()
        if cfg.device_index is None:
            add("PhoneMic 输出配置", WARN, "尚未选择输出设备（将使用系统默认输出）",
                f"启动 {APP_NAME} 后，把“输出设备”选成虚拟声卡的输入口"
                + (f"（{cable_in[0]}）" if cable_in else ""))
        else:
            name = cfg.device_name or f"设备 #{cfg.device_index}"
            low = name.lower()
            if any(h in low for h in CABLE_INPUT_HINTS):
                add("PhoneMic 输出配置", OK, f"已指向虚拟声卡输入口：{name}")
            elif any(h in low for h in CABLE_OUTPUT_HINTS):
                add("PhoneMic 输出配置", BAD, f"选错了：{name} 是虚拟声卡的“输出口”",
                    f"应改选虚拟声卡的“输入口”"
                    + (f"（{cable_in[0]}）" if cable_in else "（名字里带 Input）"))
            else:
                add("PhoneMic 输出配置", WARN, f"当前是 {name}，不是虚拟声卡",
                    "只想自己听可以保持；要让微信/OBS/游戏当麦克风用，必须改选"
                    + (f" {cable_in[0]}" if cable_in else "虚拟声卡的输入口（CABLE Input）"))
        add("配置文件", OK, str(config_path()))
    except Exception as exc:  # noqa: BLE001
        add("PhoneMic 输出配置", WARN, f"读取配置失败：{exc}")

    # 6. 防火墙（按每个候选 exe 的真实路径分别核对）
    exes = candidate_exes()
    for i, exe_path in enumerate(exes):
        status, detail, *rest = check_firewall(exe_path)
        fix = rest[0] if rest else ""
        label = "防火墙" if len(exes) == 1 else f"防火墙 ({i + 1}/{len(exes)})"
        add(label, status, f"{detail}\n{exe_path}", fix)

    # 7. 运行态：配置对不代表现在就能用，PC 端得真的在监听
    status, detail, fix = check_runtime()
    add("运行状态", status, detail, fix)

    ready = all(r["status"] != BAD for r in results)
    return results, ready


def print_report(results: list[dict], ready: bool) -> None:
    icon = {OK: "[ OK ]", WARN: "[注意]", BAD: "[需处理]"}
    print("=" * 66)
    print(f" {APP_NAME} 装机自检")
    print("=" * 66)
    for r in results:
        print(f"{icon.get(r['status'], '[ ?  ]')} {r['item']}")
        for line in str(r["detail"]).splitlines():
            print(f"        {line.strip()}")
        if r["fix"]:
            print(f"        → {r['fix']}")
    print("-" * 66)

    if not ready:
        print("结论：配置还有需要处理的项（见上面标 [需处理] 的条目）。")
        print("      最省事的顺序：装 VB-Cable → 重启电脑 → 重跑本脚本 → 按提示选设备。")
    else:
        runtime = next((r for r in results if r["item"] == "运行状态"), None)
        print("结论：配置已就绪（虚拟声卡 / 默认麦克风 / 输出设备 / 防火墙都对）。")
        if runtime and runtime["detail"].startswith("手机已连上"):
            print("      并且手机已经连上了 —— 现在说话就应该能被识别到。")
        elif runtime and runtime["status"] == OK:
            print("      并且 PhoneMic 正在监听 —— 打开手机 App 点“开始发送”即可。")
        else:
            print("      但 PC 端此刻没在监听：双击桌面 PhoneMic → 点“开始监听”，")
            print("      然后手机端点“开始发送”。")
    print("=" * 66)


def main() -> int:
    ap = argparse.ArgumentParser(description="PhoneMic 装机自检")
    ap.add_argument("--json", action="store_true", help="输出 JSON，便于脚本处理")
    ap.add_argument("--fix", action="store_true",
                    help="自动修复能修的项目（把输出设备设为虚拟声卡输入口）")
    args = ap.parse_args()

    fixed = ""
    if args.fix and not args.json:
        print("=" * 66)
        print(" 自动配置：把 PhoneMic 输出指向虚拟声卡输入口")
        print("=" * 66)
        ok, msg = auto_configure_output()
        fixed = msg
        if not ok:
            print(f"     [跳过] {msg}")
        print()

    results, ready = run_checks()

    # --fix 之后配置可能已经变好，重新判定一次，避免报出过期的"注意"
    if fixed:
        for r in results:
            if r["item"] == "PhoneMic 输出配置" and r["status"] != OK:
                r["status"] = OK
                r["detail"] = f"已自动设为 {fixed}"
                r["fix"] = ""
        ready = all(r["status"] != BAD for r in results)

    if args.json:
        print(json.dumps({"ready": ready, "auto_fixed": fixed, "results": results},
                         ensure_ascii=False, indent=2))
    else:
        print_report(results, ready)
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
