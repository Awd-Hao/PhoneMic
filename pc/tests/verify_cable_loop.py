"""端到端验证：手机音频是否真的流进了虚拟声卡的"麦克风"端。

原理：VB-Cable 把送进 CABLE Input 的声音原样吐到 CABLE Output。
所以这里一边让模拟手机把 440Hz 推给 PhoneMic（输出到 CABLE Input），
一边从 CABLE Output 录制——录到 440Hz 就证明"其它软件能拿到手机麦克风"。

用法（需要 PhoneMic 已在监听的另一进程里运行，或用 --self-run 自己启动）：
    python tests/verify_cable_loop.py
    python tests/verify_cable_loop.py --self-run     # 自己拉起 PhoneMic.exe headless
"""

from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sounddevice as sd  # noqa: E402

from phonemic import protocol as P  # noqa: E402

CABLE_OUT_HINTS = ("cable output",)
TONE_HZ = 440.0
RATE = 48000


def cable_output_candidates() -> list[tuple[int, str]]:
    """所有可当麦克风读的虚拟声卡录音端点，按优先级排序。

    优先 WASAPI（现代后端），但实测某些机器上显式传 WasapiSettings 反而开流失败，
    所以这里只按顺序尝试裸开，谁能开就用谁。
    """
    apis = sd.query_hostapis()
    scored: list[tuple[tuple[int, int, int], int, str]] = []
    for idx, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] <= 0:
            continue
        low = str(dev["name"]).lower()
        if not any(h in low for h in CABLE_OUT_HINTS):
            continue
        api = str(apis[dev["hostapi"]]["name"]).lower()
        if "wdm-ks" in api or "wdm/ks" in api:
            continue   # 共享模式下不可用
        rank = 0 if "wasapi" in api else (1 if "directsound" in api else 2)
        scored.append(((rank, 1 if "16" in low else 0, idx), idx, str(dev["name"])))
    scored.sort(key=lambda s: s[0])
    return [(i, n) for _, i, n in scored]


