"""直接给声卡回调插桩：欠载到底发生在什么水位下？

之前的发现：
  A. 48k 源 -> 声卡（不重采样）：水位同样稳定在 ~100ms，欠载 0
  B. 48k 源 -> 声卡（重采样）  ：水位同样稳定在 ~100ms，欠载 104
两种情况水位都不是 0，所以"欠载"这个计数在 B 情况下含义不明。
这里记录每次 callback 看到的水位，尤其是记欠载那几次的真实水位。
"""

from __future__ import annotations

import socket
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonemic import protocol as P  # noqa: E402
from phonemic.engine import Engine, EngineConfig  # noqa: E402


def run(label: str, seconds: float = 4.0):
    cfg = EngineConfig(udp_port=47901, tcp_port=47902, discovery_port=47903,
                       volume=0.3, prebuffer_ms=120, target_ms=100, callback_latency_ms=20)
    eng = Engine(cfg, log=lambda m: None)
    eng.start()
    out = eng.out
    dev_rate = out.device_rate

    events = {"cb": 0, "silent": 0, "avail_at_silent": [], "frames": 0}
    orig_cb = out._callback

    def traced_cb(outdata, frames, time_info, status):
        events["cb"] += 1
        events["frames"] = frames
        with out._lock:
            avail = out._buf.size
        if avail == 0:
            events["silent"] += 1
            events["avail_at_silent"].append((events["cb"], avail))
        elif avail < frames:
            events["avail_at_silent"].append((events["cb"], avail))
        return orig_cb(outdata, frames, time_info, status)

    out._callback = traced_cb

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    src_rate = 48000
    fs = 480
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
    st = eng.snapshot()
    out._callback = orig_cb
    eng.stop()

    print(f"=== {label} ===")
    print(f"  源 {src_rate}Hz -> 声卡 {dev_rate}Hz  重采样={out._resampler.enabled}")
    print(f"  引擎上报欠载 {st.underruns} 次；回调实际被调用 {events['cb']} 次")
    print(f"  回调里缓冲为空 {events['silent']} 次；每回调 frames={events['frames']}")
    print(f"  缓冲 <frames 的事件（回调序号, 可用样本）：{events['avail_at_silent'][:10]}")
    print(f"  溢出 {st.overflows}")
    print()
    return st


def main() -> int:
    run("48k 源 -> 44.1k 声卡")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
