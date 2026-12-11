"""Labeled SYNTHETIC fixtures for acceptance replays and tests. Not real tokens or pools."""
from __future__ import annotations
import os
from dataclasses import dataclass, field

from .config import Config
from .coordinator import Desk
from .journal import Journal
from .market import TOKEN_PROGRAM

QUOTE = "So11111111111111111111111111111111111111112"
T0 = 1_800_000_000.0


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


@dataclass
class FxToken:
    label: str
    mint: str
    pool: str
    symbol: str
    quote_reserve: float          # SOL actually executable in the pool
    token_reserve: float          # tokens in the pool (UI units)
    reported_liquidity_usd: float
    age_min: float = 120.0
    decimals: int = 6
    blocked_exit: bool = False
    stale_quotes: bool = False
    mint_authority: str | None = None
    freeze_authority: str | None = None
    extensions: list = field(default_factory=list)
    top_holder_share: float = 0.05


def fx(label: str, **kw) -> FxToken:
    tag = label.upper().replace("_", "")[:20]
    return FxToken(label=label, mint=f"FX{tag}Mint".ljust(43, "1")[:43], pool=f"FX{tag}Poo1".ljust(43, "2")[:43], **kw)


def world() -> dict[str, FxToken]:
    return {
        "good": fx("good", symbol="FXGOOD", quote_reserve=400.0, token_reserve=4e8, reported_liquidity_usd=48000),
        "copied_ticker": fx("copied_ticker", symbol="BONK", quote_reserve=400.0, token_reserve=4e8, reported_liquidity_usd=48000),
        "thin_pool": fx("thin_pool", symbol="FXTHIN", quote_reserve=0.6, token_reserve=6e5, reported_liquidity_usd=900000),
        "stale_quote": fx("stale_quote", symbol="FXSTALE", quote_reserve=400.0, token_reserve=4e8, reported_liquidity_usd=48000, stale_quotes=True),
        "blocked_exit": fx("blocked_exit", symbol="FXNOEXIT", quote_reserve=400.0, token_reserve=4e8, reported_liquidity_usd=48000, blocked_exit=True),
        "reduce_size": fx("reduce_size", symbol="FXREDUCE", quote_reserve=4.5, token_reserve=4.5e6, reported_liquidity_usd=480000),
        "freeze": fx("freeze", symbol="FXFREEZE", quote_reserve=400.0, token_reserve=4e8, reported_liquidity_usd=48000, freeze_authority="FXFreezeAuth1111111111111111111111111111111"),
        "new_pool": fx("new_pool", symbol="FXNEW", quote_reserve=400.0, token_reserve=4e8, reported_liquidity_usd=48000, age_min=5),
    }


class FakeMarket:
    def __init__(self, tokens, clock, holders_fail=False):
        self.tokens = {t.mint: t for t in tokens}
        self.clock = clock
        self.holders_fail = holders_fail

    def obs(self, t: FxToken) -> dict:
        return {"source": "fixture", "fetched_at": self.clock(), "chain": "solana", "pool": t.pool,
                "venue": "fixture-amm", "mint": t.mint, "symbol": t.symbol, "token_decimals": t.decimals,
                "quote_mint": QUOTE, "pool_created_at": self.clock() - t.age_min * 60,
                "reserve_usd": t.reported_liquidity_usd, "token_price_usd": None, "quote_price_usd": 120.0,
                "price_in_quote": t.quote_reserve / t.token_reserve, "liquidity_quote_est": t.reported_liquidity_usd / 240,
                "volume_usd": {"m5": 100.0, "h1": 1200.0}, "txns": {"m5": {"buys": 2, "sells": 2}, "h1": {"buys": 30, "sells": 30}}}

    def new_pools(self, pages=1):
        return [self.obs(t) for t in self.tokens.values()]

    def watch_observations(self, mints):
        return []

    def token_pairs(self, mint):
        t = self.tokens[mint]
        return [{"source": "fixture", "fetched_at": self.clock(), "pool": t.pool, "venue": "fixture-amm",
                 "base_mint": t.mint, "base_symbol": t.symbol, "quote_mint": QUOTE,
                 "price_native": t.quote_reserve / t.token_reserve, "price_usd": None,
                 "liquidity_usd": t.reported_liquidity_usd, "liquidity_base": t.token_reserve,
                 "liquidity_quote": t.reported_liquidity_usd / 240, "volume_usd": {}, "txns": {}, "created_at": None}]

    def mint_info(self, mint):
        t = self.tokens[mint]
        supply = int(1e9 * 10 ** t.decimals)
        return {"exists": True, "is_mint": True, "program": TOKEN_PROGRAM, "decimals": t.decimals, "supply": supply,
                "mint_authority": t.mint_authority, "freeze_authority": t.freeze_authority,
                "extensions": t.extensions, "fetched_at": self.clock()}

    def largest_accounts(self, mint):
        if self.holders_fail:
            from .http import HttpError
            raise HttpError("HTTP 429 from fixture-rpc")
        t = self.tokens[mint]
        supply = int(1e9 * 10 ** t.decimals)
        return [{"address": "FXpoolVau1t", "amount": int(supply * 0.4), "owner": t.pool},
                {"address": "FXwha1e", "amount": int(supply * t.top_holder_share), "owner": "FXwha1eOwner"},
                {"address": "FXsma11", "amount": int(supply * 0.01), "owner": "FXsma11Owner"}]


class FakeRouting:
    """Constant-product pools with a 0.25% fee, in base units."""

    def __init__(self, tokens, clock, qdec=9):
        self.tokens = {t.mint: t for t in tokens}
        self.clock = clock
        self.qdec = qdec
        self.calls = 0

    def quote(self, input_mint, output_mint, amount, slippage_bps):
        self.calls += 1
        sell = input_mint != QUOTE
        t = self.tokens.get(output_mint if not sell else input_mint)
        if t is None:
            return None, "no route (unknown mint)"
        if sell and t.blocked_exit:
            return None, "no route (fixture: exit blocked)"
        x = t.quote_reserve * 10 ** self.qdec
        y = t.token_reserve * 10 ** t.decimals
        rin, rout = (y, x) if sell else (x, y)
        a = amount * 0.9975
        out = int(rout * a / (rin + a))
        if out <= 0:
            return None, "no route (zero output)"
        return {"provider": "fixture", "input_mint": input_mint, "output_mint": output_mint, "in_amount": int(amount),
                "out_amount": out, "min_out": int(out * (1 - slippage_bps / 10000)), "slippage_bps": slippage_bps,
                "raw_price_impact_pct": None, "route": ["fixture-amm"], "fees": [], "context_slot": 1,
                "fetched_at": self.clock() - (120 if t.stale_quotes else 0)}, None


def fixture_config(**kw) -> Config:
    base = dict(known_tickers={"BONK": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"}, min_pool_age_minutes=30.0,
                preview_balance=0.25)
    base.update(kw)
    return Config(**base)


def make_desk(path: str, labels: list[str], cfg: Config | None = None, clock: Clock | None = None, **mk):
    clock = clock or Clock()
    w = world()
    toks = [w[l] for l in labels]
    return Desk(cfg or fixture_config(), Journal(path, clock=clock), FakeMarket(toks, clock, **mk),
                FakeRouting(toks, clock), clock)


def replay_all(journal_path: str) -> str:
    if os.path.exists(journal_path):
        os.remove(journal_path)
    labels = list(world())
    desk = make_desk(journal_path, labels, cfg=fixture_config(max_open_plans=3))
    desk.run_cycle(max_candidates=len(labels))
    desk.run_cycle(max_candidates=len(labels))  # second pass: every signal is a duplicate
    w = world()
    lines = ["FIXTURE REPLAY (synthetic, labeled; not real tokens)"]
    for l in labels:
        p = next(p for p in desk.plans.values() if p["instrument"]["mint"] == w[l].mint)
        lines.append(f"  [{l}] -> {p['state']}: {p.get('review_note')}")
    c = desk.last_cycle
    lines.append(f"  second pass duplicates: {c['duplicates']}, new signals: {c['new_signals']}")
    return "\n".join(lines)
