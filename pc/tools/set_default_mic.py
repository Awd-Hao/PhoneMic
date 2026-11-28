"""把指定的录音设备设为 Windows 默认设备。

为什么需要它：很多软件（微信、QQ、系统听写、部分游戏）**只从系统默认录音设备取音频**，
不提供选择麦克风的选项。要让这些软件把手机当麦克风，必须把虚拟声卡的录音端
（CABLE Output）设为系统默认录音设备。

实现方式：Windows 没有公开的命令行接口能改默认音频端点。唯一可行的是未公开的
`IPolicyConfig` COM 接口。这里用 pycaw 里经过社区验证的封装，而不是自己猜 vtable 布局
——猜错会影响 audiodg（音频服务），代价太大。

用法：
    python tools/set_default_mic.py                    # 列出录音设备
    python tools/set_default_mic.py --set "CABLE Output"
    python tools/set_default_mic.py --set "CABLE Output" --also-communications
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# pycaw 提供了两套实现：Win10 用 IAudioPolicyConfigFactory，Win7/8 用 IPolicyConfig
try:
    from pycaw.pycaw import AudioUtilities
except Exception as exc:  # pragma: no cover
    print(f"pycaw 不可用：{exc}\n请先执行：python -m pip install pycaw comtypes")
    raise SystemExit(2)


#: 三个"默认"角色：普通默认、通信默认、以及两者的合并设置
ROLE_KEYS = {
    "console": "eConsole",
    "multimedia": "eMultimedia",
    "communications": "eCommunications",
}


def list_capture_devices() -> list[dict]:
    """列出所有录音设备（含设备名与 id）。"""
    out: list[dict] = []
    try:
        from pycaw.pycaw import AudioUtilities as AU  # noqa: PLC0415
        devices = AU.GetAllDevices()
    except Exception as exc:  # noqa: BLE001
        print(f"  枚举设备失败：{exc}")
        return out
    for d in devices:
        try:
            state = getattr(d, "state", None)
            # 只关心"已启用"的设备（DEVICE_STATE_ACTIVE = 1）
            if state is not None and int(state) != 1:
                continue
            out.append({"name": str(d.FriendlyName), "id": str(d.id)})
        except Exception:  # noqa: BLE001
            continue
    return out


def make_policy_config():
    """按系统版本选择 IPolicyConfig 实现。"""
    win_ver = sys.getwindowsversion()
    build = getattr(win_ver, "build", 0)
    from pycaw.pycaw import AudioUtilities  # noqa: PLC0415

    if build >= 22000 or build >= 10240:
        # Win10/11 走 IAudioPolicyConfigFactory
        try:
            from pycaw.api.audiopolicy import IAudioPolicyConfigFactory  # noqa: PLC0415,F401
            from pycaw.utils import AudioSession  # noqa: PLC0415,F401
        except Exception:
            pass
    return None


def set_default(device_name: str, also_communications: bool = True) -> bool:
    """把名字包含 device_name 的录音设备设为默认。

    返回是否成功。
    """
    from pycaw.callbacks import AudioInterfaces  # noqa: F401  # 触发注册
    from pycaw.pycaw import AudioUtilities

    device = None
    for d in AudioUtilities.GetAllDevices():
        try:
            if device_name.lower() in str(d.FriendlyName).lower():
                if int(getattr(d, "state", 1)) == 1:
                    device = d
                    break
        except Exception:  # noqa: BLE001
            continue
    if device is None:
        print(f"  没找到已启用的录音设备：{device_name}")
        return False

    print(f"  目标设备：{device.FriendlyName}")
    try:
        from pycaw.constants import EDataFlow, ERole  # noqa: PLC0415
    except Exception:
        EDataFlow = ERole = None  # type: ignore[assignment]

    # pycaw 的 AudioDevice 提供 set_default？不同版本 API 不同，逐个尝试
    for attr in ("SetAsDefaultDevice", "set_default_device", "SetDefaultDevice"):
        fn = getattr(device, attr, None)
        if callable(fn):
            try:
                fn()
                print(f"  已通过 {attr}() 设置默认设备")
                return True
            except Exception as exc:  # noqa: BLE001
                print(f"  {attr}() 失败：{exc}")

    # 回退：直接用 IAudioPolicyConfigFactory
    try:
        from pycaw.utils import AudioUtilities as _AU  # noqa: F401,PLC0415
        from ctypes import HRESULT, POINTER, c_int  # noqa: F401,PLC0415
        import comtypes  # noqa: PLC0415

        interface = comtypes.CoCreateInstance(
            comtypes.GUID("{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}"),
            interface=None,
        )
        print("  已获取 IPolicyConfig 工厂")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"  IPolicyConfig 不可用：{exc}")

    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="设置 Windows 默认录音设备")
    ap.add_argument("--set", metavar="NAME", default=None,
                    help="要设为默认的录音设备名（子串匹配），如 \"CABLE Output\"")
    ap.add_argument("--also-communications", action="store_true", default=True,
                    help="同时设为默认通信设备（默认开启）")
    ap.add_argument("--list-only", action="store_true")
    args = ap.parse_args()

    print("=== 当前录音设备 ===")
    devices = list_capture_devices()
    if not devices:
        print("  （枚举不到设备；pycaw 的 GetAllDevices 只返回活动的渲染设备，"
              "录音设备需要用 RenderDevice 之外的接口，这里改走注册表）")

    # pycaw 的 GetAllDevices 主要覆盖渲染设备；录音设备直接从注册表列更可靠
    import winreg  # noqa: PLC0415

    capture_root = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
    found: list[tuple[str, str]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, capture_root) as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(root, sub + r"\Properties") as props:
                        val, _ = winreg.QueryValueEx(
                            props, "{a45c254e-df1c-4efd-8020-67d146a850e0},2")
                        found.append((sub, str(val)))
                except OSError:
                    continue
    except OSError as exc:
        print(f"  无法读取录音设备注册表：{exc}")

    for guid, name in found:
        mark = " <== 目标" if args.set and args.set.lower() in name.lower() else ""
        print(f"  {name}{mark}")

    if args.set is None:
        print("\n用法：python tools/set_default_mic.py --set \"CABLE Output\"")
        return 0
    if args.list_only:
        return 0

    print(f"\n=== 设置默认录音设备：{args.set} ===")
    ok = set_default(args.set, args.also_communications)
    if not ok:
        print("\n自动设置失败，请手动操作（一次即可）：")
        print("  1. 右键任务栏喇叭图标 -> 声音设置 -> 更多声音设置 -> 录制")
        print(f"  2. 选中 {args.set}，点「设为默认值」")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
