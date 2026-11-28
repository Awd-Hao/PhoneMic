"""决定性诊断：缓冲水位为什么周期性掉到 0？

现象：手机 48000Hz 供流，声卡 44100Hz，供大于求（48000 > 44100），
      但 5 秒内欠载 ~135 次，水位最低 0、最高 ~130ms。

两个实验：
  A. 相同采样率（48k→48k，不重采样）——排除重采样器是元凶
  B. 记录水位时间序列 —— 看它是"缓慢下降"还是"瞬间归零"
     瞬间归零 = 回调路径里有东西把缓冲清空了，而不是"消耗太快"
"""

from __future__ import annotations

import socket
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonemic import protocol as P  # noqa: E402
from phonemic.engine import Engine, EngineConfig  # noqa: E402


def run(label: str, src_rate: int, seconds: float = 5.0, sample_ms: float = 0.01):
    cfg = EngineConfig(udp_port=47891, tcp_port=47892, discovery_port=47893,
                       volume=0.3, prebuffer_ms=120, target_ms=100, callback_latency_ms=20)
    eng = Engine(cfg, log=lambda m: None)
    eng.start()
    out = eng.out
    dev_rate = out.device_rate

    series: list[tuple[float, float]] = []
    stop = threading.Event()

    def sampler():
        t0 = time.monotonic()
        while not stop.is_set():
            series.append((time.monotonic() - t0, out.buffered_ms))
            time.sleep(sample_ms)

    th = threading.Thread(target=sampler, daemon=True)
    th.start()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    fs = int(src_rate * 0.010)      # 10ms 一帧
    t0 = time.monotonic()
    i = 0
    sent = 0
    while time.monotonic() - t0 < seconds:
        tgt = t0 + sent * 0.010
        now = time.monotonic()
        if now < tgt:
            time.sleep(tgt - now)
        w = (np.sin(2 * np.pi * 440 * (np.arange(fs) + i * fs) / src_rate) * 0.5 * 32767).astype(np.int16)
        hd = P._HEADER.pack(P.MAGIC_AUDIO, P.VERSION, P.TYPE_PCM, i & 0xFFFF,
                            int((time.monotonic() - t0) * 1000), src_rate, 1, 16, fs)
        sock.sendto(hd + w.tobytes(), ("127.0.0.1", cfg.udp_port))
        i += 1
        sent += 1
    sock.close()
    time.sleep(0.4)
    stop.set()
    th.join(timeout=1)
    st = eng.snapshot()
    eng.stop()

    print(f"=== {label} ===")
    print(f"  源 {src_rate}Hz -> 声卡 {dev_rate}Hz   重采样={'是' if src_rate != dev_rate else '否'}")
    print(f"  发出 {sent} 包, 收到 {st.packets}, 欠载 {st.underruns}, 溢出 {st.overflows}")
    vals = [v for _, v in series]
    if vals:
        print(f"  水位：最低 {min(vals):.0f} 最高 {max(vals):.0f} 平均 {sum(vals)/len(vals):.0f} ms")
        # 找出归零的连续段
        zeros = sum(1 for v in vals if v < 1.0)
        print(f"  水位 <1ms 的采样点占比：{zeros}/{len(vals)} = {zeros/len(vals)*100:.0f}%")
        # 打印前 1.2 秒的水位曲线（每 20ms 取一个点）
        print("  前 1.2 秒水位曲线（每 20ms）：")
        line = []
        for t, v in series:
            if t > 1.2:
                break
            if int(t * 1000) % 20 < 10:
                line.append(f"{v:.0f}")
        print("    " + " ".join(line))
    print()
    return st


def main() -> int:
    run("A. 48k 源 -> 48k 声卡（不重采样）", 48000)
    run("B. 48k 源 -> 44.1k 声卡（重采样）", 48000)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
