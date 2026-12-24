"""SQLite kalıcılık — coin'ler, cüzdanlar ve alımlar.

EVM adresleri canonical (küçük harf) saklanır; base58 (Solana) adresleri
büyük/küçük harf duyarlı haliyle saklanır — bkz. normalize_address.
Karar ve skor coin bazlıdır (coin_verdicts, coin_scores); eski wallets.verdict*
kolonları ve scores tablosu geriye dönük durur ama artık yazılmaz/okunmaz.
`coins.chain` coin'in hangi ağdan tarandığını tutar (dashboard filtresi);
eski kayıtlarda NULL kalır ve `save_coin` zinciri verildiğinde tamamlanır.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..chains import DEFAULT_CLI_CHAIN, check_address_matches_chain

SCHEMA = """
CREATE TABLE IF NOT EXISTS coins (
    address TEXT PRIMARY KEY,
    first_block INTEGER NOT NULL,
    chain TEXT
);
CREATE TABLE IF NOT EXISTS wallets (
    address TEXT PRIMARY KEY,
    first_seen_block INTEGER NOT NULL,
    is_contract INTEGER,
    verdict TEXT,
    verdict_rule TEXT,
    verdict_reason TEXT
);
CREATE TABLE IF NOT EXISTS purchases (
    coin TEXT NOT NULL,
    wallet TEXT NOT NULL,
    block INTEGER NOT NULL,
    tx TEXT NOT NULL,
    PRIMARY KEY (coin, tx, wallet)
);
CREATE INDEX IF NOT EXISTS idx_purchases_coin_block ON purchases (coin, block);
CREATE TABLE IF NOT EXISTS scores (
    wallet TEXT PRIMARY KEY,
    winrate REAL NOT NULL,
    net_pnl INTEGER NOT NULL,
    trades INTEGER NOT NULL,
    frequency REAL NOT NULL,
    score REAL NOT NULL
);
-- Coin bazlı sonuçlar (salt-eklemeli): karar ve skor (coin, cüzdan) çiftine aittir.
-- Eski wallets.verdict* kolonları ve scores tablosu donmuştur: yeni kod yazmaz/okumaz.
CREATE TABLE IF NOT EXISTS coin_verdicts (
    coin TEXT NOT NULL,
    wallet TEXT NOT NULL,
    verdict TEXT,
    rule TEXT,
    reason TEXT,
    PRIMARY KEY (coin, wallet)
);
CREATE TABLE IF NOT EXISTS coin_scores (
    coin TEXT NOT NULL,
    wallet TEXT NOT NULL,
    winrate REAL NOT NULL,
    net_pnl INTEGER NOT NULL,
    trades INTEGER NOT NULL,
    frequency REAL NOT NULL,
    score REAL NOT NULL,
    PRIMARY KEY (coin, wallet)
);
-- watch güvenilirliği (salt-eklemeli): kalıcı cursor, pencere girişleri, bildirim kaydı.
CREATE TABLE IF NOT EXISTS watch_cursor (
    chain TEXT PRIMARY KEY,
    last_block INTEGER NOT NULL
);
-- Solana cüzdan bazlı izleme: cüzdan başına son görülen imza (boş string: henüz işlem yok).
CREATE TABLE IF NOT EXISTS watch_wallet_cursor (
    chain TEXT NOT NULL,
    wallet TEXT NOT NULL,
    last_signature TEXT NOT NULL,
    last_slot INTEGER NOT NULL,
    PRIMARY KEY (chain, wallet)
);
CREATE TABLE IF NOT EXISTS watch_inflows (
    chain TEXT NOT NULL,
    coin TEXT NOT NULL,
    wallet TEXT NOT NULL,
    first_block INTEGER NOT NULL,
    last_block INTEGER NOT NULL,
    PRIMARY KEY (chain, coin, wallet)
);
CREATE TABLE IF NOT EXISTS watch_alerts (
    chain TEXT NOT NULL,
    coin TEXT NOT NULL,
    first_sent_block INTEGER NOT NULL,
    last_sent_block INTEGER NOT NULL,
    wallets TEXT NOT NULL,
    PRIMARY KEY (chain, coin)
);
-- Kalıcı analiz penceresi (salt-eklemeli): filter ve score aynı kaydı paylaşır.
-- complete=1 ise pencere bir daha kaymaz; 0 ise sonraki çalıştırmada hedefe uzatılır.
CREATE TABLE IF NOT EXISTS analysis_windows (
    coin TEXT PRIMARY KEY,
    from_block INTEGER NOT NULL,
    to_block INTEGER NOT NULL,
    complete INTEGER NOT NULL
);
-- Otomatik keşif kuyruğu (salt-eklemeli: satır silinmez; coin başına tek kayıt).
-- discover ekler (status=pending); pipeline status/reason'ı günceller.
CREATE TABLE IF NOT EXISTS discovery_queue (
    coin TEXT NOT NULL,
    chain TEXT NOT NULL,
    source TEXT NOT NULL,
    found_at TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    metrics_json TEXT,
    PRIMARY KEY (coin, chain)
);
-- Solana getTransaction önbelleği (salt-eklemeli; scan/filter/score yazar, izleyici yazmaz): yalnız gereken alanlar; sonlanmış işlem değişmez.
CREATE TABLE IF NOT EXISTS sol_tx_cache (
    signature TEXT PRIMARY KEY,
    body TEXT NOT NULL
);
"""

# Faz 2'den önce oluşturulan veritabanlarına verdict kolonlarını ekler.
MIGRATION = """
ALTER TABLE wallets ADD COLUMN is_contract INTEGER;
ALTER TABLE wallets ADD COLUMN verdict TEXT;
ALTER TABLE wallets ADD COLUMN verdict_rule TEXT;
ALTER TABLE wallets ADD COLUMN verdict_reason TEXT;
"""

VERDICT_OK = "ok"
VERDICT_BOT = "bot"
VERDICT_DUMP = "dump"


def normalize_address(address: str) -> str:
    """Adresi saklama biçimine çevirir.

    EVM adresleri (0x önekli) büyük/küçük harf duyarsız olduğu için küçültülür;
    base58 (Solana) adresleri 0x taşıyamaz ve harf duyarlıdır — olduğu gibi
    saklanır. Zincir bilgisine gerek bırakmaz: önek yeterli ayırt edicidir.
    Önek kontrolü harf duyarsızdır ("0X" de EVM'dir) ve bu güvenlidir: base58
    alfabesinde '0' (sıfır) yoktur, yani base58 adres asla 0 ile başlamaz.
    """
    return address.lower() if address[:2].lower() == "0x" else address


BUSY_TIMEOUT_SECONDS = 30


def connect(path: str | Path) -> sqlite3.Connection:
    """Veritabanını açar (gerekirse oluşturur), şemayı ve migration'ı uygular."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # Servis (watch) ve pipeline aynı dosyaya yazar: WAL okuyucuyu yazardan ayırır,
    # busy_timeout kilit çakışmasında hemen "database is locked" vermek yerine bekletir.
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS)
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_SECONDS * 1000}")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(wallets)")}
    if "verdict" not in columns:
        conn.executescript(MIGRATION)
    # Solana desteğinden önceki veritabanları: chain kolonu sonradan eklenir.
    coin_columns = {row[1] for row in conn.execute("PRAGMA table_info(coins)")}
    if "chain" not in coin_columns:
        conn.execute("ALTER TABLE coins ADD COLUMN chain TEXT")
    conn.commit()
    return conn


