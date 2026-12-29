"""Tests for pure-Python PNG/JPEG header inspection and image hashing."""

from __future__ import annotations

import struct
import unittest

from tools.contracts import (
    MAX_IMAGE_BYTES,
    MAX_IMAGE_EDGE_PIXELS,
    compute_sha256_hex,
    inspect_image,
)


def make_png(width: int = 16, height: int = 12) -> bytes:
    """Create minimal valid PNG header bytes matching QuizImage.ReadPngDimensions."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    iend = struct.pack(">I", 0) + b"IEND" + b"\xae\x42\x60\x82"
    return sig + ihdr + iend


def make_jpeg(width: int = 20, height: int = 10, marker: int = 0xC0) -> bytes:
    """Create minimal valid JPEG header bytes matching QuizImage.ReadJpegDimensions."""
    soi = b"\xff\xd8"
    app0_payload = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    app0 = b"\xff\xe0" + struct.pack(">H", len(app0_payload) + 2) + app0_payload
    sof_payload = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00"
    sof = bytes([0xFF, marker]) + struct.pack(">H", len(sof_payload) + 2) + sof_payload
    eoi = b"\xff\xd9"
    return soi + app0 + sof + eoi


class InspectImageTests(unittest.TestCase):
    def test_valid_png(self) -> None:
        data = make_png(320, 240)
        self.assertEqual(inspect_image(data), ("png", 320, 240))
        self.assertEqual(len(compute_sha256_hex(data)), 64)

    def test_valid_jpeg_baseline_and_progressive(self) -> None:
        self.assertEqual(inspect_image(make_jpeg(640, 480, marker=0xC0)), ("jpg", 640, 480))
        self.assertEqual(inspect_image(make_jpeg(100, 50, marker=0xC2)), ("jpg", 100, 50))

    def test_rejects_empty_and_unknown_format(self) -> None:
        with self.assertRaises(ValueError):
            inspect_image(b"")
        with self.assertRaises(ValueError):
            inspect_image(b"GIF89a\x01\x00\x01\x00")

    def test_rejects_oversized_dimensions(self) -> None:
        with self.assertRaises(ValueError):
            inspect_image(make_png(MAX_IMAGE_EDGE_PIXELS + 1, 10))
        with self.assertRaises(ValueError):
            inspect_image(make_jpeg(10, MAX_IMAGE_EDGE_PIXELS + 1))

    def test_rejects_zero_dimensions(self) -> None:
        with self.assertRaises(ValueError):
            inspect_image(make_png(0, 10))
        with self.assertRaises(ValueError):
            inspect_image(make_jpeg(10, 0))

    def test_rejects_oversized_payload(self) -> None:
        payload = make_png(1, 1) + b"\x00" * (MAX_IMAGE_BYTES + 1)
        with self.assertRaises(ValueError):
            inspect_image(payload)

    def test_rejects_dht_only_jpeg_without_sof(self) -> None:
        data = make_jpeg(10, 10, marker=0xC4)  # DHT is not a SOF marker
        with self.assertRaises(ValueError):
            inspect_image(data)


if __name__ == "__main__":
    unittest.main()
