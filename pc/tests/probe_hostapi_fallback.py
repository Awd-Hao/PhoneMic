"""验证"打开输出流的回退链"是否可行。

背景：某些时刻开流会失败（音频端点被占用、驱动状态异常等），实测报
    Unanticipated host error [PaErrorCode -9999]: 'GetNameFromCategory: usbTerminalGUID = ...'
但同样的设备在别的时刻又能开。所以 App 不该"一次失败就报错"，而应依次尝试：
    1. 该设备 + 配置的 latency
    2. 该设备 + 默认 latency
    3. 该设备 + 换 hostapi（MME / DirectSound）
    4. 系统默认输出

这里验证第 3 步到底能不能通过 sd.default.hostapi 实现。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sounddevice as sd  # noqa: E402


def open_once(device: int, hostapi: int | None, rate: int, ch: int,
              latency_ms: int | None) -> tuple[bool, str]:
    saved = sd.default.hostapi
    try:
        if hostapi is not None:
            sd.default.hostapi = hostapi
        kwargs = dict(samplerate=rate, blocksize=0, device=device, channels=ch,
                      dtype="float32", callback=lambda *a: None)
        if latency_ms is not None:
            kwargs["latency"] = latency_ms / 1000.0
        stream = sd.OutputStream(**kwargs)
        stream.start()
        time.sleep(0.2)
        lat = stream.latency
        stream.stop()
        stream.close()
        return True, f"latency={lat}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    finally:
        sd.default.hostapi = saved


def main() -> int:
    apis = sd.query_hostapis()
    devices = sd.query_devices()

    print("=== 验证：同一设备换 hostapi 是否可行 ===")
    # 取一个物理设备在多个后端下的条目：扬声器
    groups: dict[str, list[tuple[int, int]]] = {}
    for idx, d in enumerate(devices):
        if d["max_output_channels"] <= 0:
            continue
        low = str(d["name"]).lower()
        if "cable input" in low and "16" not in low:
            groups.setdefault("CABLE Input", []).append((idx, d["hostapi"]))
        elif "扬声器" in low or "speakers (hd" in low:
            groups.setdefault("扬声器", []).append((idx, d["hostapi"]))

    for label, entries in groups.items():
        print(f"\n  物理设备: {label}")
        # 用第一个条目的索引，但分别强制各个 hostapi
        primary_idx = entries[0][0]
        for idx, api_i in entries:
            api_name = str(apis[api_i]["name"])
            ok, msg = open_once(idx, None, 48000, 2, 20)
            print(f"    device={idx:>2} hostapi={api_name[:18]:<20} 原样打开: "
                  f"{'可用' if ok else '失败'}  {msg[:70]}")
            # 强制用该设备的 hostapi
            ok2, msg2 = open_once(primary_idx, api_i, 48000, 2, 20)
            print(f"             强制 device={primary_idx} + hostapi={api_name[:18]:<20} "
                  f"{'可用' if ok2 else '失败'}  {msg2[:70]}")

    print()
    print("=== 验证：不存在的设备索引会怎样（回退链最后一环必须能兜住）===")
    ok, msg = open_once(9999, None, 48000, 2, 20)
    print(f"  device=9999 -> {'可用' if ok else '失败'}  {msg[:100]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
