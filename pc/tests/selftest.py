"""自测：不接手机也能验证协议、抖动缓冲、重采样和整条播放链路。

模拟一个"手机"：生成 440 Hz 正弦波，按协议打包成 UDP 帧发到本机，
再由 PC 引擎接收 → 抖动缓冲 → 输出设备播放。

用法：
    python tests/selftest.py                     # 只测协议与重采样（不碰声卡）
    python tests/selftest.py --audio             # 真实收发 + 声卡播放（会听到声音）
    python tests/selftest.py --audio --tcp       # 额外验证 TCP 通道
    python tests/selftest.py --send-to 192.168.1.3   # 只当"手机"，把音频推给另一台机器/已打包的 exe
"""

from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonemic import protocol as P  # noqa: E402
from phonemic.audio_out import Resampler  # noqa: E402
from phonemic.engine import Engine, EngineConfig  # noqa: E402

PASS, FAIL = "  [PASS]", "  [FAIL]"
_failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global _failures
    print(f"{PASS if ok else FAIL} {name}" + (f"  — {detail}" if detail else ""))
    if not ok:
        _failures += 1


def test_protocol() -> None:
    print("\n== 1. 协议编解码 ==")
    samples = 480
    pcm = np.arange(samples, dtype=np.int16).tobytes()
    head = P._HEADER.pack(P.MAGIC_AUDIO, P.VERSION, P.TYPE_PCM, 1234, 99999, 48000, 1, 16, samples)
    packet = head + pcm
    check("包头长度为 18 字节", len(head) == P.HEADER_SIZE, f"{len(head)}")

    parsed = P.parse_packet(packet)
    check("能解析出包头", parsed is not None)
    if parsed:
        h, payload = parsed
        check("seq 正确", h.seq == 1234, str(h.seq))
        check("sample_rate 正确", h.sample_rate == 48000, str(h.sample_rate))
        check("samples 正确", h.samples == samples, str(h.samples))
        check("payload 长度 = samples*2", h.payload_bytes == samples * 2, str(h.payload_bytes))
        check("payload 内容一致", payload == pcm)
        check("帧时长约 10ms", abs(h.duration_ms - 10.0) < 0.01, f"{h.duration_ms:.3f}ms")

    check("magic 错误被拒绝", P.parse_packet(b"XXXX" + packet[4:]) is None)
    check("短包被拒绝", P.parse_packet(packet[:10]) is None)

    ctl = P.ControlPacket(P.TYPE_HELLO, data={"device": "测试机", "sample_rate": 48000})
    raw = ctl.to_bytes()
    back = P.parse_control(raw)
    check("控制包可往返", back is not None and back.type == P.TYPE_HELLO)
    if back:
        check("控制包中文设备名可往返", back.data.get("device") == "测试机", repr(back.data.get("device")))
    check("音频包不会被误判成控制包", P.parse_control(packet) is None)

    # TCP 帧
    frame = P.pack_tcp_frame(pcm)
    check("TCP 帧头 8 字节 + 载荷", P.parse_tcp_header(frame) == len(pcm), str(P.parse_tcp_header(frame)))
    check("TCP 帧 magic 错误被拒绝", P.parse_tcp_header(b"XXXX" + frame[4:]) is None)

    # 序号统计
    lc = P.LossCounter()
    for s in (1, 2, 3, 4, 5):
        lc.update(s)
    check("连续包无丢包", lc.lost == 0, f"lost={lc.lost}")
    lc.update(8)
    check("跳号记为丢包", lc.lost == 2, f"lost={lc.lost}")
    lc.update(2)
    check("倒退序号记为迟到", lc.late == 1, f"late={lc.late}")
    check("丢包率可计算", 0 < lc.loss_rate < 1, f"{lc.loss_rate:.3f}")

    seq_dist = P.seq_distance(0, 65535)
    check("序号回绕处理正确", seq_dist == 1, str(seq_dist))