def check_coin_chain(conn: sqlite3.Connection, address: str, chain: str | None) -> str:
    """Seçimi yazmadan doğrular; legacy NULL kayıt açık zincir seçimi ister."""
    address = normalize_address(address)
    row = conn.execute("SELECT chain FROM coins WHERE address = ?", (address,)).fetchone()
    if row is not None and row[0] is None and chain is None:
        raise ValueError(f"{address} zinciri bilinmiyor; açıkça --chain belirtin.")
    if chain is not None:
        selected = chain
    elif row is not None:  # NULL yukarıda elendi: kayıtlı zincir kullanılır
        selected = row[0]
    else:
        selected = DEFAULT_CLI_CHAIN
    if selected not in ("robinhood", "solana"):
        raise ValueError(f"Desteklenmeyen zincir: {selected}")
    check_address_matches_chain(address, selected)
    if row is not None and row[0] is not None and row[0] != selected:
        raise ValueError(f"{address} kayıtlı zinciri {row[0]}; seçilen zincir {selected} ile uyuşmuyor.")
    return selected


def save_coin(
    conn: sqlite3.Connection, address: str, first_block: int, chain: str | None = None
) -> None:
    """Coin'i kaydeder; zincir verilmişse (ve kayıtta yoksa) tamamlar.

    Mevcut kaydın `first_block`'u korunur — yeniden tarama ilk bloğu bozmasın.
    """
    if chain is not None:
        check_coin_chain(conn, address, chain)
    conn.execute(
        "INSERT INTO coins (address, first_block, chain) VALUES (?, ?, ?)"
        " ON CONFLICT(address) DO UPDATE SET chain = COALESCE(coins.chain, excluded.chain)",
        (normalize_address(address), first_block, chain),
    )


def set_chain(conn: sqlite3.Connection, address: str, chain: str) -> None:
    """Zinciri yalnızca kayıtta yoksa yazar (legacy kayıtların tamamlanması)."""
    check_coin_chain(conn, address, chain)
    conn.execute(
        "UPDATE coins SET chain = ? WHERE address = ? AND chain IS NULL",
        (chain, normalize_address(address)),
    )


def coin_chains(conn: sqlite3.Connection) -> dict[str, str]:
    """address → chain eşlemesi (zinciri bilinmeyenler dahil edilmez)."""
    return {
        row[0]: row[1]
        for row in conn.execute("SELECT address, chain FROM coins WHERE chain IS NOT NULL")
    }


