import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phonemic.audio_out import list_output_devices

print("=== 去重后的输出设备 ===")
for d in list_output_devices():
    marks = []
    if d.is_default:
        marks.append("默认")
    if d.is_virtual:
        marks.append("虚拟")
    print("  [{:2d}] {:<52} ({}) {}".format(d.index, d.name[:50], d.hostapi.replace("Windows ", ""), "/".join(marks)))

print()
print("=== 录制（输入）设备 ===")
import sounddevice as sd
apis = sd.query_hostapis()
for i, d in enumerate(sd.query_devices()):
    if d["max_input_channels"] > 0:
        print("  [{:2d}] in={} {:<50} ({})".format(
            i, d["max_input_channels"], d["name"][:48], apis[d["hostapi"]]["name"].replace("Windows ", "")))
