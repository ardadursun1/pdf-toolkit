# AGENTS.md — PDF Toolkit

## Proje özeti
Windows ve macOS'ta çalışan, sol kenar çubuklu (`#sidebar` + `QStackedWidget`) 7 araçlı masaüstü ve CLI destekli bir PDF düzenleme uygulaması.
Mevcut özellikler (v0.4.0):
- **Sıkıştır (Compress):** CTM tabanlı görsel sıkıştırma (3 ön ayar), az renkli (`<= 256` renk) kayıpsız `/FlateDecode` görsellerde kayıpsız yeniden örnekleme (`BOX` + `zlib` level 9; asla kayıplı JPEG'e zorlanmaz), hedef boyuta göre sıkıştırma (`compress_to_target_size`, en fazla 5 denemeli ikili arama, `72 DPI / Q45` kalite tabanı) ve çoklu dosya/klasör toplu sıkıştırma (`compress_batch`, dosya bazlı hata yalıtımı).
- **Birleştir (Merge):** Birden çok PDF dosyasını sıralayıp AcroForm/yer imi/katman koruyarak tek belgede birleştirme.
- **Böl (Split):** Sayfa aralıklarına (`1-3, 5, 8-10`), her sayfaya veya her `N` sayfaya göre bölme (iptal/hata durumunda tam rollback).
- **Sayfalar (Pages):** Arka planda `pypdfium2` sayfa küçük resimleriyle sayfa silme, yeniden sıralama ve `90°`/`180°`/`270°` döndürme.
- **Dönüştür (Convert):** Görseller → PDF (`images_to_pdf`, EXIF yön düzeltme, `FIT_IMAGE`/`A4`/`LETTER`) ve PDF → Görseller (`pdf_to_images`, `PNG`/`JPEG`, 72–300 DPI, opsiyonel sayfa aralığı, iptal/hata durumunda tam rollback).
- **Güvenlik (Security):** 4 alt mod — AES-256 şifre ekleme (`encrypt_pdf`, yazdırma/kopyalama/düzenleme izinleri), şifre kaldırma (`decrypt_pdf`), DocInfo/XMP metadata okuma (`read_pdf_metadata`) ve tek tıkla temizleme (`clean_pdf_metadata`), vektör koruyucu form ve açıklama düzleştirme (`flatten_pdf`, `/AP /N` + `/AS`, eksik `/AP` için yedek Form XObject, `/Link` koruma, düzleştirilecek öğe yoksa `skipped=True`, `_flattened.pdf`).
- **Filigran (Watermark):** Unicode Türkçe destekli metin filigranı (`add_text_watermark`), şeffaf görsel/logo filigranı (`add_image_watermark`) ve `/Rotate` uyumlu sayfa numarası ekleme (`add_page_numbers`).
- **Tema, Dil ve Masaüstü Deneyimi:** Sol kenar çubuğunda kalıcı (`QSettings`) **Açık / Koyu / nötr yüzeyli Sistem tema** (`ThemeMode`, `build_system_palette`), uygulama içi canlı **TR / EN / Sistem dil seçici** (`LanguageMode`, durum koruyan `retranslate_ui()`), klavye kısayolları (`Ctrl+1..7`, `Ctrl+O`, `Esc`), kalıcı son girdi/çıktı klasörü (`QSettings`) ve "Birlikte Aç" başlangıç dosya argümanları (`extract_startup_paths`, `open_startup_files`, macOS `QFileOpenEvent`).
- **CLI (`src/pdftoolkit/cli.py`):** Sıfır yeni bağımlılıklı `argparse` arayüzü (`pdftoolkit-cli`); `PySide6` ve `pdftoolkit.ui` import etmeden 7 araç + `info` + `security flatten` komutlarını, `--json`, `--quiet`, `--password-stdin` (parola sızıntı korumalı) ve standart `0`/`1`/`2`/`130` çıkış kodlarını destekler.

Planlanan ek özellikler (v0.5+): opsiyonel harici OCR eklentisi, imzalı kurulum paketleri.
Açık kaynak, MIT lisanslı, GitHub'da yayınlanır.

## Teknoloji yığını (değiştirme)
- Python 3.11+
- Arayüz: PySide6 (Qt)
- PDF işleme: pikepdf (yapı, içerik akışı ayrıştırma, sıkıştırma, birleştirme, bölme, sayfa düzenleme, şifreleme, metadata, kaydetme)
- Görsel işleme ve sıkıştırma: Pillow
- PDF render ve önizleme: pypdfium2 (çalışma zamanı bağımlılığı; üretimde yalnızca `core/convert.py` içindeki `pdf_to_images` ve `ui/worker.py` içindeki `ThumbnailWorker` altında, paylaşımlı `core._pdfium.PDFIUM_LOCK` ile serileştirilerek kullanılır)
- Test: pytest (`276` otomatik test)
- Lint/format: ruff
- Paketleme: PyInstaller (`>=6.0,<7.0`)
- Bağımlılık yönetimi: pyproject.toml

## Yasaklı bağımlılıklar
- PyMuPDF / fitz (AGPL, MIT lisansla uyumsuz)
- Ghostscript (AGPL, harici kurulum gerektirir)
Yeni bir bağımlılık eklemeden önce lisansını kontrol et ve bana sor.

## Klasör yapısı
```
pdf-toolkit/
├── src/pdftoolkit/
│   ├── core/        # Saf iş mantığı: _io.py, _pdfium.py, compress.py, batch.py, merge.py, split.py, pages.py, convert.py, security.py, flatten.py, watermark.py, placement.py, info.py, paths.py, reader.py, errors.py
│   ├── ui/          # Sadece PySide6 arayüz kodu: main_window.py, theme.py, _shared.py, drop_area.py, compress_tab.py, merge_tab.py, split_tab.py, pages_tab.py, convert_tab.py, security_tab.py, watermark_tab.py, worker.py
│   ├── cli.py       # Sıfır yeni bağımlılıklı argparse CLI arayüzü (PySide6/ui import yasağı)
│   ├── strings.py   # Tüm kullanıcı metinleri (TR + EN)
│   └── main.py      # Uygulama giriş noktası
├── scripts/         # Geliştirici ve paketleme araçları: build_exe.py, inspect_images.py, try_compress.py
├── tests/
│   ├── fixtures/    # Test PDF'leri (küçük, telifsiz) + make_fixtures.py
│   ├── helpers.py   # ROI + 16x16 blok bazlı görsel regresyon doğrulayıcıları
│   └── test_*.py    # 276 birim, görsel regresyon, CLI, paketleme ve UI testi
├── docs/screenshots/ # compress_tab.png, merge_tab.png, split_tab.png, pages_tab.png, convert_tab.png, security_tab.png, watermark_tab.png
├── .github/workflows/  # ci.yml ve release.yml
├── AGENTS.md
├── pyproject.toml
├── LICENSE
└── README.md
```

## Mimari kurallar
1. `core/` ve `cli.py` içinde ASLA `PySide6` veya arayüz kodu (`pdftoolkit.ui`) import edilmez. `pypdfium2` üretimde YALNIZCA `core/convert.py` (`pdf_to_images`) ve `ui/worker.py` (`ThumbnailWorker`) içinde, paylaşımlı `core._pdfium.PDFIUM_LOCK` kilidi altında ve yerel kaynaklar `finally` bloklarında kapatılarak kullanılır.
2. `ui/` iş mantığını yeniden yazmaz, sadece `core/` fonksiyonlarını çağırır. `ThumbnailWorker` ana iş parçacığına her zaman kopyalanmış `QImage` (`QPixmap` değil) sinyali gönderir.
3. Uzun işlemler (sıkıştırma, hedef boyut, toplu işlem, birleştirme, bölme, sayfa düzenleme, küçük resim üretimi, dönüştürme, şifreleme/çözme, metadata temizleme, düzleştirme, filigran ve sayfa numarası) UI thread'inde ÇALIŞMAZ. `QThread`/worker (`CompressionWorker`, `TargetSizeWorker`, `BatchCompressionWorker`, `MergeWorker`, `SplitWorker`, `PageEditWorker`, `ThumbnailWorker`, `ImagesToPdfWorker`, `PdfToImagesWorker`, `EncryptPdfWorker`, `DecryptPdfWorker`, `CleanMetadataWorker`, `FlattenPdfWorker`, `TextWatermarkWorker`, `ImageWatermarkWorker`, `PageNumberWorker`) kullan, ilerleme (`progress`) sinyali ve `threading.Event` tabanlı kooperatif iptal (`is_cancelled`) desteği sağla (`QThread.terminate()` kesinlikle kullanılmaz). Aktif işlem sürerken kenar çubuğu geçişleri ve dil seçici kilitlenir; arayüz asla donmamalı.
4. Orijinal dosya ASLA değiştirilmez veya ezilmez. Çıktı her zaman yeni dosyadır (`_compressed.pdf`, `_merged.pdf`, `_pages_...pdf`, `_edited.pdf`, `_images.pdf`, `_page_01.png`, `_protected.pdf`, `_unlocked.pdf`, `_cleaned.pdf`, `_flattened.pdf`, `_watermarked.pdf`, `_numbered.pdf`). Aynı isim varsa numaralı varyant (`ad_compressed (1).pdf`) üretilir; `core/_io.py` ve `core/paths.py` üzerinden atomik `.tmp` yazımı (`PermissionError` için 5 denemeli retry), symlink/hardlink (`os.path.samefile`) ve Windows ayrılmış aygıt adları (`CON`, `NUL` vb.) güvenli şekilde ele alınır. Çoklu çıktı üreten `split_pdf` ve `pdf_to_images` iptal veya hata durumunda yeni oluşturduğu tüm parçaları geri alır (rollback).
5. Tüm dosya yolları `pathlib.Path` ile yönetilir. Windows ve macOS yol farklarını `os.path` ile elle birleştirme.
6. Core fonksiyonları net imzalı, tip belirtmeli (type hints) ve docstring'li olsun.
7. Hatalar (şifreli PDF, yanlış parola, bozuk PDF, geçersiz görsel/sayfa aralığı/düzenleme/hedef boyut/filigran, yetersiz dosya, izin yok, disk dolu) yakalanmalı ve kullanıcıya anlaşılır Türkçe/İngilizce mesajla gösterilmeli. Parolalar hiçbir log veya hata metnine yazılmamalı; uygulama çökmemeli.

## Sıkıştırma ve PDF işleme kuralları
- **Ön ayarlar:** `LOW` (`200 DPI`, JPEG `Q85`), `MEDIUM` (`150 DPI`, JPEG `Q75`), `HIGH` (`100 DPI`, JPEG `Q60`).
- **Az renkli kayıpsız yeniden örnekleme (`core/compress.py`):** Kaynak akış kayıpsızsa (`/FlateDecode` veya filtresiz vb.; `/DCTDecode`/`/JPXDecode` hariç) ve görsel `<= 256` benzersiz renge sahipse (`getcolors(maxcolors=256)`), JPEG yerine **kayıpsız `/FlateDecode`** (`BOX` yeniden örnekleme + `zlib.compress(..., level=9)`) kullanılır. Boyut küçülmezse orijinal stream korunur (`not_smaller`); asla kayıplı JPEG'e zorlanmaz.
- **Hedef boyut ve toplu işlem (`core/compress.py`, `core/batch.py`):** `compress_to_target_size` yüksek kaliteden `72 DPI / Q45` kalite tabanına kadar tanımlı 8 basamak üzerinde en fazla 5 denemeli ikili arama yapar; kaynak zaten `<= target_bytes` ise dosya yazmadan `already_under_target=True` döner. `compress_batch` bozuk/şifreli tekil dosyaları yalıtarak kuyruğun geri kalanını işlemeye devam eder.
- **CTM tabanlı gerçek yerleşim ve DPI hesabı (`core/placement.py`):** Sayfa ve iç içe/tekrar kullanılan Form XObject içerik akışlarındaki dönüşüm matrisleri (`q`/`Q`, `cm`, Form `/Matrix`, `/UserUnit`, kısmi `/Resources` mirası ve derin `q`/`Q` yığın taşması koruması) ayrıştırılır. Her benzersiz görsel için tüm yerleşimler ve her iki eksendeki **en düşük** DPI `ref_dpi` olarak alınır; hiçbir yerleşim hedef DPI'ın altına düşürülmez.
- **Küçültme eşiği ve boyut garantisi:** Yalnızca `target_dpi / ref_dpi <= 0.9` olduğunda küçültülür (`> 0.9` ise fotoğraflarda `dpi_below_target` ile dokunulmaz; az renkli kayıpsız akışlarda ise boyut büyütmeden yalnızca daha küçükse kayıpsız yeniden sıkıştırılır). Küçük görseller büyütülmez. Görsel bazında yeniden kodlama boyutu küçültmezse (`not_smaller`) orijinal stream korunur; toplam çıktı orijinalden küçük değilse kopya dosya yazılmaz ve `already_optimized=True` ("bu dosya zaten optimize") döner.
- **Renk uzayları ve şeffaflık (`/SMask`):** `DeviceRGB`, `DeviceGray` ve `ICCBased` (`N=1` veya `N=3`, orijinal `/ColorSpace` korunup JPEG içi mükerrer ICC profili temizlenerek) desteklenir. Standart 8-bit `DeviceGray` `/SMask` içeren görseller kenar halolarını önlemek için **premultiplied alpha (`RGBa` / `La`)** ile küçültülür. `/Matte`, paylaşılan `/SMask` (`smask_shared`), `/SMaskInData`, `/Mask`, `/ImageMask`, özel `/Decode` dizisi, 1-bit/16-bit, `CMYK`, `Indexed`, `JBIG2`, `CCITT`, `JPX` bozulmayı önlemek için atlanır ve `skip_reasons` altında raporlanır.
- **Sayfa-dışı kullanım ve kaynak güvenliği:** Annotation görünüm akışları (`/Annots /AP`), tiling pattern'lar, Type 3 font glifleri ve soft-mask gruplarında kullanılan görseller (sayfada ayrıca çizilmiş olsalar bile) `non_page_usage` ile atlanır. Type 3 fontların sayfa kaynaklarından miras aldığı görselleri silmemek için `remove_unreferenced_resources()` çalıştırılmaz.
- **Bellek/DoS ve belge bütünlüğü:** Flate akışlarının açılmış boyutu parça parça sınırlandırılır; decode sonrasında gerçek piksel boyutları ve `MAX_IMAGE_PIXELS` doğrulanır. Çekirdek işlemlerde dijital imzalı (`/Sig`), sahip parolalı (boş kullanıcı parolalı) ve PDF/A belgeler tespit edilip sonuçta/arayüzde uyarı olarak gösterilir; PDF/A-1 belgelerde nesne akışı üretilmez (`ObjectStreamMode.preserve`).

## Test kuralları
- Her core, paketleme ve UI özelliği için pytest testi yaz (güncel toplam: `276` test).
- `tests/fixtures/` altına küçük, telifsiz örnek PDF'ler koy: görselli (Flate ve DCTDecode/JPEG + metin/vektör), SMask/ICCBased şeffaflıklı, sadece metinli, çok sayfalı, döndürülmüş CTM'li, şeritli, şifreli ve bozuk PDF.
- Görsel regresyon testlerinde tam sayfa ortalaması yerine `tests/helpers.py` içindeki birleşim-ROI MAD ve `16x16` blok bazlı maksimum fark doğrulayıcısını (`assert_renders_match`) kullan.
- Bir özelliği "bitti" demeden önce `ruff format --check .`, `ruff check .` ve `pytest -q --tb=short` çalıştır, sonuçları göster.

## Kod stili
- ruff ile formatla ve kontrol et.
- Fonksiyon isimleri ve değişkenler İngilizce, kullanıcıya görünen metinler çeviri sözlüğünden gelir (Türkçe + İngilizce).
- Kullanıcıya görünen metinleri kod içine gömme, tek bir `strings` modülünde topla. QSS stillerinde sabit hex renk yerine yalnızca tema uyumlu `palette(...)` rolleri kullan.

## Çalışma şekli
- Tek seferde büyük iş yapma. Görevi küçük adımlara böl, her adımın sonunda dur ve ne yaptığını özetle.
- Plan çıkar, ben onaylamadan büyük mimari değişiklik yapma.
- Emin olmadığın bir şey varsa varsayım yapıp ilerleme, sor.
- Çalıştırdığın komutları ve test sonuçlarını göster. "Çalışıyor olmalı" deme, çalıştır ve kanıtla.
- Arayüz değişikliklerinden sonra uygulamayı çalıştırıp ekran görüntüsü al ve kontrol et.

## Komutlar
- Kurulum: `pip install -e ".[dev]"`
- Çalıştır: `python -m pdftoolkit.main`
- Test: `pytest -q --tb=short`
- Lint / Format: `ruff check .` ve `ruff format --check .` (veya `ruff format .`)
- Tanılama / Benchmark: `python scripts/inspect_images.py <dosya.pdf>` ve `python scripts/try_compress.py --verify <dosya.pdf>`
- Paketleme: `python scripts/build_exe.py --target {gui,cli} [--onedir] [--no-copy-root]`

## Dağıtım
- PyInstaller ile GUI ve `PySide6`/`shiboken6` dışlanmış hafif CLI derlemesi: Windows (`--onefile` -> GUI `.exe` ve CLI `--console` `.exe`) ve macOS (GUI `--onedir --windowed` -> `.app`, CLI `--onefile --console`, `ditto` ile `.zip`). `scripts/build_exe.py` her iki hedefte derleme sonrasında yerel PDFium kütüphanesinin (`pdfium.dll` için `CArchiveReader` TOC kontrolü, `libpdfium.dylib` için `.app` veya CLI kontrolü) gerçekten gömüldüğünü otomatik doğrular ve CLI derlemesinde `--version` duman testi çalıştırır.
- GitHub Actions'ta `.github/workflows/ci.yml` (`main`/`master`) ve `.github/workflows/release.yml` (`v*` tag + `workflow_dispatch`) ile `windows-latest` ve `macos-latest` matris doğrulaması ve 4 yayın varlıklı (`PDF-Toolkit-windows-X64.exe`, `PDF-Toolkit-macos-ARM64.zip`, `PDF-Toolkit-CLI-Windows.exe`, `PDF-Toolkit-CLI-macOS.zip`) taslak (`draft`) GitHub Release üretimi.
- İmzasız uygulama uyarıları (SmartScreen ve Gatekeeper) ile platform test durumu `README.md` içinde açıkça belirtilir.
