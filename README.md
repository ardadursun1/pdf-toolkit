# PDF Toolkit

A free, open-source, four-tab desktop PDF application for Windows and macOS — built with Python, PySide6 (Qt), pikepdf, Pillow, and pypdfium2, with **no AGPL dependencies**.

| Compress | Merge |
| :---: | :---: |
| ![Compress tab](docs/screenshots/compress_tab.png) | ![Merge tab](docs/screenshots/merge_tab.png) |
| **Split** | **Pages** |
| ![Split tab](docs/screenshots/split_tab.png) | ![Pages tab](docs/screenshots/pages_tab.png) |

## Features (v0.2.0)

### 1. Compress
- **Placement-Aware Image Compression**: Parses page and nested Form XObject content-stream transformation matrices (`q`/`Q`, `cm`, Form `/Matrix`, rotated/skewed placements, `/UserUnit`) to compute the true on-page DPI of every raster image. When an image is reused at multiple sizes, the lowest effective DPI (`ref_dpi`) governs downsampling so no placement drops below your target DPI.
- **Three Balanced Presets**:
  - **Low** (`200 DPI`, JPEG quality `85`) — high visual fidelity, modest reduction
  - **Medium** (`150 DPI`, JPEG quality `75`) — balanced quality and file size *(default)*
  - **High** (`100 DPI`, JPEG quality `60`) — smallest file size
- **Target File-Size Mode**: Runs a bounded binary search (at most 5 attempts) across calibrated DPI/JPEG steps down to a `72 DPI / Q45` quality floor to find the highest-quality output under your target `MB`/`KB` limit (skips untouched if already under target).
- **Batch Compression**: Queue multiple PDFs via drag-and-drop, file picker, or whole-folder import with per-file error isolation so a single encrypted or corrupt file never aborts the rest of the batch.
- **Sharp Text, Vectors & Transparency**: Text and vector paths are never rasterized. Supports `DeviceRGB`, `DeviceGray`, and `ICCBased` (`N=1` and `N=3`, preserving the original PDF color profile), plus 8-bit soft-masked (`/SMask`) transparency downsampled in premultiplied-alpha space (`RGBa` / `La` LANCZOS) to prevent dark or bright edge halos.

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

### Shared Safety & Native Desktop Experience
- **Non-Destructive Atomic Output**: Never modifies or overwrites your original PDFs. Writes via temporary files with numbered collision suffixes (`(1)`, `(2)`, …) and symlink/hardlink + Windows reserved device-name protection.
- **Document Integrity Warnings**: Detects digital signatures, owner-password permission restrictions, and PDF/A archival metadata (preserving non-object-stream structure for PDF/A-1) across all four tools and warns clearly in the results panel.
- **Responsive Qt UI**: Cooperative background cancellation across all tabs, automatic light/dark palette adaptation, and English / Turkish UI localization based on system locale.

---

## Download & Installation (End Users)

Pre-built binaries are published on the [**GitHub Releases**](../../releases) page:

- **Windows (10 / 11 x64)**: Download `PDF-Toolkit-windows-X64.exe` and run it directly — no installation or Python runtime required.
- **macOS (Apple Silicon / arm64)**: Download `PDF-Toolkit-macos-ARM64.zip`, extract it, and move `PDF-Toolkit.app` to your *Applications* folder (or run it in place).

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

- **Digitally signed PDFs**: Saving a modified, merged, split, or reordered PDF invalidates cryptographic byte-range signatures. Your original signed PDF is never modified, and the UI warns that signatures in the output copy may be invalid.
- **Password-protected PDFs**: PDFs requiring a user password to open are rejected with an error. PDFs encrypted with an empty user password (owner-password permission restrictions only) are processed into an unrestricted copy and flagged with a warning.
- **PDF/A documents**: PDF/A-1 files are saved without generating PDF 1.5 object streams, and the UI notes that modifying streams or pages may affect strict PDF/A conformance.

---

## v0.3 Roadmap

- Password protection: add password encryption and unlock PDFs with a known user password
- Text/image watermarks and customizable page numbering
- PDF ↔ image conversion (export pages as PNG/JPEG and create PDFs from images)
- In-app language (TR/EN) and light/dark theme selector
- Document metadata inspection and sanitization
- Lossless Flate resampling for low-color diagrams and UI screenshots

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

# Run tests and linters
pytest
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
- Build a standalone Windows `.exe` or macOS `.app` bundle with PyInstaller (automatically verifies bundled `pdfium.dll` / `libpdfium.dylib`):
  ```bash
  python scripts/build_exe.py
  ```
- Regenerate deterministic copyright-free test fixtures:
  ```bash
  python tests/fixtures/make_fixtures.py
  ```

---

## Türkçe Özet

**PDF Toolkit**, Windows ve macOS için geliştirilen, MIT lisanslı açık kaynaklı, 4 sekmeli bir masaüstü PDF düzenleme uygulamasıdır (hiçbir AGPL bağımlılığı içermez).

- **Sıkıştır (Compress)**: Metin ve vektör çizimlerine dokunmadan, görsellerin sayfa üzerindeki gerçek yerleşim boyutuna (CTM / DPI) göre 3 ön ayarla (*Düşük* 200 DPI, *Orta* 150 DPI, *Yüksek* 100 DPI) veya **Hedef boyut** moduyla (en fazla 5 denemeli ikili arama, `72 DPI / Q45` kalite tabanı) boyutu küçültür; şeffaflık (`/SMask`) kenarlarında halo oluşumunu önler ve çoklu dosya/klasör **toplu sıkıştırma** kuyruğunu dosya bazlı hata yalıtımıyla destekler.
- **Birleştir (Merge)**: Birden çok PDF dosyasını istediğiniz sırayla tek bir PDF belgesinde birleştirir.
- **Böl (Split)**: Sayfa aralıklarına (`1-3, 5, 8-10`), her sayfayı ayrı PDF yapmaya veya her `N` sayfada bir bölmeye olanak tanır; iptal veya hata durumunda yarım kalan çıktıları otomatik temizler.
- **Sayfalar (Pages)**: Arka planda `pypdfium2` ile üretilen sayfa küçük resimleri üzerinden sayfa silme, yeniden sıralama ve `90°`/`180°`/`270°` döndürme işlemlerini yapar.
- **Güvenli çıktı ve bütünlük uyarıları**: Orijinal dosyaları asla değiştirmez veya üzerine yazmaz. Dijital imzalı, sahip parolalı ve PDF/A belgelerde kullanıcıyı sonuç panelinde açıkça uyarır.
- **İmzasız uygulama ve platform durumu**: Windows'ta ilk çalıştırmada SmartScreen uyarısı çıkarsa *Ek bilgi → Yine de çalıştır* adımlarını izleyin. macOS `.app` paketi GitHub Actions üzerinde otomatik derlenip test edilmektedir ancak henüz fiziksel bir Mac cihazda doğrulanmamıştır (*deneysel*); Gatekeeper uyarısında uygulamaya *sağ tık → Aç* veya *Sistem Ayarları → Gizlilik ve Güvenlik → Yine de Aç* iznini kullanabilirsiniz.

---

## License

Released under the [MIT License](LICENSE).
