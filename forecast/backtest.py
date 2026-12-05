"""Owner: Person A.

python -m forecast.backtest --model NAME --data PATH --out results.json [--train-end D] [--start D --end D]
NAME in {lgbm, pjm-band}. Reads only the file passed in (runs in a sandbox with no network).
Default: test on the last 62 days in the file, train on everything before. Writes a BacktestResult.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta

from forecast import challenger, champion
from forecast.features import build_features
from forecast.score import backtest_result

MODELS = {"lgbm": champion, "pjm-band": challenger}
TEST_DAYS = 62
MIN_TRAIN_DAYS = 14


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Backtest one forecast model; write results.json.")
    ap.add_argument("--model", required=True, choices=sorted(MODELS))
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--train-end", type=date.fromisoformat)
    ap.add_argument("--start", type=date.fromisoformat)
    ap.add_argument("--end", type=date.fromisoformat)
    ap.add_argument("--n-estimators", type=int, default=300, help="trees per quantile (lgbm only)")
    ap.add_argument("--static", action="store_true", help="skip the daily recalibration of the range")
    a = ap.parse_args(argv)

    feats = build_features(champion.read_hourly(a.data))
    days = sorted(feats.loc[feats["err"].notna(), "day"].unique())
    if not days:
        sys.exit(f"{a.data}: no hours with both load and PJM forecast")
    end = a.end or days[-1]
    start = a.start or end - timedelta(days=TEST_DAYS - 1)
    train_end = a.train_end or start - timedelta(days=1)
    n_train = sum(d <= train_end for d in days)
    n_test = sum(start <= d <= end for d in days)
    if n_train < MIN_TRAIN_DAYS or n_test < 1:
        sys.exit(f"{a.data}: too little data ({n_train} training days <= {train_end}, "
                 f"{n_test} test days {start}..{end}); need >= {MIN_TRAIN_DAYS} and >= 1")

    mod = MODELS[a.model]
    model = mod.fit(feats, train_end, n_estimators=a.n_estimators)
    rows = mod.predict(model, feats, start, end)
    from forecast.combine import pjm_real_by_hour, with_pjm_benchmark

    real = pjm_real_by_hour(champion.read_hourly(a.data))
    if real:
        rows = with_pjm_benchmark(rows, real)
    if not a.static:
        from forecast.recalibrate import recalibrate

        rows, _ = recalibrate(rows)
    res = backtest_result(rows, mod.MODEL_ID)
    res.write(a.out)
    print(f"{res.model_id}: pinball {res.pinball_loss:.1f} cov80 {res.coverage_80:.3f} "
          f"mape {res.mape:.4f} pjm_mape {res.pjm_mape:.4f} skill {res.skill_vs_pjm:+.3f} "
          f"n_days {res.n_days} (train <= {train_end}, test {start}..{end}) -> {a.out}")


if __name__ == "__main__":
    main()
