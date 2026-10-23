# AGENTS.md — PDF Toolkit

## Proje özeti
Windows ve macOS'ta çalışan, masaüstü bir PDF düzenleme uygulaması.
Ana özellik: PDF boyutunu küçültme (sıkıştırma). Ek özellikler: birleştirme,
bölme, sayfa silme/sıralama/döndürme. Açık kaynak, MIT lisanslı, GitHub'da yayınlanacak.

## Teknoloji yığını (değiştirme)
- Python 3.11+
- Arayüz: PySide6 (Qt)
- PDF işleme: pikepdf (yapı, birleştirme, bölme, optimizasyon)
- Görsel sıkıştırma: Pillow
- Sayfa önizleme: pypdfium2
- Test: pytest
- Lint/format: ruff
- Paketleme: PyInstaller
- Bağımlılık yönetimi: pyproject.toml

## Yasaklı bağımlılıklar
- PyMuPDF / fitz (AGPL, MIT lisansla uyumsuz)
- Ghostscript (AGPL, harici kurulum gerektirir)
Yeni bir bağımlılık eklemeden önce lisansını kontrol et ve bana sor.

## Klasör yapısı
```
pdf-toolkit/
├── src/pdftoolkit/
│   ├── core/        # Saf iş mantığı: compress.py, merge.py, split.py, pages.py
│   ├── ui/          # Sadece PySide6 arayüz kodu
│   └── main.py      # Uygulama giriş noktası
├── tests/
│   ├── fixtures/    # Test PDF'leri (küçük, telifsiz)
│   └── test_*.py
├── .github/workflows/
├── AGENTS.md
├── pyproject.toml
├── LICENSE
└── README.md
```

## Mimari kurallar
1. `core/` içinde ASLA PySide6 veya arayüz kodu import edilmez. Saf Python olmalı ve arayüzsüz test edilebilmeli.
2. `ui/` iş mantığını yeniden yazmaz, sadece `core/` fonksiyonlarını çağırır.
3. Uzun işlemler (sıkıştırma, birleştirme) UI thread'inde ÇALIŞMAZ. QThread/worker kullan ve ilerleme (progress) sinyali gönder. Arayüz asla donmamalı.
4. Orijinal dosya ASLA değiştirilmez veya ezilmez. Çıktı her zaman yeni dosyadır (`ad_compressed.pdf`). Aynı isim varsa üzerine yazmadan önce kullanıcıya sor veya numara ekle.
5. Tüm dosya yolları `pathlib.Path` ile yönetilir. Windows ve macOS yol farklarını `os.path` ile elle birleştirme.
6. Core fonksiyonları net imzalı, tip belirtmeli (type hints) ve docstring'li olsun.
7. Hatalar (şifreli PDF, bozuk PDF, izin yok, disk dolu) yakalanmalı ve kullanıcıya anlaşılır Türkçe/İngilizce mesajla gösterilmeli. Uygulama çökmemeli.

## Sıkıştırma kuralları
- Ön ayarlar: Düşük (yüksek kalite), Orta, Yüksek (küçük boyut). Her biri hedef DPI ve JPEG kalitesi belirler.
- Sadece görsel boyutu hedef DPI'ın üstündeyse küçült. Küçük görselleri büyütme.
- Sıkıştırma sonucu orijinalden BÜYÜKSE, kullanıcıya bildir ve orijinal boyutlu kopya üretme, "bu dosya zaten optimize" de.
- Metin ve vektör içeriği bozulmamalı. Sadece görsel (image XObject) ve yapı optimizasyonu yap.
- Şeffaflık (alpha/SMask) olan görselleri bozma, gerekirse atla.

## Test kuralları
- Her core özelliği için pytest testi yaz.
- `tests/fixtures/` altına küçük örnek PDF'ler koy: görselli, sadece metinli, çok sayfalı. Şifreli ve bozuk PDF testleri de olsun.
- Sıkıştırma testi: çıktı açılabiliyor mu, sayfa sayısı aynı mı, boyut küçüldü mü.
- Bir özelliği "bitti" demeden önce `pytest` ve `ruff check` çalıştır, sonuçları göster.

## Kod stili
- ruff ile formatla.
- Fonksiyon isimleri ve değişkenler İngilizce, kullanıcıya görünen metinler çeviri sözlüğünden gelir (Türkçe + İngilizce).
- Kullanıcıya görünen metinleri kod içine gömme, tek bir `strings` modülünde topla.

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
- Lint: `ruff check .` ve `ruff format .`

## Dağıtım (ilerleyen aşama)
- PyInstaller ile Windows (.exe) ve macOS (.app) build.
- GitHub Actions'ta matrix build (windows-latest, macos-latest), tag atılınca GitHub Releases'e yükle.
- İmzasız uygulama uyarıları README'de açıklanacak.