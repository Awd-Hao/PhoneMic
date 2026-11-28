"""PhoneMic PC 端 Tkinter 界面。

交互型小工具，单窗口搞定：选输出设备 → 开机监听 → 手机连上来 → 电平表动。
所有引擎调用都放到后台线程，避免绑定 socket/打开声卡时卡住界面。
"""

from __future__ import annotations

import json
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import APP_NAME, __version__
from .audio_out import HAVE_SOUNDDEVICE, IMPORT_ERROR
from .engine import Engine, EngineConfig, Stats, status_path
from . import vbcable


def config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    folder = Path(base) / APP_NAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "config.json"


def load_config() -> EngineConfig:
    """读取配置。任何解析失败都退回默认值，绝不因此让程序起不来。

    用 utf-8-sig 读：Windows PowerShell 的 Set-Content -Encoding UTF8 会写入 BOM，
    而带 BOM 的 JSON 会让 json.loads 直接报错（实测踩过——用户手工改配置就中招）。
    """
    cfg = EngineConfig()
    path = config_path()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return cfg
    try:
        raw = json.loads(text)
    except ValueError as exc:
        # 不静默：把损坏的配置改名保留，用户能自己看一眼，也避免反复报错
        try:
            path.with_suffix(".json.bad").write_text(text, encoding="utf-8")
        except OSError:
            pass
        print(f"[警告] 配置文件无法解析（{exc}），已改用默认设置；"
              f"原文件备份为 {path.with_suffix('.json.bad').name}")
        return cfg
    if not isinstance(raw, dict):
        return cfg
    for key, value in raw.items():
        if hasattr(cfg, key):
            current = getattr(cfg, key)
            try:
                setattr(cfg, key, type(current)(value) if current is not None else value)
            except (TypeError, ValueError):
                setattr(cfg, key, value)
    if cfg.device_index is not None and not isinstance(cfg.device_index, int):
        cfg.device_index = None
    if not isinstance(cfg.device_name, str):
        cfg.device_name = ""
    return cfg