def test_resampler() -> None:
    print("\n== 2. 重采样 ==")
    rate_in, rate_out = 48000, 44100
    rs = Resampler(rate_in, rate_out)
    t = np.arange(4800) / rate_in
    sine = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    out = []
    for i in range(0, sine.size, 480):
        out.append(rs.process(sine[i : i + 480]))
    y = np.concatenate([o for o in out if o.size])
    expect = sine.size * rate_out / rate_in
    check("输出样本数接近理论值", abs(y.size - expect) < rate_out * 0.02, f"{y.size} vs {expect:.0f}")
    # 频率正确性：过零率换算
    zero_cross = np.sum(np.diff(np.signbit(y)) != 0) / 2
    freq = zero_cross / (y.size / rate_out)
    check("重采样后频率仍为 440Hz", abs(freq - 440) < 25, f"{freq:.1f} Hz")

    # 长跑一致性：反复喂同一块，累计输出不应漂移（否则延迟会持续累积）
    rs2 = Resampler(48000, 44100)
    total = 0
    for i in range(600):  # 6 秒
        x = np.sin(2 * np.pi * 440 * (np.arange(480) + i * 480) / 48000).astype(np.float32)
        total += rs2.process(x).size
    want = 600 * 480 * 44100 / 48000
    check("6 秒长跑无采样数漂移", abs(total - want) < 10, f"{total} vs {want:.0f}（偏差 {total - want:+.0f}）")


def _sine(samples: int, phase: int, rate: int) -> bytes:
    tt = (np.arange(samples) + phase) / rate
    return (np.sin(2 * np.pi * 440 * tt) * 0.6 * 32767).astype(np.int16).tobytes()


