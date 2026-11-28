"""检查 CABLE Input 各后端能否真正开流播放 —— 决定 PhoneMic 该选哪个设备。

只"能枚举到"不等于"能打开"。实测 WASAPI 的 CABLE Output 开流会报 WDM-KS 错误，
所以必须逐个后端实际试开一次输出流。
"""
import sys
from pathlib import Path
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import sounddevice as sd

apis = sd.query_hostapis()
cands = [(i, d) for i, d in enumerate(sd.query_devices())
         if d['max_output_channels'] > 0 and 'cable' in d['name'].lower()]

print("=== CABLE Input 各后端实际开流测试（播放 0.4 秒静音）===")
for idx, d in cands:
    api = apis[d['hostapi']]['name']
    rate = int(d['default_samplerate'] or 48000)
    ch = min(int(d['max_output_channels']), 2)
    label = "[{}] {:<38} {:<22}".format(idx, d['name'][:36], api)
    try:
        with sd.OutputStream(device=idx, samplerate=rate, channels=ch, dtype='float32') as s:
            s.start()
            s.write(np.zeros((int(rate * 0.4), ch), dtype='float32'))
        print("  {} 可用   ({}Hz, {}ch)".format(label, rate, ch))
    except Exception as e:
        print("  {} 失败   {}".format(label, str(e)[:64]))

print()
print("=== 结论：PhoneMic 应选第一个「可用」的条目 ===")
