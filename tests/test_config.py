import os
import pytest
from sanhar_desk import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_example_loads_and_everything_is_placeholder():
    cfg = config.load(os.path.join(ROOT, "config.example.toml"))
    assert len(cfg.placeholders) == 14
    assert cfg.base_units(0.05) == 50_000_000


@pytest.mark.parametrize("op,msg", [
    ({"max_slippage_bps": 0}, "max_slippage_bps"),
    ({"max_slippage_bps": 1.5}, "max_slippage_bps"),
    ({"max_order_debit": -1}, "max_order_debit"),
    ({"max_price_impact_pct": 150}, "max_price_impact_pct"),
    ({"quote_asset_mint": "not-a-mint"}, "quote_asset_mint"),
    ({"max_open_plans": 0}, "max_open_plans"),
])
def test_bad_values_rejected(op, msg):
    with pytest.raises(config.ConfigError, match=msg):
        config.from_dict({"operator": op})


def test_execution_cannot_be_enabled():
    with pytest.raises(config.ConfigError, match="execution cannot be enabled"):
        config.from_dict({"execution": {"enabled": True}})


@pytest.mark.parametrize("key", ["private_key", "seed_phrase", "mnemonic", "wallet_keypair"])
def test_secret_keys_rejected(key):
    with pytest.raises(config.ConfigError, match="secret"):
        config.from_dict({"desk": {key: "x"}})


def test_unknown_key_rejected():
    with pytest.raises(config.ConfigError, match="unknown"):
        config.from_dict({"operator": {"max_leverage": 5}})
