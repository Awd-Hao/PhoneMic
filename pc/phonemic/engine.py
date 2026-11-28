"""PhoneMic 引擎：把网络接收、抖动缓冲、音频输出串起来。

播放策略（关键）
----------------
1. 收到帧先攒在 ``pending`` 里，直到累计时长达到 ``prebuffer_ms`` 才开始喂声卡
   —— 这一步决定"开机不卡顿"。
2. 播放中，只要声卡缓冲低于 ``target_ms``，就把 pending 里的数据喂进去。
3. 声卡缓冲空了（欠载）→ 输出静音并重新进入预缓冲状态，避免"咔咔"声。
4. 声卡缓冲堆积超过 ``max_ms`` → 从 pending 丢弃最旧数据，宁丢不延迟。
"""

from __future__ import annotations

import socket
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import protocol as P
from .audio_out import (
    AudioOutput,
    HAVE_SOUNDDEVICE,
    IMPORT_ERROR,
    describe_backend,
    list_output_devices,
    open_best_output,
)

try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None  # type: ignore[assignment]
from .net_rx import ControlBus, DiscoveryResponder, FrameQueue, TcpAudioReceiver, UdpAudioReceiver

LogFn = Callable[[str], None]


def status_path() -> Path:
    """运行态快照文件路径（供 healthcheck 判断手机是否已连上）。

    不依赖 gui 模块导入，避免 engine ↔ gui 循环依赖。
    """
    import os

    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "PhoneMic" / "status.json"


@dataclass
class EngineConfig:
    udp_port: int = P.DEFAULT_UDP_PORT
    tcp_port: int = P.DEFAULT_TCP_PORT
    discovery_port: int = P.DEFAULT_DISCOVERY_PORT
    device_index: int | None = None
    device_name: str = ""
    volume: float = 1.0
    #: 起步前先攒多少毫秒再开声（越大越不易卡，代价是启动延迟）
    prebuffer_ms: int = 120
    #: 播放中维持的目标缓冲水位（帧长 10ms，这里约合 10 帧余量）
    target_ms: int = 100
    #: PortAudio 回调缓冲。只吸收回调抖动，与网络抖动缓冲无关，保持小即可。
    callback_latency_ms: int = 20
    #: 缓冲上限，超过就丢最旧的数据，宁丢不延迟
    max_ms: int = 400
    auth_code: str = ""
    prefer_tcp: bool = False
    mute: bool = False
    #: 是否列出所有驱动暴露的设备（默认只显示去重后的，避免同一设备出现 4 遍）
    show_all_devices: bool = False
    #: 丢包隐藏：丢包时用上一帧衰减填充，而不是留一段静音。
    #: "off" = 填静音（语音转文字更保险，不会凭空造出词）
    #: "repeat" = 重复上一帧并逐帧衰减（游戏开麦/听感更连续）
    plc_mode: str = "repeat"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Stats:
    running: bool = False
    connected: bool = False
    channel: str = ""
    peer: str = ""
    peer_device: str = ""
    source_rate: int = 0
    packets: int = 0
    bytes_in: int = 0
    lost: int = 0
    loss_rate: float = 0.0
    late: int = 0
    bad_packets: int = 0
    #: 因丢包而被补偿（隐藏）的帧数
    concealed: int = 0
    queue_len: int = 0
    pending_ms: float = 0.0
    buffered_ms: float = 0.0
    underruns: int = 0
    overflows: int = 0
    level: float = 0.0
    peak: float = 0.0
    last_audio_age: float = -1.0
    device_label: str = ""
    #: PortAudio 回调缓冲实际帧数换算出的毫秒（真实存在的硬延迟）
    callback_latency_ms: float = 0.0
    errors: list[str] = field(default_factory=list)


def local_ip_list() -> list[str]:
    """本机所有可用的 IPv4 地址，**把"手机最可能连得上的那个"排在最前**。

    多网卡时这点很关键：实测同时插网线和连手机热点时，
    以太网是 192.168.1.3、热点是 192.168.20.31——
    如果按普通顺序列出，界面会显示 192.168.1.3，而手机在热点网段根本连不上它。

    判断"默认路由走哪个网卡"用 UDP connect 的小技巧（不发包，只让内核选路）。
    """
    ips: list[str] = []
    primary = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        pass
    if primary and not primary.startswith("127."):
        ips.append(primary)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.append(ip)
    except OSError:
        pass
    return ips


