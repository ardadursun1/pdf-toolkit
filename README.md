# PDF Toolkit

A free, open-source, 7-tool local desktop and CLI PDF application for Windows and macOS — built with Python, PySide6 (Qt), pikepdf, Pillow, and pypdfium2, with **no AGPL dependencies** and **no cloud uploads**.

![Compress tool](docs/screenshots/compress_tab.png)

| Merge | Split |
| :---: | :---: |
| ![Merge tool](docs/screenshots/merge_tab.png) | ![Split tool](docs/screenshots/split_tab.png) |
| **Pages** | **Convert** |
| ![Pages tool](docs/screenshots/pages_tab.png) | ![Convert tool](docs/screenshots/convert_tab.png) |
| **Security** | **Watermark** |
| ![Security tool](docs/screenshots/security_tab.png) | ![Watermark tool](docs/screenshots/watermark_tab.png) |

## Features (v0.4.0)

### 1. Compress
- **Placement-Aware Image Compression**: Parses page and nested Form XObject content-stream transformation matrices (`q`/`Q`, `cm`, Form `/Matrix`, rotated/skewed placements, `/UserUnit`) to compute the true on-page DPI of every raster image. When an image is reused at multiple sizes, the lowest effective DPI (`ref_dpi`) governs downsampling so no placement drops below your target DPI.
- **Three Balanced Presets**:
  - **Low** (`200 DPI`, JPEG quality `85`) — high visual fidelity, modest reduction
  - **Medium** (`150 DPI`, JPEG quality `75`) — balanced quality and file size *(default)*
  - **High** (`100 DPI`, JPEG quality `60`) — smallest file size
- **Lossless Low-Color Resampling**: Lossless streams (such as `/FlateDecode` diagrams, charts, and UI screenshots with `<= 256` unique colors) are resampled losslessly into `/FlateDecode` instead of lossy JPEG to eliminate ringing artifacts and size bloat. Rich photographs (`> 256` colors) continue using JPEG (`/DCTDecode`).
- **Target File-Size Mode**: Runs a bounded binary search (at most 5 attempts) across calibrated DPI/JPEG steps down to a `72 DPI / Q45` quality floor to find the highest-quality output under your target `MB`/`KB` limit (skips untouched if already under target).
- **Batch Compression**: Queue multiple PDFs via drag-and-drop, file picker, or whole-folder import with per-file error isolation so a single encrypted or corrupt file never aborts the rest of the batch.
- **Sharp Text, Vectors & Transparency**: Text and vector paths are never rasterized. Supports `DeviceRGB`, `DeviceGray`, and `ICCBased` (`N=1` and `N=3`, preserving the original PDF color profile), plus 8-bit soft-masked (`/SMask`) transparency downsampled in premultiplied-alpha space (`RGBa` / `La`) to prevent dark or bright edge halos.

### 2. Merge
- **Multi-PDF Combining**: Add multiple PDFs via drag-and-drop or file dialog, reorder entries, and combine them into `<first>_merged.pdf` while preserving page structure, AcroForm fields, bookmarks/outlines, and optional content layers.

### 3. Split
- **Flexible Page Splitting**:
  - **Page ranges** (e.g., `1-3, 5, 8-10`) — writes one PDF per range or single page
  - **Extract every page** — zero-padded `<name>_page_01.pdf` numbering for natural sort order
  - **Every N pages** — splits into fixed-size page chunks
- **Transactional Rollback**: If cancelled or interrupted midway, any partial output files created during the run are automatically cleaned up while pre-existing files remain untouched.

### 4. Pages
- **Visual Page Organizer**: Renders page thumbnails asynchronously on a background thread (`pypdfium2`) while keeping the grid immediately interactive.
- **Delete, Reorder & Rotate**: Remove selected pages (preventing empty-document deletion), move pages forward/backward, apply relative `90°` / `180°` / `270°` rotations with instant cached-thumbnail transforms, or reset all edits before saving `<name>_edited.pdf`.

### 5. Convert
- **Images → PDF**: Queue JPG, PNG, WebP, BMP, and TIFF images, reorder them, apply automatic EXIF orientation correction, flatten alpha onto a white background, and choose **Fit image**, **A4**, or **Letter** page sizing (`<first>_images.pdf`).
- **PDF → Images**: Export selected or all pages to **PNG** or **JPEG** at `72–300 DPI` with zero-padded naming (`<name>_page_01.png`), shared PDFium locking, and full rollback on cancellation or failure.

