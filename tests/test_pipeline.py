"""Unit and end-to-end tests for angya-photo-sync."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from angya_photo_sync.cli import main as cli_main
from angya_photo_sync.pipeline import (
    compute_dhash,
    is_near_duplicate,
    next_sequence_index,
    process_image,
    update_travel_data_js,
    verify_webp_clean,
)
from angya_photo_sync.prefectures import PREFECTURES, init_inbox_folders, resolve_prefecture


def make_test_image(path: Path, size=(2400, 1200), color=(40, 120, 200), pattern="bars", orientation=None) -> None:
    """Create a synthetic JPEG/PNG image, optionally with EXIF orientation and camera tags."""
    img = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(img)
    if pattern == "bars":
        for i in range(0, size[0], 200):
            draw.rectangle([i, 0, i + 90, size[1]], fill=(230, 180, 90))
    elif pattern == "diagonal":
        draw.line([(0, 0), (size[0], size[1])], fill=(255, 255, 255), width=140)
        draw.ellipse([size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4], fill=(220, 60, 80))

    if orientation is not None:
        exif = Image.Exif()
        exif[274] = orientation  # EXIF Orientation tag
        exif[271] = "TestCamera"  # Make
        exif[272] = "Model-X"  # Model
        img.save(path, format="JPEG", exif=exif.tobytes(), quality=90)
    else:
        img.save(path)


class TestPrefectures(unittest.TestCase):
    def test_prefecture_count(self) -> None:
        self.assertEqual(len(PREFECTURES), 47)

    def test_resolve_variants(self) -> None:
        self.assertEqual(resolve_prefecture("26_kyoto"), (26, "kyoto"))
        self.assertEqual(resolve_prefecture("07-fukushima"), (7, "fukushima"))
        self.assertEqual(resolve_prefecture("13"), (13, "tokyo"))
        self.assertEqual(resolve_prefecture("kyoto"), (26, "kyoto"))
        self.assertEqual(resolve_prefecture("京都府"), (26, "kyoto"))
        self.assertEqual(resolve_prefecture("奈良县"), (29, "nara"))
        self.assertIsNone(resolve_prefecture("unknown_folder"))

    def test_init_inbox_creates_47_folders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            inbox = Path(tmp) / "inbox"
            created = init_inbox_folders(inbox)
            self.assertEqual(created, 47)
            self.assertTrue((inbox / "01_hokkaido").is_dir())
            self.assertTrue((inbox / "47_okinawa").is_dir())
            # Second call is idempotent
            self.assertEqual(init_inbox_folders(inbox), 0)


class TestPipeline(unittest.TestCase):
    def test_exif_transpose_resize_and_strip_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src = tmp_dir / "IMG_9999.jpg"
            # 2400x1200 with Orientation=6 (90 deg CW) -> becomes portrait 1200x2400 -> scaled to 800x1600
            make_test_image(src, size=(2400, 1200), orientation=6)

            main_dst = tmp_dir / "out" / "kyoto-01.webp"
            thumb_dst = tmp_dir / "out" / "kyoto-01-thumb.webp"
            main_sz, thumb_sz = process_image(src, main_dst, thumb_dst, enhance=True)

            self.assertGreater(main_sz, 0)
            self.assertGreater(thumb_sz, 0)
            verify_webp_clean(main_dst)
            verify_webp_clean(thumb_dst)

            with Image.open(main_dst) as main_im:
                self.assertEqual(main_im.size, (800, 1600))
            with Image.open(thumb_dst) as thumb_im:
                self.assertEqual(thumb_im.size, (300, 600))

    def test_verify_webp_clean_rejects_exif_chunk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src = tmp_dir / "sample.jpg"
            make_test_image(src, size=(400, 300))
            out = tmp_dir / "dirty.webp"
            with Image.open(src) as im:
                im.save(out, format="WEBP", quality=80)

            # Inject a fake EXIF RIFF chunk into the WebP container
            raw = bytearray(out.read_bytes())
            payload = b"Exif\x00\x00FAKE"
            chunk = b"EXIF" + struct.pack("<I", len(payload)) + payload
            if len(payload) % 2 == 1:
                chunk += b"\x00"
            raw.extend(chunk)
            # Update RIFF total length
            raw[4:8] = struct.pack("<I", len(raw) - 8)
            out.write_bytes(bytes(raw))

            with self.assertRaises(RuntimeError):
                verify_webp_clean(out)

    def test_dhash_deduplication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            a = tmp_dir / "a.jpg"
            b = tmp_dir / "b.jpg"
            c = tmp_dir / "c.jpg"
            make_test_image(a, size=(800, 600), pattern="bars")
            make_test_image(b, size=(800, 600), pattern="bars")
            make_test_image(c, size=(800, 600), pattern="diagonal", color=(20, 20, 30))

            ha, hb, hc = compute_dhash(a), compute_dhash(b), compute_dhash(c)
            self.assertTrue(is_near_duplicate(hb, [ha], threshold=12))
            self.assertFalse(is_near_duplicate(hc, [ha], threshold=12))
            self.assertFalse(is_near_duplicate(hb, [ha], threshold=0))

    def test_next_sequence_index_scans_disk_and_travel_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "kyoto"
            dest.mkdir()
            (dest / "kyoto-02.webp").write_bytes(b"")
            travel_js = tmp_dir / "travel-data.js"
            travel_js.write_text(
                'src: "https://img.example.com/travel/kyoto/kyoto-07.webp"',
                encoding="utf-8",
            )
            self.assertEqual(next_sequence_index(dest, "kyoto", travel_js), 8)

    def test_update_travel_data_js_never_mutates_prefectures_table(self) -> None:
        sample_js = """window.TRAVEL_DATA = {
  prefectures: {
    7:  { en: "Fukushima", zh: "福岛县", ja: "福島県" },
    26: { en: "Kyoto",     zh: "京都府", ja: "京都府" }
  },
  visited: {
    7: {
      date: "Aizu",
      photos: []
    },
    26: {
      date: "Kyoto",
      photos: [
        { src: "https://img.example.com/travel/kyoto/kyoto-01.webp", thumb: "https://img.example.com/travel/kyoto/kyoto-01-thumb.webp", caption: "" }
      ]
    }
  }
};
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "travel-data.js"
            js_path.write_text(sample_js, encoding="utf-8")

            missing = update_travel_data_js(
                js_path,
                {
                    26: [{"src": "https://img.example.com/travel/kyoto/kyoto-02.webp", "thumb": "https://img.example.com/travel/kyoto/kyoto-02-thumb.webp"}],
                    13: [{"src": "https://img.example.com/travel/tokyo/tokyo-01.webp", "thumb": "https://img.example.com/travel/tokyo/tokyo-01-thumb.webp"}],
                },
            )
            self.assertEqual(missing, [13])

            updated = js_path.read_text(encoding="utf-8")
            # Fukushima (7) must remain empty; Kyoto (26) must contain kyoto-02
            self.assertIn("photos: []", updated)
            self.assertIn("kyoto-02.webp", updated)
            # Prefectures block must remain untouched
            self.assertIn('26: { en: "Kyoto",     zh: "京都府", ja: "京都府" }', updated)


