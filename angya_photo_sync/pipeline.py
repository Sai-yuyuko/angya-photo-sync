"""Core image processing, EXIF stripping verification, deduplication, and R2 upload."""

from __future__ import annotations

import os
import re
import struct
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

try:
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
    HEIF_SUPPORTED = True
except ImportError:
    HEIF_SUPPORTED = False

SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
if HEIF_SUPPORTED:
    SUPPORTED_EXTS.update({".heic", ".heif"})


def verify_webp_clean(path: Path) -> None:
    """Strictly verify that a WebP file contains no EXIF, GPS, XMP, or ICC metadata."""
    data = path.read_bytes()
    if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise RuntimeError(f"Invalid WebP RIFF header: {path}")

    pos = 12
    forbidden_chunks = {b"EXIF", b"XMP ", b"ICCP"}
    while pos + 8 <= len(data):
        fourcc = data[pos : pos + 4]
        chunk_size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        if fourcc in forbidden_chunks:
            raise RuntimeError(
                f"Privacy check FAILED: found {fourcc.decode('ascii', 'replace')} chunk in {path}"
            )
        pos += 8 + chunk_size + (chunk_size % 2)

    with Image.open(path) as im:
        exif = im.getexif()
        if exif and len(exif) > 0:
            raise RuntimeError(f"Privacy check FAILED: Pillow EXIF not empty in {path}")
        for key in ("exif", "xmp", "icc_profile", "comment"):
            if key in im.info and im.info[key]:
                raise RuntimeError(f"Privacy check FAILED: metadata '{key}' present in {path}")


def compute_dhash(path: Path, size: int = 8) -> int:
    """Compute a 64-bit perceptual difference hash to detect near-duplicate scenes."""
    with Image.open(path) as im:
        gray = ImageOps.exif_transpose(im).convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
        px = list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())
        bits = 0
        for y in range(size):
            for x in range(size):
                bits = (bits << 1) | (1 if px[y * (size + 1) + x] < px[y * (size + 1) + x + 1] else 0)
        return bits


def is_near_duplicate(candidate_hash: int, existing_hashes: List[int], threshold: int = 12) -> bool:
    """Return True if candidate_hash is within Hamming distance <= threshold of any existing hash."""
    if threshold <= 0:
        return False
    return any((candidate_hash ^ h).bit_count() <= threshold for h in existing_hashes)


def next_sequence_index(dest_dir: Path, slug: str, travel_js_path: Optional[Path] = None) -> int:
    """Find the next available 1-based index for `<slug>-NN.webp` across disk and travel-data.js."""
    pattern = re.compile(rf"(?:^|/){re.escape(slug)}-(\d+)\.webp\b")
    max_idx = 0
    if dest_dir.exists():
        for p in dest_dir.iterdir():
            m = pattern.search(p.name)
            if m:
                max_idx = max(max_idx, int(m.group(1)))
    if travel_js_path and travel_js_path.exists():
        text = travel_js_path.read_text(encoding="utf-8")
        for m in pattern.finditer(text):
            max_idx = max(max_idx, int(m.group(1)))
    return max_idx + 1


def enhance_photo(img: Image.Image, sharpen: bool = True) -> Image.Image:
    """Apply subtle, natural photographic polish: gentle haze lift, mild color, micro-sharpen."""
    auto = ImageOps.autocontrast(img, cutoff=(0.5, 0.5))
    out = Image.blend(img, auto, alpha=0.22)
    out = ImageEnhance.Contrast(out).enhance(1.04)
    out = ImageEnhance.Color(out).enhance(1.06)
    if sharpen:
        out = out.filter(ImageFilter.UnsharpMask(radius=1.0, percent=45, threshold=4))
    return out


