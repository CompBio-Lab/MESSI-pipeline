#!/usr/bin/env python3
"""Run TWO real Nextflow local-executor workflows, fixed then nested.

Run on a workstation or inside an allocated compute node, not on a login node.
Samplesheet uses the normal tar.gz inputs. Each workflow runs all five outer folds.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time


def save(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samplesheet", type=Path, required=True, help="Normal server CSV, 1-4 new simulated datasets")
    parser.add_argument("--out", type=Path, required=True, help="New directory for both runs, work dirs and reports")
    parser.add_argument("--container-profile", choices=["apptainer", "docker"], default="apptainer")
    parser.add_argument("--models", choices=["trees", "all"], default="trees")
    parser.add_argument("--task-cpus", type=int, default=2)
    parser.add_argument("--max-concurrent", type=int, default=2)
    parser.add_argument("--total-memory", default="16 GB")
    parser.add_argument("--task-memory", default="4 GB")
    parser.add_argument("--order", choices=["fixed-first", "nested-first"], default="fixed-first")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    samplesheet = args.samplesheet.resolve()
    output = args.out.resolve()
    if args.task_cpus < 1 or args.max_concurrent < 1:
        parser.error("CPU/concurrency must be positive")
    with samplesheet.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        records = list(reader)
    if not 1 <= len(records) <= 4:
        parser.error("Use 1-4 dataset rows, not the full production samplesheet")
    if not shutil.which("nextflow"):
        parser.error("nextflow is not available on PATH")
    if not shutil.which(args.container_profile):
        parser.error(f"{args.container_profile} is not available on PATH")
    output.mkdir(parents=True, exist_ok=False)
    models = ["Random_Forest", "XGBoost"] if args.models == "trees" else ["Logit", "Random_Forest", "MLP", "XGBoost"]
    manifest = {"status": "running", "dataset_count": len(records), "models": models,
                "samplesheet": str(samplesheet), "samplesheet_sha256": hashlib.sha256(samplesheet.read_bytes()).hexdigest(),
                "hostname": platform.node(), "platform": platform.platform(), "pipeline_root": str(root),
                "executor": "local", "order": args.order, "runs": []}
    for name, command in ["git_head", ["git", "rev-parse", "HEAD"]], ["git_status", ["git", "status", "--short"]], ["nextflow_version", ["nextflow", "-version"]]:
        result = subprocess.run(command, cwd=root, capture_output=True, text=True)
        manifest[name] = result.stdout + result.stderr
    try:
        modes = ["fixed", "nested"] if args.order == "fixed-first" else ["nested", "fixed"]
        for mode in modes:
            run_dir = output / mode
            run_dir.mkdir()
            parameters = {
                "samplesheet": str(samplesheet), "outdir": str(run_dir / "results"),
                "runInnerCV": mode == "nested", "sklearn_classifier_names": models,
                "sklearn_tune_models": models, "pilot_task_cpus": args.task_cpus,
                "pilot_max_training_tasks": args.max_concurrent,
                "pilot_total_cpus": args.task_cpus * args.max_concurrent,
                "pilot_total_memory": args.total_memory, "pilot_task_memory": args.task_memory,
            }
            params_path = run_dir / "params.json"
            save(params_path, parameters)
            command = ["nextflow", "-log", str(run_dir / "nextflow.log"), "run", "main.nf",
                       "-profile", args.container_profile, "-c", "conf/sklearn_timing_local.config",
                       "-params-file", str(params_path), "-work-dir", str(run_dir / "work"),
                       "-with-trace", str(run_dir / "trace.tsv"),
                       "-with-report", str(run_dir / "report.html"),
                       "-with-timeline", str(run_dir / "timeline.html"), "-ansi-log", "false"]
            record = {"mode": mode, "command": command, "parameters": parameters,
                      "expected_sklearn_train_tasks": len(records) * len(models) * 5}
            manifest["runs"].append(record)
            save(output / "pilot_manifest.json", manifest)
            print(f"\nStarting {mode}: {record['expected_sklearn_train_tasks']} SKLEARN_TRAIN tasks", flush=True)
            print(" ".join(command), flush=True)
            started = time.perf_counter()
            result = subprocess.run(command, cwd=root)
            record.update(elapsed_seconds=time.perf_counter() - started, returncode=result.returncode)
            save(output / "pilot_manifest.json", manifest)
            if result.returncode:
                raise RuntimeError(f"Nextflow {mode} failed; inspect {run_dir / 'nextflow.log'}")
        manifest["status"] = "complete"
    except Exception as error:
        manifest.update(status="failed", error=str(error))
        raise
    finally:
        save(output / "pilot_manifest.json", manifest)
    print(f"\nBoth workflows finished. Keep {output}; run scripts/summarize_sklearn_nextflow_pilot.py next.")


if __name__ == "__main__":
    main()
