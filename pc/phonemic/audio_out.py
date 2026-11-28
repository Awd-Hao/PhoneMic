"""音频输出：把接收到的 PCM 送给 Windows 的一个输出设备。

默认使用 sounddevice（自带 PortAudio，无需另装驱动）。如果用户把输出设备选成
VB-Cable / VoiceMeeter 之类的虚拟声卡，其它程序（微信、OBS、Teams…）就能把
这个流当成"麦克风"来用。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np

try:
    import sounddevice as sd

    HAVE_SOUNDDEVICE = True
    IMPORT_ERROR = ""
except Exception as exc:  # pragma: no cover - 仅在缺 DLL 时发生
    sd = None  # type: ignore[assignment]
    HAVE_SOUNDDEVICE = False
    IMPORT_ERROR = str(exc)


#: 常见虚拟声卡的关键字，用于在设备列表里给出友好提示
VIRTUAL_DEVICE_HINTS = (
    "cable input",
    "vb-audio",
    "voicemeeter",
    "virtual audio",
    "virtual cable",
    "blackhole",
    "loopback",
)


@dataclass(slots=True)
class DeviceInfo:
    index: int
    name: str
    hostapi: str
    channels: int
    default_samplerate: int
    is_virtual: bool
    is_default: bool

    @property
    def label(self) -> str:
        marks = []
        if self.is_default:
            marks.append("系统默认")
        if self.is_virtual:
            marks.append("虚拟声卡")
        suffix = f"  [{'/'.join(marks)}]" if marks else ""
        return f"[{self.index}] {self.name}{suffix}（{short_api(self.hostapi)}）"


def short_api(api: str) -> str:
    """把驱动名缩短，列表里不至于被挤爆。"""
    low = api.lower()
    if "wasapi" in low:
        return "WASAPI"
    if "directsound" in low:
        return "DirectSound"
    if "wdm-ks" in low or "wdm/ks" in low:
        return "WDM-KS"
    if "mme" in low:
        return "MME"
    if "asio" in low:
        return "ASIO"
    return api or "?"


#: 同一设备被多套驱动重复列出时，优先保留哪一个（越靠前越优先）。
#: WASAPI 是现代后端，延迟和音质最好；MME 最老但兼容性最好，作为兜底。
_API_PRIORITY = ("wasapi", "wdm-ks", "directsound", "mme", "asio")


def _api_rank(api: str) -> int:
    low = api.lower()
    for i, key in enumerate(_API_PRIORITY):
        if key in low:
            return i
    return len(_API_PRIORITY)


#: 前缀相似度判定时要求的最短公共长度，避免 "speakers" 误吞 "speakers (usb)"
_PREFIX_MIN = 12

#: 这些驱动不参与"系统默认设备"的判定：WDM-KS/ASIO 是低层后端，其默认端点
#: 与用户在系统里看到的默认播放设备往往不是一回事。
_DEFAULT_APIS = ("mme", "wasapi", "directsound")


#: 这些名字是驱动层的伪设备/占位项，对用户没有意义
_JUNK_NAMES = ("microsoft sound mapper", "主声音驱动程序", "primary sound driver")
_JUNK_EXACT = ("output ()", "output", "speakers ()", "default output device")


def _is_junk(name: str) -> bool:
    low = name.lower().strip()
    if not low:
        return True
    if any(low.startswith(j) for j in _JUNK_NAMES):
        return True
    # 形如 "Output ()" / "Speakers ()" 这种没有真实名字的占位设备
    if any(low == j for j in _JUNK_EXACT):
        return True
    if low.endswith("()") or low.endswith("( )"):
        return True
    return False


def list_output_devices(dedupe: bool = True, hide_junk: bool = True,
                        prefer_apis: tuple[str, ...] | None = None) -> list[DeviceInfo]:
    """列出所有能播放的输出设备。

    默认去重：同一个物理声卡会被 MME / DirectSound / WASAPI / WDM-KS 各列一遍，
    这里每个物理设备只保留最合适的那一个（优先 WASAPI）。

    注意 MME 会把设备名**截断到 31 字符**（"P2511G+ (NVIDIA High Definition"），
    所以判定"同一设备"用前缀匹配，不能只比全名。

    :param dedupe: 是否去除同一设备的驱动重复项
    :param hide_junk: 是否隐藏 "Microsoft Sound Mapper"、"Output ()" 之类的占位设备
    :param prefer_apis: 保留的驱动，按优先级排列；None 表示默认只留 WASAPI
    """
    if not HAVE_SOUNDDEVICE:
        return []
    devices = sd.query_devices()
    hostapis = sd.query_hostapis()
    # sd.default.device 往往指向 MME 默认设备，不能用来判断 WASAPI 条目。
    # 收集各驱动声明的默认输出设备**原始名**（供跨驱动相似度比较），
    # 并排除 WDM-KS/ASIO 这类低层后端，避免冒出多个"系统默认"。
    default_names: list[str] = []
    default_index = None
    try:
        default_index = sd.default.device[1]
    except Exception:
        default_index = None
    for api in hostapis:
        api_name = str(api.get("name", "")).lower()
        if not any(k in api_name for k in _DEFAULT_APIS):
            continue
        d = api.get("default_output_device", -1)
        if isinstance(d, int) and d >= 0:
            try:
                default_names.append(str(devices[d].get("name", "")))
            except Exception:
                pass
    if default_index is not None and default_index >= 0:
        try:
            default_names.append(str(devices[default_index].get("name", "")))
        except Exception:
            pass

    result: list[DeviceInfo] = []
    for idx, dev in enumerate(devices):
        if dev.get("max_output_channels", 0) <= 0:
            continue
        name = str(dev.get("name", f"device {idx}"))
        api = ""
        try:
            api = str(hostapis[dev["hostapi"]]["name"])
        except Exception:
            pass
        low = name.lower()
        is_default = (idx == default_index) or any(
            _same_device(nm, name) for nm in default_names if nm
        )
        result.append(
            DeviceInfo(
                index=idx,
                name=name,
                hostapi=api,
                channels=int(dev.get("max_output_channels", 2)),
                default_samplerate=int(dev.get("default_samplerate", 48000) or 48000),
                is_virtual=any(h in low for h in VIRTUAL_DEVICE_HINTS),
                is_default=is_default,
            )
        )
    if hide_junk:
        result = [d for d in result if not _is_junk(d.name)]
    if not dedupe:
        return result

    wanted = prefer_apis if prefer_apis is not None else ("wasapi",)
    preferred: list[DeviceInfo] = []
    fallback: list[DeviceInfo] = []      # DirectSound / MME：同设备没有首选版本时补位
    last_resort: list[DeviceInfo] = []   # WDM-KS / ASIO：低层后端，再退一步才用
    for dev in result:
        low = dev.hostapi.lower()
        if any(k in low for k in wanted):
            preferred.append(dev)
        elif "wdm-ks" in low or "wdm/ks" in low or "asio" in low:
            last_resort.append(dev)
        else:
            fallback.append(dev)

    def dedupe_tier(devs: list[DeviceInfo]) -> list[DeviceInfo]:
        """层内按设备名去重：先到先得（设备按索引升序，默认设备天然靠前）。"""
        out: list[DeviceInfo] = []
        for dev in devs:
            if not any(_same_device(k.name, dev.name) for k in out):
                out.append(dev)
        return out

    # 关键：按**层级优先**合并。同一物理设备只要高优先级层里有，低优先级层就不再补位。
    # 不能按"名字更长者胜"这类启发式，那会无视 prefer_apis 的意图。
    merged: list[DeviceInfo] = []
    for tier in (preferred, fallback, last_resort):
        for dev in dedupe_tier(tier):
            if not any(_same_device(k.name, dev.name) for k in merged):
                merged.append(dev)
    return sorted(merged, key=lambda d: d.index)


def _same_device(a: str, b: str) -> bool:
    """判断两个设备名是否指向同一物理设备。

    直接对**原始名字**做字符级比较，因为 MME 会把名字截断（实测 31 字符），
    截断点常落在词中间（"…audio devi" vs "…audio device"），
    此时不能用 startswith 精确匹配，也不能靠删括号归一化（会误合并不同设备）。

    两条规则：
    1. 一个是另一个的**真前缀**且不是太短 → 同一设备（典型就是 MME 截断）。
       注意 MME 有时丢掉的不止几个字符（"…(S/PDIF) (High De" 比全名短 24 字符），
       所以这条不能叠加长度差限制。
    2. 否则看相似度：公共前缀占短名大部分且长度接近。
    """
    x = a.lower().strip()
    y = b.lower().strip()
    if not x or not y:
        return False
    if x == y:
        return True
    short, long = (x, y) if len(x) <= len(y) else (y, x)
    if len(short) >= 16 and long.startswith(short):
        return True
    if len(short) < _PREFIX_MIN:
        return False
    common = 0
    for ca, cb in zip(short, long):
        if ca != cb:
            break
        common += 1
    return common >= len(short) * 0.8 and len(long) - len(short) <= max(8, len(long) * 0.25)





def describe_backend() -> str:
    if not HAVE_SOUNDDEVICE:
        return f"sounddevice 不可用：{IMPORT_ERROR}"
    try:
        return f"sounddevice {sd.__version__} / PortAudio {sd.get_portaudio_version()[1]}"
    except Exception:
        return f"sounddevice {getattr(sd, '__version__', '?')}"


def to_stereo_i16(mono: np.ndarray) -> np.ndarray:
    """(N,) float32 [-1,1] → (N,2) int16，供立体声设备播放。"""
    clipped = np.clip(mono, -1.0, 1.0)
    ints = (clipped * 32767.0).astype(np.int16)
    return np.repeat(ints[:, None], 2, axis=1)


def open_best_output(device_index: int | None, requested_rate: int,
                     latency_ms: int) -> tuple["AudioOutput", list[str]]:
    """按回退链打开输出流，返回 (成功的 AudioOutput, 尝试记录)。

    为什么要回退：实测某些时刻开流会失败并报
        Unanticipated host error [PaErrorCode -9999]: 'GetNameFromCategory: usbTerminalGUID = ...'
    而同一设备稍后又能正常打开（音频端点被占用、驱动状态异常等都会这样）。
    早期版本一次失败就直接报错弹框，用户只能干瞪眼。

    尝试顺序（对用户越"无损"的越先）：
      1. 所选设备 + 配置的 latency
      2. 所选设备 + 默认 latency（自定义 latency 在部分驱动上不被接受）
      3. 同一物理设备的其它后端条目（MME / DirectSound 往往比 WASAPI 更皮实）
      4. 系统默认输出
    """
    attempts: list[str] = []

    def label(idx: int | None) -> str:
        if idx is None:
            return "系统默认输出"
        try:
            d = sd.query_devices(idx)
            return f"[{idx}] {d['name']}"
        except Exception:  # noqa: BLE001
            return f"[{idx}]（无效设备索引）"

    # 候选设备列表：所选设备优先，然后同一物理设备的其它后端条目
    candidates: list[int | None] = []
    if device_index is not None:
        candidates.append(device_index)
        try:
            for idx in _same_device_rows(device_index):
                candidates.append(idx)
        except Exception:  # noqa: BLE001
            pass
    else:
        candidates.append(None)
    candidates.append(None)   # 兜底：系统默认输出
    # 去重但保持顺序
    seen: set[int | None] = set()
    ordered: list[int | None] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            ordered.append(c)

    for cand in ordered:
        # 先试用户配置的 latency，再试"让 PortAudio 自己选默认缓冲"（传 latency=None）
        for lat in (latency_ms, None):
            out = AudioOutput(latency_ms=latency_ms)
            if lat is None:
                out.latency_override = None
            else:
                out.latency_override = lat
            tag = f"{label(cand)} @latency={lat if lat else '默认'}"
            try:
                out.open(cand, requested_rate)
                attempts.append(f"成功：{tag}")
                out.attempts = attempts
                return out, attempts
            except Exception as exc:  # noqa: BLE001
                attempts.append(f"失败：{tag} — {str(exc)[:120]}")
                try:
                    out.close()
                except Exception:  # noqa: BLE001
                    pass
    raise RuntimeError("所有输出设备都打不开：\n  " + "\n  ".join(attempts))


def _same_device_rows(device_index: int) -> list[int]:
    """找出与指定设备同一物理设备的其它后端条目索引（用于开流回退）。"""
    try:
        mine = sd.query_devices(device_index)
    except Exception:  # noqa: BLE001
        return []
    if mine.get("max_output_channels", 0) <= 0:
        return []
    name = str(mine.get("name", ""))
    out: list[int] = []
    for idx, d in enumerate(sd.query_devices()):
        if idx == device_index or d.get("max_output_channels", 0) <= 0:
            continue
        api = ""
        try:
            api = str(sd.query_hostapis()[d["hostapi"]]["name"]).lower()
        except Exception:  # noqa: BLE001
            pass
        if "wdm-ks" in api or "wdm/ks" in api:
            continue   # 低层后端在共享模式下不可用
        if _same_device(name, str(d.get("name", ""))):
            out.append(idx)
    return out


class Resampler:
    """极轻量的线性插值重采样（够用且零依赖，CPU 占用可忽略）。

    手机端采样率与 PC 输出设备采样率不一致时使用（例如 48k → 44.1k）。
    """

    def __init__(self, src_rate: int, dst_rate: int) -> None:
        self.src_rate = int(src_rate)
        self.dst_rate = int(dst_rate)
        self.enabled = self.src_rate != self.dst_rate and self.src_rate > 0 and self.dst_rate > 0
        self._tail: np.ndarray | None = None
        self._phase = 0.0
        self._ratio = (self.src_rate / self.dst_rate) if self.enabled else 1.0

    def reset(self) -> None:
        self._tail = None
        self._phase = 0.0

    def process(self, block: np.ndarray) -> np.ndarray:
        if not self.enabled or block.size == 0:
            return block
        if self._tail is not None and self._tail.size:
            x = np.concatenate((self._tail, block))
        else:
            x = block
        if x.size < 2:
            self._tail = x
            return np.zeros(0, dtype=np.float32)

        n_src = x.size
        # 本块覆盖的目标样本位置
        start = self._phase
        n_out = int(np.floor((n_src - 1 - start) / self._ratio)) + 1
        if n_out <= 0:
            self._tail = x
            return np.zeros(0, dtype=np.float32)
        pos = start + np.arange(n_out, dtype=np.float64) * self._ratio
        i0 = np.floor(pos).astype(np.int64)
        frac = (pos - i0).astype(np.float32)
        out = x[i0] * (1.0 - frac) + x[i0 + 1] * frac
        # 保留最后一个样本作为下次插值的左邻点
        self._phase = pos[-1] + self._ratio - (n_src - 1)
        self._tail = x[-1:].copy()
        return out.astype(np.float32)


class AudioOutput:
    """带环形缓冲的输出流。

    接收线程调用 :meth:`feed`，PortAudio 回调从缓冲区取数据。
    缓冲区欠载时输出静音，绝不阻塞接收线程。
    """

    def __init__(self, latency_ms: int = 60, target_rate: int = 48000) -> None:
        self._lock = threading.Lock()
        self._buf = np.zeros(0, dtype=np.float32)
        self._stream = None
        self._device_index: int | None = None
        self._device_rate = target_rate
        self._src_rate = target_rate
        self._channels = 2
        #: PortAudio 回调缓冲。它只用来吸收回调调度抖动，不需要大；
        #: 抗网络抖动是上面那层 jitter buffer 的职责，两者别叠加（会白白翻倍延迟）。
        self._latency_ms = max(10, int(latency_ms))
        self._resampler = Resampler(target_rate, target_rate)
        self.underruns = 0
        self.overflows = 0
        self.frames_played = 0
        self.latency_frames = 0
        #: 打开输出流时的尝试记录（成功/失败各次），用于把回退过程告诉用户
        self.attempts: list[str] = []
        #: None 表示不传 latency 参数，交给 PortAudio 选默认缓冲
        self.latency_override: int | None = latency_ms
        self._samples_per_ms = target_rate / 1000.0
        #: 只有"本该在放音"的时段才统计欠载，否则空闲时的空回调会灌满计数器
        self.count_underruns = False

    # ---------------------------------------------------------------- 设备
    @property
    def device_index(self) -> int | None:
        return self._device_index

    @property
    def device_rate(self) -> int:
        return self._device_rate

    def open(self, device_index: int | None, sample_rate: int, source_rate: int | None = None) -> None:
        """打开输出流。device_index=None 表示系统默认输出。"""
        if not HAVE_SOUNDDEVICE:
            raise RuntimeError(f"音频后端不可用：{IMPORT_ERROR}")
        self.close()
        if device_index is None:
            info = sd.query_devices(kind="output")
            device_index = None
            max_ch = int(info.get("max_output_channels", 2))
            rate = int(info.get("default_samplerate", sample_rate) or sample_rate)
        else:
            info = sd.query_devices(device_index)
            max_ch = int(info.get("max_output_channels", 2))
            rate = int(sample_rate)
            # 尽量用设备原生采样率，避免 WASAPI 共享模式下的重采样失真/爆音
            native = int(info.get("default_samplerate", rate) or rate)
            if abs(native - rate) > 1:
                rate = native
        if max_ch <= 0:
            raise RuntimeError("所选设备没有输出通道")
        self._channels = 2 if max_ch >= 2 else 1
        self._device_index = device_index
        self._device_rate = rate
        self._src_rate = int(source_rate or rate)
        self._resampler = Resampler(self._src_rate, self._device_rate)
        self._samples_per_ms = self._device_rate / 1000.0
        kwargs: dict = dict(
            samplerate=self._device_rate,
            blocksize=0,
            device=device_index,
            channels=self._channels,
            dtype="float32",
            callback=self._callback,
        )
        # latency_override=None 表示不传该参数，让 PortAudio 自己挑默认缓冲
        if self.latency_override is not None:
            kwargs["latency"] = self.latency_override / 1000.0
        self._stream = sd.OutputStream(**kwargs)
        self._stream.start()
        try:
            lat = self._stream.latency
            self.latency_frames = int(lat * self._device_rate) if isinstance(lat, (int, float)) else int(lat[1] * self._device_rate)
        except Exception:
            self.latency_frames = 0

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        with self._lock:
            self._buf = np.zeros(0, dtype=np.float32)

    @property
    def is_open(self) -> bool:
        return self._stream is not None and bool(getattr(self._stream, "active", False))

    # ------------------------------------------------------------- 数据通路
    def set_source_rate(self, rate: int) -> None:
        rate = int(rate)
        if rate > 0 and rate != self._src_rate:
            self._src_rate = rate
            self._resampler = Resampler(rate, self._device_rate)

    def feed(self, mono: np.ndarray) -> None:
        """接收线程投喂 float32 单声道数据。"""
        if mono.size == 0:
            return
        if self._resampler.enabled:
            mono = self._resampler.process(mono)
            if mono.size == 0:
                return
        limit = max(int(self._samples_per_ms * 400), self._device_rate // 2)  # 最多缓存 400ms
        with self._lock:
            if self._buf.size:
                self._buf = np.concatenate((self._buf, mono))
            else:
                self._buf = mono.copy()
            if self._buf.size > limit:
                drop = self._buf.size - limit
                # 丢弃最旧数据时，在接缝处做交叉淡化：直接硬切会造成波形跳变，
                # 听感就是"咔"的一声。丢帧本来就是降级路径，但不能额外制造杂音。
                keep = self._buf[drop:].copy()
                fade = self._fade_samples()
                tail = self._buf[max(0, drop - fade):drop]
                n = min(tail.size, keep.size, fade)
                if n >= 8:
                    fade_in = np.linspace(0.0, 1.0, n, dtype=np.float32)
                    keep[:n] = keep[:n] * fade_in + tail[-n:] * (1.0 - fade_in)
                self._buf = keep
                self.overflows += 1

    def _fade_samples(self) -> int:
        """交叉淡化用的样本数（约 2ms）。"""
        return max(8, int(self._device_rate * 0.002))

    def flush(self) -> None:
        with self._lock:
            self._buf = np.zeros(0, dtype=np.float32)
        self._resampler.reset()

    @property
    def buffered_ms(self) -> float:
        with self._lock:
            return self._buf.size / self._samples_per_ms if self._samples_per_ms else 0.0

    def _callback(self, outdata, frames, time_info, status) -> None:  # noqa: ANN001
        need = frames
        with self._lock:
            avail = self._buf.size
            if avail >= need:
                chunk = self._buf[:need]
                self._buf = self._buf[need:]
            elif avail > 0:
                chunk = np.zeros(need, dtype=np.float32)
                chunk[:avail] = self._buf
                self._buf = np.zeros(0, dtype=np.float32)
                if self.count_underruns:
                    self.underruns += 1
            else:
                chunk = np.zeros(need, dtype=np.float32)
                if self.count_underruns:
                    self.underruns += 1
        self.frames_played += need
        if self._channels == 2:
            outdata[:] = np.repeat(chunk[:, None], 2, axis=1)
        else:
            outdata[:, 0] = chunk

    # ------------------------------------------------------------------ 电平
    def level_snapshot(self) -> tuple[float, float]:
        """返回 (当前缓冲毫秒, 最近一次的峰值电平)。"""
        return self.buffered_ms, 0.0