class TestCLI(unittest.TestCase):
    def test_end_to_end_cli_sync_and_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox = root / "inbox"
            done = root / "done"
            out = root / "out"
            kyoto_in = inbox / "26_kyoto"
            kyoto_in.mkdir(parents=True)

            make_test_image(kyoto_in / "IMG_0001.jpg", size=(2000, 1000), pattern="bars", orientation=6)
            make_test_image(kyoto_in / "IMG_0002.jpg", size=(2000, 1000), pattern="bars", orientation=6)  # near-dup
            make_test_image(kyoto_in / "IMG_0003.jpg", size=(2000, 1000), pattern="diagonal")

            travel_js = root / "travel-data.js"
            travel_js.write_text(
                "window.TRAVEL_DATA = {\n  visited: {\n    26: {\n      photos: []\n    }\n  }\n};\n",
                encoding="utf-8",
            )

            rc = cli_main([
                "--inbox", str(inbox),
                "--done", str(done),
                "--output", str(out),
                "--travel-data", str(travel_js),
                "--url-prefix", "https://img.example.com/travel",
            ])
            self.assertEqual(rc, 0)

            # IMG_0001 and IMG_0003 processed; IMG_0002 skipped as near-duplicate
            self.assertTrue((out / "kyoto" / "kyoto-01.webp").exists())
            self.assertTrue((out / "kyoto" / "kyoto-01-thumb.webp").exists())
            self.assertTrue((out / "kyoto" / "kyoto-02.webp").exists())
            self.assertFalse((out / "kyoto" / "kyoto-03.webp").exists())

            # Processed originals archived to done/
            self.assertTrue((done / "26_kyoto" / "IMG_0001.jpg").exists())
            self.assertTrue((done / "26_kyoto" / "IMG_0003.jpg").exists())
            self.assertTrue((kyoto_in / "IMG_0002.jpg").exists())

            updated_js = travel_js.read_text(encoding="utf-8")
            self.assertIn("https://img.example.com/travel/kyoto/kyoto-01.webp", updated_js)
            self.assertIn("https://img.example.com/travel/kyoto/kyoto-02.webp", updated_js)


if __name__ == "__main__":
    unittest.main()
