"""Run the deterministic synthetic Monte Carlo example and write its QA report."""
from copy import deepcopy
import argparse
import json
from pathlib import Path

from radar.commercial.monte_carlo import (
    run_monte_carlo,
    run_sensitivity,
    synthetic_example_spec,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--iterations", type=int, default=500)
    parser.add_argument("--output")
    args = parser.parse_args()

    spec = synthetic_example_spec(seed=args.seed, iterations=args.iterations)
    result = run_monte_carlo(spec)
    higher_price = deepcopy(spec["shared_distributions"]["net_price_per_pack"])
    higher_price["parameters"]["median"] *= 1.25
    sensitivity = run_sensitivity(spec, "net_price_per_pack", higher_price)
    report = {"input": spec, "result": result, "sensitivity": sensitivity}

    if result.get("status") != "complete" or sensitivity.get("status") != "complete":
        raise SystemExit(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    summary = {
        "status": result["status"],
        "seed": result["seed"],
        "iterations": result["iterations_requested"],
        "successful_simulations": result["successful_simulations"],
        "runtime_ms": result["runtime_ms"],
        "routes": {
            route: {
                "expected_npv": row["expected_npv"],
                "probability_positive_npv": row["probability_positive_npv"],
                "npv_p10": row["npv_p10"],
                "npv_p50": row["npv_p50"],
                "npv_p90": row["npv_p90"],
                "successful_simulations": row["successful_simulations"],
            }
            for route, row in result["routes"].items()
        },
        "price_plus_25pct_delta_expected_npv": sensitivity["delta_expected_npv"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
