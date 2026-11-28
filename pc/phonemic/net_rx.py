"""局域网接收服务：UDP 音频流 + TCP 音频流 + 设备发现/握手。

设计要点
--------
* 每个 socket 线程只做 "收包 → 解析 → 入队"，不做任何阻塞操作。
* 音频帧进 :class:`FrameQueue`，由播放线程消费，避免网络抖动直通到声卡。
* HELLO/BYE 控制包单独走 :class:`ControlBus`，避免和音频争锁。
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from . import protocol as P


@dataclass(slots=True)
class AudioFrame:
    pcm: bytes
    seq: int
    ts: int
    sample_rate: int
    samples: int
    channels: int
    recv_time: float
    channel: str  # "udp" | "tcp"


class FrameQueue:
    """有界帧队列；满了丢最旧的（保持低延迟优先）。"""

    def __init__(self, maxlen: int = 400) -> None:
        self._dq: deque[AudioFrame] = deque()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._maxlen = maxlen
        self.dropped = 0

    def put(self, frame: AudioFrame) -> None:
        with self._cond:
            if len(self._dq) >= self._maxlen:
                self._dq.popleft()
                self.dropped += 1
            self._dq.append(frame)
            self._cond.notify()

    def get(self, timeout: float = 0.2) -> AudioFrame | None:
        with self._cond:
            if not self._dq:
                self._cond.wait(timeout)
            if self._dq:
                return self._dq.popleft()
            return None

    def wait_for(self, count: int, timeout: float) -> bool:
        """等待队列里至少有 count 帧（用于预缓冲），超时返回 False。"""
        deadline = time.monotonic() + timeout
        with self._cond:
            while len(self._dq) < count:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    return len(self._dq) > 0
                self._cond.wait(remain)
            return True

    def clear(self) -> None:
        with self._cond:
            self._dq.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._dq)


class ControlBus:
    """收集控制事件（HELLO/BYE），GUI 轮询取用。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=64)
        self.peer: tuple[str, int] | None = None
        self.peer_name = ""
        self.last_hello = 0.0
        self.bye_seen = False

    def push(self, kind: str, addr: tuple[str, int], data: dict[str, Any]) -> None:
        with self._lock:
            if kind == "hello":
                self.peer = addr
                self.peer_name = str(data.get("device", "")) or addr[0]
                self.last_hello = time.monotonic()
                self.bye_seen = False
            elif kind == "bye":
                self.bye_seen = True
            self._events.append(
                {"kind": kind, "addr": addr, "data": data, "time": time.monotonic()}
            )

    def drain(self) -> list[dict[str, Any]]:
        with self._lock:
            out = list(self._events)
            self._events.clear()
            return out

    def snapshot(self) -> tuple[tuple[str, int] | None, str, float, bool]:
        with self._lock:
            return self.peer, self.peer_name, self.last_hello, self.bye_seen

    def clear_peer(self) -> None:
        with self._lock:
            self.peer = None
            self.peer_name = ""
            self.last_hello = 0.0
            self.bye_seen = False


