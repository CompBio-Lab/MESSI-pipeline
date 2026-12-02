"""Local tests for fold-only search, serialization, metadata and compatibility."""
import importlib.util
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin/python_utils"))
from load_classifier_class import load_classifier_class
from sklearn_cv_training import AdaptivePCA, build_pipeline, fit_training_fold, write_json


class TrainingTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(6)
        self.X = pd.DataFrame(rng.normal(size=(40, 18)), index=[f"s{i}" for i in range(40)],
                              columns=[f"v{view}_f{feature}" for view in range(3) for feature in range(6)])
        self.y = np.tile([0, 1], 20)

    def test_legacy_loader_and_revision_override(self):
        _, legacy, old_space = load_classifier_class("Random_Forest")
        _, revision, space = load_classifier_class("Random_Forest", parameter_profile="revision_tree_v1")
        self.assertEqual(legacy["n_estimators"], 10)
        self.assertEqual(legacy["max_depth"], 10)
        self.assertNotIn("n_estimators", old_space)
        self.assertEqual(revision["n_estimators"], 500)
        self.assertIsNone(revision["max_depth"])
        self.assertEqual(set(space), {"n_estimators", "max_depth"})

    def test_fold_only_search_and_roundtrip(self):
        X, y = self.X.iloc[:32], self.y[:32]
        fitted, record, inner, results = fit_training_fold(
            X, y, ["v0", "v1", "v2"], "Random_Forest", run_inner_cv=True,
            parameter_profile="revision_tree_v1", n_iter=2, inner_folds=3, cpus=1)
        self.assertEqual(record["timing"]["fit_count"], 7)
        self.assertEqual(len(results["params"]), 2)
        self.assertEqual({r["sample_id"] for r in inner}, set(X.index))
        self.assertFalse({r["sample_id"] for r in inner} & set(self.X.index[32:]))
        self.assertEqual(len(inner), len(X))
        self.assertEqual(record["parameters"]["random_state"]["treatment"], "fixed")
        self.assertEqual(record["parameters"]["n_estimators"]["treatment"], "tuned")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.pkl"
            joblib.dump(fitted, path)
            reloaded = joblib.load(path)
            np.testing.assert_allclose(fitted.predict_proba(self.X.iloc[32:]), reloaded.predict_proba(self.X.iloc[32:]))
            record.update(dataset="test", outer_fold="fold_1", n_test=8)
            record["timing"].update(load_and_convert_seconds=0.1, model_and_test_write_seconds=0.1)
            write_json(Path(directory) / "test_training_metadata.json", record)
            subprocess.run([sys.executable, str(ROOT / "modules/sklearn/merge_training_metadata/resources/usr/bin/merge_training_metadata.py"),
                            "--input-dir", directory], cwd=directory, check=True, capture_output=True)
            table = pd.read_csv(Path(directory) / "sklearn_training_timings.csv")
            self.assertEqual(int(table.iloc[0].fit_count), 7)

    def test_pca_caps_each_inner_fit_and_is_pickleable(self):
        transformer = clone(AdaptivePCA(50, 42)).fit(np.ones((8, 15)) + np.random.default_rng(1).normal(size=(8, 15)))
        self.assertEqual(transformer.n_components_, 7)
        fitted, record, _, _ = fit_training_fold(
            self.X, self.y, ["v0", "v1", "v2"], "Logit", reduction="pca50",
            run_inner_cv=True, n_iter=2, inner_folds=3)
        for _, block, _ in fitted.named_steps["preprocess"].transformers_:
            self.assertEqual(block.named_steps["pca"].n_components_, 6)
        self.assertEqual(record["timing"]["fit_count"], 7)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pca.pkl"
            joblib.dump(fitted, path)
            np.testing.assert_allclose(joblib.load(path).predict_proba(self.X), fitted.predict_proba(self.X))

    def test_fixed_mode_and_invalid_inner_cv(self):
        fitted, record, inner, results = fit_training_fold(self.X, self.y, ["v0", "v1", "v2"], "Logit")
        self.assertEqual(record["mode"], "fixed")
        self.assertEqual(record["timing"]["fit_count"], 1)
        self.assertEqual(inner, [])
        self.assertIsNone(results)
        with self.assertRaisesRegex(ValueError, "too few"):
            fit_training_fold(self.X.iloc[:4], [0, 0, 1, 1], ["v0", "v1", "v2"], "Logit", run_inner_cv=True)

    def test_small_sample_pca_search_and_mlp_interface(self):
        rng = np.random.default_rng(7)
        small = pd.DataFrame(rng.normal(size=(28, 180)), columns=[f"v{v}_f{f}" for v in range(3) for f in range(60)])
        fitted, _, _, _ = fit_training_fold(small, np.tile([0, 1], 14), ["v0", "v1", "v2"],
                                            "Logit", reduction="pca50", run_inner_cv=True, n_iter=2)
        for _, block, _ in fitted.named_steps["preprocess"].transformers_:
            self.assertEqual(block.named_steps["pca"].n_components_, 27)
        mlp, record, _, _ = fit_training_fold(self.X, self.y, ["v0", "v1", "v2"], "MLP",
                                             run_inner_cv=True, n_iter=1, inner_folds=2)
        self.assertEqual(mlp.predict_proba(self.X).shape, (40, 2))
        self.assertEqual(record["timing"]["fit_count"], 3)

    def test_nextflow_summary_pairs_and_rejects_cached_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = {"status": "complete", "dataset_count": 1, "models": ["Random_Forest"], "runs": []}
            for mode, milliseconds in [("fixed", 1000), ("nested", 3000)]:
                folder = root / mode
                meta_dir = folder / "results/sklearn_training_metadata"
                meta_dir.mkdir(parents=True)
                manifest["runs"].append({"mode": mode, "expected_sklearn_train_tasks": 5, "elapsed_seconds": 10})
                records = []
                for fold in range(1, 6):
                    records.append({"dataset": "synthetic_test", "model_name": "Random_Forest", "reduction": "empty",
                                    "outer_fold": f"fold_{fold}", "mode": mode, "training_samples_sha256": f"train{fold}",
                                    "outer_test_samples_sha256": f"test{fold}", "n_train": 40, "n_test": 10,
                                    "n_input_features": 12, "cpus": 1, "versions": {}, "implementation_sha256": {},
                                    "parameter_profile": "revision_tree_v1", "timing": {"fit_seconds": milliseconds / 1000}})
                write_json(meta_dir / "sklearn_training_metadata.json", {"runs": records})
                with (folder / "trace.tsv").open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=["process", "status", "exit", "attempt", "realtime", "peak_rss"], delimiter="\t")
                    writer.writeheader()
                    for _ in range(5):
                        writer.writerow({"process": "TEST:SKLEARN_TRAIN", "status": "COMPLETED", "exit": 0,
                                         "attempt": 1, "realtime": milliseconds, "peak_rss": 1024})
            write_json(root / "pilot_manifest.json", manifest)
            command = [sys.executable, str(ROOT / "scripts/summarize_sklearn_nextflow_pilot.py"),
                       "--pilot", str(root), "--out", str(root / "summary")]
            subprocess.run(command, check=True, capture_output=True)
            report = json.loads((root / "summary/comparison.json").read_text())
            self.assertEqual(report["task_time_nested_over_fixed"], 3)
            trace = root / "nested/trace.tsv"
            trace.write_text(trace.read_text().replace("COMPLETED", "CACHED", 1))
            rejected = subprocess.run(command[:-1] + [str(root / "summary_rejected")], capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)

    @unittest.skipUnless(importlib.util.find_spec("xgboost"), "xgboost not installed locally")
    def test_xgboost(self):
        fitted, record, _, _ = fit_training_fold(self.X, self.y, ["v0", "v1", "v2"], "XGBoost",
                                                run_inner_cv=True, parameter_profile="revision_tree_v1", n_iter=1)
        self.assertEqual(fitted.predict_proba(self.X).shape, (40, 2))
        self.assertEqual(record["parameters"]["learning_rate"]["value"], 0.1)


if __name__ == "__main__":
    unittest.main()
