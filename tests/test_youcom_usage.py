from events.youcom_usage import usage


def test_usage_counts_committed_youcom_work():
    u = usage()
    assert u["checks"] == sum(u["verdicts"].values()) > 0
    assert u["n_calls"] == sum(u["calls"].values()) and u["calls"].get("search", 0) > 0
    assert u["misses"] >= 1 and 0 < u["sources"] and 0 < u["spend_usd"] < 5