class UdpAudioReceiver(threading.Thread):
    """监听 UDP 音频包 + 控制包。"""

    def __init__(
        self,
        port: int,
        frames: FrameQueue,
        control: ControlBus,
        discovery_port: int = P.DEFAULT_DISCOVERY_PORT,
        tcp_port: int = P.DEFAULT_TCP_PORT,
        server_name: str = "PhoneMic PC",
        auth_code: str = "",
        max_sample_rate: int = 48000,
        preferred_rate: int = 48000,
    ) -> None:
        super().__init__(name="udp-rx", daemon=True)
        self.port = port
        self.discovery_port = discovery_port
        self.tcp_port = tcp_port
        self.frames = frames
        self.control = control
        self.server_name = server_name
        self.auth_code = auth_code
        self.max_sample_rate = max_sample_rate
        #: 建议手机使用的采样率（= PC 输出设备原生采样率），两端一致即可免去重采样
        self.preferred_rate = preferred_rate
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self.packets = 0
        self.bad_packets = 0
        self.bytes_in = 0
        self.loss = P.LossCounter()
        self.last_audio_time = 0.0
        self.error = ""

    def stop(self) -> None:
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def run(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            except OSError:
                pass
            sock.bind(("0.0.0.0", self.port))
            sock.settimeout(0.25)
        except OSError as exc:
            self.error = f"UDP {self.port} 绑定失败：{exc}"
            return
        self._sock = sock
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            self.bytes_in += len(data)
            pkt = P.parse_control(data)
            if pkt is not None:
                if pkt.type == P.TYPE_HELLO:
                    self._reply_hello(addr, sock, pkt.data)
                elif pkt.type == P.TYPE_BYE:
                    self.control.push("bye", addr, pkt.data)
                continue
            parsed = P.parse_packet(data)
            if parsed is None:
                self.bad_packets += 1
                continue
            head, payload = parsed
            if head.type == P.TYPE_PCM:
                if head.samples <= 0 or not payload:
                    continue
                self.packets += 1
                self.last_audio_time = time.monotonic()
                self.loss.update(head.seq)
                self.frames.put(
                    AudioFrame(
                        pcm=payload[: head.payload_bytes],
                        seq=head.seq,
                        ts=head.timestamp,
                        sample_rate=head.sample_rate or 48000,
                        samples=head.samples,
                        channels=head.channels or 1,
                        recv_time=time.monotonic(),
                        channel="udp",
                    )
                )
            else:
                # 非 PCM 且不是本端认识的控制包 → 记一次坏包
                self.bad_packets += 1

    def _reply_hello(self, addr, sock, data: dict[str, Any]) -> None:
        accepted = True
        if self.auth_code:
            accepted = str(data.get("auth", "")) == self.auth_code
        self.control.push("hello", addr, data if accepted else {**data, "_rejected": True})
        ack = {
            "server": self.server_name,
            "app": "PhoneMic PC 1.0",
            "audio_port": self.port if accepted else 0,
            "tcp_port": self.tcp_port if accepted else 0,
            "max_sample_rate": self.max_sample_rate,
            "frame_ms": 10,
            "auth_required": bool(self.auth_code),
            # 建议采样率：手机照这个发，两端一致就不用重采样了（音质更干净）
            "preferred_rate": self.preferred_rate,
            # 主动告诉手机"该往哪个 IP 发音频"。多网卡时这条很关键：
            # 手机看到的源地址可能不是它该用的那个（PC 同时插网线+连热点时就会这样）。
            "audio_host": _self_ip_for(addr[0]),
        }
        pkt = P.ControlPacket(P.TYPE_HELLO_ACK, seq=0, timestamp=int(time.monotonic() * 1000), data=ack)
        try:
            sock.sendto(pkt.to_bytes(), addr)
        except OSError:
            pass


def _self_ip_for(peer_ip: str) -> str:
    """本机在"通往该手机"这个方向上使用的源地址。

    用 UDP connect 让内核选路（不发任何包）。多网卡下这是唯一靠谱的办法：
    同时插网线和连手机热点时，本机有两个 IP，只有一个手机能连上。

    只返回真正可用的地址：回环/未分配/空值一律返回空串，让手机退回用它看到的源地址。
    （实测从本机发探测包时内核会选 127.0.0.1，那种值绝不能告诉手机。）
    """
    ip = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((peer_ip, 9))
            ip = s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return ""
    if not ip or ip.startswith("127.") or ip.startswith("169.254.") or ip == "0.0.0.0":
        return ""
    return ip


class TcpAudioReceiver(threading.Thread):
    """监听 TCP 音频流（可靠模式）。"""

    def __init__(self, port: int, frames: FrameQueue, control: ControlBus) -> None:
        super().__init__(name="tcp-rx", daemon=True)
        self.port = port
        self.frames = frames
        self.control = control
        self._stop = threading.Event()
        self._srv: socket.socket | None = None
        self.packets = 0
        self.bytes_in = 0
        self.last_audio_time = 0.0
        self.error = ""
        self.connected = False
        self.peer = ""

    def stop(self) -> None:
        self._stop.set()
        srv, self._srv = self._srv, None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass

    def run(self) -> None:
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("0.0.0.0", self.port))
            srv.listen(2)
            srv.settimeout(0.25)
        except OSError as exc:
            self.error = f"TCP {self.port} 绑定失败：{exc}"
            return
        self._srv = srv
        while not self._stop.is_set():
            try:
                conn, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.connected = True
            self.peer = f"{addr[0]}:{addr[1]}"
            try:
                self._serve(conn)
            finally:
                self.connected = False
                try:
                    conn.close()
                except OSError:
                    pass

    def _serve(self, conn: socket.socket) -> None:
        conn.settimeout(0.5)
        state = {"rate": 48000, "channels": 1, "declared": False}
        buf = bytearray()
        while not self._stop.is_set():
            try:
                chunk = conn.recv(16384)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            self.bytes_in += len(chunk)
            # 第一包是 18 字节 UDP 头，用于声明参数
            if not state["declared"] and len(buf) >= P.HEADER_SIZE:
                parsed = P.parse_packet(bytes(buf[: P.HEADER_SIZE]))
                if parsed is not None:
                    head, _ = parsed
                    state["rate"] = head.sample_rate or 48000
                    state["channels"] = head.channels or 1
                    state["declared"] = True
                    del buf[: P.HEADER_SIZE]
                else:
                    state["declared"] = True
            while len(buf) >= P.TCP_HEADER_SIZE:
                length = P.parse_tcp_header(bytes(buf[: P.TCP_HEADER_SIZE]))
                if length is None:
                    self.control.push("tcp_error", ("tcp", self.port), {"reason": "bad magic"})
                    return
                if len(buf) < P.TCP_HEADER_SIZE + length:
                    break
                payload = bytes(buf[P.TCP_HEADER_SIZE : P.TCP_HEADER_SIZE + length])
                del buf[: P.TCP_HEADER_SIZE + length]
                self.packets += 1
                self.last_audio_time = time.monotonic()
                samples = len(payload) // 2 // max(1, state["channels"])
                self.frames.put(
                    AudioFrame(
                        pcm=payload,
                        seq=self.packets & 0xFFFF,
                        ts=0,
                        sample_rate=state["rate"],
                        samples=samples,
                        channels=state["channels"],
                        recv_time=time.monotonic(),
                        channel="tcp",
                    )
                )