def process_image(
    src: Path,
    main_dst: Path,
    thumb_dst: Path,
    *,
    enhance: bool = True,
    main_max_edge: int = 1600,
    thumb_max_edge: int = 600,
    main_quality: int = 82,
    thumb_quality: int = 80,
) -> Tuple[int, int]:
    """Orient, resize, optionally enhance, strip all metadata, export WebP pairs, and verify."""
    with Image.open(src) as raw_img:
        # Step 1: Bake EXIF orientation into pixels BEFORE stripping metadata
        img = ImageOps.exif_transpose(raw_img)

        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[3])
            clean_img = bg
        else:
            clean_img = img.convert("RGB")

        # Resize first, then rebuild from raw RGB bytes to guarantee zero surviving metadata
        main_img = clean_img.copy()
        main_img.thumbnail((main_max_edge, main_max_edge), Image.Resampling.LANCZOS)
        if enhance:
            main_img = enhance_photo(main_img, sharpen=True)
        main_clean = Image.frombytes("RGB", main_img.size, main_img.tobytes())
        main_dst.parent.mkdir(parents=True, exist_ok=True)
        main_clean.save(main_dst, format="WEBP", quality=main_quality, method=6)

        thumb_img = main_clean.copy()
        thumb_img.thumbnail((thumb_max_edge, thumb_max_edge), Image.Resampling.LANCZOS)
        thumb_clean = Image.frombytes("RGB", thumb_img.size, thumb_img.tobytes())
        thumb_clean.save(thumb_dst, format="WEBP", quality=thumb_quality, method=6)

    # Step 2: Mandatory post-write privacy verification
    try:
        verify_webp_clean(main_dst)
        verify_webp_clean(thumb_dst)
    except Exception:
        main_dst.unlink(missing_ok=True)
        thumb_dst.unlink(missing_ok=True)
        raise

    return main_dst.stat().st_size, thumb_dst.stat().st_size


def upload_to_r2(
    bucket: str,
    key: str,
    local_path: Path,
    *,
    cache_control: str = "public, max-age=31536000, immutable",
) -> None:
    """Upload a processed WebP file to Cloudflare R2 via Wrangler with immutable caching."""
    npx_bin = "npx.cmd" if os.name == "nt" else "npx"
    cmd = [
        npx_bin, "--no-install", "wrangler", "r2", "object", "put",
        f"{bucket}/{key}",
        "--file", str(local_path),
        "--content-type", "image/webp",
        "--cache-control", cache_control,
        "--remote",
    ]
    env = os.environ.copy()
    env["WRANGLER_HIDE_BANNER"] = "true"
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    if res.returncode != 0:
        raise RuntimeError(f"R2 upload failed for {key}: {(res.stderr or res.stdout).strip()}")


def update_travel_data_js(
    travel_js_path: Path, additions: Dict[int, List[Dict[str, str]]]
) -> List[int]:
    """Append new photo objects into `visited[code].photos` in travel-data.js.

    Strictly scopes matches inside `visited: { ... }` so `prefectures: { ... }` is never modified.
    Returns a list of prefecture codes not yet present in `visited`.
    """
    content = travel_js_path.read_text(encoding="utf-8")
    missing_visited: List[int] = []

    visited_match = re.search(r"\bvisited\s*:\s*\{", content)
    if not visited_match:
        return list(additions.keys())

    for code, entries in additions.items():
        if not entries:
            continue
        visited_start = visited_match.end()
        block_re = re.compile(
            rf"(^\s*{code}:\s*\{{(?:(?!^\s*\d+:\s*\{{)[\s\S])*?photos:\s*\[)([\s\S]*?)(\])",
            re.MULTILINE,
        )
        m = block_re.search(content, pos=visited_start)
        if not m:
            missing_visited.append(code)
            continue

        existing_body = m.group(2)
        new_lines = []
        for item in entries:
            if item["src"] in existing_body:
                continue
            new_lines.append(
                f'        {{ src: "{item["src"]}", thumb: "{item["thumb"]}", caption: "" }}'
            )
        if not new_lines:
            continue

        stripped = existing_body.strip()
        if stripped:
            joined = existing_body.rstrip()
            if not joined.endswith(","):
                joined += ","
            replacement_body = joined + "\n" + ",\n".join(new_lines) + "\n      "
        else:
            replacement_body = "\n" + ",\n".join(new_lines) + "\n      "

        content = content[: m.start(2)] + replacement_body + content[m.end(2) :]

    travel_js_path.write_text(content, encoding="utf-8")
    return missing_visited
