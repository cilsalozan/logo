# Proje notları (Claude için)

Kullanıcıyla Türkçe konuş. Kullanıcı Unity'ye yeni başlıyor; adımları açık ve kısa anlat.

## Proje
- `MysteryGame/`: Unity 6 LTS ile 2D tıkla-keşfet gizem / odadan kaçış oyunu. Hedef platform PC + mobil (yatay ekran).
- Ayrıntılar ve kurulum: `MysteryGame/README.md`.
- Repodaki logo görseli bu oyunla ilgili değil.

## Mimari kuralı
- Oyun kuralları `MysteryGame/Assets/_Project/Scripts/Core/` altında, Unity'den bağımsız düz C# (asmdef: `noEngineReferences`). C# 9 sözdizimiyle sınırlı kal (record, init, file-scoped namespace yok).
- Unity tarafı (`Scripts/Game/`) sadece arayüz: `RoomSession`'ı çağırır, dönen `Outcome`'a göre ekranı günceller. Kural mantığını buraya koyma.
- Bölüm içeriği `Scripts/Core/Content/` altında veri olarak tanımlanır.

## Test
- Çekirdek testleri (Unity gerekmez): `dotnet test MysteryGame/Tests/Mystery.Core.Tests`
- `RoomSolver` her olası hamleyi dener: yeni oda ya da bulmaca eklerken çözülebilirlik ve "çıkmaz yok" testleri geçmeli.
- Unity tarafı: kullanıcının makinesinde Unity CLI (`unity`) varsa `unity recompile` ile derleme hatalarını kontrol et; oyunu çalıştırma / görüntü alma için Pipeline paketi gerekir (`unity pipeline --help`). Emin olmadığın alt komutlarda önce `--help` oku.
- Editor'e ağır `unity command eval` çağrıları gönderme; önce değişiklikleri kaydet / commit'le.

## Git
- Çalışma dalı: `claude/unity-game-programming-lxk5zz`.
- Unity'nin ürettiği `.meta` dosyaları commit'lenmeli; `Library/`, `Temp/`, `Logs/`, `UserSettings/` commit'lenmez.
