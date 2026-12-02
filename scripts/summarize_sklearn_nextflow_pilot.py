#!/usr/bin/env python3
"""Compare paired real Nextflow fixed/nested runs. Raw trace times are milliseconds."""
import argparse
import csv
import json
from pathlib import Path
import statistics


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, required=True)
    parser.add_argument("--datasets", type=int, default=144)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((args.pilot / "pilot_manifest.json").read_text())
    if manifest["status"] != "complete":
        raise ValueError("Both runs must complete; do not extrapolate a successful subset")
    if args.datasets < 1:
        raise ValueError("datasets must be positive")
    results, identities, stats, summaries = {}, {}, [], []
    for mode in ["fixed", "nested"]:
        folder = args.pilot / mode
        run = next(x for x in manifest["runs"] if x["mode"] == mode)
        with (folder / "trace.tsv").open(newline="") as stream:
            trace = list(csv.DictReader(stream, delimiter="\t"))
        training = [x for x in trace if x["process"].split(":")[-1] == "SKLEARN_TRAIN"]
        expected = run["expected_sklearn_train_tasks"]
        if len(training) != expected or any(x["status"] != "COMPLETED" or x["exit"] != "0" or x["attempt"] != "1" for x in training):
            raise ValueError(f"{mode}: expected {expected} uncached, successful, first-attempt training tasks")
        # Trace with raw=true supplies milliseconds and bytes. Fail if formatted units occur.
        for row in training:
            float(row["realtime"])
        payload = folder / "results/sklearn_training_metadata/sklearn_training_metadata.json"
        records = json.loads(payload.read_text())["runs"]
        if len(records) != expected:
            raise ValueError(f"{mode}: missing training metadata")
        results[mode] = records
        identities[mode] = {}
        for record in records:
            key = tuple(record[k] for k in ["dataset", "model_name", "reduction", "outer_fold"])
            if key in identities[mode]:
                raise ValueError(f"Duplicate model/fold: {key}")
            identities[mode][key] = record
        for model in manifest["models"]:
            subset = [x for x in records if x["model_name"] == model]
            seconds = [x["timing"]["fit_seconds"] for x in subset]
            stats.append({"mode": mode, "model": model, "measured_tasks": len(subset),
                          "median_fit_seconds": statistics.median(seconds),
                          "min_fit_seconds": min(seconds), "max_fit_seconds": max(seconds),
                          "extrapolated_fit_task_hours": statistics.median(seconds) * args.datasets * 5 / 3600})
        task_seconds = sum(float(row["realtime"]) / 1000 for row in training)
        summaries.append({"mode": mode, "measured_workflow_seconds": run["elapsed_seconds"],
                          "sklearn_train_tasks": len(training), "train_task_seconds_sum": task_seconds,
                          "fit_seconds_sum": sum(x["timing"]["fit_seconds"] for x in records),
                          "extrapolated_train_task_hours": task_seconds / manifest["dataset_count"] * args.datasets / 3600,
                          "max_train_peak_rss_bytes": max(float(x["peak_rss"]) if x["peak_rss"] not in {"-", ""} else 0 for x in training)})
    if identities["fixed"].keys() != identities["nested"].keys():
        raise ValueError("Fixed/nested dataset-model-fold keys differ")
    for key, fixed in identities["fixed"].items():
        nested = identities["nested"][key]
        for field in ["training_samples_sha256", "outer_test_samples_sha256", "n_train", "n_test", "n_input_features", "cpus", "versions", "implementation_sha256", "parameter_profile"]:
            if fixed[field] != nested[field]:
                raise ValueError(f"Not comparable: {key}, differing {field}")
        if fixed["mode"] != "fixed" or nested["mode"] != "nested":
            raise ValueError("Search was not enabled for all requested pilot models")
    args.out.mkdir(parents=True, exist_ok=False)
    write_csv(args.out / "model_fit_times.csv", stats)
    write_csv(args.out / "nextflow_run_times.csv", summaries)
    ratio = summaries[1]["train_task_seconds_sum"] / summaries[0]["train_task_seconds_sum"]
    report = {"pilot_datasets": manifest["dataset_count"], "extrapolated_datasets": args.datasets,
              "models": manifest["models"], "task_time_nested_over_fixed": ratio,
              "observed": summaries, "limitations": [
                  "Workflow elapsed includes startup, scheduling, image/cache and all preprocessing/prediction tasks.",
                  "Trace train realtime is task wall time; Python fit time isolates fitting/search/refit.",
                  "Task-hours are neither CPU-core-hours nor Slurm completion time.",
                  "Local concurrency does not measure Slurm queue delays, job arrays or cluster contention.",
                  "Few simulated cases do not represent all settings or differently sized real cohorts/PCA50.",
                  "Full-data feature-weight fitting and other methods are disabled and not included.",
              ]}
    (args.out / "comparison.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
