"""PhoneMic 传输协议 v1 的编解码实现（与 Android 端保持一致）。

详见 docs/PROTOCOL.md。所有多字节整数均为小端序。
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from typing import Any

MAGIC_AUDIO = b"PMIC"
MAGIC_TCP = b"PMTC"

VERSION = 1

# --- 包类型 ---
TYPE_PCM = 0x01
TYPE_HELLO = 0x10
TYPE_HELLO_ACK = 0x11
TYPE_BYE = 0x12

HEADER_SIZE = 18
TCP_HEADER_SIZE = 8

#: struct 格式：magic(4s) version(B) type(B) seq(H) ts(I) rate(H) ch(B) bits(B) samples(H)
_HEADER = struct.Struct("<4sBBHIHBBH")
_TCP_HEADER = struct.Struct("<4sI")

DEFAULT_UDP_PORT = 47777
DEFAULT_TCP_PORT = 47778
DEFAULT_DISCOVERY_PORT = 47779

TYPE_NAMES = {
    TYPE_PCM: "PCM",
    TYPE_HELLO: "HELLO",
    TYPE_HELLO_ACK: "HELLO_ACK",
    TYPE_BYE: "BYE",
}


@dataclass(slots=True)
class AudioHeader:
    """18 字节音频包头的解析结果。"""

    version: int
    type: int
    seq: int
    timestamp: int
    sample_rate: int
    channels: int
    bits: int
    samples: int

    @property
    def payload_bytes(self) -> int:
        return self.samples * self.channels * (self.bits // 8)

    @property
    def duration_ms(self) -> float:
        if self.sample_rate <= 0:
            return 0.0
        return self.samples / self.sample_rate * 1000.0


@dataclass(slots=True)
class ControlPacket:
    """控制包（HELLO / HELLO_ACK / BYE）。"""

    type: int
    seq: int = 0
    timestamp: int = 0
    data: dict[str, Any] = field(default_factory=dict)

    def to_bytes(self) -> bytes:
        payload = json.dumps(self.data, ensure_ascii=False).encode("utf-8")
        # 控制包复用音频包头；samples 字段用来携带 payload 字节数（每个"样本"1 字节）。
        head = _HEADER.pack(
            MAGIC_AUDIO, VERSION, self.type, self.seq & 0xFFFF,
            self.timestamp & 0xFFFFFFFF, 0, 1, 8, len(payload),
        )
        return head + payload


def parse_packet(buf: bytes) -> tuple[AudioHeader, bytes] | None:
    """解析 UDP 包头 + payload。magic/version 不匹配时返回 None。"""
    if len(buf) < HEADER_SIZE:
        return None
    magic, version, ptype, seq, ts, rate, ch, bits, samples = _HEADER.unpack_from(buf, 0)
    if magic != MAGIC_AUDIO or version != VERSION:
        return None
    head = AudioHeader(version, ptype, seq, ts, rate, ch, bits, samples)
    return head, buf[HEADER_SIZE:]


def parse_control(buf: bytes) -> ControlPacket | None:
    """解析控制包；非控制包返回 None。"""
    parsed = parse_packet(buf)
    if parsed is None:
        return None
    head, payload = parsed
    if head.type == TYPE_PCM:
        return None
    data: dict[str, Any] = {}
    if payload:
        try:
            obj = json.loads(payload.decode("utf-8", "replace"))
            if isinstance(obj, dict):
                data = obj
        except (ValueError, UnicodeDecodeError):
            data = {}
    return ControlPacket(head.type, head.seq, head.timestamp, data)


def pack_tcp_frame(pcm: bytes) -> bytes:
    """把裸 PCM 封装成一个 TCP 音频帧。"""
    return _TCP_HEADER.pack(MAGIC_TCP, len(pcm)) + pcm


def parse_tcp_header(buf: bytes) -> int | None:
    """返回 TCP 帧的 payload 长度；头非法时返回 None。"""
    if len(buf) < TCP_HEADER_SIZE:
        return None
    magic, length = _TCP_HEADER.unpack_from(buf, 0)
    if magic != MAGIC_TCP:
        return None
    return length


def seq_distance(a: int, b: int) -> int:
    """uint16 序号 a 相对 b 的前向距离（a 在 b 之后为正）。"""
    return (a - b) & 0xFFFF


class LossCounter:
    """基于 uint16 序号的丢包/乱序统计。"""

    __slots__ = ("_last", "received", "lost", "late", "dup", "reordered")

    def __init__(self) -> None:
        self._last: int | None = None
        self.received = 0
        self.lost = 0
        self.late = 0
        self.dup = 0
        self.reordered = 0

    def update(self, seq: int) -> str:
        """登记一个包，返回 'ok' / 'dup' / 'late' / 'reordered'。"""
        self.received += 1
        if self._last is None:
            self._last = seq
            return "ok"
        dist = seq_distance(seq, self._last)
        if dist == 0:
            self.dup += 1
            return "dup"
        if dist > 0x8000:  # 回退过头 → 迟到包
            self.late += 1
            return "late"
        if dist == 1:
            self._last = seq
            return "ok"
        if dist > 1:
            # 中间有空档：可能乱序，也可能真丢包。稍后由 timeout 判定。
            self.lost += dist - 1
            self._last = seq
            return "ok"
        self.reordered += 1
        self._last = seq
        return "reordered"

    @property
    def loss_rate(self) -> float:
        total = self.received + self.lost
        return (self.lost / total) if total else 0.0

    def reset(self) -> None:
        self._last = None
        self.received = self.lost = self.late = self.dup = self.reordered = 0
