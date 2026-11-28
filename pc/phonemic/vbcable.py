"""虚拟声卡（VB-Audio Virtual Cable）的检测与一键安装。

Windows 不允许普通程序把自己注册成"麦克风"设备，所以要让微信 / OBS / 会议软件
把手机当麦克风用，必须借助虚拟声卡：PhoneMic 把声音播到 ``CABLE Input``，
其它软件再从 ``CABLE Output`` 录音。

本模块负责两件事：

* :func:`has_virtual_output` —— 从设备列表判断系统里有没有可用的虚拟声卡；
* :func:`install` —— 下载官方 VB-Cable 安装包、校验数字签名、以管理员权限静默安装，
  然后轮询音频端点，确认它真的出现了。

设计约束：

* 只依赖标准库 + sounddevice，打包进 exe 后无需额外文件；
* 安装驱动属于高危操作，**必须**通过 Authenticode 签名校验，校验不过就中止；
* 安装过程可能弹 UAC，调用方应放到后台线程并给出进度提示。
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from .audio_out import HAVE_SOUNDDEVICE, IMPORT_ERROR, list_output_devices

VBCABLE_URL = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack45.zip"
ZIP_NAME = "VBCABLE_Driver_Pack45.zip"
SETUP_NAME = "VBCABLE_Setup_x64.exe"

#: 驱动文件（安装包内）——签名校验一并覆盖，避免只验 exe 被掉包
DRIVER_FILES = ("vbaudio_cable64_win10.cat", "vbaudio_cable64_win10.sys")

#: 判断"这是虚拟声卡"的关键字，与 audio_out.VIRTUAL_DEVICE_HINTS 保持一致的语义
_CABLE_HINTS = ("cable input", "vb-audio", "voicemeeter", "virtual audio", "virtual cable")

Progress = Callable[[str], None]


def _noop(_msg: str) -> None:
    pass


def has_virtual_output(devices=None) -> bool:
    """系统里是否存在可用的虚拟声卡输出端。"""
    if devices is None:
        devices = list_output_devices()
    return any(d.is_virtual for d in devices)


def cable_output_device(devices, strict: bool = False):
    """在设备列表里找 VB-Cable 的 ``CABLE Input``（播放端）。

    :param strict: 只认名字里带 ``CABLE Input`` 的设备（用于安装后自动切换）；
                   为 False 时允许退回任意虚拟声卡，只用于界面状态展示。
    """
    for dev in devices:
        if "cable input" in dev.name.lower():
            return dev
    if strict:
        return None
    for dev in devices:
        if dev.is_virtual:
            return dev
    return None


def _project_root() -> Path:
    """源码运行时定位仓库根目录（pc/phonemic/vbcable.py → 上两级）。"""
    return Path(__file__).resolve().parents[2]


def _zip_candidates() -> list[Path]:
    """按优先级列出可能已经存在的安装包（离线安装 / 二次安装走这里）。"""
    out: list[Path] = []
    env = os.environ.get("PHONEMIC_VBCABLE_ZIP")
    if env:
        out.append(Path(env))
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
    if exe_dir is not None:
        out.append(exe_dir / ZIP_NAME)
        out.append(exe_dir / "vbcable" / ZIP_NAME)
    out.append(_project_root() / ".toolchain" / "vbcable" / ZIP_NAME)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        out.append(Path(local) / "PhoneMic" / "vbcable" / ZIP_NAME)
    return out


def _cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    folder = Path(base) / "PhoneMic" / "vbcable"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _download(dest: Path, progress: Progress) -> None:
    progress(f"开始下载 VB-Cable 安装包（约 1.3 MB）：{VBCABLE_URL}")
    req = urllib.request.Request(VBCABLE_URL, headers={"User-Agent": "PhoneMic/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as fh:  # noqa: S310
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        next_report = 0.25
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            if total and done / total >= next_report:
                progress(f"下载中… {done * 100 // total}%")
                next_report += 0.25
    progress(f"下载完成：{dest.name}（{dest.stat().st_size / 1024 / 1024:.1f} MB）")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _signature_status(path: Path) -> tuple[str, str]:
    """调用 PowerShell 做 Authenticode 校验，返回 (状态, 签名者)。

    只信任 ``Valid``。PowerShell 不可用时按失败处理 —— 宁可不装，也不装来路不明的驱动。
    """
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        return "PowerShellNotFound", ""
    quoted = str(path).replace("'", "''")
    script = (
        f"$s = Get-AuthenticodeSignature -LiteralPath '{quoted}'; "
        "Write-Output $s.Status; "
        "if ($s.SignerCertificate) { Write-Output $s.SignerCertificate.Subject }"
    )
    try:
        proc = subprocess.run(  # noqa: S603
            [ps, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Error:{exc}", ""
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if lines:
        status = lines[0]
        subject = lines[1] if len(lines) > 1 else ""
    else:
        err_lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
        status = err_lines[-1] if err_lines else "Unknown"
        subject = ""
    return status, subject


def _is_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def _run_setup(setup: Path, workdir: Path, progress: Progress) -> None:
    """静默安装。非管理员时用 runas 触发 UAC，让用户确认一次。"""
    if _is_admin():
        progress("以管理员权限运行安装程序…")
        proc = subprocess.run(  # noqa: S603
            [str(setup), "-i"], cwd=str(workdir),
            capture_output=True, text=True, timeout=600,
        )
        if proc.returncode not in (0, 3010):   # 3010 = 需要重启但已成功
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"安装程序返回 {proc.returncode}：{detail[:200]}")
        return

    progress("需要管理员权限，正在弹出 UAC 确认框…（请点“是”）")
    # ShellExecuteW 返回 >32 表示进程已启动；等待端点出现即可，不阻塞 UAC。
    rc = ctypes.windll.shell32.ShellExecuteW(  # type: ignore[attr-defined]
        None, "runas", str(setup), "-i", str(workdir), 1
    )
    if rc <= 32:
        raise RuntimeError(f"无法启动安装程序（ShellExecute 返回 {rc}），可能取消了 UAC")


def _refresh_portaudio() -> None:
    """让 PortAudio 重新枚举设备，否则刚装的端点可能看不见。"""
    try:
        import sounddevice as sd

        sd._terminate()   # noqa: SLF001 - 官方没有公开的重枚举接口
        sd._initialize()  # noqa: SLF001
    except Exception:  # noqa: BLE001
        pass


def _wait_for_cable(timeout: float, progress: Progress) -> bool:
    deadline = time.monotonic() + timeout
    last_note = 0.0
    while time.monotonic() < deadline:
        _refresh_portaudio()
        try:
            devices = list_output_devices()
        except Exception:  # noqa: BLE001
            devices = []
        if has_virtual_output(devices):
            return True
        now = time.monotonic()
        if now - last_note >= 10:
            remaining = int(deadline - now)
            progress(f"等待音频端点注册…（还剩 {remaining}s，装好后通常几秒内出现）")
            last_note = now
        time.sleep(2)
    return False


def install(progress: Progress | None = None, timeout: float = 180.0) -> tuple[bool, str]:
    """下载并安装 VB-Cable。

    :returns: ``(是否成功检测到虚拟声卡, 面向用户的说明)``
    """
    log = progress or _noop
    if os.name != "nt":
        return False, "一键安装目前只支持 Windows。"
    if not HAVE_SOUNDDEVICE:
        return False, f"音频后端不可用，无法检测安装结果：{IMPORT_ERROR}"

    # 已经装了就不用折腾
    if has_virtual_output():
        return True, "已检测到虚拟声卡，无需安装。"

    zip_path = next((p for p in _zip_candidates() if p.exists()), None)
    if zip_path is None:
        zip_path = _cache_dir() / ZIP_NAME
        try:
            _download(zip_path, log)
        except Exception as exc:  # noqa: BLE001
            return False, (
                f"下载失败：{exc}\n"
                f"可以手动下载 {VBCABLE_URL}，"
                f"保存到 {zip_path.parent} 后再点一次“一键安装”。"
            )
    else:
        log(f"使用已有安装包：{zip_path}")

    log(f"安装包 SHA256：{_sha256(zip_path)}")

    work = Path(tempfile.mkdtemp(prefix="extract-", dir=_cache_dir()))
    try:
        try:
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(work)
        except (OSError, zipfile.BadZipFile) as exc:
            return False, f"安装包解压失败：{exc}（文件可能损坏，删掉后重试）"

        setup = work / SETUP_NAME
        if not setup.exists():
            nested = list(work.rglob(SETUP_NAME))
            if not nested:
                return False, "安装包里没有找到 VBCABLE_Setup_x64.exe。"
            setup = nested[0]

        # 签名校验：安装包 + 驱动文件，任一不合法就中止
        targets = [(setup, "安装程序")]
        for name in DRIVER_FILES:
            hit = next((p for p in work.rglob(name)), None)
            if hit is not None:
                targets.append((hit, name))
        for path, label in targets:
            status, subject = _signature_status(path)
            log(f"签名校验 {label}：{status}" + (f"（{subject}）" if subject else ""))
            if status != "Valid":
                return False, (
                    f"{label} 的数字签名无效（{status}），为安全起见已停止安装。\n"
                    "请检查网络是否被劫持，或手动从官网下载安装包。"
                )

        try:
            _run_setup(setup, work, log)
        except Exception as exc:  # noqa: BLE001
            return False, f"启动安装失败：{exc}"

        log("安装程序已结束，等待虚拟声卡端点出现…")
        if _wait_for_cable(timeout, log):
            log("✔ 虚拟声卡已就绪：CABLE Input / CABLE Output")
            return True, (
                "安装完成，已检测到 CABLE Input。\n"
                "输出设备已自动切换到它；在微信/OBS/会议软件里把麦克风选成 "
                "“CABLE Output (VB-Audio Virtual Cable)”即可。"
            )
        return False, (
            "驱动已安装，但音频端点暂时没出现。\n"
            "请重启电脑后再打开 PhoneMic，设备列表里应能看到 “CABLE Input”。"
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
