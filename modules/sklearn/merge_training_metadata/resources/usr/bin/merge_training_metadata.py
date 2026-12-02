#!/usr/bin/env python3
"""Merge per-outer-fold records, separately from full-data feature parameters."""
import argparse
import csv
import json
from pathlib import Path


def write_csv(path, rows):
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    args = parser.parse_args()
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.input_dir.glob("*_training_metadata.json"))]
    if not runs:
        raise ValueError("No training metadata found")
    keys, timings, parameters = set(), [], []
    for run in runs:
        key = tuple(run[k] for k in ["dataset", "model_name", "reduction", "outer_fold"])
        if key in keys:
            raise ValueError(f"Duplicate model/fold record: {key}")
        keys.add(key)
        if run["analysis_stage"] != "performance_training":
            raise ValueError("Do not merge full-data feature parameters into performance records")
        identity = {k: run[k] for k in ["dataset", "model_name", "reduction", "outer_fold", "mode", "parameter_profile"]}
        timings.append(dict(identity, n_train=run["n_train"], n_test=run["n_test"],
                            n_features=run["n_input_features"], cpus=run["cpus"],
                            fit_seconds=run["timing"]["fit_seconds"], fit_count=run["timing"]["fit_count"],
                            load_seconds=run["timing"]["load_and_convert_seconds"],
                            write_seconds=run["timing"]["model_and_test_write_seconds"],
                            n_candidates=run["selection"]["n_candidates"],
                            inner_folds=run["selection"]["inner_folds"], warning_count=len(run["warnings"])))
        for name, record in sorted(run["parameters"].items()):
            parameters.append(dict(identity, parameter=name,
                                   value=json.dumps(record["value"]), treatment=record["treatment"]))
    Path("sklearn_training_metadata.json").write_text(json.dumps({"runs": runs}, indent=2), encoding="utf-8")
    write_csv("sklearn_training_timings.csv", timings)
    write_csv("sklearn_training_parameters.csv", parameters)
    print(f"Collected {len(runs)} outer training tasks")


if __name__ == "__main__":
    main()
