"""İzleyicinin işlem önbelleği: bellekte, sınırlı; watch.main() veritabanına yazmaz (ağ yok)."""

from __future__ import annotations

import dataclasses
import sqlite3
import sys

import pytest

from avimsin import watch as watch_cli
from avimsin.alerts import watcher as watcher_mod
from avimsin.config import settings as base_settings
from avimsin.storage.db import connect, save_coin, save_purchase, save_verdict
from avimsin.storage.tx_cache import MemoryTxCache
from tests.test_watch_wallets import KNOWN, NEW, WALLETS, adapter_for, base_chain, entry, inflow_tx


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "w.sqlite"
    conn = connect(path)
    save_coin(conn, KNOWN, 100, chain="solana")
    for w in WALLETS:
        save_purchase(conn, KNOWN, w, 101, f"p{w[0]}")
        save_verdict(conn, KNOWN, w, "ok", "none", "geçti")
    conn.commit()
    conn.close()
    return path


def run_main(monkeypatch, path, chain, *between_rounds, mode="wallet", once=False) -> None:
    """watch.main()'i çalıştırır; turlar arasında sırayla ``between_rounds``, sonra Ctrl+C."""
    steps = iter(between_rounds)

    def fake_sleep(_seconds):
        step = next(steps, None)
        if step is None:
            raise KeyboardInterrupt
        step()

    monkeypatch.setattr(
        watcher_mod, "settings", dataclasses.replace(base_settings, watch_solana_mode=mode)
    )
    monkeypatch.setattr(watcher_mod.time, "sleep", fake_sleep)
    monkeypatch.setattr(watch_cli, "open_chain", lambda c: adapter_for(chain))
    monkeypatch.setattr(watch_cli, "TelegramClient", lambda: None)
    argv = ["avimsin-watch", "--db", str(path)] + (["--once"] if once else [])
    monkeypatch.setattr(sys, "argv", argv)
    watch_cli.main()


def count(path, table: str) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def opened(chain) -> list[str]:
    return [p[0] for m, p in chain.calls if m == "getTransaction"]


@pytest.mark.parametrize("once", [False, True])
@pytest.mark.parametrize("mode", ["wallet", "coin"])
def test_watch_main_writes_nothing_to_tx_cache_table(monkeypatch, db_path, mode, once) -> None:
    chain = base_chain()
    w = WALLETS[0]

    def new_activity():
        chain.latest_slot = 1010
        chain.transactions["n1"] = inflow_tx(KNOWN, w)
        chain.address_signatures[w].insert(0, entry("n1", 1005))  # cüzdan modu
        chain.address_signatures[KNOWN] = [entry("n1", 1005)]  # coin modu

    if once:
        run_main(monkeypatch, db_path, chain, mode=mode, once=True)  # cursor'lar
        new_activity()
        run_main(monkeypatch, db_path, chain, mode=mode, once=True)
    else:
        run_main(monkeypatch, db_path, chain, new_activity, mode=mode)
    assert opened(chain) == ["n1"]  # işlem gerçekten açıldı
    assert count(db_path, "watch_inflows") == 1
    assert count(db_path, "sol_tx_cache") == 0


def test_failed_wallet_retry_does_not_refetch_opened_tx(monkeypatch, db_path) -> None:
    chain = base_chain()
    w = WALLETS[0]

    def activity_with_failure():
        chain.address_signatures[w][:0] = [entry("m2", 1002), entry("m1", 1001)]
        chain.transactions["m2"] = inflow_tx(NEW, w)  # m1 eksik: getTransaction hata verir

    def recover():
        assert opened(chain) == ["m2", "m1"]
        assert count(db_path, "watch_inflows") == 0  # cüzdan turu düştü, cursor ilerlemedi
        chain.transactions["m1"] = inflow_tx(KNOWN, w)

    run_main(monkeypatch, db_path, chain, activity_with_failure, recover)
    assert opened(chain) == ["m2", "m1", "m1"]  # m2 önbellekten geldi
    assert count(db_path, "watch_inflows") == 2


def test_tx_shared_by_two_wallets_is_fetched_once(monkeypatch, db_path) -> None:
    chain = base_chain()
    a, b = WALLETS[:2]

    def shared_tx():
        tx = inflow_tx(NEW, a)
        tx["meta"]["postTokenBalances"] += inflow_tx(NEW, b)["meta"]["postTokenBalances"]
        chain.transactions["s1"] = tx
        for w in (a, b):
            chain.address_signatures[w].insert(0, entry("s1", 1001))

    run_main(monkeypatch, db_path, chain, shared_tx)
    assert opened(chain) == ["s1"]
    assert count(db_path, "watch_inflows") == 2


def test_memory_cache_evicts_least_recently_used() -> None:
    cache = MemoryTxCache(max_entries=2)
    cache.put("a", {"slot": 1})
    cache.put("b", {"slot": 2})
    assert cache.get("a") == {"slot": 1}  # a tazelendi; en eski kullanılan b
    cache.put("c", {"slot": 3})
    assert cache.get("b") is None
    assert (cache.get("a"), cache.get("c")) == ({"slot": 1}, {"slot": 3})
    for i in range(50):
        cache.put(f"x{i}", {"slot": i})
        assert len(cache._bodies) <= 2


def test_memory_cache_default_limit_is_5000() -> None:
    cache = MemoryTxCache()
    for i in range(5001):
        cache.put(str(i), {"slot": i})
    assert len(cache._bodies) == 5000
    assert cache.get("0") is None and cache.get("5000") == {"slot": 5000}


def test_memory_cache_returns_independent_copies() -> None:
    cache = MemoryTxCache()
    cache.put("a", {"meta": {"err": None}})
    cache.get("a")["meta"]["err"] = "bozuldu"
    assert cache.get("a") == {"meta": {"err": None}}