### 6. Security
- **Protect (AES-256)**: Encrypt PDFs with a user/open password, optional owner/permissions password, and granular toggles for **printing**, **copying text/images**, and **modifying the document** (`<name>_protected.pdf`).
- **Unlock**: Remove password protection when you supply the valid password (`<name>_unlocked.pdf`); skips unencrypted files safely without creating copies.
- **Metadata Preview & Cleanup**: Inspect DocInfo fields and XMP presence, then sanitize all document metadata and XMP streams in one click (`<name>_cleaned.pdf`).
- **Flatten**: Vector-preserving form field and annotation flattening that renders `/AP /N` (respecting `/AS`) with a fallback Form XObject when appearances are missing, preserves `/Link` annotations, skips untouched when nothing needs flattening (`skipped=True`), and outputs `<name>_flattened.pdf`.

### 7. Watermark
- **Text Watermark**: Stamp crisp, Unicode-safe (full Turkish glyph support) rotated text watermarks with customizable font size, opacity, angle, position, and preset colors (`<name>_watermarked.pdf`).
- **Image Watermark**: Place transparent logos or stamps (PNG/JPG/WebP/BMP/TIFF) with configurable scale, opacity, angle, and position.
- **Page Numbers**: Add `/Rotate`-aware page numbering (`1, 2, 3`, `1 / 10`, `- 1 -`) with custom starting number, font size, margin, color, position, and optional page ranges (`<name>_numbered.pdf`).

### Shared Desktop Experience & Safety
- **Sidebar Navigation, Theme & Live Language Switching**: Left sidebar hosts all 7 tools plus persistent **Light / Dark / neutral-surface System** theme and live **English / Türkçe / System** language selectors (stored via `QSettings`). Switching languages updates every panel immediately without losing loaded files, queues, edits, or results.
- **Keyboard Shortcuts, Last-Used Folders & Open With**: Switch tools with `Ctrl+1`–`Ctrl+7`, open files with `Ctrl+O`, and cooperatively cancel active work with `Esc`. Remembers your last-used input/output folders via `QSettings` and supports OS **"Open With"** / startup PDF arguments (including macOS `QFileOpenEvent`).
- **Non-Destructive Atomic Output**: Never modifies or overwrites your original PDFs. Writes via temporary files with numbered collision suffixes (`(1)`, `(2)`, …) and symlink/hardlink + Windows reserved device-name protection.
- **Document Integrity Warnings**: Detects digital signatures, owner-password permission restrictions, and PDF/A archival metadata (preserving non-object-stream structure for PDF/A-1) and warns clearly in the results panel.
- **Responsive Cooperative Workers**: All heavy operations run off the UI thread with progress reporting and cooperative cancellation (`QThread.terminate()` is never used).

---

## CLI Usage

A lightweight, pure-Python `argparse` CLI (`pdftoolkit-cli` when installed, or standalone `PDF-Toolkit-CLI`) exposes all 7 tools plus `info` without requiring `PySide6`:

```bash
# Inspect page count, size, encryption, and integrity flags
pdftoolkit-cli info report.pdf --json

# Compress to a target size
pdftoolkit-cli compress scan.pdf --target-size 2MB

# Merge and split
pdftoolkit-cli merge a.pdf b.pdf -o combined.pdf
pdftoolkit-cli split combined.pdf --ranges "1-3, 5"

# Convert PDF pages to PNG images
pdftoolkit-cli convert to-images report.pdf --format png --dpi 150

# Flatten forms/annotations (pass password securely via stdin)
echo my-password | pdftoolkit-cli security flatten form.pdf --password-stdin

# Add a text watermark
pdftoolkit-cli watermark text report.pdf "CONFIDENTIAL" --opacity 0.35
```

Pass `--json` for machine-readable output, `-q` / `--quiet` to suppress human-readable stdout, and `--password-stdin` to avoid exposing passwords in shell history. Exit codes: `0` success, `1` operational error, `2` invalid CLI arguments, `130` cancelled / interrupted.