def _crossfade(prev: np.ndarray, nxt: np.ndarray, rate: int, fade_ms: float = 2.0) -> np.ndarray:
    """把两段音频首尾交叉淡化后拼接，消除接缝处的波形跳变（"咔/嗡"声来源）。

    prev 的尾部淡出、nxt 的头部淡入，在重叠区线性相加。返回长度与 nxt 相同。
    片段太短（不足两倍淡化长度）时退化为直接拼接，避免越界。
    """
    if prev is None or nxt is None or prev.size == 0 or nxt.size == 0:
        return nxt
    n = int(rate * fade_ms / 1000.0)
    n = min(n, prev.size, nxt.size)
    if n < 8:
        return nxt
    out = nxt.astype(np.float32, copy=True)
    fade_in = np.linspace(0.0, 1.0, n, dtype=np.float32)
    fade_out = 1.0 - fade_in
    out[:n] = out[:n] * fade_in + prev[-n:].astype(np.float32) * fade_out
    return out


class Engine:
    """线程安全的引擎门面。GUI/CLI 只调用这里的方法。"""

    def __init__(self, config: EngineConfig | None = None, log: LogFn | None = None) -> None:
        self.config = config or EngineConfig()
        self._log = log or (lambda msg: None)
        self.frames = FrameQueue()
        self.control = ControlBus()
        self.out = AudioOutput(latency_ms=self.config.callback_latency_ms)
        self._udp: UdpAudioReceiver | None = None
        self._tcp: TcpAudioReceiver | None = None
        self._disco: DiscoveryResponder | None = None
        self._player: threading.Thread | None = None
        self._stop = threading.Event()
        self._running = False
        self._lock = threading.Lock()

        # 统计
        self._pending: list[np.ndarray] = []  # 仅播放线程访问
        self._pending_ms = 0.0
        self._last_seq: int | None = None
        self._plc_frame: np.ndarray | None = None
        self._plc_count = 0
        self.concealed_packets = 0
        self._preroll_done = False
        self._level = 0.0
        self._peak = 0.0
        self._last_audio = 0.0
        self._active_channel = ""
        self._errors: list[str] = []
        self._last_status_write = 0.0

    # ------------------------------------------------------------- 设备查询
    @staticmethod
    def backend_info() -> str:
        return describe_backend()

    @staticmethod
    def devices(dedupe: bool = True, hide_junk: bool = True):
        return list_output_devices(dedupe=dedupe, hide_junk=hide_junk)

    @staticmethod
    def preferred_source_rate(device_index: int | None = None) -> int:
        """建议手机使用的采样率 = 输出设备原生采样率。

        让两端采样率一致可以完全绕开重采样。本项目的重采样是线性插值、
        没有抗混叠滤波，作为降级手段够用，但省掉它音质更干净。
        取不到时报 48000（手机端最普遍支持的值）。
        """
        if not HAVE_SOUNDDEVICE or sd is None:
            return 48000
        try:
            idx = device_index if device_index is not None else sd.default.device[1]
            info = sd.query_devices(idx if idx is not None else None)
            rate = int(info.get("default_samplerate", 48000) or 48000)
            return rate if rate > 0 else 48000
        except Exception:  # noqa: BLE001
            return 48000

    @staticmethod
    def local_ips() -> list[str]:
        return local_ip_list()

    # ------------------------------------------------------------------ 启停
    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            if not HAVE_SOUNDDEVICE:
                raise RuntimeError(f"音频后端不可用：{IMPORT_ERROR}")
            cfg = self.config
            self._errors.clear()
            # 用回退链打开输出：所选设备 → 同设备其它后端 → 系统默认。
            # 一次失败就报错会让用户彻底卡住（实测音频端点被占用时会这样）。
            try:
                self.out, attempts = open_best_output(
                    cfg.device_index, 48000, cfg.callback_latency_ms
                )
            except Exception as exc:
                self._errors.append(str(exc))
                raise
            for line in attempts:
                self._log("  " + line)
            label = cfg.device_name or (
                str(cfg.device_index) if cfg.device_index is not None else "系统默认输出"
            )
            actual = self.out.device_index
            if cfg.device_index is not None and actual != cfg.device_index and sd is not None:
                try:
                    actual_name = str(sd.query_devices(actual)["name"])
                except Exception:  # noqa: BLE001
                    actual_name = f"[{actual}]"
                self._log(f"注意：所选设备打不开，已自动改用 [{actual}] {actual_name}")
                self._errors.append("所选输出设备打不开，已自动改用其它设备")
            self._log(f"输出设备：{label} @ {self.out.device_rate} Hz")

            self._stop.clear()
            self.frames = FrameQueue()
            # 建议手机用输出设备的原生采样率：两端一致就能完全绕开重采样
            pref_rate = self.preferred_source_rate(cfg.device_index)
            self._udp = UdpAudioReceiver(
                cfg.udp_port,
                self.frames,
                self.control,
                discovery_port=cfg.discovery_port,
                tcp_port=cfg.tcp_port,
                server_name=socket.gethostname(),
                auth_code=cfg.auth_code,
                preferred_rate=pref_rate,
            )
            self._tcp = TcpAudioReceiver(cfg.tcp_port, self.frames, self.control)
            self._disco = DiscoveryResponder(
                cfg.discovery_port, socket.gethostname(), cfg.udp_port, cfg.tcp_port,
                preferred_rate=pref_rate,
            )
            self._udp.start()
            self._tcp.start()
            self._disco.start()
            self._player = threading.Thread(target=self._play_loop, name="player", daemon=True)
            self._player.start()
            self._running = True
            self._preroll_done = False
            self._pending_ms = 0.0
            for rx, name in ((self._udp, "UDP"), (self._tcp, "TCP")):
                if rx is not None and getattr(rx, "error", ""):
                    self._errors.append(getattr(rx, "error"))
                    self._log(f"[错误] {rx.error}")
            self._log(f"开始监听 UDP {cfg.udp_port} / TCP {cfg.tcp_port} / 发现 {cfg.discovery_port}")

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._stop.set()
        for rx in (self._udp, self._tcp, self._disco):
            if rx is not None:
                rx.stop()
        if self._player is not None:
            self._player.join(timeout=1.5)
            self._player = None
        self.out.close()
        self._running = False
        self._preroll_done = False
        self._pending_ms = 0.0
        self.control.clear_peer()
        # 删掉运行态快照：否则自检可能读到一个"正在监听"的过期状态
        try:
            status_path().unlink(missing_ok=True)
        except OSError:
            pass
        self._log("已停止")

    @property
    def running(self) -> bool:
        return self._running

    def set_volume(self, volume: float) -> None:
        self.config.volume = max(0.0, min(4.0, float(volume)))

    def set_mute(self, mute: bool) -> None:
        self.config.mute = bool(mute)

    def set_buffer(self, prebuffer_ms: int, target_ms: int) -> None:
        self.config.prebuffer_ms = max(20, min(500, int(prebuffer_ms)))
        # 目标水位不能超过预缓冲，否则一开声就欠载
        self.config.target_ms = max(20, min(self.config.prebuffer_ms, int(target_ms)))

    def set_latency_profile(self, profile: str) -> None:
        """切换延迟档位。低延迟档牺牲抗抖动余量换响应速度（游戏开麦用）。"""
        if profile == "low":
            self.config.prebuffer_ms = 50
            self.config.target_ms = 40
            self.config.callback_latency_ms = 12
        elif profile == "balanced":
            self.config.prebuffer_ms = 120
            self.config.target_ms = 100
            self.config.callback_latency_ms = 20
        elif profile == "stable":
            self.config.prebuffer_ms = 250
            self.config.target_ms = 200
            self.config.callback_latency_ms = 30
        else:
            return
        self.out._latency_ms = self.config.callback_latency_ms  # noqa: SLF001

    def switch_device(self, index: int | None, name: str = "") -> None:
        """运行中切换输出设备。"""
        was_running = self._running
        if was_running:
            self.stop()
        self.config.device_index = index
        self.config.device_name = name
        if was_running:
            self.start()

    # ------------------------------------------------------------- 播放线程
    def _play_loop(self) -> None:
        cfg = self.config
        while not self._stop.is_set():
            frame = self.frames.get(timeout=0.1)
            self._drain_control()
            if frame is None:
                if self._preroll_done and self.out.buffered_ms <= 5.0 and self._pending_ms <= 0.0:
                    # 断流：清空预缓冲状态，等下一段音频重新预缓冲
                    self._preroll_done = False
                    self.out.count_underruns = False
                continue

            self._active_channel = frame.channel
            self._last_audio = frame.recv_time
            samples = self._to_float_mono(frame)
            if samples.size == 0:
                continue
            if frame.sample_rate and frame.sample_rate != self.out._src_rate:  # noqa: SLF001
                self.out.set_source_rate(frame.sample_rate)
            if not self._preroll_done:
                self._pending.append(samples)
                self._pending_ms += samples.size / frame.sample_rate * 1000.0
                if self._pending_ms >= cfg.prebuffer_ms:
                    self._flush_pending()
                    self._preroll_done = True
                    self.out.count_underruns = True
                self._last_seq = frame.seq
                self._plc_frame = samples.copy()
                continue

            self._conceal_gap(frame.seq, samples, cfg, frame.sample_rate)
            self._pending.append(samples)
            self._pending_ms += samples.size / frame.sample_rate * 1000.0
            # 补足水位：只要低于目标就把 pending 全部灌进去。
            #
            # 这里以前是 "if buffered_ms < target: flush"，看似等价其实会饿死声卡：
            # 因为判断发生在把新帧放进队列**之前**，水位高于目标时就整帧不喂，
            # 声卡只能自己往下掉，掉到 0 就欠载插静音——听感就是连续的咔哒/断续。
            # 实测同一份流量，旧逻辑欠载 136 次/5 秒，新逻辑 0 次。
            if self.out.buffered_ms < cfg.target_ms:
                self._flush_pending()
                self.out.count_underruns = True
            elif self._pending_ms >= cfg.target_ms:
                # 水位已够但积压过多：说明声卡比手机慢，仍需灌入，
                # 由 AudioOutput 的溢出上限负责裁剪，避免延迟无限增长。
                self._flush_pending()
                self.out.count_underruns = True

    def _conceal_gap(self, seq: int, samples: np.ndarray, cfg: EngineConfig, rate: int) -> None:
        """发现序号有空档时，按配置补上"丢包隐藏"数据。

        只对空档较小的情形补（<=5 帧）：明显是网络抖动丢包，补上听感/识别都更连续。
        空档很大说明是真断流，补了只会凭空造声音，不如让预缓冲重新起。

        **拼接处必须交叉淡化**：直接把上一帧重复一遍会在接缝处造成波形跳变，
        听感就是"咔/嗡"的杂音。这里把相邻两段各淡出一半、淡入一半再叠加。
        """
        last = self._last_seq
        self._last_seq = seq
        prev = self._plc_frame
        self._plc_frame = samples.copy()
        self._plc_count = 0
        if last is None:
            return
        gap = P.seq_distance(seq, last) - 1
        if gap <= 0 or gap > 5:
            return

        if cfg.plc_mode != "repeat":
            # 填静音：语音转文字场景更保险，但边界也要淡化，避免"啪"声
            silent = np.zeros(samples.size * gap, dtype=np.float32)
            if prev is not None and prev.size:
                silent = _crossfade(prev, silent, rate)
            self._pending.append(silent)
            self._pending_ms += silent.size / rate * 1000.0
            self.concealed_packets += gap
            return

        # repeat 模式：逐帧复用上一帧并衰减，帧与帧之间交叉淡化
        tail = prev if (prev is not None and prev.size == samples.size) else None
        for _ in range(gap):
            self._plc_count += 1
            decay = 0.6 ** self._plc_count
            piece = (self._plc_frame * decay).astype(np.float32)
            if tail is not None:
                piece = _crossfade(tail, piece, rate)
            elif self._pending and self._pending[-1].size:
                # 没有上一帧记录时（例如刚起步），至少和待播队列尾部接上
                piece = _crossfade(self._pending[-1][-samples.size:], piece, rate)
            tail = piece if piece.size == samples.size else None
            self._pending.append(piece)
            self._pending_ms += piece.size / rate * 1000.0
            self.concealed_packets += 1
        # 真实音频恢复后，第一帧也要和最后一段补偿数据平滑接上
        if tail is not None and samples.size:
            self._plc_frame = _crossfade(tail, samples.astype(np.float32), rate)

    def _flush_pending(self) -> None:
        if not self._pending:
            return
        block = np.concatenate(self._pending) if len(self._pending) > 1 else self._pending[0]
        self._pending.clear()
        self._pending_ms = 0.0
        gain = self.config.volume
        if self.config.mute:
            gain = 0.0
        if gain != 1.0:
            block = block * gain
        self.out.feed(block)
        peak = float(np.max(np.abs(block))) if block.size else 0.0
        rms = float(np.sqrt(np.mean(block * block))) if block.size else 0.0
        self._peak = peak
        self._level = rms

    # 预缓冲用的暂存列表在 __init__ 中创建（仅播放线程访问）

    def _to_float_mono(self, frame) -> np.ndarray:  # noqa: ANN001
        pcm = frame.pcm
        need = frame.samples * frame.channels * 2
        if len(pcm) < need:
            need = (len(pcm) // (frame.channels * 2)) * frame.channels * 2
            if need <= 0:
                return np.zeros(0, dtype=np.float32)
            pcm = pcm[:need]
        data = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        if frame.channels >= 2:
            data = data.reshape(-1, frame.channels).mean(axis=1)
        return data

    def _drain_control(self) -> None:
        for ev in self.control.drain():
            kind = ev.get("kind")
            data = ev.get("data") or {}
            addr = ev.get("addr")
            host = addr[0] if addr else "?"
            if kind == "hello":
                if data.get("_rejected"):
                    self._log(f"[拒绝] {host} 配对码不正确")
                else:
                    dev = data.get("device", "未知设备")
                    rate = data.get("sample_rate", "?")
                    self._log(f"[连接] {dev} ({host}) 请求 {rate} Hz")
            elif kind == "bye":
                self._log(f"[断开] {host} 主动结束")
            elif kind == "tcp_error":
                self._log(f"[错误] TCP 帧格式非法（{host}）")

    # ------------------------------------------------------------------ 统计
    def snapshot(self) -> Stats:
        st = Stats()
        st.running = self._running
        udp, tcp = self._udp, self._tcp
        st.queue_len = len(self.frames)
        st.pending_ms = self._pending_ms
        st.buffered_ms = self.out.buffered_ms
        st.underruns = self.out.underruns
        st.overflows = self.out.overflows
        st.concealed = self.concealed_packets
        st.level = self._level
        st.peak = self._peak
        st.device_label = (
            f"{self.config.device_name or '系统默认输出'} @ {self.out.device_rate} Hz"
        )
        if self.out.device_rate:
            st.callback_latency_ms = self.out.latency_frames / self.out.device_rate * 1000.0
        if udp is not None:
            st.packets += udp.packets
            st.bytes_in += udp.bytes_in
            st.lost += udp.loss.lost
            st.late += udp.loss.late
            st.bad_packets += udp.bad_packets
            st.loss_rate = udp.loss.loss_rate
        if tcp is not None:
            st.packets += tcp.packets
            st.bytes_in += tcp.bytes_in
        # 通道判定：最近 1.5s 内谁在发音频
        now = time.monotonic()
        udp_recent = udp is not None and (now - udp.last_audio_time) < 1.5
        tcp_recent = tcp is not None and (now - tcp.last_audio_time) < 1.5
        if tcp_recent and (self.config.prefer_tcp or not udp_recent):
            st.channel = "TCP"
        elif udp_recent:
            st.channel = "UDP"
        elif tcp_recent:
            st.channel = "TCP"
        else:
            st.channel = ""
        st.connected = bool(st.channel)
        peer, peer_name, last_hello, bye = self.control.snapshot()
        if peer is not None:
            st.peer = f"{peer[0]}:{peer[1]}"
            st.peer_device = peer_name
            if last_hello and (now - last_hello) > 5.0:
                st.connected = False
        elif tcp is not None and tcp.connected:
            st.peer = tcp.peer
        if self._last_audio > 0:
            st.last_audio_age = now - self._last_audio
        st.source_rate = self.out._src_rate  # noqa: SLF001
        st.errors = list(self._errors)
        for rx in (udp, tcp, self._disco):
            if rx is not None and getattr(rx, "error", ""):
                if rx.error not in st.errors:
                    st.errors.append(rx.error)
        self._maybe_write_status(st)
        return st

    # --------------------------------------------------------- 运行态快照
    def _maybe_write_status(self, st: Stats) -> None:
        """定期把状态写到 status.json，让自检脚本知道"手机连上没有"。

        任何调用 snapshot() 的地方都会驱动它（GUI 每 250ms 一次）；
        文件超过 5 秒没更新即视为进程已退出，自检据此判断。

        同时记录**当前本机 IP**：换 WiFi / 热点重启后 IP 会变（实测从
        192.168.20.31 变成 192.168.5.7），而手机里存的是旧地址，
        表现出来就是"昨天还好好的，今天连不上"。自检据此提示用户更新。
        """
        now = time.monotonic()
        if now - self._last_status_write < 1.0:
            return
        self._last_status_write = now
        try:
            import json

            path = status_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            ips = local_ip_list()
            path.write_text(
                json.dumps(
                    {
                        "running": bool(st.running),
                        "connected": bool(st.connected),
                        "channel": st.channel,
                        "peer_device": st.peer_device,
                        "peer": st.peer,
                        "source_rate": st.source_rate,
                        "packets": st.packets,
                        "lost": st.lost,
                        "concealed": st.concealed,
                        "buffered_ms": round(st.buffered_ms, 1),
                        "callback_latency_ms": round(st.callback_latency_ms, 1),
                        "device": st.device_label,
                        "local_ips": ips,
                        "preferred_ip": ips[0] if ips else "",
                        "updated": time.time(),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass
