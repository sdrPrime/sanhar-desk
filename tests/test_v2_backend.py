"""Tests for v2 backend: rolling ledger, Jupiter api.jup.ag migration, and optional Helius RPC."""
import pytest

from sanhar_desk import config
from sanhar_desk.http import HttpError
from sanhar_desk.ledger import (
    build_ledger_doc,
    extract_entries_from_snapshot,
    is_price_outlier,
    merge_ledger_entries,
)
from sanhar_desk.market import MarketAdapter
from sanhar_desk.roles.challenger import ChallengeInput, challenge
from sanhar_desk.routing import JUPITER_QUOTE_URL, RoutingAdapter
from sanhar_desk.util import redact_secret_text, redact_url


def test_jupiter_endpoint_is_api_jup_ag_quote_only():
    assert JUPITER_QUOTE_URL == "https://api.jup.ag/swap/v1/quote"

    seen = []

    class FakeHttp:
        def get_json(self, url, params=None):
            seen.append((url, params))
            return {
                "inAmount": "10000000",
                "outAmount": "500000",
                "otherAmountThreshold": "495000",
                "slippageBps": 100,
                "priceImpactPct": "0.1",
                "routePlan": [{"swapInfo": {"label": "Raydium", "feeMint": "So1", "feeAmount": "100"}}],
                "contextSlot": 123,
            }

    r = RoutingAdapter(FakeHttp(), clock=lambda: 1000.0)
    q, err = r.quote("So11111111111111111111111111111111111111112", "Mint1", 10_000_000, 100)
    assert err is None
    assert q["provider"] == "jupiter"
    assert seen[0][0] == "https://api.jup.ag/swap/v1/quote"


def test_solana_rpc_url_override_and_fallback(monkeypatch):
    monkeypatch.delenv("SOLANA_RPC_URL", raising=False)
    cfg_pub = config.from_dict({})
    assert cfg_pub.rpc_url == config.DEFAULT_PUBLIC_RPC_URL
    assert cfg_pub.rpc_is_custom is False

    monkeypatch.setenv("SOLANA_RPC_URL", "   ")
    cfg_blank = config.from_dict({})
    assert cfg_blank.rpc_url == config.DEFAULT_PUBLIC_RPC_URL
    assert cfg_blank.rpc_is_custom is False

    secret_rpc = "https://mainnet.helius-rpc.com/?api-key=SUPER_SECRET_KEY_123"
    monkeypatch.setenv("SOLANA_RPC_URL", secret_rpc)
    cfg_custom = config.from_dict({})
    assert cfg_custom.rpc_url == secret_rpc
    assert cfg_custom.rpc_is_custom is True
    assert "SUPER_SECRET_KEY_123" not in cfg_custom.rpc_url_redacted
    assert cfg_custom.rpc_url_redacted == "https://mainnet.helius-rpc.com"


def test_rpc_url_redaction_and_http_error_scrubbing():
    url = "https://user:pass@mainnet.helius-rpc.com/v0?api-key=abc123xyz&foo=bar"
    assert redact_url(url) == "https://mainnet.helius-rpc.com"
    err = HttpError(f"failed calling {url}")
    assert "abc123xyz" not in str(err)
    assert "user:pass" not in str(err)
    assert redact_secret_text("https://rpc.example.com?api-key=secret999") == "https://rpc.example.com?api-key=***"


def test_custom_rpc_still_enforces_read_only_allowlist():
    m = MarketAdapter(
        http=None,
        quote_mint="So11111111111111111111111111111111111111112",
        rpc_url="https://mainnet.helius-rpc.com/?api-key=secret",
        clock=lambda: 0,
    )
    for bad in ("sendTransaction", "sendRawTransaction", "simulateTransaction", "requestAirdrop"):
        with pytest.raises(PermissionError):
            m.rpc(bad, [])