---

## Download & Installation (End Users)

Pre-built binaries are published on the [**GitHub Releases**](../../releases) page:

- **Windows (10 / 11 x64)**:
  - Desktop GUI: `PDF-Toolkit-windows-X64.exe` (run directly — no installation or Python runtime required)
  - Standalone CLI: `PDF-Toolkit-CLI-Windows.exe`
- **macOS (Apple Silicon / arm64)**:
  - Desktop GUI: `PDF-Toolkit-macos-ARM64.zip` (extract and move `PDF-Toolkit.app` to *Applications*, or run in place)
  - Standalone CLI: `PDF-Toolkit-CLI-macOS.zip`

### Unsigned Application Warnings

Release binaries are built transparently on GitHub Actions and are **not code-signed** with paid Microsoft Authenticode or Apple Developer certificates, so the operating system will show a first-launch warning:

- **Windows SmartScreen** (*"Windows protected your PC"*):
  1. Click **More info**.
  2. Click **Run anyway**.
- **macOS Gatekeeper** (*unidentified developer / app not notarized*):
  1. In Finder, **Control-click (right-click)** `PDF-Toolkit.app` and select **Open**.
  2. If macOS still blocks launch, open **System Settings → Privacy & Security**, scroll down to the *Security* section, and click **Open Anyway** next to `PDF-Toolkit.app`.

---

## Platform Status & Known Limitations

### Platform Status

- **Windows**: Verified and tested both locally and on GitHub Actions (`windows-latest`).
- **macOS (`experimental` — CI-built, untested on physical Mac hardware)**: The macOS `.app` bundle and full automated test suite build and pass on GitHub Actions (`macos-latest`), but the packaged app has not yet been manually tested on physical Mac hardware. Issues and feedback from macOS users are welcome.

### Skipped Image & Mask Formats (Compression)

To guarantee zero silent visual corruption, unsupported or ambiguous image structures are left untouched and itemized in the **Details** panel:

- **Color spaces**: `CMYK` (`DeviceCMYK` or `ICCBased` with `N=4`), `Indexed` palettes, `Lab`, `CalRGB`, `Separation`, and `DeviceN`.
- **Bit depths & filters**: 1-bit monochrome images, non-8-bit components (e.g., 16-bit), `JBIG2Decode`, `CCITTFaxDecode`, and `JPXDecode` (JPEG2000).
- **Complex masks & decode transforms**: Soft masks with `/Matte` pre-blending, `/SMask` streams shared by multiple images, embedded `/SMaskInData`, explicit or color-key `/Mask`, stencil `/ImageMask`, and custom `/Decode` arrays.
- **Unplaced or non-page usage**: Images without static page/Form `Do` placements (`placement_unknown`) and images referenced inside annotation appearances (`/Annots`), tiling patterns, Type 3 font glyphs, or soft-mask transparency groups (`non_page_usage`).

### Document Integrity Notes

- **Digitally signed PDFs**: Saving a modified, merged, split, reordered, or watermarked PDF invalidates cryptographic byte-range signatures. Your original signed PDF is never modified, and the UI warns that signatures in the output copy may be invalid.
- **Password-protected PDFs**: Tools that modify content require an unlocked PDF; use the **Security** tool to unlock or re-encrypt PDFs when you know the password. PDFs encrypted with an empty user password (owner-password permission restrictions only) are processed into an unrestricted copy and flagged with a warning.
- **PDF/A documents**: PDF/A-1 files are saved without generating PDF 1.5 object streams, and the UI notes that modifying streams or pages may affect strict PDF/A conformance.

---

## Future Ideas

- Optional external OCR plugin for searchable PDF layers
- Code-signed Windows and macOS installers / notarization

---

## Development

Requires **Python 3.11+**.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS:   source .venv/bin/activate

pip install -e ".[dev]"

# Launch the desktop UI
python -m pdftoolkit.main

# Use the CLI
pdftoolkit-cli --help

