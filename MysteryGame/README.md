# Gizem Oyunu: Unity Prototipi

2D tıkla-keşfet tarzı bir gizem / odadan kaçış oyunu. PC ve mobilde aynı kontrollerle oynanır.

**Bölüm 1: Dedemin Çalışma Odası.** Kapı kilitlendi. Odadaki eşyaları bul, birleştir, karşı komşu Ayla ile konuş ve kapının şifresini çöz.

> Şu an tüm görseller renkli kutulardan oluşuyor (yer tutucu). Önce oyunun işleyişini oturtuyoruz, çizimler sonra gelecek.

---

## 1. Kurulum (bir kez)

1. **Unity Hub'ı indir ve kur:** https://unity.com/download
2. Hub'da **Installs → Install Editor** bölümüne git ve önerilen en güncel **Unity 6 LTS** sürümünü seç.
   - Modül ekranında **Android Build Support** ve (Mac'te) **iOS Build Support** kutularını işaretle. Mobil test için gerekecek.
   - Windows'ta Visual Studio Community'yi de kurmayı teklif eder; kabul et (kod editörü).
3. Bu repoyu bilgisayarına indir (GitHub Desktop ile ya da `git clone`). Doğru dalı seç: `claude/unity-game-programming-lxk5zz`.
4. Hub'da **Projects → Add → Add project from disk** ile `MysteryGame` klasörünü seç.
5. Projeyi aç. Hub "farklı Editor sürümü" uyarısı verirse kurduğun Unity 6 sürümüyle açmayı onayla.
   - İlk açılış birkaç dakika sürer (Library klasörü oluşturuluyor).
   - Ana sahne **otomatik oluşturulur**: `Assets/_Project/Scenes/Main.unity`.

## 2. Oynama

- `Main` sahnesi açıkken üstteki **▶ Play** düğmesine bas.
- **Game** penceresinin üst kısmındaki çözünürlük menüsünden **16:9 (1920x1080)** seç, ya da bir telefon boyutu ekleyip dene.

**Kontroller (PC ve mobilde aynı):**

| Eylem | Nasıl |
|---|---|
| İncele | Bir nesneye dokun / tıkla |
| Eşya seç | Alttaki envanterden eşyaya dokun (sarı olur) |
| Eşyayı kullan | Eşya seçiliyken bir nesneye dokun |
| Eşyaları birleştir | Eşya seçiliyken başka bir eşyaya dokun |
| Seçimi bırak | Seçili eşyaya tekrar dokun |

Oyun her adımda otomatik kaydedilir. Baştan başlamak için sağ üstteki **Yeni Oyun** düğmesini kullan.

**Menü (Unity'nin üst çubuğu → Mystery):**
- *Ana Sahneyi Yeniden Oluştur*: Sahne bozulursa ya da silinirse.
- *Kayıtlı Oyunu Sil*: Kaydı Editor'den sıfırlar.

## 3. Test ederken bana ne göndermelisin?

Bir şey ters giderse şunları gönder:
1. **Ne yaptın?** (ör. "fenere pil taktım, sonra karanlık köşeye tıkladım")
2. **Ne oldu / ne bekliyordun?**
3. **Console penceresindeki kırmızı hatalar.** (Window → General → Console; hatanın üstüne tıklayıp alttaki metni kopyala.)
4. Görsel bir sorunsa **ekran görüntüsü**.

Ayrıca "şurası sıkıcı", "bu bulmaca çok kolay", "şunu anlamadım" gibi his geri bildirimleri de çok değerli.

## 4. Proje yapısı

```
MysteryGame/
├── Assets/_Project/
│   ├── Scenes/Main.unity          ← otomatik oluşur
│   └── Scripts/
│       ├── Core/                  ← Oyun kuralları (Unity'den bağımsız, testli)
│       │   ├── GameState.cs         bayraklar + envanter + kayıt
│       │   ├── Definitions.cs       eşya, alan, diyalog, kilit tanımları
│       │   ├── RoomSession.cs       kural motoru
│       │   └── Content/StudyRoom.cs Bölüm 1'in içeriği (bulmacalar, metinler)
│       ├── Game/                  ← Unity tarafı (ekran, dokunma)
│       │   ├── MysteryGame.cs       arayüz ve oyun akışı
│       │   ├── RoomLayout.cs        nesnelerin ekrandaki yerleri
│       │   └── UiKit.cs             arayüz yardımcıları
│       └── Editor/                ← Unity Editor araçları
└── Tests/Mystery.Core.Tests/      ← Unity olmadan çalışan testler
```

**Neden böyle?** Bulmaca mantığı `Core` içinde düz C# olarak duruyor. Bu sayede Claude Unity'yi açmadan bu kısmı test edebiliyor. Testler ayrıca odanın **çözülebildiğini** ve oyuncunun **asla çıkmaza girmediğini** her olası hamleyi deneyerek kanıtlıyor. Senin test yükün görünüş ve his tarafında kalıyor.

Testleri kendin çalıştırmak istersen (.NET 8 SDK gerekir):

```bash
dotnet test MysteryGame/Tests/Mystery.Core.Tests
```

## 5. Git notları

- Unity her dosya için bir `.meta` dosyası oluşturur. **Bunları mutlaka commit'le.** Silinirlerse sahnedeki bağlantılar kopar.
- `Library/`, `Temp/`, `Logs/`, `UserSettings/` klasörleri `.gitignore` ile dışarıda tutuluyor; onları commit'leme.

<details>
<summary>⚠️ Çözüm (spoiler)</summary>

1. Saksı → Küçük Anahtar
2. Küçük Anahtar → Çekmece → Pilsiz Fener
3. Kitaplık → Pil
4. Pilsiz Fener + Pil → El Feneri
5. El Feneri → Karanlık Köşe → Yırtık Not (4 _ _ 7)
6. Pencere → Ayla'ya notu sor → saat ipucu
7. Duvar Saati → akrep 9, yelkovan 2
8. Kapı → **4927**

</details>
