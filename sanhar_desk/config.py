"""Operator configuration: load, validate units/signs/required values, flag placeholders."""
from __future__ import annotations
import os
import re
import tomllib
from dataclasses import dataclass, field

from .journal import SENSITIVE_KEY
from .util import redact_url

DEFAULT_PUBLIC_RPC_URL = "https://api.mainnet-beta.solana.com"
BASE58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
OPERATOR_KEYS = ["quote_asset_mint", "pool_allowlist", "watchlist_mints", "min_pool_age_minutes",
                 "min_quote_depth", "max_spread_pct", "max_quote_age_seconds", "max_price_impact_pct",
                 "max_slippage_bps", "max_order_debit", "max_token_exposure", "daily_loss_limit",
                 "max_open_plans", "report_channel"]


class ConfigError(Exception):
    pass


def resolve_rpc_url(configured: str | None = None, env_value: str | None = None) -> str:
    """Return SOLANA_RPC_URL override when set and non-empty, else configured/default public RPC."""
    override = (os.environ.get("SOLANA_RPC_URL") if env_value is None else env_value) or ""
    override = override.strip()
    if override:
        return override
    base = (configured or "").strip()
    return base or DEFAULT_PUBLIC_RPC_URL


@dataclass
class Config:
    quote_asset_mint: str = "So11111111111111111111111111111111111111112"
    quote_asset_symbol: str = "SOL"
    quote_asset_decimals: int = 9
    pool_allowlist: list = field(default_factory=list)
    watchlist_mints: list = field(default_factory=list)
    min_pool_age_minutes: float = 30.0
    min_quote_depth: float = 50.0
    max_spread_pct: float = 3.0
    max_quote_age_seconds: float = 20.0
    max_price_impact_pct: float = 1.0
    max_slippage_bps: int = 100
    max_order_debit: float = 0.05
    max_token_exposure: float = 0.05
    daily_loss_limit: float = 0.10
    max_open_plans: int = 1
    report_channel: str = ""
    confirmed_by_operator: list = field(default_factory=list)
    # desk internals
    journal_path: str = "data/journal.jsonl"
    rpc_url: str = DEFAULT_PUBLIC_RPC_URL
    new_pool_pages: int = 1
    max_candidates: int = 3
    plan_ttl_minutes: float = 15.0
    preview_balance: float = 0.25
    network_reserve: float = 0.01
    est_network_fee: float = 0.0001
    min_order: float = 0.005
    max_price_divergence_pct: float = 5.0
    max_top_holder_pct: float = 20.0
    max_top10_holder_pct: float = 50.0
    stop_loss_pct: float = 15.0
    take_profit_pct: float = 30.0
    feed_max_age_seconds: float = 120.0
    known_tickers: dict = field(default_factory=dict)

    @property
    def placeholders(self) -> list[str]:
        return [k for k in OPERATOR_KEYS if k not in self.confirmed_by_operator]

    @property
    def rpc_url_redacted(self) -> str:
        return redact_url(self.rpc_url)

    @property
    def rpc_is_custom(self) -> bool:
        return redact_url(self.rpc_url) != redact_url(DEFAULT_PUBLIC_RPC_URL)

    def base_units(self, ui: float) -> int:
        return int(round(ui * 10 ** self.quote_asset_decimals))

    def ui(self, base: int | float) -> float:
        return base / 10 ** self.quote_asset_decimals


def _scan_sensitive(d, path=""):
    for k, v in d.items():
        if SENSITIVE_KEY.search(str(k)):
            raise ConfigError(f"config key '{path}{k}' looks like a secret. Never put keys or seeds in config.")
        if isinstance(v, dict):
            _scan_sensitive(v, f"{path}{k}.")


def from_dict(raw: dict, *, env_rpc_url: str | None = None) -> Config:
    _scan_sensitive(raw)
    if raw.get("execution", {}).get("enabled"):
        raise ConfigError("execution cannot be enabled in Release 1 (it is locked in code)")
    flat: dict = {}
    flat.update(raw.get("operator", {}))
    flat.update(raw.get("desk", {}))
    if "known_tickers" in raw:
        flat["known_tickers"] = raw["known_tickers"]
    if "placeholders" in raw:
        flat["confirmed_by_operator"] = raw["placeholders"].get("confirmed_by_operator", [])
    names = set(Config.__dataclass_fields__)
    unknown = [k for k in flat if k not in names]
    if unknown:
        raise ConfigError(f"unknown config keys: {unknown}")
    flat["rpc_url"] = resolve_rpc_url(flat.get("rpc_url"), env_value=env_rpc_url)
    cfg = Config(**flat)
    validate(cfg)
    return cfg


def load(path: str) -> Config:
    with open(path, "rb") as f:
        return from_dict(tomllib.load(f))


def validate(c: Config) -> None:
    errs = []
    if not BASE58.match(c.quote_asset_mint or ""):
        errs.append("quote_asset_mint must be a base58 mint address")
    if not isinstance(c.rpc_url, str) or not c.rpc_url.startswith(("https://", "http://")):
        errs.append("rpc_url must start with https:// or http://")
    for name in ("pool_allowlist", "watchlist_mints"):
        v = getattr(c, name)
        if not isinstance(v, list) or any(not BASE58.match(str(x)) for x in v):
            errs.append(f"{name} must be a list of base58 addresses")
    for name in ("min_quote_depth", "max_order_debit", "max_token_exposure", "daily_loss_limit",
                 "max_quote_age_seconds", "preview_balance", "min_order", "plan_ttl_minutes"):
        v = getattr(c, name)
        if not isinstance(v, (int, float)) or v <= 0:
            errs.append(f"{name} must be a positive number")
    for name in ("min_pool_age_minutes", "network_reserve", "est_network_fee"):
        v = getattr(c, name)
        if not isinstance(v, (int, float)) or v < 0:
            errs.append(f"{name} must be zero or positive")
    for name in ("max_spread_pct", "max_price_impact_pct", "max_price_divergence_pct",
                 "max_top_holder_pct", "max_top10_holder_pct", "stop_loss_pct", "take_profit_pct"):
        v = getattr(c, name)
        if not isinstance(v, (int, float)) or not 0 < v <= 100:
            errs.append(f"{name} must be a percent in (0, 100]")
    if not isinstance(c.max_slippage_bps, int) or not 1 <= c.max_slippage_bps <= 10000:
        errs.append("max_slippage_bps must be an integer 1..10000 (basis points)")
    if not isinstance(c.max_open_plans, int) or c.max_open_plans < 1:
        errs.append("max_open_plans must be an integer >= 1")
    if not isinstance(c.quote_asset_decimals, int) or not 0 <= c.quote_asset_decimals <= 12:
        errs.append("quote_asset_decimals must be an integer 0..12")
    if isinstance(c.min_order, (int, float)) and isinstance(c.max_order_debit, (int, float)) and c.min_order > c.max_order_debit:
        errs.append("min_order cannot exceed max_order_debit")
    bad = [s for s in c.confirmed_by_operator if s not in OPERATOR_KEYS]
    if bad:
        errs.append(f"confirmed_by_operator has unknown keys {bad}")
    for sym, mint in c.known_tickers.items():
        if not BASE58.match(str(mint)):
            errs.append(f"known_tickers.{sym} must be a base58 mint")
    if errs:
        raise ConfigError("; ".join(errs))