def save_config(cfg: EngineConfig) -> None:
    try:
        config_path().write_text(
            json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


class Tooltip:
    """极简悬浮提示（tkinter 没有内置的）。"""

    def __init__(self, widget: tk.Widget, text: str, delay: int = 400) -> None:
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after: str | None = None
        self._tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:  # noqa: ANN001
        self._cancel()
        self._after = self.widget.after(self.delay, self._show)

    def _cancel(self) -> None:
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except Exception:  # noqa: BLE001
                pass
            self._after = None

    def _show(self) -> None:
        if self._tip is not None or not self.text:
            return
        try:
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            tk.Label(
                tip, text=self.text, justify="left", background="#ffffe0",
                relief="solid", borderwidth=1, wraplength=300, padx=6, pady=3,
            ).pack()
            self._tip = tip
        except Exception:  # noqa: BLE001
            self._tip = None

    def _hide(self, _event=None) -> None:  # noqa: ANN001
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._tip = None


def detect_profile(cfg: EngineConfig) -> str:
    """按当前缓冲设置反推它在哪个档位，让界面单选框显示正确。"""
    for name, pre, cb in (("low", 50, 12), ("balanced", 120, 20), ("stable", 250, 30)):
        if cfg.prebuffer_ms == pre and cfg.callback_latency_ms == cb:
            return name
    return "custom"


class App:
    def __init__(self, root: tk.Tk, cfg: EngineConfig, autostart: bool = False) -> None:
        self.root = root
        self.cfg = cfg
        self.engine = Engine(cfg, log=self._log_threadsafe)
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.devices: list = []
        self._stats = Stats()
        self._busy = False
        self._installing = False

        root.title(f"{APP_NAME} PC {__version__} — 手机当电脑麦克风")
        root.geometry("760x720")
        root.minsize(700, 640)

        self._build_ui()
        self.refresh_devices()
        self._show_backend()
        self._pump_logs()
        self._pump_stats()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        if autostart:
            root.after(300, self.toggle)

    # ------------------------------------------------------------------ 布局
    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 6}
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        # ---- 状态区 ----
        box = ttk.LabelFrame(outer, text="状态", padding=8)
        box.pack(fill="x", **pad)
        self.var_status = tk.StringVar(value="未监听")
        self.var_peer = tk.StringVar(value="手机：—")
        self.var_chan = tk.StringVar(value="通道：—")
        self.var_rate = tk.StringVar(value="采样率：—")
        self.var_loss = tk.StringVar(value="丢包：—")
        self.var_ip = tk.StringVar(value=self._ip_text())
        self._last_ip_shown = ""
        self._ip_tick = 0
        ttk.Label(box, textvariable=self.var_status, font=("Segoe UI", 11, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(box, textvariable=self.var_peer).grid(row=1, column=0, sticky="w", pady=2)
        ttk.Label(box, textvariable=self.var_chan).grid(row=1, column=1, sticky="w")
        ttk.Label(box, textvariable=self.var_rate).grid(row=2, column=0, sticky="w", pady=2)
        ttk.Label(box, textvariable=self.var_loss).grid(row=2, column=1, sticky="w")
        ttk.Label(box, textvariable=self.var_ip, foreground="#1a5fb4").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )
        self.var_hint = tk.StringVar(value="")
        ttk.Label(box, textvariable=self.var_hint, foreground="#a35200", wraplength=690, justify="left").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )

        # ---- 设备区 ----
        dev = ttk.LabelFrame(outer, text="输出设备（想给别的软件当麦克风，就选 VB-Cable / VoiceMeeter 的输入）", padding=8)
        dev.pack(fill="x", **pad)
        self.var_device = tk.StringVar()
        self.combo = ttk.Combobox(dev, textvariable=self.var_device, state="readonly", width=78)
        self.combo.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.combo.bind("<<ComboboxSelected>>", lambda _e: self.on_device_change())
        ttk.Button(dev, text="刷新", width=8, command=self.refresh_devices).grid(row=0, column=1)
        dev.columnconfigure(0, weight=1)
        row2 = ttk.Frame(dev)
        row2.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Button(row2, text="打开 Windows 声音设置", command=self.open_sound_settings).pack(side="left")
        self.var_show_all = tk.BooleanVar(value=self.cfg.show_all_devices)
        chk = ttk.Checkbutton(
            row2, text="显示全部设备（含各驱动的重复项）",
            variable=self.var_show_all, command=self.on_show_all,
        )
        chk.pack(side="left", padx=(12, 0))
        Tooltip(chk, "同一块声卡会被 MME / DirectSound / WASAPI / WDM-KS 各列一遍，\n"
                     "默认只保留最合适的那个（优先 WASAPI）。\n"
                     "只有在默认设备无法出声或卡顿时才需要打开这个开关换一个驱动试试。")

        # ---- 虚拟声卡状态 + 一键安装 ----
        self.var_vb = tk.StringVar(value="正在检测虚拟声卡…")
        self.lbl_vb = tk.Label(
            dev, textvariable=self.var_vb, anchor="w", justify="left",
            padx=10, pady=6, wraplength=700, background="#fff4e5", foreground="#8a4b00",
        )
        self.lbl_vb.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.btn_vb = ttk.Button(
            dev, text="一键安装虚拟声卡", width=20, command=self.on_install_vbcable
        )
        self.btn_vb.grid(row=3, column=0, sticky="w", pady=(6, 0))
        Tooltip(self.btn_vb, "自动下载官方 VB-Cable、校验数字签名并静默安装。\n"
                             "装好后微信 / OBS / 会议软件就能把手机当麦克风。\n"
                             "需要管理员权限；若当前不是管理员，会弹一次 UAC 确认。")

        # ---- 控制区 ----
        ctl = ttk.LabelFrame(outer, text="控制", padding=8)
        ctl.pack(fill="x", **pad)
        self.btn_toggle = ttk.Button(ctl, text="开始监听", command=self.toggle, width=14)
        self.btn_toggle.grid(row=0, column=0, rowspan=2, padx=(0, 12), sticky="ns")

        ttk.Label(ctl, text="音量").grid(row=0, column=1, sticky="w")
        self.var_vol = tk.DoubleVar(value=self.cfg.volume)
        self.scale_vol = ttk.Scale(
            ctl, from_=0.0, to=3.0, variable=self.var_vol, command=self.on_volume, length=200
        )
        self.scale_vol.grid(row=0, column=2, sticky="w", padx=6)
        self.var_vol_text = tk.StringVar(value="100%")
        ttk.Label(ctl, textvariable=self.var_vol_text, width=6).grid(row=0, column=3, sticky="w")

        self.var_mute = tk.BooleanVar(value=False)
        ttk.Checkbutton(ctl, text="静音", variable=self.var_mute, command=self.on_mute).grid(
            row=0, column=4, padx=10
        )

        ttk.Label(ctl, text="预缓冲").grid(row=1, column=1, sticky="w", pady=(6, 0))
        self.var_pre = tk.IntVar(value=self.cfg.prebuffer_ms)
        self.scale_pre = ttk.Scale(
            ctl, from_=20, to=300, variable=self.var_pre, command=self.on_buffer, length=200
        )
        self.scale_pre.grid(row=1, column=2, sticky="w", padx=6, pady=(6, 0))
        self.var_pre_text = tk.StringVar(value=f"{self.cfg.prebuffer_ms} ms")
        ttk.Label(ctl, textvariable=self.var_pre_text, width=8).grid(row=1, column=3, columnspan=2, sticky="w", pady=(6, 0))
        ctl.columnconfigure(5, weight=1)

        # ---- 延迟档位 ----
        ttk.Label(ctl, text="延迟档位").grid(row=2, column=1, sticky="w", pady=(8, 0))
        self.var_profile = tk.StringVar(value=detect_profile(self.cfg))
        prof = ttk.Frame(ctl)
        prof.grid(row=2, column=2, columnspan=3, sticky="w", pady=(8, 0))
        for value, text, tip in (
            ("low", "低延迟", "游戏开麦：约 50-80ms，WiFi 差时可能轻微卡顿"),
            ("balanced", "均衡", "默认：约 120-160ms，日常够用"),
            ("stable", "稳定", "语音转文字最稳：约 250-300ms，几乎不卡"),
        ):
            rb = ttk.Radiobutton(
                prof, text=text, value=value, variable=self.var_profile,
                command=self.on_profile,
            )
            rb.pack(side="left", padx=(0, 10))
            Tooltip(rb, tip)

        # ---- 电平/缓冲 ----
        meter = ttk.LabelFrame(outer, text="电平 / 缓冲", padding=8)
        meter.pack(fill="x", **pad)
        self.canvas = tk.Canvas(meter, height=34, bg="#101418", highlightthickness=0)
        self.canvas.grid(row=0, column=0, columnspan=3, sticky="ew")
        self.canvas.bind("<Configure>", lambda _e: self._draw_meter())
        self.var_buf = tk.StringVar(value="缓冲 0 ms")
        ttk.Label(meter, textvariable=self.var_buf, width=18).grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.var_under = tk.StringVar(value="欠载 0")
        ttk.Label(meter, textvariable=self.var_under, width=18).grid(row=1, column=1, sticky="w", pady=(4, 0))
        self.var_drop = tk.StringVar(value="溢出 0")
        ttk.Label(meter, textvariable=self.var_drop, width=18).grid(row=1, column=2, sticky="w", pady=(4, 0))
        self.var_lat = tk.StringVar(value="估算延迟 —")
        ttk.Label(meter, textvariable=self.var_lat, width=26, foreground="#1a5fb4").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(2, 0)
        )
        meter.columnconfigure(0, weight=1)
        meter.columnconfigure(1, weight=1)
        meter.columnconfigure(2, weight=1)

        # ---- 日志 ----
        logbox = ttk.LabelFrame(outer, text="日志", padding=6)
        logbox.pack(fill="both", expand=True, **pad)
        self.txt = tk.Text(logbox, height=8, wrap="word", state="disabled", bg="#0f1115", fg="#c8d0da")
        sb = ttk.Scrollbar(logbox, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # ------------------------------------------------------------- 引擎调用
    def _run_async(self, fn, *args) -> None:
        """把可能阻塞的操作丢到后台线程，结束后回到主线程刷新。"""
        if self._busy:
            return
        self._busy = True
        self.btn_toggle.state(["disabled"])

        def worker() -> None:
            try:
                fn(*args)
            except Exception as exc:  # noqa: BLE001
                self.log(f"[错误] {exc}")
                self.root.after(0, lambda: messagebox.showerror(APP_NAME, str(exc)))
            finally:
                self.root.after(0, self._after_async)

        threading.Thread(target=worker, daemon=True).start()

    def _after_async(self) -> None:
        self._busy = False
        self.btn_toggle.state(["!disabled"])
        self._sync_button()
        self.refresh_devices(keep_selection=True)

    def _sync_button(self) -> None:
        self.btn_toggle.configure(text="停止监听" if self.engine.running else "开始监听")

    def toggle(self) -> None:
        if self.engine.running:
            self._run_async(self.engine.stop)
            self.log("正在停止…")
        else:
            self.cfg.device_index, self.cfg.device_name = self._selected_device()
            self._run_async(self.engine.start)

    def on_volume(self, _value: str = "") -> None:
        self.engine.set_volume(float(self.var_vol.get()))
        self.var_vol_text.set(f"{int(float(self.var_vol.get()) * 100)}%")

    def on_mute(self) -> None:
        self.engine.set_mute(bool(self.var_mute.get()))

    def on_buffer(self, _value: str = "") -> None:
        pre = int(float(self.var_pre.get()))
        self.var_pre_text.set(f"{pre} ms")
        # 目标水位保持在预缓冲以内，避免一开声就欠载
        self.engine.set_buffer(pre, max(20, pre - 20))
        self.var_profile.set("custom")

    def on_profile(self) -> None:
        profile = self.var_profile.get()
        self.engine.set_latency_profile(profile)
        self.var_pre.set(self.engine.config.prebuffer_ms)
        self.var_pre_text.set(f"{self.engine.config.prebuffer_ms} ms")
        self.log(f"延迟档位 → {profile}（预缓冲 {self.engine.config.prebuffer_ms} ms，"
                 f"声卡回调缓冲 {self.engine.config.callback_latency_ms} ms）")
        if not self.engine.running:
            self.log("提示：档位在下次开始监听时生效")

    def on_device_change(self) -> None:
        index, name = self._selected_device()
        if index == self.cfg.device_index and name == self.cfg.device_name:
            return
        self.cfg.device_index, self.cfg.device_name = index, name
        if self.engine.running:
            self.log(f"切换输出设备 → {name or index}")
            self._run_async(self.engine.switch_device, index, name)
        else:
            self.log(f"已选择输出设备：{name or index}")

    def _selected_device(self) -> tuple[int | None, str]:
        raw = self.var_device.get()
        if not raw:
            return None, ""
        for dev in self.devices:
            if dev.label == raw:
                if dev.index == 0 and "Sound Mapper" in dev.name:
                    return None, dev.name
                return dev.index, dev.name
        return self.cfg.device_index, self.cfg.device_name

    # ------------------------------------------------------------------ 刷新
    def _ip_text(self) -> str:
        ips = Engine.local_ips()
        if not ips:
            return "本机 IP：未检测到（检查是否已连局域网/热点）"
        return "手机要连的 IP：" + ips[0] + (f"（另有 {'、'.join(ips[1:])}）" if len(ips) > 1 else "")

    def _refresh_ip(self) -> None:
        """定期刷新 IP 显示。

        换 WiFi / 热点重启 / DHCP 续约失败都会让本机 IP 变化（实测从
        192.168.20.31 变成 192.168.5.7）。长期开着界面时不刷新的话，
        用户按屏幕上那个过期地址去填手机，就会"昨天还好好的，今天连不上"。
        一旦发现 IP 变了，顺便把新地址打进日志提醒一句。
        """
        self._ip_tick += 1
        if self._ip_tick % 20 != 0:      # 每 20 次 ≈ 5 秒查一次
            return
        text = self._ip_text()
        if text != self.var_ip.get():
            old = self.var_ip.get()
            self.var_ip.set(text)
            if old and "未检测到" not in old:
                self.log(f"本机 IP 已变化：{old} → {text}，请把手机端的 IP 改成新地址")

    def refresh_devices(self, keep_selection: bool = False) -> None:
        try:
            self.devices = Engine.devices(dedupe=not self.var_show_all.get())
        except Exception as exc:  # noqa: BLE001
            self.log(f"[错误] 无法枚举音频设备：{exc}")
            self.devices = []
        labels = [d.label for d in self.devices]
        self.combo.configure(values=labels)
        target = self.cfg.device_index
        chosen = ""
        for dev in self.devices:
            if target is not None and dev.index == target:
                chosen = dev.label
                break
        if not chosen:
            for dev in self.devices:
                if dev.is_default:
                    chosen = dev.label
                    break
        if not chosen and labels:
            chosen = labels[0]
        if chosen:
            self.var_device.set(chosen)
            self.cfg.device_index, self.cfg.device_name = self._selected_device()
        raw_count = len(Engine.devices(dedupe=False))
        hidden = raw_count - len(self.devices)
        if hidden > 0 and not self.var_show_all.get():
            self.log(f"设备列表已合并重复项：{raw_count} → {len(self.devices)}（同一块声卡被多套驱动重复列出）")
        virtuals = [d for d in self.devices if d.is_virtual]
        self._refresh_virtual_ui(virtuals)

    def _refresh_virtual_ui(self, virtuals=None) -> None:
        """根据设备列表刷新"虚拟声卡"提示条：有就显示状态，没有就露出安装按钮。"""
        if virtuals is None:
            virtuals = [d for d in self.devices if d.is_virtual]
        if virtuals:
            dev = vbcable.cable_output_device(self.devices) or virtuals[0]
            self.var_vb.set(
                f"✔ 已检测到虚拟声卡：{dev.name} —— 其它软件请把麦克风选成它的输出端"
                f"（VB-Cable 对应 CABLE Output）"
            )
            self.lbl_vb.configure(background="#e8f5e9", foreground="#1b5e20")
            self.btn_vb.grid_remove()
        else:
            self.var_vb.set(
                "未检测到虚拟声卡。要在微信 / OBS / 会议软件里把手机当麦克风，"
                "需要先安装一个（免费，可一键完成）。"
            )
            self.lbl_vb.configure(background="#fff4e5", foreground="#8a4b00")
            self.btn_vb.grid()
            if not self._installing:
                self.btn_vb.state(["!disabled"])

    def on_install_vbcable(self) -> None:
        """下载并安装 VB-Cable。耗时操作放后台线程，避免界面假死。"""
        if self._installing:
            return
        if not messagebox.askyesno(
            APP_NAME,
            "将下载并安装 VB-Audio Virtual Cable（免费虚拟声卡）。\n\n"
            "· 安装包来自 vb-audio.com 官网，会先校验数字签名再安装\n"
            "· 需要管理员权限；若当前不是管理员，会弹一次 UAC 确认\n"
            "· 安装期间会先停止当前监听\n\n"
            "继续吗？",
            parent=self.root,
        ):
            return

        self._installing = True
        self.btn_vb.state(["disabled"])
        self.var_vb.set("正在安装虚拟声卡…（下载、签名校验、安装，约 1–2 分钟）")
        self.log("开始安装虚拟声卡…")

        def worker() -> None:
            ok, msg = False, ""
            try:
                if self.engine.running:
                    self.engine.stop()
                ok, msg = vbcable.install(progress=self._log_threadsafe)
            except Exception as exc:  # noqa: BLE001
                msg = f"安装过程出错：{exc}"
            self.root.after(0, lambda: self._after_install(ok, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _after_install(self, ok: bool, msg: str) -> None:
        self._installing = False
        self.btn_vb.state(["!disabled"])
        for line in msg.splitlines():
            self.log(line)
        self.refresh_devices(keep_selection=True)
        if ok:
            self._select_cable()
            messagebox.showinfo(APP_NAME, msg, parent=self.root)
        else:
            messagebox.showwarning(APP_NAME, msg, parent=self.root)

    def _select_cable(self) -> None:
        """安装成功后把输出设备切到 CABLE Input，省得用户再去列表里找。"""
        dev = vbcable.cable_output_device(self.devices, strict=True)
        if dev is None:
            return
        self.var_device.set(dev.label)
        self.cfg.device_index, self.cfg.device_name = dev.index, dev.name
        self.log(f"输出设备已切换到虚拟声卡：{dev.name}")

    def on_show_all(self) -> None:
        self.cfg.show_all_devices = bool(self.var_show_all.get())
        self.var_device.set("")
        self.refresh_devices()
        self.log("已切换为显示全部设备（含重复项）" if self.cfg.show_all_devices
                 else "已恢复合并重复项的设备列表")

    def _show_backend(self) -> None:
        self.log(f"{APP_NAME} PC {__version__}")
        if HAVE_SOUNDDEVICE:
            self.log(f"音频后端：{Engine.backend_info()}")
        else:
            self.log(f"[错误] 音频后端不可用：{IMPORT_ERROR}")
            self.var_status.set("音频后端不可用")
        self.log(f"配置文件：{config_path()}")
        self.log("用法：手机装 PhoneMic APK → 填本机 IP → 点开始，然后这里点“开始监听”。")

    def open_sound_settings(self) -> None:
        try:
            os.startfile("ms-settings:sound")  # noqa: S606
        except OSError:
            self.log("无法打开系统声音设置，请手动打开 设置 → 系统 → 声音")

    # ------------------------------------------------------------------ 日志
    def log(self, msg: str) -> None:
        import time

        stamp = time.strftime("%H:%M:%S")
        self.log_queue.put(f"[{stamp}] {msg}")

    def _log_threadsafe(self, msg: str) -> None:
        self.log(msg)

    def _pump_logs(self) -> None:
        wrote = False
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.txt.configure(state="normal")
            self.txt.insert("end", line + "\n")
            wrote = True
        if wrote:
            self.txt.see("end")
            self.txt.configure(state="disabled")
        self.root.after(200, self._pump_logs)

    # ------------------------------------------------------------------ 统计
    def _pump_stats(self) -> None:
        st = self.engine.snapshot()
        self._stats = st
        if not self.engine.running:
            self.var_status.set("未监听")
        elif st.connected:
            self.var_status.set(f"● 已连接（{st.channel}）正在接收音频")
        else:
            self.var_status.set("○ 监听中，等待手机连接…")
        self.var_peer.set(f"手机：{st.peer_device or '—'}" + (f"  {st.peer}" if st.peer else ""))
        self.var_chan.set(f"通道：{st.channel or '—'}")
        self.var_rate.set(f"采样率：{st.source_rate or '—'} Hz")
        self.var_loss.set(
            f"丢包：{st.lost}（{st.loss_rate * 100:.1f}%）  乱序/迟到 {st.late}"
            + (f"  已补偿 {st.concealed}" if st.concealed else "")
        )
        self.var_buf.set(f"缓冲 {st.buffered_ms:.0f} ms")
        self.var_under.set(f"欠载 {st.underruns}")
        self.var_drop.set(f"溢出 {st.overflows}")
        if st.connected:
            # 估算：抖动缓冲水位 + 声卡回调缓冲。这是"手机听到声音"到"PC 输出"的实际等待。
            total = max(st.buffered_ms, self.engine.config.target_ms) + st.callback_latency_ms
            self.var_lat.set(f"估算延迟 ≈{total:.0f} ms（声卡 {st.callback_latency_ms:.0f}）")
        else:
            self.var_lat.set("估算延迟 —")
        # 状态文件由 Engine.snapshot() 统一落盘（每 1 秒一次），这里不再重复写
        self._refresh_ip()
        self._draw_meter()
        self.root.after(250, self._pump_stats)

    def _draw_meter(self) -> None:
        c = self.canvas
        c.delete("all")
        w = max(c.winfo_width(), 10)
        h = max(c.winfo_height(), 10)
        level = max(0.0, min(1.0, self._stats.level * 3.0))
        peak = max(0.0, min(1.0, self._stats.peak))
        c.create_rectangle(0, 0, w, h, fill="#101418", outline="")
        # 分段电平条
        seg = 44
        gap = 2
        segw = max(2.0, (w - gap * (seg - 1)) / seg)
        for i in range(seg):
            frac = (i + 1) / seg
            x0 = i * (segw + gap)
            color = "#1e2430"
            if frac <= level:
                if frac > 0.9:
                    color = "#e01b24"
                elif frac > 0.72:
                    color = "#f5c211"
                else:
                    color = "#26a269"
            c.create_rectangle(x0, 6, x0 + segw, h - 6, fill=color, outline="")
        if peak > 0:
            x = min(w - 2, peak * w)
            c.create_line(x, 0, x, h, fill="#ffffff", width=2)

    def on_close(self) -> None:
        try:
            self.cfg.volume = float(self.var_vol.get())
            self.cfg.prebuffer_ms = int(float(self.var_pre.get()))
            save_config(self.cfg)
        except Exception:  # noqa: BLE001
            pass
        # 删掉运行态快照，避免自检读到"正在监听"的残留状态
        try:
            status_path().unlink(missing_ok=True)
        except OSError:
            pass
        if self.engine.running:
            threading.Thread(target=self.engine.stop, daemon=True).start()
        self.root.after(120, self.root.destroy)


def run(cfg: EngineConfig | None = None, autostart: bool = False) -> int:
    if cfg is None:
        cfg = load_config()
    root = tk.Tk()
    try:
        # 高 DPI 下界面不至于糊
        from ctypes import windll

        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    style = ttk.Style()
    for theme in ("vista", "winnative", "clam"):
        if theme in style.theme_names():
            style.theme_use(theme)
            break
    App(root, cfg, autostart=autostart)
    root.mainloop()
    return 0
