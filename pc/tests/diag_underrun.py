"""插桩诊断：为什么缓冲会被抽干（欠载）？

怀疑点：播放线程里的"何时喂声卡"判断有误——
    if self.out.buffered_ms < cfg.target_ms: self._flush_pending()
当水位高于 target 时就不喂，于是水位只能靠声卡自己消耗往下掉，
掉到 0 就成了欠载、插入静音 → 听感是连续的咔哒/断续。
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


def main() -> int:
    cfg = EngineConfig(udp_port=47881, tcp_port=47882, discovery_port=47883,
                       volume=0.3, prebuffer_ms=120, target_ms=100, callback_latency_ms=20)
    eng = Engine(cfg, log=lambda m: None)
    eng.start()
    out = eng.out
    rate_out = out.device_rate

    stats = {"flush": 0, "skip": 0, "min_buf": 1e9, "max_buf": -1e9, "samples": [],
             "feed_events": []}

    # 必须在 start() 之后才能拿到真正在用的 AudioOutput 对象
    # （start() 会新建一个，替换掉构造函数里那个——挂错对象会导致探针永远不触发）
    orig_flush = out.feed

    def traced_flush(mono):
        stats["flush"] += 1
        stats["samples"].append(int(mono.size))
        stats["feed_events"].append((round(time.monotonic() - t_start, 3),
                                     int(mono.size), round(out.buffered_ms, 1)))
        return orig_flush(mono)

    out.feed = traced_flush
    t_start = time.monotonic()

    # 记录每个帧到达时：水位、pending、是否触发 flush
    orig_loop_marker = {"n": 0}

    stop = threading.Event()

    def sampler():
        while not stop.is_set():
            b = out.buffered_ms
            stats["min_buf"] = min(stats["min_buf"], b)
            stats["max_buf"] = max(stats["max_buf"], b)
            time.sleep(0.001)

    th = threading.Thread(target=sampler, daemon=True)
    th.start()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rate, fs = 48000, 480
    t0 = time.monotonic()
    i = 0
    sent = 0
    # 记录每次发送前后的水位（从接收端看），用于对照
    while time.monotonic() - t0 < 5.0:
        tgt = t0 + sent * 0.010
        now = time.monotonic()
        if now < tgt:
            time.sleep(tgt - now)
        w = (np.sin(2 * np.pi * 440 * (np.arange(fs) + i * fs) / rate) * 0.5 * 32767).astype(np.int16)
        hd = P._HEADER.pack(P.MAGIC_AUDIO, P.VERSION, P.TYPE_PCM, i & 0xFFFF,
                            int((time.monotonic() - t0) * 1000), rate, 1, 16, fs)
        sock.sendto(hd + w.tobytes(), ("127.0.0.1", cfg.udp_port))
        i += 1
        sent += 1
    sock.close()
    time.sleep(0.5)
    stop.set()
    st = eng.snapshot()
    eng.stop()

    print(f"  声卡速率 {rate_out} Hz，手机 {rate} Hz")
    print(f"  发出 {sent} 包 -> 收到 {st.packets}，丢包 {st.lost}，补偿 {st.concealed}")
    print(f"  欠载 {st.underruns}，溢出 {st.overflows}")
    print()
    print(f"  缓冲水位：最低 {stats['min_buf']:.0f} ms  最高 {stats['max_buf']:.0f} ms")
    print(f"  feed() 被调用 {stats['flush']} 次，每次样本数：{stats['samples'][:8]}")
    print()
    print("  前 12 次喂入（时刻 s / 样本数 / 喂入前水位 ms）：")
    for ev in stats["feed_events"][:12]:
        print(f"    t={ev[0]:>6.3f}s  {ev[1]:>5} 样本  水位 {ev[2]:>6.1f} ms")
    print()
    need_per_sec = rate_out
    fed_per_sec = sum(stats["samples"]) / 5.0 if stats["samples"] else 0
    print(f"  声卡每秒需要 {need_per_sec} 样本，实际每秒喂入 {fed_per_sec:.0f} 样本")
    if fed_per_sec < need_per_sec * 0.95:
        print("  >> 命中：喂入量不足，缓冲必然被抽干 → 欠载插静音 → 听感断续")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
