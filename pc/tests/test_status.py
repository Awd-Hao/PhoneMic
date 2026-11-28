"""运行态快照的自测：status.json 是否被正确写入、手机连接状态是否准确。

为什么需要它：healthcheck 依赖 status.json 判断"手机连上没有"，
而"有没有音频在流动"是个时间敏感状态（1.5 秒窗口），一次性手工验证容易误判——
实测就踩过：推流停止 2 秒后再查，connected 已经是 false，看起来像 bug，其实是对的。

用法：
    python tests/test_status.py                     # 自己拉起 PhoneMic.exe headless
    python tests/test_status.py --python            # 用源码方式起（需要能监听端口）
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonemic import protocol as P  # noqa: E402
from phonemic.engine import status_path  # noqa: E402

PASS, FAIL = "  [PASS]", "  [FAIL]"
_failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global _failures
    print(f"{PASS if ok else FAIL} {name}" + (f"  — {detail}" if detail else ""))
    if not ok:
        _failures += 1


def read_status(max_age: float = 5.0) -> dict:
    p = status_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if time.time() - float(data.get("updated", 0)) > max_age:
        return {}
    return data


def stream_phone(seconds: float, udp_port: int = 47777) -> int:
    """模拟手机推流；返回发送包数。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    hello = P.ControlPacket(P.TYPE_HELLO, data={"device": "状态测试机", "sample_rate": 48000,
                                               "frame_ms": 10, "channel": "udp"})
    sock.sendto(hello.to_bytes(), ("127.0.0.1", udp_port))
    rate, fs = 48000, 480
    t0 = time.monotonic()
    i = 0
    while time.monotonic() - t0 < seconds:
        tgt = t0 + i * 0.010
        now = time.monotonic()
        if now < tgt:
            time.sleep(min(0.002, tgt - now))
        tt = (np.arange(fs) + i * fs) / rate
        wave = (np.sin(2 * np.pi * 440 * tt) * 0.5 * 32767).astype(np.int16)
        head = P._HEADER.pack(P.MAGIC_AUDIO, P.VERSION, P.TYPE_PCM, i & 0xFFFF,
                              int((time.monotonic() - t0) * 1000), rate, 1, 16, fs)
        sock.sendto(head + wave.tobytes(), ("127.0.0.1", udp_port))
        i += 1
    sock.close()
    return i


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", action="store_true", help="用源码方式启动而不是 exe")
    args = ap.parse_args()

    print("PhoneMic 运行态快照自测")
    sp = status_path()
    print(f"  快照文件: {sp}")

    # 干净起点
    if sp.exists():
        sp.unlink()
    proc = None
    repo = Path(__file__).resolve().parents[1]
    if args.python:
        proc = subprocess.Popen([sys.executable, str(repo / "main.py"), "--headless"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        exe = repo / "dist" / "PhoneMic" / "PhoneMic.exe"
        if not exe.exists():
            print(f"  [FAIL] 找不到 {exe}，先运行 build_exe.ps1")
            return 1
        proc = subprocess.Popen([str(exe), "--headless"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    try:
        print("\n== 1. 启动后应写出快照，且标记为未连接 ==")
        deadline = time.time() + 15
        snap = {}
        while time.time() < deadline:
            snap = read_status()
            if snap:
                break
            time.sleep(0.5)
        check("status.json 已生成", bool(snap), str(sp) if snap else "文件不存在或被判定为过期")
        if not snap:
            return 1
        check("running 为 true", snap.get("running") is True, str(snap.get("running")))
        check("connected 为 false（手机还没连）", snap.get("connected") is False,
              str(snap.get("connected")))
        check("记录了输出设备", bool(snap.get("device")), str(snap.get("device")))

        print("\n== 2. 推流期间 connected 应为 true（关键：要在流还在跑的时候查） ==")
        result: dict = {}

        def worker() -> None:
            result["sent"] = stream_phone(4.0)

        th = threading.Thread(target=worker)
        th.start()
        time.sleep(1.5)          # 等流稳定
        live = read_status()
        th.join()
        check("推流期间 connected 为 true", live.get("connected") is True,
              f"connected={live.get('connected')} packets={live.get('packets')}")
        check("记录到手机设备名", live.get("peer_device") == "状态测试机",
              str(live.get("peer_device") or "(空)"))
        check("通道识别为 UDP", live.get("channel") == "UDP", str(live.get("channel") or "(空)"))
        check("采样率正确", live.get("source_rate") == 48000, str(live.get("source_rate")))
        check("包数在增长", int(live.get("packets") or 0) > 100, str(live.get("packets")))
        check("延迟字段有值", float(live.get("callback_latency_ms") or 0) > 0,
              str(live.get("callback_latency_ms")))

        print("\n== 3. 停流后 connected 应回到 false ==")
        time.sleep(2.5)
        after = read_status()
        check("停流后 connected 为 false", after.get("connected") is False,
              f"connected={after.get('connected')}")
        check("包数保留（用于排查用）", int(after.get("packets") or 0) > 0,
              str(after.get("packets")))
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                proc.kill()

    print("\n== 4. Engine.stop() 必须删掉快照（这是清理逻辑的真正单元） ==")
    # 直接测行为本身，不依赖"往一个无控制台的 windowed exe 发 Ctrl+C"这种脆弱机制。
    from phonemic.engine import Engine, EngineConfig  # noqa: PLC0415
    eng = Engine(EngineConfig(udp_port=47787, tcp_port=47788, discovery_port=47789),
                 log=lambda _m: None)
    try:
        eng.start()
        time.sleep(1.6)                    # 等 heartbeat 落盘
        check("运行中快照存在", sp.exists(), str(sp))
        check("运行中快照标记 running=True", read_status().get("running") is True)
    finally:
        eng.stop()
    time.sleep(0.3)
    check("stop() 之后快照已被删除", not sp.exists(),
          f"仍存在，内容={read_status(max_age=0)}")
    check("stop() 之后引擎确实停了", not eng.running)

    # 无论怎么退出，残留的过期快照都必须被忽略——这是安全底线
    print("\n== 5. 残留快照过期后必须被忽略（硬杀场景的安全底线） ==")
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps({"running": True, "connected": True, "updated": time.time() - 60}),
                  encoding="utf-8")
    check("60 秒前的残留快照被判定过期", read_status(max_age=5.0) == {},
          str(read_status(max_age=5.0)))
    try:
        sp.unlink(missing_ok=True)
    except OSError:
        pass

    print(f"\n{'=' * 46}")
    if _failures:
        print(f"结果：{_failures} 项失败")
        return 1
    print("结果：全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
