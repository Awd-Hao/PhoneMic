import sys
from pathlib import Path
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import sounddevice as sd

apis = sd.query_hostapis()
cands = [(i, d) for i, d in enumerate(sd.query_devices())
         if d['max_input_channels'] > 0 and 'cable output' in d['name'].lower()]

print("=== 逐个后端尝试从 CABLE Output 录制 0.6 秒 ===")
for idx, d in cands:
    api_name = apis[d['hostapi']]['name']
    label = "[{}] {:<38} {}".format(idx, d['name'][:36], api_name)
    for mode, kwargs in (
        ("裸开", {}),
        ("(hostapi,idx)", {"device": (d['hostapi'], idx)}),
        ("WasapiSettings", {"device": idx, "extra_settings": sd.WasapiSettings(exclusive=False)
                            if hasattr(sd, "WasapiSettings") else None}),
    ):
        try:
            captured = {"n": 0, "peak": 0.0}
            def cb(indata, frames, ti, status, c=captured):
                c["n"] += frames
                c["peak"] = max(c["peak"], float(np.max(np.abs(indata))) if indata.size else 0.0)
            rate = int(d['default_samplerate'] or 48000)
            ch = min(int(d['max_input_channels']), 2)
            with sd.InputStream(device=kwargs.get("device", idx), samplerate=rate,
                                channels=ch, dtype='float32', callback=cb,
                                extra_settings=kwargs.get("extra_settings")) as s:
                s.start()
                time.sleep(0.6)
            print("  {:<18} {:<16} OK   收到 {} 帧 峰值 {:.4f}".format(
                label, mode, captured["n"], captured["peak"]))
            break
        except Exception as e:
            print("  {:<18} {:<16} 失败 {}".format(label, mode, str(e)[:70]))
    print()
