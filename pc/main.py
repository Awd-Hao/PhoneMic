"""PhoneMic PC 端入口。

无参数运行 = 打开界面。
带 ``--headless`` 运行 = 纯命令行接收（适合做服务/开机自启）。
"""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # 支持直接 python main.py 运行
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from phonemic import APP_NAME, __version__  # noqa: E402
from phonemic.engine import Engine, EngineConfig  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="PhoneMic",
        description="把安卓手机的麦克风通过网络变成这台电脑的麦克风输入。",
    )
    p.add_argument("--version", action="version", version=f"{APP_NAME} PC {__version__}")
    p.add_argument("--headless", action="store_true", help="不显示界面，只在命令行里接收")
    p.add_argument("--autostart", action="store_true", help="启动界面后立刻开始监听")
    p.add_argument("--device", type=int, default=None, help="输出设备索引（--list-devices 可查）")
    p.add_argument("--list-devices", action="store_true", help="列出所有音频输出设备后退出")
    p.add_argument("--install-vbcable", action="store_true",
                   help="检测并一键安装 VB-Audio Virtual Cable（虚拟声卡）")
    p.add_argument("--all-devices", action="store_true",
                   help="列出设备时不合并重复项（默认合并同一设备的多套驱动条目）")
    p.add_argument("--port", type=int, default=None, help="UDP 音频端口（默认 47777）")
    p.add_argument("--tcp-port", type=int, default=None, help="TCP 音频端口（默认 47778）")
    p.add_argument("--auth", default=None, help="配对码；设置后手机端必须填同样的值")
    p.add_argument("--volume", type=float, default=None, help="音量倍率，默认 1.0")
    p.add_argument("--prebuffer", type=int, default=None, help="预缓冲毫秒，默认 120（卡顿时加大）")
    return p


def cmd_list_devices(show_all: bool = False) -> int:
    print(f"音频后端：{Engine.backend_info()}")
    print(f"本机 IP：{', '.join(Engine.local_ips()) or '未检测到'}")
    raw = Engine.devices(dedupe=False)
    devs = Engine.devices(dedupe=not show_all)
    print(f"\n输出设备（{len(devs)} 项" +
          (f"，原始 {len(raw)} 项" if len(raw) != len(devs) else "") + "）：")
    for dev in devs:
        print(f"  {dev.label}")
        if dev.is_virtual:
            print(f"      ↑ 虚拟声卡，适合让其它软件当麦克风用")
    if len(raw) != len(devs):
        print(f"\n（已合并 {len(raw) - len(devs)} 个重复条目：同一块声卡被多套驱动重复列出；"
              f"加 --all-devices 可查看全部）")
    virtuals = [d for d in Engine.devices(dedupe=False) if d.is_virtual]
    if not virtuals:
        print("\n未检测到虚拟声卡。运行  python main.py --install-vbcable  可一键安装，")
        print("或点界面上的「一键安装虚拟声卡」。装好后会出现 “CABLE Input”，")
        print("选它即可让微信/OBS/语音识别软件把手机当麦克风用。")
    return 0


def cmd_install_vbcable() -> int:
    from phonemic.vbcable import has_virtual_output, install

    if has_virtual_output():
        print("已检测到虚拟声卡，无需安装。")
        return 0
    ok, msg = install(progress=lambda m: print(f"[vbcable] {m}", flush=True))
    print(msg)
    return 0 if ok else 1


def cmd_headless(cfg: EngineConfig) -> int:
    stop = {"flag": False}

    def on_signal(_signum, _frame):  # noqa: ANN001
        stop["flag"] = True

    signal.signal(signal.SIGINT, on_signal)
    try:
        signal.signal(signal.SIGTERM, on_signal)
    except (AttributeError, ValueError):
        pass

    engine = Engine(cfg, log=lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True))
    engine.start()
    print(f"[{APP_NAME}] 监听中：UDP {cfg.udp_port} / TCP {cfg.tcp_port}，Ctrl+C 退出")
    print(f"本机 IP：{', '.join(Engine.local_ips())}")
    last_print = 0.0
    try:
        while not stop["flag"]:
            time.sleep(0.25)
            st = engine.snapshot()
            now = time.time()
            if now - last_print >= 2.0:
                last_print = now
                bar_len = int(min(1.0, st.level * 4.0) * 20)
                bar = "█" * bar_len + "·" * (20 - bar_len)
                state = f"{st.channel} {st.peer_device or st.peer}" if st.connected else "等待手机连接"
                print(
                    f"  {state:<28} [{bar}] 包 {st.packets:<7} 丢 {st.lost:<5} "
                    f"缓冲 {st.buffered_ms:5.0f}ms 欠载 {st.underruns}",
                    flush=True,
                )
    finally:
        engine.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.install_vbcable:
        return cmd_install_vbcable()

    if args.list_devices:
        return cmd_list_devices(show_all=args.all_devices)

    from phonemic.gui import load_config

    cfg = load_config()
    if args.device is not None:
        cfg.device_index = args.device
        cfg.device_name = ""
    if args.port is not None:
        cfg.udp_port = args.port
    if args.tcp_port is not None:
        cfg.tcp_port = args.tcp_port
    if args.auth is not None:
        cfg.auth_code = args.auth
    if args.volume is not None:
        cfg.volume = args.volume
    if args.prebuffer is not None:
        cfg.prebuffer_ms = args.prebuffer

    if args.headless:
        return cmd_headless(cfg)

    from phonemic.gui import run

    return run(cfg, autostart=args.autostart)


if __name__ == "__main__":
    raise SystemExit(main())
