"""Command-line interface for angya-photo-sync."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from . import __version__
from .pipeline import (
    HEIF_SUPPORTED,
    SUPPORTED_EXTS,
    compute_dhash,
    is_near_duplicate,
    next_sequence_index,
    process_image,
    update_travel_data_js,
    upload_to_r2,
)
from .prefectures import PREFECTURES, init_inbox_folders, resolve_prefecture


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="angya-photo-sync",
        description=(
            "Privacy-first CLI pipeline to strip EXIF/GPS metadata, deduplicate scenes, "
            "export WebP main+thumb pairs, upload to Cloudflare R2, and update japan-angya-map."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--inbox",
        type=Path,
        default=Path(os.environ["ANGYA_INBOX"]) if "ANGYA_INBOX" in os.environ else None,
        help="Input directory containing per-prefecture subfolders (or set ANGYA_INBOX).",
    )
    parser.add_argument(
        "--done",
        type=Path,
        default=None,
        help="Optional archive directory to move processed originals into.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("./assets/travel"),
        help="Local output directory for exported WebP files (default: ./assets/travel).",
    )
    parser.add_argument(
        "--travel-data",
        type=Path,
        default=None,
        help="Optional path to travel-data.js to append new photo entries.",
    )
    parser.add_argument(
        "--url-prefix",
        default="./assets/travel",
        help="Public URL or relative prefix written into travel-data.js (e.g. https://img.example.com/travel).",
    )
    parser.add_argument(
        "--r2-bucket",
        default="",
        help="Optional Cloudflare R2 bucket name to upload processed WebP files directly via Wrangler.",
    )
    parser.add_argument(
        "--r2-key-prefix",
        default="travel",
        help="Key prefix inside the R2 bucket (default: travel).",
    )
    parser.add_argument("--main-max-edge", type=int, default=1600, help="Max long edge for main WebP (default: 1600).")
    parser.add_argument("--thumb-max-edge", type=int, default=600, help="Max long edge for thumb WebP (default: 600).")
    parser.add_argument("--main-quality", type=int, default=82, help="WebP quality for main image (default: 82).")
    parser.add_argument("--thumb-quality", type=int, default=80, help="WebP quality for thumbnail (default: 80).")
    parser.add_argument(
        "--dedup-threshold",
        type=int,
        default=12,
        help="64-bit dHash Hamming distance threshold for near-duplicate skipping (0 disables, default: 12).",
    )
    parser.add_argument(
        "--no-enhance",
        dest="enhance",
        action="store_false",
        default=True,
        help="Disable default subtle haze lift, mild color balance, and micro-sharpening.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview actions without writing, uploading, or moving files.")
    parser.add_argument("--keep-inbox", action="store_true", help="Keep originals in --inbox even when --done is set.")
    parser.add_argument(
        "--init-inbox",
        action="store_true",
        help="Create all 47 JIS X 0401 prefecture folders (01_hokkaido .. 47_okinawa) inside --inbox and exit.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.inbox is None:
        parser.error("--inbox is required (or set the ANGYA_INBOX environment variable).")

    if args.init_inbox:
        created = init_inbox_folders(args.inbox)
        print(f"[OK] Initialized 47 prefecture folders in {args.inbox} ({created} newly created).")
        return 0

    if not args.inbox.exists():
        print(f"[ERROR] Inbox directory not found: {args.inbox}", file=sys.stderr)
        return 1

    additions: Dict[int, List[Dict[str, str]]] = {}
    processed_count = 0
    heic_skipped: List[Path] = []
    prefix = args.url_prefix.rstrip("/")
    r2_prefix = args.r2_key_prefix.strip("/")

    for sub in sorted(args.inbox.iterdir()):
        if not sub.is_dir():
            continue
        resolved = resolve_prefecture(sub.name)
        if not resolved:
            print(f"[WARN] Skipping unrecognized folder: {sub.name}")
            continue

        code, slug = resolved
        files = sorted(p for p in sub.iterdir() if p.is_file())
        if not files:
            continue

        dest_dir = args.output / slug
        seq = next_sequence_index(dest_dir, slug, args.travel_data)
        existing_hashes: List[int] = []
        if args.dedup_threshold > 0 and dest_dir.exists():
            for existing in sorted(dest_dir.glob(f"{slug}-*-thumb.webp")):
                try:
                    existing_hashes.append(compute_dhash(existing))
                except Exception:
                    pass

        for src in files:
            ext = src.suffix.lower()
            if ext in {".heic", ".heif"} and not HEIF_SUPPORTED:
                heic_skipped.append(src)
                continue
            if ext not in SUPPORTED_EXTS:
                continue

            cand_hash: Optional[int] = None
            if args.dedup_threshold > 0:
                try:
                    cand_hash = compute_dhash(src)
                    if is_near_duplicate(cand_hash, existing_hashes, threshold=args.dedup_threshold):
                        print(f"[SKIP] {sub.name}/{src.name} (near-duplicate of an existing scene)")
                        continue
                except Exception:
                    cand_hash = None

            main_name = f"{slug}-{seq:02d}.webp"
            thumb_name = f"{slug}-{seq:02d}-thumb.webp"
            main_dst = dest_dir / main_name
            thumb_dst = dest_dir / thumb_name
            entry_main = f"{prefix}/{slug}/{main_name}"
            entry_thumb = f"{prefix}/{slug}/{thumb_name}"

            if args.dry_run:
                print(f"[DRY-RUN] {sub.name}/{src.name} -> {entry_main} (+ thumb)")
            else:
                main_sz, thumb_sz = process_image(
                    src,
                    main_dst,
                    thumb_dst,
                    enhance=args.enhance,
                    main_max_edge=args.main_max_edge,
                    thumb_max_edge=args.thumb_max_edge,
                    main_quality=args.main_quality,
                    thumb_quality=args.thumb_quality,
                )
                r2_note = ""
                if args.r2_bucket:
                    key_base = f"{r2_prefix}/{slug}" if r2_prefix else slug
                    upload_to_r2(args.r2_bucket, f"{key_base}/{main_name}", main_dst)
                    upload_to_r2(args.r2_bucket, f"{key_base}/{thumb_name}", thumb_dst)
                    r2_note = f" [UPLOADED TO R2:{args.r2_bucket}]"

                print(
                    f"[OK] {sub.name}/{src.name} -> {entry_main} "
                    f"({main_sz // 1024} KB, thumb {thumb_sz // 1024} KB) [EXIF/GPS VERIFIED CLEAN]{r2_note}"
                )

                if args.done and not args.keep_inbox:
                    done_sub = args.done / sub.name
                    done_sub.mkdir(parents=True, exist_ok=True)
                    done_dst = done_sub / src.name
                    if done_dst.exists():
                        done_dst = done_sub / f"{slug}_{seq:02d}_{src.name}"
                    shutil.move(str(src), str(done_dst))

            if cand_hash is not None:
                existing_hashes.append(cand_hash)
            additions.setdefault(code, []).append({"src": entry_main, "thumb": entry_thumb})
            seq += 1
            processed_count += 1

    if heic_skipped:
        print(
            f"[WARN] Skipped {len(heic_skipped)} HEIC file(s) because pillow-heif is not installed. "
            "Install with: pip install angya-photo-sync[heic]"
        )

    if processed_count == 0:
        print("No new photos found in inbox.")
        return 0

    if not args.dry_run and args.travel_data and args.travel_data.exists():
        missing = update_travel_data_js(args.travel_data, additions)
        if missing:
            names = [f"{c} ({PREFECTURES[c][0]})" for c in missing]
            print("[NOTE] Prefecture(s) not yet in travel-data.js `visited`: " + ", ".join(names))
            print("       Photos were exported cleanly; add their `visited` block and travel note.")

    print(f"Done! Processed {processed_count} photo(s). Review visually for privacy before publishing.")
    return 0