class DiscoveryResponder(threading.Thread):
    """在发现端口上被动响应 HELLO（UDP 音频端口已能响应；这里兜底）。"""

    def __init__(self, port: int, server_name: str, audio_port: int, tcp_port: int,
                 preferred_rate: int = 48000) -> None:
        super().__init__(name="discovery", daemon=True)
        self.port = port
        self.server_name = server_name
        self.audio_port = audio_port
        self.tcp_port = tcp_port
        self.preferred_rate = preferred_rate
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self.error = ""

    def stop(self) -> None:
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def run(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", self.port))
            sock.settimeout(0.25)
        except OSError as exc:
            self.error = f"发现端口 {self.port} 绑定失败：{exc}"
            return
        self._sock = sock
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            head = P.parse_packet(data)
            if head is None:
                continue
            h, payload = head
            if h.type != P.TYPE_HELLO:
                continue
            try:
                info: dict[str, Any] = json.loads(payload.decode("utf-8", "replace"))
            except (ValueError, UnicodeDecodeError):
                info = {}
            # 转发到音频端口，让手机知道真正的音频落点
            fwd = P.ControlPacket(
                P.TYPE_HELLO_ACK,
                timestamp=int(time.monotonic() * 1000),
                data={
                    "server": self.server_name,
                    "app": "PhoneMic PC 1.0",
                    "audio_port": self.audio_port,
                    "tcp_port": self.tcp_port,
                    "max_sample_rate": 48000,
                    "frame_ms": 10,
                    "auth_required": False,
                    "heard_device": str(info.get("device", "")),
                    # 同上：多网卡时告诉手机该用哪个本机地址
                    "audio_host": _self_ip_for(addr[0]),
                    # 建议采样率：与 PC 输出设备一致，避免重采样带来的噪声
                    "preferred_rate": self.preferred_rate,
                },
            )
            try:
                sock.sendto(fwd.to_bytes(), addr)
            except OSError:
                pass
