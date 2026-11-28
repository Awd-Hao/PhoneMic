"""设备列表去重的自测：用当前机器真实设备验证规则，不依赖声卡是否存在。"""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phonemic import audio_out
from phonemic.audio_out import _is_junk, _same_device, list_output_devices


class TestNameRules(unittest.TestCase):
    def test_mme_truncation_is_same_device(self):
        # 实测：MME 名被截断到 31 字符，与 WASAPI 全名的公共前缀停在词中间
        mme = "P2511G+ (NVIDIA High Definition"
        wasapi = "P2511G+ (NVIDIA High Definition Audio)"
        self.assertTrue(_same_device(mme, wasapi), f"{mme!r} vs {wasapi!r}")

    def test_spdif_variants_are_same_device(self):
        mme = "Digital Audio (S/PDIF) (High De"
        wasapi = "Digital Audio (S/PDIF) (High Definition Audio Device)"
        self.assertTrue(_same_device(mme, wasapi), f"{mme!r} vs {wasapi!r}")

    def test_speaker_variants_are_same_device(self):
        mme = "扬声器 (High Definition Audio Devi"
        wasapi = "扬声器 (High Definition Audio Device)"
        self.assertTrue(_same_device(mme, wasapi))

    def test_different_devices_not_merged(self):
        """关键回归：显卡 HDMI 音频与真实声卡不能被合并。"""
        self.assertFalse(
            _same_device("P2511G+ (NVIDIA High Definition Audio)",
                         "扬声器 (High Definition Audio Device)"))
        self.assertFalse(_same_device("Speakers (USB Audio)", "Headphones (USB Audio)"))
        self.assertFalse(_same_device("Speakers", "Speakers (USB Audio)"),
                         "短名不该吞掉带后缀的不同设备")

    def test_prefer_apis_is_respected(self):
        """prefer_apis 必须真的生效，不能被"名字更长者胜"之类启发式盖掉。"""
        for api in ("wasapi", "mme", "directsound"):
            devs = list_output_devices(prefer_apis=(api,))
            if not devs:
                continue
            got = {d.hostapi.lower() for d in devs
                   if not any(k in d.hostapi.lower() for k in ("wdm-ks", "wdm/ks", "asio"))}
            self.assertTrue(got, f"prefer_apis=('{api}',) 却没有任何该驱动的设备")
            for h in got:
                self.assertIn(api, h,
                              f"prefer_apis=('{api}',) 返回了别的驱动: {h}")

    def test_same_name_always_same(self):
        self.assertTrue(_same_device("CABLE Input (VB-Audio Virtual Cable)",
                                     "CABLE Input (VB-Audio Virtual Cable)"))

    def test_junk_detection(self):
        for name in ("Microsoft Sound Mapper - Output", "Output ()", "主声音驱动程序", ""):
            self.assertTrue(_is_junk(name), f"应被判为占位设备: {name!r}")
        for name in ("扬声器 (High Definition Audio Device)",
                     "CABLE Input (VB-Audio Virtual Cable)",
                     "Digital Audio (S/PDIF) (High Definition Audio Device)"):
            self.assertFalse(_is_junk(name), f"不应被判为占位设备: {name!r}")

    def test_unclosed_paren_scenario_covered(self):
        """MME 截断会产生未闭合括号，这类名字必须能正确合并（见 _same_device）。"""
        self.assertTrue(_same_device("Digital Audio (S/PDIF) (High De",
                                     "Digital Audio (S/PDIF) (High Definition Audio Device)"))


class TestRealDevices(unittest.TestCase):
    """针对当前机器的集成校验。"""

    def setUp(self):
        self.all_devs = list_output_devices(dedupe=False, hide_junk=False)
        if not self.all_devs:
            self.skipTest("本机没有输出设备，跳过集成校验")

    def test_dedupe_reduces_count(self):
        self.assertLessEqual(len(list_output_devices()), len(self.all_devs))

    def test_no_duplicate_physical_devices(self):
        deduped = list_output_devices()
        for i, a in enumerate(deduped):
            for b in deduped[i + 1:]:
                self.assertFalse(_same_device(a.name, b.name),
                                 f"去重后仍有同一设备的多个条目: {a.label} | {b.label}")

    def test_junk_removed(self):
        for d in list_output_devices():
            self.assertFalse(_is_junk(d.name), f"占位设备没被过滤: {d.label}")

    def test_only_one_default(self):
        """最多只应有一个设备被标记为系统默认，否则用户会困惑。"""
        deduped = [d for d in list_output_devices() if d.is_default]
        self.assertLessEqual(len(deduped), 1,
                             "多个设备被标为默认: " + ", ".join(d.label for d in deduped))

    def test_default_device_flagged(self):
        deduped = list_output_devices()
        if len(deduped) == 1:
            self.skipTest("只有一个设备，无需校验默认标记")
        if not any(d.is_default for d in self.all_devs):
            self.skipTest("本机没有可识别的默认设备")
        self.assertTrue(any(d.is_default for d in deduped),
                        "去重后没有任何设备被标记为系统默认")

    def test_virtual_devices_not_hidden(self):
        """虚拟声卡必须保留，否则无法把声音送进其它软件。"""
        if not any(d.is_virtual for d in self.all_devs):
            self.skipTest("本机没有虚拟声卡")
        self.assertTrue(any(d.is_virtual for d in list_output_devices()),
                        "虚拟声卡被错误隐藏了")

    def test_indices_are_valid(self):
        import sounddevice as sd
        n = len(sd.query_devices())
        for d in list_output_devices():
            self.assertTrue(0 <= d.index < n, f"设备索引越界: {d.label}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
