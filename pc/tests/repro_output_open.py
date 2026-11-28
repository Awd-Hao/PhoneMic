"""用 PhoneMic 完全相同的参数复现"点击开始监听"的报错。

PhoneMic 打开输出流的方式（phonemic/audio_out.py）：
    sd.OutputStream(samplerate=..., blocksize=0, device=..., channels=...,
                    dtype="float32", latency=<毫秒/1000>, callback=...)

而我的设备探针用的是 sd.OutputStream(device=..., callback=None)（阻塞式）——
两者走的 PortAudio 路径不同，所以探针"可用"不代表 App 能开。

用法：python tests/repro_output_open.py [设备索引...]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sounddevice as sd  # noqa: E402

from phonemic.audio_out import AudioOutput  # noqa: E402


def try_callback_stream(device: int | None, rate: int, channels: int, latency_ms: int) -> tuple[bool, str]:
    """完全照抄 App 的打开方式。"""
    try:
        stream = sd.OutputStream(
            samplerate=rate,
            blocksize=0,
            device=device,
            channels=channels,
            dtype="float32",
            latency=latency_ms / 1000.0,
            callback=lambda *a: None,
        )
        stream.start()
        time.sleep(0.3)
        lat = stream.latency
        stream.stop()
        stream.close()
        return True, f"latency={lat}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def try_audio_output(device: int | None, latency_ms: int = 20) -> tuple[bool, str]:
    """直接走 PhoneMic 的 AudioOutput 封装。"""
    out = AudioOutput(latency_ms=latency_ms)
    try:
        out.open(device, 48000)
        time.sleep(0.3)
        out.feed(np.zeros(480, dtype=np.float32))
        time.sleep(0.3)
        info = f"device_rate={out.device_rate} latency_frames={out.latency_frames}"
        out.close()
        return True, info
    except Exception as exc:  # noqa: BLE001
        try:
            out.close()
        except Exception:  # noqa: BLE001
            pass
        return False, str(exc)


def main() -> int:
    args = sys.argv[1:]
    apis = sd.query_hostapis()
    devices = sd.query_devices()

    if args:
        targets = [int(a) for a in args]
    else:
        # 默认测：默认输出、WASAPI 扬声器、WASAPI CABLE Input、MME CABLE Input
        targets = []
        for i, d in enumerate(devices):
            if d["max_output_channels"] <= 0:
                continue
            low = str(d["name"]).lower()
            if i == sd.default.device[1] or ("wasapi" in str(apis[d["hostapi"]]["name"]).lower()
                                             and ("cable" in low or "扬声器" in low)):
                targets.append(i)
        targets = sorted(set(targets))

    print("=== A. 回调式流（App 的真实方式）===")
    for idx in targets:
        d = devices[idx]
        api = str(apis[d["hostapi"]]["name"])
        rate = int(d["default_samplerate"] or 48000)
        ch = 2 if d["max_output_channels"] >= 2 else 1
        for lat in (20, 0):
            ok, msg = try_callback_stream(idx, rate, ch, lat) if lat else \
                try_callback_stream_raw(idx, rate, ch)
            print(f"  [{idx:>2}] {api[:18]:<20} {str(d['name'])[:30]:<32} "
                  f"latency={lat or '默认':>4}  {'可用' if ok else '失败'}  {msg[:90]}")

    print()
    print("=== B. 经过 AudioOutput 封装 ===")
    for idx in targets:
        d = devices[idx]
        api = str(apis[d["hostapi"]]["name"])
        ok, msg = try_audio_output(idx)
        print(f"  [{idx:>2}] {api[:18]:<20} {str(d['name'])[:30]:<32} {'可用' if ok else '失败'}  {msg[:110]}")

    print()
    print("=== C. 默认设备（device=None）===")
    ok, msg = try_audio_output(None)
    print(f"  默认输出: {'可用' if ok else '失败'}  {msg[:110]}")
    ok, msg = try_callback_stream(None, 48000, 2, 20)
    print(f"  默认输出(回调+latency): {'可用' if ok else '失败'}  {msg[:110]}")
    return 0


def try_callback_stream_raw(device: int, rate: int, channels: int) -> tuple[bool, str]:
    """不带 latency 参数的回调式流。"""
    try:
        stream = sd.OutputStream(samplerate=rate, blocksize=0, device=device,
                                 channels=channels, dtype="float32",
                                 callback=lambda *a: None)
        stream.start()
        time.sleep(0.3)
        stream.stop()
        stream.close()
        return True, "无 latency 参数"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


if __name__ == "__main__":
    raise SystemExit(main())
