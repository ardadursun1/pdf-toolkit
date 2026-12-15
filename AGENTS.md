# AGENTS.md — PDF Toolkit

## Proje özeti
Windows ve macOS'ta çalışan, masaüstü bir PDF düzenleme uygulaması.
Ana özellik (v0.1.0): PDF boyutunu küçültme (görsel sıkıştırma). Planlanan ek özellikler (v0.2+):
birleştirme, bölme, sayfa silme/sıralama/döndürme, hedef boyut ve toplu işlem.
Açık kaynak, MIT lisanslı, GitHub'da yayınlanır.

## Teknoloji yığını (değiştirme)
- Python 3.11+
- Arayüz: PySide6 (Qt)
- PDF işleme: pikepdf (yapı, içerik akışı ayrıştırma, birleştirme, bölme, kaydetme)
- Görsel sıkıştırma: Pillow
- Sayfa önizleme ve görsel test render: pypdfium2
- Test: pytest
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
│   ├── core/        # Saf iş mantığı: compress.py, placement.py, info.py, paths.py, reader.py, errors.py
│   ├── ui/          # Sadece PySide6 arayüz kodu: main_window.py, drop_area.py, worker.py
│   ├── strings.py   # Tüm kullanıcı metinleri (TR + EN)
│   └── main.py      # Uygulama giriş noktası
├── scripts/         # Geliştirici ve paketleme araçları: build_exe.py, inspect_images.py, try_compress.py
├── tests/
│   ├── fixtures/    # Test PDF'leri (küçük, telifsiz) + make_fixtures.py
│   ├── helpers.py   # ROI + 16x16 blok bazlı görsel regresyon doğrulayıcıları
│   └── test_*.py
├── docs/screenshots/
├── .github/workflows/  # ci.yml ve release.yml
├── AGENTS.md
├── pyproject.toml
├── LICENSE
└── README.md
```

## Mimari kurallar
1. `core/` içinde ASLA PySide6 veya arayüz kodu import edilmez. Saf Python olmalı ve arayüzsüz test edilebilmeli.
2. `ui/` iş mantığını yeniden yazmaz, sadece `core/` fonksiyonlarını çağırır.
3. Uzun işlemler (sıkıştırma, birleştirme) UI thread'inde ÇALIŞMAZ. `QThread`/worker kullan, ilerleme (`progress`) sinyali ve kooperatif iptal (`is_cancelled`) desteği sağla. Arayüz asla donmamalı.
4. Orijinal dosya ASLA değiştirilmez veya ezilmez. Çıktı her zaman yeni dosyadır (`ad_compressed.pdf`). Aynı isim varsa numaralı varyant (`ad_compressed (1).pdf`) üretilir; symlink/hardlink (`os.path.samefile`) ve Windows ayrılmış aygıt adları (`CON`, `NUL` vb.) güvenli şekilde ele alınır.
5. Tüm dosya yolları `pathlib.Path` ile yönetilir. Windows ve macOS yol farklarını `os.path` ile elle birleştirme.
6. Core fonksiyonları net imzalı, tip belirtmeli (type hints) ve docstring'li olsun.
7. Hatalar (şifreli PDF, bozuk PDF, izin yok, disk dolu) yakalanmalı ve kullanıcıya anlaşılır Türkçe/İngilizce mesajla gösterilmeli. Uygulama çökmemeli.

## Sıkıştırma kuralları
- **Ön ayarlar:** `LOW` (`200 DPI`, JPEG `Q85`), `MEDIUM` (`150 DPI`, JPEG `Q75`), `HIGH` (`100 DPI`, JPEG `Q60`).
- **CTM tabanlı gerçek yerleşim ve DPI hesabı (`core/placement.py`):** Sayfa ve iç içe/tekrar kullanılan Form XObject içerik akışlarındaki dönüşüm matrisleri (`q`/`Q`, `cm`, Form `/Matrix`, `/UserUnit`, kısmi `/Resources` mirası ve derin `q`/`Q` yığın taşması koruması) ayrıştırılır. Her benzersiz görsel için tüm yerleşimler ve her iki eksendeki **en düşük** DPI `ref_dpi` olarak alınır; hiçbir yerleşim hedef DPI'ın altına düşürülmez.
- **Küçültme eşiği ve boyut garantisi:** Yalnızca `target_dpi / ref_dpi <= 0.9` olduğunda küçültülür (`> 0.9` ise `dpi_below_target` ile dokunulmaz). Küçük görseller büyütülmez. Görsel bazında yeniden kodlama boyutu küçültmezse (`not_smaller`) orijinal stream korunur; toplam çıktı orijinalden küçük değilse kopya dosya yazılmaz ve `already_optimized=True` ("bu dosya zaten optimize") döner.
- **Renk uzayları ve şeffaflık (`/SMask`):** `DeviceRGB`, `DeviceGray` ve `ICCBased` (`N=1` veya `N=3`, orijinal `/ColorSpace` korunup JPEG içi mükerrer ICC profili temizlenerek) desteklenir. Standart 8-bit `DeviceGray` `/SMask` içeren görseller kenar halolarını önlemek için **premultiplied alpha (`RGBa` / `La`) LANCZOS** ile küçültülür. `/Matte`, paylaşılan `/SMask` (`smask_shared`), `/SMaskInData`, `/Mask`, `/ImageMask`, özel `/Decode` dizisi, 1-bit/16-bit, `CMYK`, `Indexed`, `JBIG2`, `CCITT`, `JPX` bozulmayı önlemek için atlanır ve `skip_reasons` altında raporlanır.
- **Sayfa-dışı kullanım ve kaynak güvenliği:** Annotation görünüm akışları (`/Annots /AP`), tiling pattern'lar, Type 3 font glifleri ve soft-mask gruplarında kullanılan görseller (sayfada ayrıca çizilmiş olsalar bile) `non_page_usage` ile atlanır. Type 3 fontların sayfa kaynaklarından miras aldığı görselleri silmemek için `remove_unreferenced_resources()` çalıştırılmaz.
- **Bellek/DoS ve belge bütünlüğü:** Flate akışlarının açılmış boyutu parça parça sınırlandırılır; decode sonrasında gerçek piksel boyutları ve `MAX_IMAGE_PIXELS` doğrulanır. Dijital imzalı (`/Sig`), sahip parolalı (boş kullanıcı parolalı) ve PDF/A belgeler tespit edilip sonuçta/arayüzde uyarı olarak gösterilir; PDF/A-1 belgelerde nesne akışı üretilmez (`ObjectStreamMode.preserve`).

## Test kuralları
- Her core ve UI özelliği için pytest testi yaz.
- `tests/fixtures/` altına küçük, telifsiz örnek PDF'ler koy: görselli (Flate ve DCTDecode/JPEG + metin/vektör), SMask/ICCBased şeffaflıklı, sadece metinli, çok sayfalı, döndürülmüş CTM'li, şeritli, şifreli ve bozuk PDF.
- Görsel regresyon testlerinde tam sayfa ortalaması yerine `tests/helpers.py` içindeki birleşim-ROI MAD ve `16x16` blok bazlı maksimum fark doğrulayıcısını (`assert_renders_match`) kullan.
- Bir özelliği "bitti" demeden önce `ruff format --check .`, `ruff check .` ve `pytest` çalıştır, sonuçları göster.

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
- Test: `pytest`
- Lint / Format: `ruff check .` ve `ruff format --check .` (veya `ruff format .`)
- Tanılama / Benchmark: `python scripts/inspect_images.py <dosya.pdf>` ve `python scripts/try_compress.py --verify <dosya.pdf>`
- Paketleme: `python scripts/build_exe.py [--onedir] [--no-copy-root]`

## Dağıtım
- PyInstaller ile Windows (`--onefile --windowed` -> `.exe`) ve macOS (`--onedir --windowed` -> `.app`, `ditto` ile `.zip`) derlemesi.
- GitHub Actions'ta `.github/workflows/ci.yml` (`main`/`master`) ve `.github/workflows/release.yml` (`v*` tag + `workflow_dispatch`) ile `windows-latest` ve `macos-latest` matris doğrulaması ve taslak (`draft`) GitHub Release üretimi.
- İmzasız uygulama uyarıları (SmartScreen ve Gatekeeper) ile platform test durumu `README.md` içinde açıkça belirtilir.