def test_loopback(seconds: float = 3.0, external_host: str | None = None,
                  ports: tuple[int, int, int] = (47777, 47778, 47779),
                  use_tcp: bool = False) -> None:
    udp_port, tcp_port, disco_port = ports
    engine = None
    logs: list[str] = []
    if external_host:
        print(f"\n== 3. 端到端（把模拟手机音频推给外部目标 {external_host}:{udp_port}，{seconds:.0f}s）==")
        check("不启动本机引擎（目标是外部程序）", True)
    else:
        print(f"\n== 3. 端到端（模拟手机发 UDP，PC 接收并播放 {seconds:.0f}s）==")
        cfg = EngineConfig(
            udp_port=udp_port,
            tcp_port=tcp_port,
            discovery_port=disco_port,
            volume=0.25,
            prebuffer_ms=60,
            target_ms=50,
        )
        engine = Engine(cfg, log=logs.append)
        try:
            engine.start()
        except Exception as exc:  # noqa: BLE001
            check("引擎启动", False, str(exc))
            return
        check("引擎已启动", engine.running)
        st = engine.snapshot()
        check("引擎无错误", not st.errors, "; ".join(st.errors))

    target = external_host or "127.0.0.1"
    rate = 48000
    frame_samples = 480
    # --- 先测握手 ---
    hello = P.ControlPacket(
        P.TYPE_HELLO,
        timestamp=int(time.monotonic() * 1000),
        data={"device": "自测模拟机", "sample_rate": rate, "frame_ms": 10, "channel": "udp"},
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(2.0)
    got_ack = False
    try:
        sock.sendto(hello.to_bytes(), (target, udp_port))
        data, _ = sock.recvfrom(4096)
        ack = P.parse_control(data)
        got_ack = ack is not None and ack.type == P.TYPE_HELLO_ACK
        if got_ack and ack:
            check("HELLO_ACK 里带 UDP 端口", ack.data.get("audio_port") == udp_port, str(ack.data.get("audio_port")))
            check("HELLO_ACK 里带 TCP 端口", ack.data.get("tcp_port") == tcp_port, str(ack.data.get("tcp_port")))
            check("HELLO_ACK 带电脑名", bool(ack.data.get("server")), str(ack.data.get("server")))
    except socket.timeout:
        pass
    check("收到 PC 的 HELLO_ACK", got_ack)
    if not got_ack:
        if engine:
            engine.stop()
        sock.close()
        return

    if engine is not None:
        time.sleep(0.3)
        st = engine.snapshot()
        check("PC 识别到手机设备名", st.peer_device == "自测模拟机", st.peer_device or "(空)")

    # --- 推 UDP 音频流 ---
    # 注意：为了跑得快，这里的发送节奏是"尽力而为"，在 localhost 上会明显快于实时，
    # 所以缓冲水位会顶到 400ms 上限并触发丢最旧帧（这正是设计里的降级行为）。
    # 真正的实时节奏下水位稳定在 50~80ms —— 见 README「技术说明」。
    seq = 0
    sent = 0
    t0 = time.monotonic()
    phase = 0
    while time.monotonic() - t0 < seconds:
        tgt = t0 + sent * 0.010
        now = time.monotonic()
        if now < tgt - 0.001:
            time.sleep(min(0.002, tgt - now))
        hd = P._HEADER.pack(
            P.MAGIC_AUDIO, P.VERSION, P.TYPE_PCM, seq & 0xFFFF,
            int((time.monotonic() - t0) * 1000), rate, 1, 16, frame_samples,
        )
        sock.sendto(hd + _sine(frame_samples, phase, rate), (target, udp_port))
        seq += 1
        sent += 1
        phase += frame_samples
        if seq % 100 == 0:  # 故意丢 1% 的包，验证容错
            seq += 1
    try:
        sock.sendto(P.ControlPacket(P.TYPE_BYE).to_bytes(), (target, udp_port))
    except OSError:
        pass

    time.sleep(0.5)
    if engine is not None:
        st = engine.snapshot()
        print(f"     发出 {sent} 包，PC 收到 {st.packets} 包，丢包 {st.lost}，欠载 {st.underruns}")
        check("PC 收到了音频包", st.packets > sent * 0.9, f"{st.packets}/{sent}")
        check("丢包统计有反应", st.lost >= 1, f"lost={st.lost}")
        check("电平非零（真的在出声）", st.peak > 0.1, f"peak={st.peak:.3f}")
        check("采样率被正确识别", st.source_rate == rate, str(st.source_rate))
        check("通道识别为 UDP", st.channel == "UDP", st.channel or "(空)")
        # 只验证"没有无限累积"（上限 400ms）；突发快发下顶到上限是预期行为
        check("缓冲未突破 400ms 上限", st.buffered_ms <= 410, f"{st.buffered_ms:.0f} ms")
    else:
        print(f"     已向 {target}:{udp_port} 发出 {sent} 个音频包 + 1 个 HELLO + 1 个 BYE")
        check("音频包已全部发出（接收端需自行确认）", True, f"{sent} 包")
    sock.close()

    # --- 推 TCP 音频流 ---
    if use_tcp:
        print(f"\n== 4. TCP 通道（可靠模式 {target}:{tcp_port}，{seconds:.0f}s）==")
        try:
            ts = socket.create_connection((target, tcp_port), timeout=4.0)
        except OSError as exc:
            check("TCP 连接建立", False, str(exc))
            if engine:
                engine.stop()
            return
        check("TCP 连接建立", True, f"{target}:{tcp_port}")
        ts.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # 与安卓端一致：先发 18 字节音频头声明参数（samples=0）
        ts.sendall(P._HEADER.pack(P.MAGIC_AUDIO, P.VERSION, P.TYPE_PCM, 0, 0, rate, 1, 16, 0))
        tsent = 0
        t0 = time.monotonic()
        phase = 0
        try:
            while time.monotonic() - t0 < seconds:
                tgt = t0 + tsent * 0.010
                now = time.monotonic()
                if now < tgt - 0.001:
                    time.sleep(min(0.002, tgt - now))
                ts.sendall(P.pack_tcp_frame(_sine(frame_samples, phase, rate)))
                tsent += 1
                phase += frame_samples
            time.sleep(0.4)
        finally:
            ts.close()
        if engine is not None:
            st = engine.snapshot()
            print(f"     发出 {tsent} 帧，PC 累计收到 {st.packets} 包，通道={st.channel}, 欠载 {st.underruns}")
            check("TCP 帧被正确解析", tsent > 0 and st.packets >= tsent, f"{st.packets} vs {tsent}")
            check("TCP 通道被识别", st.channel == "TCP", st.channel or "(空)")
            check("TCP 无坏包", st.bad_packets == 0, f"bad={st.bad_packets}")
        else:
            print(f"     已通过 TCP 发出 {tsent} 帧")
            check("TCP 帧已全部发出", tsent > 0, f"{tsent} 帧")

    if engine is not None:
        engine.stop()
        check("引擎已停止", not engine.running)
        print("\n     引擎日志：")
        for line in logs[-14:]:
            print(f"       {line}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", action="store_true", help="跑真实的收发声卡回环测试（会出声）")
    ap.add_argument("--tcp", action="store_true", help="额外验证 TCP 通道（隐含 --audio）")
    ap.add_argument("--seconds", type=float, default=3.0)
    ap.add_argument("--send-to", default=None,
                    help="把模拟手机音频发给这个 IP（用于测试已打包的 exe / 另一台机器），本机不启动引擎")
    ap.add_argument("--port", type=int, default=47777, help="目标 UDP 端口")
    args = ap.parse_args()

    print("PhoneMic 自测")
    test_protocol()
    test_resampler()
    if args.audio or args.tcp or args.send_to:
        ports = (args.port, args.port + 1, args.port + 2)
        test_loopback(args.seconds, external_host=args.send_to, ports=ports,
                      use_tcp=args.tcp and not args.send_to)
    else:
        print("\n（跳过收发/声卡测试；加 --audio 可跑完整链路）")

    print(f"\n{'=' * 46}")
    if _failures:
        print(f"结果：{_failures} 项失败")
        return 1
    print("结果：全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
