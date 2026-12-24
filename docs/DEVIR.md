# Devir

Son güncelleme: 2026-12-24

## Açık işler

- [ ] 2026-12-24 düzeltmelerini canlıya alma + eski `sol_tx_cache` satırlarının temizliği (kullanıcı onayı bekliyor). Canlıya almadan önce: canlı ortamda `WATCH_IGNORED_MINTS` tanımlıysa koddaki listeyi ezer; eski USDT adresini (`Es9vMFrajba…`) içermediğini kontrol et.
- [ ] Sinyal karnesi: sinyal sonrası fiyat ölçümü; ardından gerçek swap/fiyat modeli kararı.
- [ ] scan/filter/score önbelleği (`sol_tx_cache`) hâlâ sınırsız; coin başına yavaş büyür.
- [ ] `client.unreadable` listesi yalnız cüzdan modunda temizleniyor (`src/avimsin/alerts/watcher.py:397-399`); sürekli coin modunda sınırsız büyüyebilir (eski sorun).
- [ ] Robinhood Chain coinleri (0x0bd7…, 0x90a7…) yeniden filter/score bekliyor — Solana işi bitince.
- [ ] Sıradaki Solana işi: kullanıcı belirleyecek.
- [ ] MACCA (C5eGEXJZ…) 50/50 erken alıcı `ok` çıktı; elle kontrol et (fazla cömert olabilir).
- [ ] Sır sızıntısı bakiyesi: `discover.py:246,266,283,364` ham `{exc}` basıyor; anahtarsız API olduğu için şimdilik zararsız, anahtarlı uç eklenirse `describe_error`'a geçir. `redact_urls` yalnız http(s) kapsar.
- [ ] Tepe mcap keşfi (7 gün ≥ 1M) elle betikle yapıldı; kalıcı istenirse `avimsin-discover`'a kural olarak eklenebilir.

Kasadaki 2026-11-16 notundan taşındı (o tarihten sonra kapanmış olabilir, doğrulanmadı):

- [ ] Solana coin adresleri kullanıcıdan alınıp scan/filter/score.
- [ ] Eski global kayıtlar taşınmadı; her coin için filter+score yeniden çalıştırılmalı (yoksa watcher sinyal vermez).
- [ ] Panel görsel/mobil düzeni doğrulanmadı; `docs/screenshots/dashboard.png` eski.
- [ ] Önerilen: gerçek swap + fiyat modeli (zarar koşullu dump, USD P&L).
- [ ] Açılışta cursor yokken ilk block_number hatası süreci düşürür.
- [ ] Sürekli RPC arızası için Telegram uyarısı yok.
- [ ] Telegram 1 saatten uzun kapalıysa bekleyen sinyal kaybolur.
- [ ] Gerçek Telegram/RPC ile uçtan uca deneme yapılmadı.

## Biten (2026-12-24)

Henüz canlıya alınmadı.

- Yok sayılan mint listesindeki USDT adresi yanlıştı (zincirde yok); düzeltildi. Canlıda 30 günde 230 sinyalin 28'i USDT içindi (2026-12-24 ölçümü: servis günlüğü). Aynı ayarı kullanan `avimsin-discover` da düzeldi.
- İzleyici açtığı her işlemi `sol_tx_cache` tablosuna yazıyordu (canlı DB 33 günde 373 MB → 5,4 GB; 2026-12-24 ölçümü: DB dosya boyutu, başlangıç 21 Kasım yedeği). Artık bellekte, en çok 5000 girdili LRU önbellek kullanır; scan/filter/score kalıcı önbelleği kullanmaya devam eder.

## Biten (2026-11-20)

- 10 eski worktree ve birleşmiş dalları temizlendi.
- PR #29 (bağımlılık güncellemesi, yalnız `uv.lock`) güncel main üzerinde 325 test geçti, birleştirildi.
- `.env.example`'a yanlışlıkla yazılan gerçek Telegram token'ı commit edilmeden geri alındı; token BotFather'da yenilendi.
- `.env.example`'a 5 izleme ayarı (`WATCH_SOLANA_MODE`, `WATCH_MAX_TX_PER_WALLET_POLL`, `WATCH_IGNORED_MINTS`, `WATCH_BOT_WINDOW_SECONDS`, `WATCH_BOT_MAX_INFLOWS`) `deploy/avimsin.env.example` ile aynı açıklamalarla eklendi. Not: ajan izin ayarı `.env*` dosyalarını okumayı/düzenlemeyi engelliyor; bu dosyaya ekleme kullanıcı komutuyla yapılır.
