# Building a Privacy-Conscious Travel Photo Pipeline with Cloudflare R2

While building the [Nationwide Angya](https://saigyouji.me/travel.html) travel map on my personal site ([saigyouji.me](https://saigyouji.me))—tracking visited prefectures across Japan with trilingual notes and per-prefecture photo albums—I wanted a photo workflow that was cheap, fast, and hard to mess up from a privacy standpoint. Uploading raw smartphone photos straight to a public static repo leaks GPS coordinates, embeds camera serials and timestamps, bloats Git history, and serves multi-megabyte files to mobile visitors.

This note documents the pipeline I built to solve that: a small Python CLI (`angya-photo-sync`) that ingests raw phone photos, strips and verifies metadata at the container byte level, deduplicates burst shots, uploads immutable WebP pairs to Cloudflare R2, and feeds a lightweight vanilla-JS album and lightbox.

- **Live Gallery**: <https://saigyouji.me/travel.html>
- **CLI Pipeline & Tests**: <https://github.com/Sai-yuyuko/angya-photo-sync>
- **Open-Source Map Template**: <https://github.com/Sai-yuyuko/japan-angya-map>

---

## 1. Why Cloudflare R2

`saigyouji.me` is a zero-build static site hosted on GitHub Pages. Keeping binary travel albums out of Git was the first requirement:

- **A lean Git repository.** Today, the entire `saigyouji.me` repository contains **77 tracked files totaling 3.91 MB**. None of the 102 published travel photos (204 WebP objects) live in Git, so clones, diffs, and GitHub Actions CI stay fast.
- **Zero egress fees and a generous free tier.** [Cloudflare R2](https://developers.cloudflare.com/r2/) includes 10 GB-month of storage and zero egress charges. R2 eliminates egress bandwidth charges, while storage and request operations remain subject to the applicable [pricing tiers](https://developers.cloudflare.com/r2/pricing/).
- **Custom domain + immutable edge caching.** Serving objects from `img.saigyouji.me` behind Cloudflare lets every uploaded file carry `Cache-Control: public, max-age=31536000, immutable`.
- **Clean CSP integration.** Every HTML page on `saigyouji.me` enforces a strict `<meta>` Content Security Policy; adding `https://img.saigyouji.me` to `img-src` allows all album images without loosening `script-src` or opening wildcard image origins.

---

## 2. Raw Photo Ingestion and Normalization

The pipeline starts from a folder-per-prefecture inbox (in my setup, synced from phone via Google Drive into `05_Angya_Inbox/<prefecture>/` and archived to `05_Angya_Done/` after processing):

1. **Prefecture resolution (`resolve_prefecture`).** Folder names map to Japan's 47 JIS X 0401 prefecture codes whether they are written as `26_kyoto`, `26`, `kyoto`, `京都府`, or `京都`.
2. **Format support & RGB normalization.** The CLI reads JPEG, PNG, WebP, TIFF, BMP, and—when `pillow-heif` is installed—iPhone HEIC/HEIF originals. Images with alpha channels (`RGBA`, `LA`, or palette transparency) are composited onto a solid white RGB canvas so downstream WebP encoding never carries unexpected alpha planes.
3. **Restrained default polish (`enhance_photo`).** Travel snapshots taken on overcast days often look flat. Unless `--no-enhance` is passed, the pipeline applies a subtle preset: a 22% blend of `ImageOps.autocontrast(img, cutoff=(0.5, 0.5))`, `1.04×` contrast, `1.06×` color saturation, and a light post-resize `UnsharpMask(radius=1.0, percent=45, threshold=4)`.
4. **Canonical lowercase ASCII naming.** Original camera filenames such as `IMG_9999.jpg` or `DSC01234.JPG`—which often leak shoot dates, sequence numbers, or device conventions—are never preserved. Every exported pair is named `<slug>-NN.webp` and `<slug>-NN-thumb.webp`.

---

## 3. EXIF Orientation and Fail-Closed Metadata Stripping

There is a classic ordering bug when stripping EXIF metadata from smartphone photos: **if you strip EXIF before applying `Orientation`, portrait photos turn sideways.**

In `process_image()`, the pipeline handles orientation and metadata removal in two strict stages:

1. **Bake orientation into pixels first.** `ImageOps.exif_transpose(raw_img)` rotates or mirrors the pixel buffer according to EXIF tag `274` (`Orientation`) while that tag still exists.
2. **Rebuild from raw RGB bytes.** After resizing, pixels are copied into a brand-new image via `Image.frombytes("RGB", main_img.size, main_img.tobytes())` before saving. Because `frombytes` constructs a clean `Image` with an empty `info` dictionary, no EXIF, GPS, XMP, comment, or ICC profile metadata rides along.

Relying on "we didn't pass `exif=` to `save()`" is still an assumption. To fail closed, `verify_webp_clean()` re-reads every written WebP file directly from disk, walks its [RIFF container](https://developers.google.com/speed/webp/docs/riff_container) chunks (`EXIF`, `XMP `, `ICCP`), and re-opens it with Pillow to assert empty metadata. If anything is detected, both output files are deleted immediately and the run aborts:

```python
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
```

**What automation cannot catch (and current upload order):** metadata stripping does not protect against *visual* PII—bystanders' faces, license plates, house entrances, or printed tickets. Although `angya-photo-sync` deliberately never runs `git commit` or `git push`, passing `--r2-bucket` in the current CLI uploads processed WebPs to R2 *before* prompting for visual inspection—meaning those objects are already reachable by URL if a public custom domain is attached. Until an explicit two-step `--upload-reviewed` command is added, the safer workflow is to run locally without `--r2-bucket` first, visually inspect the exported WebPs, upload the reviewed files to R2, and only then commit and publish the site.

---

## 4. WebP Compression and Dual-Size Thumbnails

Each accepted photo is exported as two Lanczos-resampled WebP files using Pillow's highest compression effort (`method=6`):

| Variant | Max Long Edge | Quality | Role |
| :--- | :---: | :---: | :--- |
| Main (`<slug>-NN.webp`) | `1600 px` | `82` | Full-screen lightbox viewing & adjacent preloading |
| Thumbnail (`<slug>-NN-thumb.webp`) | `600 px` | `80` | Prefecture album grid tiles & lightbox thumbnail strip |

A `600 px` thumbnail ceiling is intentionally larger than a `300 px` CSS grid cell so tiles stay crisp on `2×` and `3×` mobile HiDPI screens while still keeping median thumbnail size under `40 KB`. Crucially, the thumbnail is downscaled from the already-cleaned `main_clean` buffer rather than reopening the raw original.

---

## 5. Incremental Sync and Near-Duplicate Filtering

Travel photography usually produces burst shots of the same landmark. To avoid publishing near-identical frames—and to keep repeated runs safe—the CLI combines four mechanisms:

1. **64-bit perceptual difference hashing (`compute_dhash`).** Each candidate image is orientation-transposed, converted to grayscale, resized to `9×8` with Lanczos resampling, and encoded as a 64-bit horizontal gradient bitmask. Before processing a new file, `is_near_duplicate()` compares its `dHash` against existing local `*-thumb.webp` files (and earlier images in the same batch) using Hamming distance `<= 12` (configurable via `--dedup-threshold`, or `0` to disable).
2. **Collision-free sequence numbering (`next_sequence_index`).** Because processed WebPs are hosted on R2 rather than committed to Git, checking only local disk could reuse numbers on a fresh clone. `next_sequence_index()` scans both `--output` on disk and existing URLs inside `travel-data.js`, starting at `max_idx + 1`.
3. **Scoped `travel-data.js` updates (`update_travel_data_js`).** New entries (`{ src, thumb, caption: "" }`) are appended strictly inside the `visited: { ... }` block for matching prefecture codes, leaving the `prefectures: { ... }` lookup table untouched. If a prefecture has not been added to `visited` yet, the CLI prints a reminder so you can add its trilingual travel note manually.
4. **Direct R2 upload & inbox archiving.** When `--r2-bucket` is passed, `upload_to_r2()` invokes `wrangler r2 object put <bucket>/<key> --remote` with `--content-type image/webp` and `--cache-control "public, max-age=31536000, immutable"`. Once processed (and uploaded, if enabled), the raw original is moved from `--inbox` into `--done` so the next run only sees new photos. *(Note: because this step runs immediately after local verification, omit `--r2-bucket` on the first pass if you want to visually review images before they reach a public R2 domain.)*

---

## 6. Frontend Album Loading and Lightbox UX

On the frontend, `travel.js` renders each prefecture's album without any framework or runtime image-transformation proxy:

- **Capped 1–6+ adaptive grid.** The prefecture detail card renders at most 6 tiles (`record.photos.slice(0, 6)`), using `photo.thumb` with native `loading="lazy"`. When a prefecture has more than 6 photos, the sixth tile becomes an accessible `+N` overflow button (`aria-label` localized as `"View all {n} (<prefecture>)"`).
- **On-demand full-size loading & adjacent preloading.** Clicking any tile opens the full-screen lightbox (`openLightbox`), swaps to `photo.src`, and immediately preloads `idx + 1` and `idx - 1` full-size images into a `preloadedUrls` `Set` so arrow-key and swipe navigation feels instant.
- **Lazy lightbox thumbnail strip.** When an album has multiple photos, `renderLightboxStrip()` builds a horizontal strip where the first 6 thumbnails load eagerly (`loading="eager"`) and the rest use `loading="lazy"` and `decoding="async"`.
- **Keyboard, focus, and touch isolation.** The lightbox locks body scroll, moves focus to the close button and restores it to the triggering tile on close, supports `ArrowLeft` / `ArrowRight` / `Escape` and `Tab` focus trapping, and ignores horizontal swipes that originate inside `#lightbox-strip` so scrolling the thumbnail strip never accidentally flips the main photo.

---

## 7. Real-World Storage and Performance Measurements

The table below summarizes measurements collected on **2026-12-15** across the live production gallery (**14 visited prefectures, 102 published photos / 204 R2 objects**):

| Metric | Count | Total Size | Mean | Median | Min – Max |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Archived raw originals (`05_Angya_Done`) | `104` | **`637.05 MB`** | `~6.13 MB` | — | — |
| Main WebP (`<= 1600 px`, Q82, `method=6`) | `102` | **`31.76 MB`** | `318.8 KB` | **`267.9 KB`** | `65.2 – 850.6 KB` |
| Thumbnail WebP (`<= 600 px`, Q80, `method=6`) | `102` | **`4.20 MB`** | `42.2 KB` | **`39.1 KB`** | `14.7 – 104.0 KB` |
| **Combined R2 storage** | `204` | **`35.96 MB`** | — | — | **`0.351%`** of 10 GB free tier |
| Static site Git repo (`saigyouji.me`) | `77` | **`3.91 MB`** | — | — | `0` travel photos in Git |

**Key takeaways:**

- **94.4% storage difference (archive vs. published collection):** The published WebP collection (`35.96 MB` across `102` photos) occupies **94.4% less storage** than the archived source collection (`637.05 MB` across `104` files), including the effects of image selection and compression (rather than a strict 1:1 compression ratio on an identical `102`-photo input set). Even after covering 14 of Japan's 47 prefectures, **99.65%** of Cloudflare R2's 10 GB free storage tier remains unused.
- **Lightweight initial card load:** Displaying 6 thumbnails on a prefecture card transfers **`~235 KB` at the median** (`6 × 39.1 KB`), compared to **`~1.6 MB`** for 6 full-size WebPs or **`~37 MB`** for 6 raw originals.
- **Verified edge caching (`GET` vs. `HEAD`):** During testing on `img.saigyouji.me`, `HEAD` requests returned `CF-Cache-Status: DYNAMIC` while repeated `GET` requests returned `CF-Cache-Status: HIT` (with `Content-Type: image/webp` and `Cache-Control: public, max-age=31536000, immutable`). This observation is specific to the tested configuration; per [Cloudflare's cache behavior documentation](https://developers.cloudflare.com/cache/concepts/cache-behavior/), cacheable `HEAD` requests can be handled via `GET` depending on setup.

---

## 8. Limitations and Trade-offs

- **Immutable caching makes in-place edits sticky.** Because every object ships with `max-age=31536000, immutable`, purging Cloudflare's edge cache does not invalidate existing browser caches. For corrected images, publishing a new versioned filename is the most reliable approach. When an image must be replaced or withdrawn for privacy reasons, the old object should also be deleted from public R2 storage and purged from the edge cache.
- **Upload precedes visual review when `--r2-bucket` is enabled.** In the current CLI, `--r2-bucket` uploads WebP pairs immediately after metadata verification and before prompting for human review, exposing unreviewed images if the bucket is bound to a public domain. Splitting upload into an explicit `--upload-reviewed` step is a planned improvement; until then, run without `--r2-bucket` first, inspect locally, and upload afterward.
- **Local-only `dHash` baseline.** `compute_dhash()` compares new candidates against local `*-thumb.webp` files in `--output`, not against objects already on R2. On a clean machine without local thumbnails, burst deduplication only applies within the current batch.
- **Per-file `wrangler` subprocesses.** Calling `npx wrangler r2 object put` once per file is simple and reliable for incremental travel batches (5–30 photos), but bulk migrations of hundreds of images would be much faster via R2's S3-compatible API (`boto3` or `rclone`).
- **Single WebP format (no AVIF or `srcset`).** Serving one `1600 px` WebP and one `600 px` WebP per photo avoids build pipelines and keeps `travel-data.js` readable by hand, at the cost of leaving marginal AVIF byte savings on the table.
- **Visual privacy still requires human eyes.** EXIF/GPS verification guarantees clean containers, not clean frames—visually inspecting every exported photo before publishing remains non-negotiable.

---

## References

- [Cloudflare R2 Documentation](https://developers.cloudflare.com/r2/) & [Pricing](https://developers.cloudflare.com/r2/pricing/)
- [Cloudflare Cache Behavior](https://developers.cloudflare.com/cache/concepts/cache-behavior/)
- [Cloudflare Edge & Browser Cache TTL](https://developers.cloudflare.com/cache/how-to/edge-browser-cache-ttl/)
- [Google WebP Container Specification (RIFF)](https://developers.google.com/speed/webp/docs/riff_container)
- [Pillow `ImageOps.exif_transpose`](https://pillow.readthedocs.io/en/stable/reference/ImageOps.html#PIL.ImageOps.exif_transpose)
- [Kind of Like That — dHash Perceptual Hashing (Neal Krawetz)](https://www.hackerfactor.com/blog/index.php?/archives/529-Kind-of-Like-That.html)
- [MDN: `Cache-Control` (`immutable`)](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Cache-Control#immutable)

---

*This article is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (attribution required). The accompanying source code is licensed under MIT.*