class Recorder:
    """后台从虚拟声卡录音端点录制，返回 numpy 数组。"""

    def __init__(self, device: int, seconds: float) -> None:
        self.device = device
        self.seconds = seconds
        self.chunks: list[np.ndarray] = []
        self.peak = 0.0
        self.error = ""
        self.rate = RATE

    def run(self) -> None:
        info = sd.query_devices(self.device)
        self.rate = int(info["default_samplerate"] or RATE)
        ch = min(int(info["max_input_channels"]), 2)
        try:
            with sd.InputStream(device=self.device, samplerate=self.rate, channels=ch,
                                dtype="float32", callback=self._cb) as stream:
                stream.start()
                time.sleep(self.seconds)
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)

    def _cb(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        block = indata.copy()
        if block.ndim > 1 and block.shape[1] > 1:
            block = block.mean(axis=1)
        else:
            block = block.reshape(-1)
        self.chunks.append(block)
        if block.size:
            self.peak = max(self.peak, float(np.max(np.abs(block))))


def feed_phone(udp_port: int, seconds: float, remote: str = "127.0.0.1") -> int:
    """扮演手机：发 HELLO + 持续推 440Hz 单声道 PCM10ms 帧。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    hello = P.ControlPacket(P.TYPE_HELLO, data={"device": "环回验证机", "sample_rate": RATE,
                                               "frame_ms": 10, "channel": "udp"})
    sock.sendto(hello.to_bytes(), (remote, udp_port))
    rate, fs = RATE, 480
    t0 = time.monotonic()
    i = 0
    while time.monotonic() - t0 < seconds:
        tgt = t0 + i * 0.010
        now = time.monotonic()
        if now < tgt:
            time.sleep(tgt - now)
        tt = (np.arange(fs) + i * fs) / rate
        wave = (np.sin(2 * np.pi * TONE_HZ * tt) * 0.7 * 32767).astype(np.int16)
        head = P._HEADER.pack(P.MAGIC_AUDIO, P.VERSION, P.TYPE_PCM, i & 0xFFFF,
                              int((time.monotonic() - t0) * 1000), rate, 1, 16, fs)
        sock.sendto(head + wave.tobytes(), (remote, udp_port))
        i += 1
    sock.close()
    return i


def dominant_freq(x: np.ndarray, rate: int) -> tuple[float, float]:
    """返回 (主频, 该频占频谱能量比)。

    先定位信号最响的那一段再测频：录音开头/结尾常是静音（推流起止不同步），
    直接取开头会把静音当成信号，频谱就乱了。
    """
    n = x.size
    if n < 2048 or rate <= 0:
        return 0.0, 0.0
    # 按 50ms 窗口找能量最高的连续 0.5 秒
    win_len = max(1024, int(rate * 0.5))
    hop = max(1, int(rate * 0.05))
    best_pos, best_energy = 0, -1.0
    for pos in range(0, max(1, n - win_len + 1), hop):
        seg = x[pos:pos + win_len]
        e = float(np.mean(seg * seg))
        if e > best_energy:
            best_energy, best_pos = e, pos
    seg = x[best_pos:best_pos + win_len]
    if seg.size < 2048:
        seg = numpy_pad(seg, 2048)
    seg = seg - float(np.mean(seg))
    peak = float(np.max(np.abs(seg)))
    if peak < 1e-4:
        return 0.0, 0.0

    size = 1 << int(np.floor(np.log2(min(seg.size, 1 << 16))))
    size = max(size, 2048)
    windowed = seg[:size] * np.hanning(size)
    spec = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(size, 1.0 / rate)
    if spec.size < 3:
        return 0.0, 0.0
    k = int(np.argmax(spec[1:]) + 1)
    # 抛物线插值，把频率精度提到 bin 以下
    if 0 < k < spec.size - 1:
        a, b, c = float(spec[k - 1]), float(spec[k]), float(spec[k + 1])
        denom = a - 2 * b + c
        delta = 0.5 * (a - c) / denom if abs(denom) > 1e-12 else 0.0
    else:
        delta = 0.0
    freq = float(freqs[k] + delta * (freqs[1] - freqs[0]) if spec.size > 1 else freqs[k])
    band = spec[max(0, k - 2): k + 3]
    total = float(np.sum(spec))
    return freq, (float(np.sum(band)) / total if total else 0.0)


def numpy_pad(a: np.ndarray, size: int) -> np.ndarray:
    out = np.zeros(size, dtype=a.dtype)
    out[: min(a.size, size)] = a[:size]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=47777)
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--self-run", action="store_true", help="自己启动 PhoneMic.exe headless")
    args = ap.parse_args()

    print("=" * 66)
    print(" 端到端验证：手机音频是否真的进入虚拟声卡麦克风端")
    print("=" * 66)

    cands = cable_output_candidates()
    if not cands:
        print("[失败] 找不到可用的 CABLE Output 录音端点，请确认 VB-Cable 已安装")
        return 1
    print("候选录制端点：" + "、".join(f"[{i}] {n[:34]}" for i, n in cands))

    proc = None
    exe_log = None
    log_path: Path | None = None
    if args.self_run:
        repo = Path(__file__).resolve().parents[1]          # 指向 .../PhoneMic/pc
        exe = repo / "dist" / "PhoneMic" / "PhoneMic.exe"
        if not exe.exists():
            print(f"[失败] 找不到 {exe}")
            return 1
        # 把 exe 的日志留下：验证失败时要能看出它到底打开的是哪个设备
        # （曾经因此发现 exe 静默退回了"系统默认输出"，而不是配置里的 CABLE Input）
        log_path = repo / "build" / "loop_phonemic.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        exe_log = open(log_path, "w", encoding="utf-8", errors="replace")
        print(f"启动 {exe.name} --headless （日志：{log_path}）")
        proc = subprocess.Popen([str(exe), "--headless"], stdout=exe_log,
                                stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace")
        time.sleep(5)

    # 逐个候选尝试：录音线程起不来就换下一个后端
    rec = None
    for dev, name in cands:
        cand_rec = Recorder(dev, args.seconds + 1.0)
        th = threading.Thread(target=cand_rec.run, daemon=True)
        th.start()
        time.sleep(0.7)
        if cand_rec.error:
            print(f"  [{dev}] {name[:34]} 开流失败，换下一个：{cand_rec.error[:60]}")
            continue
        print(f"使用录制端点: [{dev}] {name}")
        rec = cand_rec
        break

    if rec is None:
        if proc is not None:
            proc.terminate()
        print("[失败] 所有候选端点都无法开流")
        return 1

    print(f"推送 {TONE_HZ:.0f}Hz 到 PhoneMic（{args.seconds:.0f}s）...")
    sent = feed_phone(args.port, args.seconds)
    th.join(timeout=args.seconds + 5)

    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            proc.kill()
    if exe_log is not None:
        try:
            exe_log.close()
        except Exception:  # noqa: BLE001
            pass
        if log_path is not None:
            try:
                lines = [ln.rstrip() for ln in log_path.read_text(
                    encoding="utf-8", errors="replace").splitlines() if ln.strip()]
                # 这几行最关键：能看出它到底成功打开了哪个输出设备
                print("     PhoneMic 启动日志（末尾 5 行）：")
                for ln in lines[-5:]:
                    print(f"       {ln}")
                opened = [ln for ln in lines if "成功" in ln or "失败" in ln or "注意" in ln]
                device_lines = [ln for ln in lines if "输出设备" in ln]
                for ln in (opened[:1] + device_lines[:1]):
                    print(f"       >>> {ln}")
            except OSError:
                pass

    if rec.error:
        print(f"[失败] 录音出错: {rec.error}")
        return 1
    if not rec.chunks:
        print("[失败] 没有录到任何音频数据")
        return 1

    audio = np.concatenate(rec.chunks)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    rms = float(np.sqrt(np.mean(audio ** 2))) if audio.size else 0.0
    freq, ratio = dominant_freq(audio, rec.rate)

    print()
    print(f"  发送帧数      : {sent}")
    print(f"  录制样本数    : {audio.size}  ({audio.size / rec.rate:.1f}s @ {rec.rate}Hz)")
    print(f"  峰值 / 均方根 : {peak:.4f} / {rms:.4f}")
    print(f"  主频          : {freq:.1f} Hz  (占频谱能量 {ratio * 100:.1f}%)")
    print()

    ok = True
    if peak < 0.02:
        print("[失败] 录到的是静音 —— 声音没进虚拟声卡")
        print("       检查 PhoneMic 的输出设备是否指向 CABLE Input")
        ok = False
    elif abs(freq - TONE_HZ) > 25:
        print(f"[失败] 主频 {freq:.1f}Hz 不是预期的 {TONE_HZ:.0f}Hz")
        ok = False
    else:
        print(f"[通过] 从 CABLE Output 录到了 {freq:.1f}Hz ——")
        print("       微信 / OBS / 游戏 / 语音识别把麦克风选成 “CABLE Output” 即可拿到手机声音")

    print("=" * 66)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
