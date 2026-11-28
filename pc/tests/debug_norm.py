import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import phonemic.audio_out as ao

# 复刻 list_output_devices 内部的分层逻辑，打印每一步
raw = ao.list_output_devices(dedupe=False)
print("raw =", len(raw))
for d in raw:
    print("   [{:2d}] {:<22} {}".format(d.index, d.hostapi, d.name[:46]))

wanted = ("wasapi",)
preferred, fallback, last_resort = [], [], []
for dev in raw:
    low = dev.hostapi.lower()
    if any(k in low for k in wanted):
        preferred.append(dev)
    elif "wdm-ks" in low or "wdm/ks" in low or "asio" in low:
        last_resort.append(dev)
    else:
        fallback.append(dev)
print()
print("preferred =", [d.index for d in preferred])
print("fallback  =", [d.index for d in fallback])
print("last_resort =", [d.index for d in last_resort])


def dedupe_tier(devs):
    out = []
    for dev in devs:
        dup = [k.index for k in out if ao._same_device(k.name, dev.name)]
        if not dup:
            out.append(dev)
        else:
            print("    层内丢弃 [{}] {} (与 {} 同设备)".format(dev.index, dev.hostapi, dup))
    return out


print()
print("--- dedupe_tier(fallback) ---")
fb = dedupe_tier(fallback)
print("  ->", [d.index for d in fb])
print("--- dedupe_tier(preferred) ---")
pf = dedupe_tier(preferred)
print("  ->", [d.index for d in pf])

merged = []
for name, tier in (("preferred", pf), ("fallback", fb), ("last_resort", dedupe_tier(last_resort))):
    for dev in tier:
        clash = [k.index for k in merged if ao._same_device(k.name, dev.name)]
        if clash:
            print("  合并时跳过 [{:2d}] {} (已由 {} 代表)".format(dev.index, dev.hostapi, clash))
        else:
            merged.append(dev)
print()
print("merged =", [(d.index, d.hostapi) for d in merged])
print()
print("实际函数返回 =", [(d.index, d.hostapi) for d in ao.list_output_devices()])