def test_challenger_preserves_structured_holders_and_rate_limit():
    base_ev = {
        "mint": "Mint111111111111111111111111111111111111111",
        "pool": "Pool111111111111111111111111111111111111111",
        "symbol": "TEST",
        "token_program": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
        "token_program_known": True,
        "mint_info": {"exists": True, "is_mint": True, "decimals": 6, "supply": 1_000_000, "extensions": []},
        "pool_check": {"found_in_second_source": True, "quote_matches": True, "base_matches": True, "venue": "raydium", "liquidity_quote": 100.0, "liquidity_usd": 20000.0},
        "data_age": {"pool_age_min": 60.0},
        "quotes": {"entry": {"fetched_at": 100.0, "route": ["Raydium"]}, "exit": {"fetched_at": 100.0, "route": ["Raydium"]}},
        "metrics": {"round_trip_loss_pct": 1.0, "price_divergence_pct": 0.5},
        "pairs": [],
    }
    inp = ChallengeInput(
        plan_id="P-1", version=1, evidence=base_ev, thesis={"exit_verified": True},
        known_tickers={}, min_pool_age_minutes=30, min_quote_depth=50,
        max_quote_age_seconds=20, max_spread_pct=3.0, max_price_divergence_pct=5.0,
        max_top_holder_pct=20.0, max_top10_holder_pct=50.0,
    )

    class OkMarket:
        def largest_accounts(self, mint):
            return [
                {"address": "PoolAcct1", "amount": 500_000, "owner": base_ev["pool"]},
                {"address": "H1", "amount": 120_000, "owner": "Wallet111111111111111111111111111111111111"},
                {"address": "H2", "amount": 80_000, "owner": "Wallet222222222222222222222222222222222222"},
            ]

    res_ok = challenge(inp, OkMarket(), clock=lambda: 105.0)
    assert res_ok["holders"]["status"] == "ok"
    assert res_ok["holders"]["top1_pct"] == 12.0
    assert res_ok["holders"]["top5_pct"] == 20.0
    assert res_ok["holders"]["top10_pct"] == 20.0
    assert res_ok["holders"]["excluded_pools"] == 1
    assert len(res_ok["holders"]["top_holders"]) == 2

    class RateLimitedMarket:
        def largest_accounts(self, mint):
            raise HttpError("HTTP 429 from api.mainnet-beta.solana.com", status=429)

    res_429 = challenge(inp, RateLimitedMarket(), clock=lambda: 105.0)
    assert res_429["holders"]["status"] == "rate_limited"
    assert res_429["holders"]["top_holders"] == []


def test_ledger_extract_dedup_outlier_and_bounding():
    assert is_price_outlier(0.00001) is False
    assert is_price_outlier(25.0) is True
    assert is_price_outlier(35.71) is True
    assert is_price_outlier(0.0) is True

    snap1 = {
        "generated_at": 1797600000,
        "snapshot_et": "Dec 18, 2026 12:00:00 ET",
        "tokens": [
            {"plan": "P-1", "sym": "AAA", "mint": "MintA", "pool": "PoolA", "venue": "pump-fun",
             "state": "OBSERVED", "upd": "Dec 18 11:55:00", "res": 2000.0, "reasons": ["under review"], "npass": 0, "nchk": 0},
            {"plan": "P-2", "sym": "MIKOL", "mint": "MintB", "pool": "PoolB", "venue": "pump-fun",
             "state": "VETOED", "upd": "Dec 18 11:56:00", "res": 5000.0,
             "reasons": ["pool_age: too young", "holder_concentration: 429"], "npass": 10, "nchk": 14},
        ],
        "reviews": {
            "P-1": {"metrics": {"route_price_quote_per_token": 1e-7}},
            "P-2": {"metrics": {"route_price_quote_per_token": 25.0}},
        },
    }
    e1 = extract_entries_from_snapshot(snap1)
    assert len(e1) == 2
    by_plan = {e["plan_id"]: e for e in e1}
    assert by_plan["P-2"]["price_outlier"] is True
    assert by_plan["P-2"]["veto_codes"] == ["pool_age", "holder_concentration"]
    assert by_plan["P-1"]["price_outlier"] is False

    # Same (mint, plan_id) upgrades from OBSERVED -> VETOED without duplicating
    snap2 = {
        "generated_at": 1797600600,
        "snapshot_et": "Dec 18, 2026 12:10:00 ET",
        "tokens": [
            {"plan": "P-1", "sym": "AAA", "mint": "MintA", "pool": "PoolA", "venue": "pump-fun",
             "state": "VETOED", "upd": "Dec 18 12:05:00", "res": 2100.0,
             "reasons": ["quote_depth: thin"], "npass": 11, "nchk": 14},
        ],
        "reviews": {"P-1": {"metrics": {"route_price_quote_per_token": 1.1e-7}}},
    }
    merged = merge_ledger_entries(e1, extract_entries_from_snapshot(snap2), max_entries=10)
    assert len(merged) == 2
    p1 = next(x for x in merged if x["plan_id"] == "P-1")
    assert p1["state"] == "VETOED"
    assert p1["veto_codes"] == ["quote_depth"]
    assert p1["decision_time"] == "2026-12-18T16:55:00Z"  # earliest decision_time preserved

    # Bounding works
    many = [{"mint": f"M{i}", "plan_id": f"P-{i}", "state": "VETOED", "decision_time": f"2026-12-18T10:{i:02d}:00Z"}
            for i in range(25)]
    bounded = merge_ledger_entries([], many, max_entries=10)
    assert len(bounded) == 10
    assert bounded[0]["plan_id"] == "P-24"
    doc = build_ledger_doc(bounded, 1797600600, max_entries=10)
    assert doc["total_entries"] == 10
    assert doc["max_entries"] == 10
