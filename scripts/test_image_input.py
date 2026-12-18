# -*- coding: utf-8 -*-
"""故障截图校验、隐私清理和多模态编码测试。"""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from PIL import Image  # noqa: E402

from image_input import (  # noqa: E402
    ImageInputError,
    prepare_image,
    prepare_images,
)


class ImageInputTests(unittest.TestCase):
    def _jpeg(self, *, exif: bool = False) -> bytes:
        image = Image.new("RGB", (3000, 2000), "#4a90e2")
        output = io.BytesIO()
        options = {"format": "JPEG", "quality": 90}
        if exif:
            metadata = Image.Exif()
            metadata[0x010E] = "SensitiveImageDescription"
            metadata[0x013B] = "PrivateOwner"
            options["exif"] = metadata
        image.save(output, **options)
        return output.getvalue()

    def test_large_jpeg_is_resized_reencoded_and_metadata_removed(self):
        raw = self._jpeg(exif=True)
        self.assertIn(b"PrivateOwner", raw)
        prepared = prepare_image("../../故障截图.JPEG", raw)
        self.assertEqual(prepared.filename, "故障截图.jpg")
        self.assertEqual(prepared.media_type, "image/jpeg")
        self.assertEqual(max(prepared.width, prepared.height), 2048)
        self.assertLessEqual(len(prepared.content), 4_000_000)
        self.assertTrue(prepared.preview.startswith(b"\xff\xd8"))
        self.assertTrue(prepared.data_url.startswith("data:image/jpeg;base64,"))
        self.assertNotIn(b"PrivateOwner", prepared.content)
        with Image.open(io.BytesIO(prepared.content)) as sanitized:
            self.assertFalse(sanitized.getexif())

    def test_transparent_png_stays_png_and_webp_is_accepted(self):
        transparent = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
        png_buffer = io.BytesIO()
        transparent.save(png_buffer, format="PNG")
        prepared = prepare_image("dashboard.png", png_buffer.getvalue())
        self.assertEqual(prepared.media_type, "image/png")
        self.assertTrue(prepared.content.startswith(b"\x89PNG"))
        self.assertTrue(prepared.preview.startswith(b"\xff\xd8"))

        webp_buffer = io.BytesIO()
        Image.new("RGB", (300, 200), "white").save(
            webp_buffer, format="WEBP"
        )
        webp = prepare_image("screen.webp", webp_buffer.getvalue())
        self.assertEqual(webp.media_type, "image/jpeg")

    def test_invalid_content_count_and_empty_images_are_rejected(self):
        with self.assertRaises(ImageInputError):
            prepare_image("fake.png", b"not-an-image")
        with self.assertRaises(ImageInputError):
            prepare_image("empty.png", b"")
        gif_buffer = io.BytesIO()
        Image.new("RGB", (20, 20), "white").save(gif_buffer, format="GIF")
        with self.assertRaises(ImageInputError):
            prepare_image("unsupported.gif", gif_buffer.getvalue())
        sample = (
            "one.png",
            prepare_image("one.png", self._jpeg()).content,
        )
        with self.assertRaises(ImageInputError):
            prepare_images([sample] * 4)

    def test_history_record_contains_only_small_preview(self):
        prepared = prepare_image("screen.jpg", self._jpeg())
        record = prepared.history_record()
        self.assertEqual(record["filename"], "screen.jpg")
        self.assertLess(len(record["preview"]), len(prepared.content))
        self.assertNotIn("content", record)
        self.assertNotIn("data_url", record)


if __name__ == "__main__":
    unittest.main(verbosity=2)
