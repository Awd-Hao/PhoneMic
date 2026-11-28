"""找出这台机器上哪些「输出设备 × 后端」组合能真正打开音频流。

为什么需要它：实测某些组合会报
    Unanticipated host error [PaErrorCode -9999]:
    'GetNameFromCategory: usbTerminalGUID = 9324' [Windows WDM-KS error -9999]
即使选的是 WASAPI 设备也会报 WDM-KS 的错。只"能枚举到"不等于"能打开"，
所以 PhoneMic 必须知道可用的组合，并在失败时自动退到能用的那个。

用法：python tests/probe_output_backends.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sounddevice as sd  # noqa: E402


def try_open(device: int, rate: int, channels: int) -> tuple[bool, str]:
    """试着真开一次输出流并写一点数据。"""
    try:
        with sd.OutputStream(device=device, samplerate=rate, channels=channels,
                             dtype="float32") as stream:
            stream.start()
            stream.write(np.zeros((int(rate * 0.2), channels), dtype="float32"))
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def main() -> int:
    apis = sd.query_hostapis()
    devices = sd.query_devices()

    print("=== 输出设备 × 后端 实际开流测试 ===")
    print(f"{'idx':>4} {'后端':<22} {'设备名':<40} {'结果'}")
    print("-" * 100)

    ok_combos: list[tuple[int, str]] = []
    for idx, dev in enumerate(devices):
        if dev["max_output_channels"] <= 0:
            continue
        api = str(apis[dev["hostapi"]]["name"])
        rate = int(dev["default_samplerate"] or 48000)
        ch = min(int(dev["max_output_channels"]), 2)
        name = str(dev["name"])[:38]
        ok, err = try_open(idx, rate, ch)
        mark = "可用" if ok else "失败"
        print(f"{idx:>4} {api[:20]:<22} {name:<40} {mark}")
        if ok:
            ok_combos.append((idx, f"{name} ({api})"))
        else:
            print(f"      └─ {err[:150]}")

    print()
    print("=== 结论 ===")
    if ok_combos:
        print(f"可用的输出设备（{len(ok_combos)} 个）：")
        for idx, label in ok_combos:
            print(f"  [{idx}] {label}")
    else:
        print("没有任何输出设备能开流！")
    return 0 if ok_combos else 1


if __name__ == "__main__":
    raise SystemExit(main())
