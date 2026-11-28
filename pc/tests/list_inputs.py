import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sounddevice as sd

apis = sd.query_hostapis()
print("=== 录音（输入）设备 ===")
n = 0
for i, d in enumerate(sd.query_devices()):
    if d["max_input_channels"] > 0:
        n += 1
        print("  [{:2d}] in={} {:<48} ({})".format(
            i, d["max_input_channels"], d["name"][:46], apis[d["hostapi"]]["name"]))
print("  共 {} 个".format(n))

print()
print("=== 是否已存在虚拟声卡 / 环回设备 ===")
kw = ["cable", "vb-audio", "voicemeeter", "virtual", "loopback",
      "stereo mix", "立体声混音", "what u hear", "wave out"]
hits = [d["name"] for d in sd.query_devices()
        if any(k in d["name"].lower() for k in kw)]
print("  命中:", hits if hits else "无 —— 本机没有安装任何虚拟声卡")

print()
print("=== 默认输入设备 ===")
try:
    d = sd.query_devices(kind="input")
    print("  {}  ({}Hz)".format(d["name"], d["default_samplerate"]))
except Exception as e:
    print("  查询失败:", e)