def wallet_chains(conn: sqlite3.Connection) -> dict[str, str]:
    """wallet → chain eşlemesi: cüzdanın alım yaptığı ilk coin'in zinciri.

    Bir cüzdan birden çok zincirde görünebilir (aynı adres farklı ağlarda);
    en erken bloklu kayıt kazanır ki dashboard tek satırda göstersin.
    """
    rows = conn.execute(
        """
        SELECT p.wallet, c.chain
        FROM purchases p JOIN coins c ON c.address = p.coin
        WHERE c.chain IS NOT NULL
        ORDER BY p.block
        """
    ).fetchall()
    out: dict[str, str] = {}
    for wallet, chain in rows:
        out.setdefault(wallet, chain)
    return out


def save_purchase(conn: sqlite3.Connection, coin: str, wallet: str, block: int, tx: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO purchases (coin, wallet, block, tx) VALUES (?, ?, ?, ?)",
        (normalize_address(coin), normalize_address(wallet), block, tx),
    )
    conn.execute(
        "INSERT OR IGNORE INTO wallets (address, first_seen_block) VALUES (?, ?)",
        (normalize_address(wallet), block),
    )


LEGACY_NOTE = (
    "NOT: coin bazlı kayıt (coin_verdicts/coin_scores) yok. Eski global karar/skor kayıtlarının "
    "coin bilgisi yoktur ve okunmaz; avimsin-filter ve avimsin-score'u coin bazında yeniden çalıştırın."
)


def has_coin_results(conn: sqlite3.Connection) -> bool:
    """coin_verdicts ya da coin_scores'ta herhangi bir kayıt var mı (yeni tablolar boş mu?)."""
    return any(
        conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None
        for table in ("coin_verdicts", "coin_scores")
    )


def save_verdict(
    conn: sqlite3.Connection, coin: str, wallet: str, verdict: str | None, rule: str, reason: str
) -> None:
    """Filtre sonucunu (coin, cüzdan) için yazar; uygun olmayan karar yalnız o coin'in skorunu siler."""
    coin, wallet = normalize_address(coin), normalize_address(wallet)
    conn.execute(
        "INSERT OR REPLACE INTO coin_verdicts (coin, wallet, verdict, rule, reason)"
        " VALUES (?, ?, ?, ?, ?)",
        (coin, wallet, verdict, rule, reason),
    )
    if verdict != VERDICT_OK:
        conn.execute("DELETE FROM coin_scores WHERE coin = ? AND wallet = ?", (coin, wallet))


def clear_coin_scores(conn: sqlite3.Connection, coin: str) -> None:
    """Yalnız verilen coin'in skor satırlarını siler (yeniden yazmadan önce)."""
    conn.execute("DELETE FROM coin_scores WHERE coin = ?", (normalize_address(coin),))


TOKEN_UNIT = 10**18  # Varsayılan token birimi; net akış finansal P&L değildir.


def save_score(
    conn: sqlite3.Connection,
    coin: str,
    wallet: str,
    winrate: float,
    net_pnl: int,
    trades: int,
    frequency: float,
    score: float,
    token_unit: int = TOKEN_UNIT,
) -> None:
    """coin_scores'a (coin, cüzdan) için yazar veya günceller.

    ``net_pnl`` eski kolon adıdır: çıkış eksi giriş token akış proxy'si,
    finansal P&L değil. Ham birim ``token_unit`` ile tam tokena çevrilir;
    kesir hassasiyeti bu şemada korunmaz. SQLite INTEGER taşmasını sınırlar.
    ``token_unit`` = 10**decimals; adaptörün bildirdiği hassasiyet kullanılır.
    """
    pnl_in_tokens = net_pnl // token_unit
    conn.execute(
        "INSERT OR REPLACE INTO coin_scores"
        " (coin, wallet, winrate, net_pnl, trades, frequency, score)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (normalize_address(coin), normalize_address(wallet), winrate, pnl_in_tokens, trades, frequency, score),
    )


def load_window(conn: sqlite3.Connection, coin: str) -> tuple[int, int, bool] | None:
    """Coin'in kayıtlı analiz penceresi: (from_block, to_block, complete) ya da None."""
    row = conn.execute(
        "SELECT from_block, to_block, complete FROM analysis_windows WHERE coin = ?",
        (normalize_address(coin),),
    ).fetchone()
    return None if row is None else (row[0], row[1], bool(row[2]))


def save_window(
    conn: sqlite3.Connection, coin: str, from_block: int, to_block: int, complete: bool
) -> None:
    """Pencereyi yazar ya da günceller (çağıran işlemi commit eder)."""
    conn.execute(
        "INSERT OR REPLACE INTO analysis_windows (coin, from_block, to_block, complete)"
        " VALUES (?, ?, ?, ?)",
        (normalize_address(coin), from_block, to_block, 1 if complete else 0),
    )
