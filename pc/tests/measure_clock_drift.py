"""测量声卡真实时钟速率：标称 44100Hz 的声卡实际是不是 44100？

为什么要测：手机按 48000Hz 精确发流，PC 声卡若以 44100Hz 消耗，
但声卡晶振实际略快/略慢，缓冲水位就会缓慢漂移——漂到上限就丢帧、
漂到零就欠载，两种都表现为周期性"咔哒"杂音。

做法：把 60 秒的静音写进输出流，同时用秒表测真实耗时。
stream.time 是声卡自己数出来的秒数，两者相比就是真实时钟倍率。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sounddevice as sd  # noqa: E402


def measure(device: int | None, seconds: float = 15.0) -> dict:
    info = sd.query_devices(device if device is not None else sd.default.device[1])
    rate = int(info["default_samplerate"] or 48000)
    ch = min(int(info["max_output_channels"]), 2)
    frames_written = 0
    stream_time_end = 0.0
    with sd.OutputStream(device=device, samplerate=rate, channels=ch,
                         dtype="float32", latency=0.02) as s:
        s.start()
        block = np.zeros((512, ch), dtype="float32")
        t0 = time.perf_counter()
        st0 = s.time
        while time.perf_counter() - t0 < seconds:
            s.write(block)
            frames_written += 512
        stream_time_end = s.time - st0
        wall = time.perf_counter() - t0
    return {
        "device": str(info["name"]),
        "rate": rate,
        "wall_s": wall,
        "stream_s": stream_time_end,
        "frames": frames_written,
        "ratio": stream_time_end / wall if wall else 0.0,
        "drift_ppm": ((stream_time_end / wall) - 1.0) * 1e6 if wall else 0.0,
    }


def main() -> int:
    apis = sd.query_hostapis()
    targets: list[int | None] = []
    # 候选：默认输出、CABLE Input
    try:
        targets.append(sd.default.device[1])
    except Exception:  # noqa: BLE001
        pass
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0 and "cable input" in str(d["name"]).lower() \
                and "16" not in str(d["name"]).lower() \
                and "wasapi" in str(apis[d["hostapi"]]["name"]).lower():
            targets.append(i)
    seen: set = set()
    uniq: list = []
    for t in targets:
        if t not in seen:
            seen.add(t)
            uniq.append(t)

    print(f"{'设备':<44} {'标称':>7} {'实测倍率':>10} {'漂移':>12}  结论")
    print("-" * 100)
    for dev in uniq:
        try:
            r = measure(dev, seconds=15.0)
        except Exception as exc:  # noqa: BLE001
            print(f"  [{dev}] 测量失败: {str(exc)[:60]}")
            continue
        ppm = r["drift_ppm"]
        if abs(ppm) < 200:
            verdict = "正常（漂移可忽略）"
        elif abs(ppm) < 2000:
            verdict = f"轻微漂移：约 {abs(ppm)/1e6*3600:.2f} 秒/小时"
        else:
            verdict = f"明显漂移：约 {abs(ppm)/1e6*3600:.1f} 秒/小时"
        print(f"  [{dev:>2}] {r['device'][:40]:<42} {r['rate']:>7} "
              f"{r['ratio']:>10.6f} {ppm:>+9.0f}ppm  {verdict}")

    print()
    print("说明：漂移 >200ppm 时，30 秒内缓冲就会偏 6ms 以上，")
    print("      长时间通话会出现周期性丢帧或欠载 → 听感是规律性的咔哒声。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
