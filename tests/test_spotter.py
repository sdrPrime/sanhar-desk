from sanhar_desk.fixtures import FakeMarket, Clock, world
from sanhar_desk.roles.spotter import SpotterInput, detect


def _inp(obs, baselines=None, seen=frozenset(), now=None, allow=()):
    return SpotterInput(observations=obs, baselines=baselines or {}, seen_signal_ids=seen, pool_allowlist=allow, now=now)


def test_new_pool_signal_fields_and_dedupe():
    c = Clock()
    w = world()
    m = FakeMarket([w["new_pool"]], c)
    obs = m.new_pools()
    new, d = detect(_inp(obs + obs, now=c()))
    assert len(new) == 1 and len(d) == 1
    s = new[0]
    for k in ("signal_id", "mint", "pool", "observed_at", "source", "change"):
        assert s[k] is not None
    assert "unavailable" in s["baseline_status"]
    new2, d2 = detect(_inp(obs, seen=frozenset({s["signal_id"]}), now=c()))
    assert new2 == [] and len(d2) == 1


def test_liquidity_change_vs_baseline_and_spikes():
    c = Clock()
    w = world()
    m = FakeMarket([w["good"]], c)
    base = m.new_pools()[0]
    cur = dict(base, reserve_usd=base["reserve_usd"] * 1.5, volume_usd={"m5": 5000.0, "h1": 6000.0},
               txns={"m5": {"buys": 40, "sells": 20}, "h1": {"buys": 100, "sells": 80}})
    new, _ = detect(_inp([cur], baselines={base["pool"]: base}, now=c()))
    kinds = {s["kind"] for s in new}
    assert {"LIQUIDITY_CHANGE", "VOLUME_SPIKE", "SWAP_RATE_SPIKE"} <= kinds


def test_allowlist_filters():
    c = Clock()
    w = world()
    obs = FakeMarket([w["new_pool"]], c).new_pools()
    new, _ = detect(_inp(obs, allow=("SomeOtherPoo1",), now=c()))
    assert new == []