# Run tests and linters
pytest -q --tb=short
ruff check .
ruff format --check .
```

### Developer & Packaging Scripts

- Inspect image XObjects, color spaces, masks, and computed CTM placements/DPIs:
  ```bash
  python scripts/inspect_images.py path/to/document.pdf
  ```
- Benchmark all three presets and optionally verify rendered pixel differences:
  ```bash
  python scripts/try_compress.py --verify --verify-dpi 150 path/to/document.pdf
  ```
- Build a standalone Windows `.exe` or macOS `.app` bundle with PyInstaller (automatically verifies bundled `pdfium.dll` / `libpdfium.dylib`), or build the lightweight `PySide6`-free CLI binary:
  ```bash
  python scripts/build_exe.py
  python scripts/build_exe.py --target cli
  ```
- Regenerate deterministic copyright-free test fixtures:
  ```bash
  python tests/fixtures/make_fixtures.py
  ```

---

## Türkçe Özet

**PDF Toolkit**, Windows ve macOS için geliştirilen, MIT lisanslı, açık kaynaklı ve tamamen yerel çalışan 7 araçlı bir masaüstü ve CLI PDF düzenleme uygulamasıdır (hiçbir AGPL bağımlılığı veya bulut yüklemesi içermez).

- **Sıkıştır (Compress)**: CTM/DPI tabanlı 3 ön ayar (*Düşük* 200 DPI, *Orta* 150 DPI, *Yüksek* 100 DPI), az renkli diyagram/grafiklerde kayıpsız `/FlateDecode` yeniden örnekleme, **Hedef boyut** modu (`72 DPI / Q45` kalite tabanı, en fazla 5 denemeli ikili arama), `/SMask` halo koruması ve çoklu dosya/klasör **toplu sıkıştırma** kuyruğu sunar.
- **Birleştir (Merge)**: Birden çok PDF dosyasını AcroForm, yer imi ve katmanları koruyarak istediğiniz sırayla tek belgede birleştirir.
- **Böl (Split)**: Sayfa aralıklarına (`1-3, 5, 8-10`), her sayfaya veya her `N` sayfada bir böler; iptal veya hata durumunda yarım çıktıları geri alır (rollback).
- **Sayfalar (Pages)**: Arka planda `pypdfium2` ile üretilen küçük resimler üzerinden sayfa silme, sıralama ve `90°`/`180°`/`270°` döndürme yapar.
- **Dönüştür (Convert)**: Görselleri PDF'e (EXIF yön düzeltme, Görsele Sığdır / A4 / Letter) veya PDF sayfalarını `PNG`/`JPEG` görsellere (`72–300 DPI`, sayfa aralığı destekli) dönüştürür.
- **Güvenlik (Security)**: AES-256 şifreleme (yazdırma/kopyalama/düzenleme izinleri), parola ile şifre kaldırma, DocInfo/XMP metadata görüntüleme ve tek tıkla temizleme ile vektör koruyucu form/açıklama **Düzleştirme (Flatten)** (`/Link` bağlantıları korunur, `<ad>_flattened.pdf`) sunar.
- **Filigran (Watermark)**: Türkçe karakter uyumlu metin filigranı, şeffaf görsel/logo filigranı ve sayfa `/Rotate` açısına uyumlu sayfa numarası ekler.
- **CLI ve masaüstü deneyimi**: `PySide6` gerektirmeyen `pdftoolkit-cli` / `PDF-Toolkit-CLI` komut satırı aracı 7 aracın tamamını ve `info` / `security flatten` komutlarını (`--json`, `--password-stdin`) destekler. Arayüzde kalıcı **Açık / Koyu / nötr Sistem tema**, canlı **TR / EN dil seçici**, klavye kısayolları (`Ctrl+1..7`, `Ctrl+O`, `Esc`), kalıcı son girdi/çıktı klasörü ve **"Birlikte Aç"** başlangıç dosyası desteği (macOS `QFileOpenEvent` dahil) bulunur.
- **İmzasız uygulama ve platform durumu**: GitHub Releases üzerinde Windows ve macOS için GUI + CLI olmak üzere 4 derleme varlığı yayınlanır. Windows'ta ilk açılışta SmartScreen uyarısı çıkarsa *Ek bilgi → Yine de çalıştır* adımlarını izleyin. macOS `.app` paketi GitHub Actions üzerinde otomatik derlenip test edilmektedir ancak henüz fiziksel bir Mac cihazda doğrulanmamıştır (*deneysel*).

---

## License

Released under the [MIT License](LICENSE).
