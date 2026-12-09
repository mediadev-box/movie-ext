"""源流编码探测：把「没给字节」和「给了但解不了」在面板上分开。

手机播不了有两种完全不同的病：内核不给流（服务端），和片源是 10bit HEVC、
这台手机硬解不了（客户端）。只看状态码和长度这两种长得一模一样，所以记下
codec / profile / pix_fmt。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hgtrans

HEVC10 = """
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'http://127.0.0.1:8788/stream':
  Duration: 00:01:35.00, start: 0.000000, bitrate: 1520 kb/s
  Stream #0:0[0x1](und): Video: hevc (Main 10) (hvc1 / 0x31637668), yuv420p10le(tv, bt709), 1080x1920, 1520 kb/s, 25 fps
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo, fltp, 128 kb/s
"""

H264 = """
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.mp4':
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 720x1280, 800 kb/s, 25 fps
"""


class CodecParseTests(unittest.TestCase):
    def test_hevc_main10_is_recognised(self):
        got = hgtrans._parse_codec_line(HEVC10)
        self.assertEqual(got["codec"], "hevc")
        self.assertEqual(got["profile"], "Main 10")
        self.assertTrue(got["pix_fmt"].startswith("yuv420p10"))

    def test_h264_high_is_recognised(self):
        got = hgtrans._parse_codec_line(H264)
        self.assertEqual(got["codec"], "h264")
        self.assertEqual(got["profile"], "High")
        self.assertEqual(got["pix_fmt"], "yuv420p")

    def test_garbage_is_empty(self):
        self.assertEqual(hgtrans._parse_codec_line("")["codec"], "")
        self.assertEqual(hgtrans._parse_codec_line("HTTP 415 BVC2_ONLY")["codec"], "")


if __name__ == "__main__":
    unittest.main()
