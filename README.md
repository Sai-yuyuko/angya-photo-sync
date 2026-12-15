# angya-photo-sync

[![Unit Tests](https://github.com/Sai-yuyuko/angya-photo-sync/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/Sai-yuyuko/angya-photo-sync/actions/workflows/test.yml) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-89a9d8)](pyproject.toml) [![License: MIT](https://img.shields.io/badge/License-MIT-d889aa)](LICENSE)

A privacy-first Python CLI pipeline for preparing Japan travel photos for static sites, [japan-angya-map](https://github.com/Sai-yuyuko/japan-angya-map), and Cloudflare R2.

Drop raw phone photos into per-prefecture inbox folders (e.g., synced from mobile via Google Drive), run one command, and get orientation-corrected, metadata-free WebP pairs ready for the web.

## Why This Exists

Publishing personal travel photos directly from a smartphone has a few easy-to-miss traps:
- **GPS & EXIF leaks**: Mobile photos embed exact coordinates, timestamps, and device metadata.
- **Sideways photos**: Stripping EXIF before applying orientation turns portrait shots sideways.
- **Burst duplicates & heavy payloads**: Raw 12–48 MP JPEGs bloat static Git repositories and slow down mobile browsers.

`angya-photo-sync` automates the safe path:
1. **Bake orientation first** (`ImageOps.exif_transpose`), then resize (`<= 1600px` main + `<= 600px` thumbnail).
2. **Rebuild pixels from raw RGB bytes** (`Image.frombytes`) so no EXIF, GPS, XMP, or ICC profile survives.
3. **Verify every output file** by inspecting raw WebP RIFF chunks (`EXIF`, `XMP `, `ICCP`) and re-opening with Pillow—if any metadata is found, the file is deleted and the run aborts.
4. **Skip near-duplicate burst shots** via 64-bit perceptual difference hashing (`dHash`).
5. **Apply restrained auto-polish** (subtle glare/haze lift, mild color balance, light post-resize sharpening; disable with `--no-enhance`).
6. **Rename to clean lowercase ASCII** (`<slug>-01.webp`, `<slug>-01-thumb.webp`), never preserving `IMG_*` / `DSC_*` filenames.
7. **Optionally upload directly to Cloudflare R2** with `Cache-Control: public, max-age=31536000, immutable`, update `travel-data.js`, and archive processed originals.

> **Note**: This tool never runs `git commit` or `git push`. Always visually review exported photos for faces, license plates, house entrances, tickets, or restricted exhibits before publishing.

## Installation

Requires Python 3.10+.

```bash
pip install git+https://github.com/Sai-yuyuko/angya-photo-sync.git
```

For local development:

```bash
git clone https://github.com/Sai-yuyuko/angya-photo-sync.git
cd angya-photo-sync
pip install -e .
```

Optional HEIC/HEIF support (iPhone originals):

```bash
pip install -e ".[heic]"
```

## Quick Start

### 1. Create the 47 prefecture inbox folders

```bash
angya-photo-sync --inbox ./angya_inbox --init-inbox
```

This creates `01_hokkaido` through `47_okinawa` following JIS X 0401 prefecture codes. Folder names can also be plain slugs (`kyoto`), codes (`26`), or Japanese/Chinese names (`京都府`, `京都`).

### 2. Process photos locally

```bash
angya-photo-sync \
  --inbox ./angya_inbox \
  --done ./angya_done \
  --output ./assets/travel \
  --travel-data ./travel-data.js
```

### 3. Process and upload directly to Cloudflare R2

With [Wrangler](https://developers.cloudflare.com/workers/wrangler/) authenticated (`npx wrangler login`):

```bash
angya-photo-sync \
  --inbox ./angya_inbox \
  --done ./angya_done \
  --output ./assets/travel \
  --travel-data ./travel-data.js \
  --url-prefix https://img.example.com/travel \
  --r2-bucket my-media-bucket
```

Each processed image and thumbnail is uploaded to `<bucket>/travel/<slug>/<slug>-NN.webp` with `Content-Type: image/webp` and `Cache-Control: public, max-age=31536000, immutable`.

## CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `--inbox PATH` | `$ANGYA_INBOX` | Input directory with per-prefecture subfolders |
| `--init-inbox` | `false` | Create all 47 JIS X 0401 folders inside `--inbox` and exit |
| `--done PATH` | *(none)* | Archive directory for processed originals |
| `--output PATH` | `./assets/travel` | Local output directory for WebP files |
| `--travel-data PATH` | *(none)* | Path to `travel-data.js` to append photo entries |
| `--url-prefix URL` | `./assets/travel` | URL or relative prefix written into `travel-data.js` |
| `--r2-bucket NAME` | *(none)* | Cloudflare R2 bucket name for direct upload via Wrangler |
| `--r2-key-prefix STR` | `travel` | Object key prefix inside the R2 bucket |
| `--main-max-edge PX` | `1600` | Max long edge in pixels for full-size WebP |
| `--thumb-max-edge PX` | `600` | Max long edge in pixels for thumbnail WebP |
| `--dedup-threshold N` | `12` | 64-bit dHash Hamming threshold (`0` disables deduplication) |
| `--no-enhance` | `false` | Disable subtle glare/haze lift and sharpening |
| `--dry-run` | `false` | Preview actions without writing, uploading, or moving files |
| `--keep-inbox` | `false` | Keep originals in `--inbox` even when `--done` is set |

## Running Tests

No external test runner is required—uses Python's built-in `unittest`:

```bash
python -m unittest discover -s tests -v
```

## Related Projects

- **[Technical Write-up (`ARTICLE.md`)](ARTICLE.md)** — *Building a Privacy-Conscious Travel Photo Pipeline with Cloudflare R2* (architecture, RIFF metadata verification, and real storage/performance numbers).
- [japan-angya-map](https://github.com/Sai-yuyuko/japan-angya-map) — Open-source interactive SVG map template for tracking Japan's 47 prefectures.
- [saigyouji.me](https://saigyouji.me/travel.html) — Live production gallery powered by this pipeline and Cloudflare R2.

## License

MIT © [Saigyouji UUZ](https://saigyouji.me/)
