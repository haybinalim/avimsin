"""Solana getTransaction önbelleği: kalıcı (TxCache) ve bellekte (MemoryTxCache).

TxCache (SQLite, tablo sol_tx_cache; salt-eklemeli) scan/filter/score içindir.
MemoryTxCache sürekli çalışan izleyici içindir: diske yazmaz, girdi sayısı sınırlıdır.

Sonlanmış işlem değişmez: bir kez indirilen işlem bir daha indirilmez (filter'ın
indirdiğini score yeniden indirmez; yarım kalan tarama kaldığı yerden sürer).
Yalnız adaptörün okuduğu alanlar saklanır (slot, meta.err, token bakiyeleri, accountKeys).

TxCache ayrı bağlantı kullanır ve her yazımı hemen commit eder: uzun bir taramanın ortasında
kesilse de indirilenler kalır. Çağıran, ana bağlantıda bekleyen yazma işlemi
bırakmamalıdır (SQLite tek yazar).
"""

from __future__ import annotations

import json
import sqlite3
from collections import OrderedDict
from pathlib import Path


def slim_transaction(tx: dict) -> dict:
    """getTransaction yanıtından adaptörün kullandığı alanları ayıklar."""
    meta = tx.get("meta") or {}

    def balances(side: str) -> list[dict]:
        return [
            {
                "accountIndex": b.get("accountIndex"),
                "mint": b.get("mint"),
                "owner": b.get("owner"),
                "uiTokenAmount": {"amount": (b.get("uiTokenAmount") or {}).get("amount", "0")},
            }
            for b in (meta.get(side) or [])
        ]

    keys = [
        k.get("pubkey", k) if isinstance(k, dict) else k
        for k in (tx.get("transaction", {}).get("message", {}).get("accountKeys") or [])
    ]
    return {
        "slot": tx.get("slot"),
        "transaction": {"message": {"accountKeys": keys}},
        "meta": {
            "err": meta.get("err"),
            "preTokenBalances": balances("preTokenBalances"),
            "postTokenBalances": balances("postTokenBalances"),
        },
    }


class TxCache:
    """Kalıcı önbellek (SQLite)."""

    def __init__(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, timeout=30)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS sol_tx_cache (signature TEXT PRIMARY KEY, body TEXT NOT NULL)"
        )
        self._conn.commit()

    def get(self, signature: str) -> dict | None:
        row = self._conn.execute(
            "SELECT body FROM sol_tx_cache WHERE signature = ?", (signature,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, signature: str, body: dict) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO sol_tx_cache (signature, body) VALUES (?, ?)",
                (signature, json.dumps(body, separators=(",", ":"))),
            )

    def close(self) -> None:
        self._conn.close()


class MemoryTxCache:
    """Bellekte, en çok ``max_entries`` girdili LRU önbellek (TxCache ile aynı arayüz).

    İzleyicinin cursor'ı ilerlediği için işlem yalnız kısa süre içinde yeniden istenir:
    hata alan cüzdan sonraki turda yeniden taranınca ya da aynı işlemde iki smart wallet
    olunca. Gövde JSON metni olarak durur: az yer tutar, çağıran dönen dict'i değiştirse
    de önbellek bozulmaz.
    """

    def __init__(self, max_entries: int = 5000) -> None:
        self._max_entries = max_entries
        self._bodies: OrderedDict[str, str] = OrderedDict()

    def get(self, signature: str) -> dict | None:
        body = self._bodies.get(signature)
        if body is None:
            return None
        self._bodies.move_to_end(signature)
        return json.loads(body)

    def put(self, signature: str, body: dict) -> None:
        self._bodies[signature] = json.dumps(body, separators=(",", ":"))
        self._bodies.move_to_end(signature)
        if len(self._bodies) > self._max_entries:
            self._bodies.popitem(last=False)

    def close(self) -> None:
        self._bodies.clear()
