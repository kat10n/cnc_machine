import struct
import unittest
from importlib.util import find_spec

from cnc_team.agents._vibration import channels, statistics


def capture(*samples):
    header = struct.pack("<BI", 0xA0, 15227).ljust(15227, b"\0") + struct.pack("<BII", 1, 9, 0)
    blocks = []
    for tag, signal in samples:
        blocks.append(struct.pack("<BII", tag, 9 + 8 * len(signal), len(signal)))
        blocks.append(struct.pack("<" + "d" * len(signal), *signal))
    return header + b"".join(blocks) + bytes(5)


@unittest.skipUnless(find_spec("numpy"), "Нужны зависимости worker[telemetry]")
class DiScoTests(unittest.TestCase):
    def test_separate_channels_dc_offset_and_flat_signal(self):
        result = list(channels(capture((0xA1, [3., 5., 3., 5.]), (0xA2, [1., 1.]))))
        self.assertEqual(["A", "B"], [channel for channel, _ in result])
        for actual, expected in zip(statistics(result[0][1]), (3, 5, 4, 1, 1, -2), strict=True):
            self.assertAlmostEqual(expected, actual)
        self.assertEqual((1, 1, 1, 0, None, None), statistics(result[1][1]))

    def test_malformed_records_do_not_publish_partial_statistics(self):
        good = capture((0xA1, [1.]))
        for bad in (b"other", good[:-1], good + bytes(1), capture((0xA1, [])),
                    capture((0xA2, [float("nan")])), capture((0xA1, [0.]), (0xA1, [0.]))):
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                list(channels(bad))
