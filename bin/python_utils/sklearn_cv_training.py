"""Sklearn fold-local fitting, optional inner search and audit metadata.

No outer test data is accepted by fit_training_fold. Importable transformers
allow joblib models to be loaded by the existing prediction task.
"""
import hashlib
import importlib.metadata
import json
from pathlib import Path
import time
import warnings

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.compose import ColumnTransformer
from sklearn.decomposition import PCA
from sklearn.model_selection import ParameterSampler, RandomizedSearchCV, StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from load_classifier_class import load_classifier_class


class AdaptivePCA(BaseEstimator, TransformerMixin):
    """Cap PCA components using the samples in THIS fit, including inner folds."""
    def __init__(self, n_components=50, random_state=42):
        self.n_components = n_components
        self.random_state = random_state

    def fit(self, X, y=None):
        count = min(self.n_components, X.shape[1], X.shape[0] - 1)
        if count < 1:
            raise ValueError("PCA requires at least two training rows and one feature")
        self.pca_ = PCA(n_components=count, random_state=self.random_state).fit(X)
        self.n_components_ = count
        return self

    def transform(self, X):
        return self.pca_.transform(X)


def build_pipeline(X, modalities, estimator, reduction, model_seed):
    if reduction == "empty":
        preprocessing = StandardScaler()
    elif reduction == "pca50":
        blocks, assigned = [], []
        for modality in modalities:
            columns = [c for c in X.columns if c.startswith(f"{modality}_")]
            if not columns:
                raise ValueError(f"No columns for modality {modality}")
            assigned.extend(columns)
            blocks.append((modality, Pipeline([
                ("scale", StandardScaler()), ("pca", AdaptivePCA(50, model_seed))]), columns))
        if len(set(assigned)) != len(assigned) or set(assigned) != set(X.columns):
            raise ValueError("Ambiguous modality prefixes or unassigned PCA input columns")
        preprocessing = ColumnTransformer(blocks, remainder="drop")
    else:
        raise ValueError(f"Unknown reduction: {reduction}")
    return Pipeline([("preprocess", preprocessing), ("classifier", estimator)])


def json_default(value):
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(type(value).__name__)


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, default=json_default), encoding="utf-8")


def fit_training_fold(X, y, modalities, model_name, reduction="empty", run_inner_cv=False,
                      parameter_profile="legacy", n_iter=10, inner_folds=3, cpus=1,
                      model_seed=42, search_seed=42, inner_seed=42):
    if cpus < 1 or n_iter < 1 or inner_folds < 2:
        raise ValueError("Positive cpus/n_iter and inner_folds>=2 required")
    y = np.asarray(y).ravel()
    if not isinstance(X, pd.DataFrame) or not X.index.is_unique or not X.columns.is_unique:
        raise ValueError("Training features require a DataFrame with unique sample/feature IDs")
    if len(y) != len(X) or set(np.unique(y)) != {0, 1} or not np.isfinite(X.to_numpy()).all():
        raise ValueError("Invalid features/labels; binary 0/1 and finite training data required")
    classifier, base, space = load_classifier_class(model_name, random_state=model_seed,
                                                    parameter_profile=parameter_profile)
    estimator = classifier(**base)
    if "n_jobs" in estimator.get_params():
        estimator.set_params(n_jobs=cpus)
    pipeline = build_pipeline(X, modalities, estimator, reduction, model_seed)
    search_space = {f"classifier__{k}": v for k, v in space.items()}
    inner_rows, candidates = [], []
    if run_inner_cv:
        if np.bincount(y.astype(int), minlength=2).min() < inner_folds:
            raise ValueError("Outer training fold has too few samples per class for requested inner CV")
        if all(isinstance(v, list) for v in space.values()):
            available = int(np.prod([len(v) for v in space.values()]))
            if n_iter > available:
                raise ValueError(f"n_iter={n_iter} exceeds finite search space {available}")
        splits = list(StratifiedKFold(inner_folds, shuffle=True, random_state=inner_seed).split(X, y))
        for fold, (_, validation) in enumerate(splits, 1):
            for row in validation:
                inner_rows.append({"sample_id": str(X.index[row]), "inner_validation_fold": fold})
        candidates = list(ParameterSampler(search_space, n_iter=n_iter, random_state=search_seed))
        fitted = RandomizedSearchCV(pipeline, search_space, n_iter=n_iter, cv=splits,
                                   scoring="roc_auc", refit=True, random_state=search_seed,
                                   n_jobs=1, error_score="raise", return_train_score=False)
    else:
        fitted = pipeline
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        with threadpool_limits(limits=cpus):
            start = time.perf_counter()
            fitted.fit(X, y)
            fit_seconds = time.perf_counter() - start
    best = fitted.best_estimator_ if run_inner_cv else fitted
    selected = {k[len("classifier__"):]: v for k, v in fitted.best_params_.items()} if run_inner_cv else {}
    actual = best.named_steps["classifier"].get_params(deep=False)
    records = {k: {"value": v, "treatment": "tuned" if k in selected else "fixed"}
               for k, v in actual.items()}
    versions = {}
    for package in ["numpy", "pandas", "scipy", "scikit-learn", "xgboost", "mudata", "threadpoolctl"]:
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            pass
    details = {
        "schema_version": "1.0", "analysis_stage": "performance_training",
        "parameter_profile": parameter_profile, "mode": "nested" if run_inner_cv else "fixed",
        "reduction": reduction, "model_name": model_name,
        "n_train": len(y), "n_input_features": X.shape[1], "cpus": cpus,
        "parameters": records, "selected_parameters": selected,
        "selection": {"strategy": "randomized_search" if run_inner_cv else "fixed",
                      "metric": "roc_auc" if run_inner_cv else None,
                      "inner_folds": inner_folds if run_inner_cv else 0,
                      "n_candidates": len(candidates), "inner_shuffle": True if run_inner_cv else None,
                      "inner_seed": inner_seed, "search_seed": search_seed, "model_seed": model_seed,
                      "best_inner_cv_score": float(fitted.best_score_) if run_inner_cv else None},
        "timing": {"fit_seconds": fit_seconds, "fit_count": len(candidates) * inner_folds + 1},
        "versions": versions,
        "warnings": [{"category": type(w.message).__name__, "message": str(w.message)} for w in recorded],
        "training_samples_sha256": hashlib.sha256(json.dumps([str(x) for x in X.index]).encode()).hexdigest(),
    }
    search_results = None
    if run_inner_cv:
        search_results = {"candidates": candidates, "params": fitted.cv_results_["params"],
                          "mean_test_score": fitted.cv_results_["mean_test_score"],
                          "std_test_score": fitted.cv_results_["std_test_score"],
                          "mean_fit_time": fitted.cv_results_["mean_fit_time"],
                          "mean_score_time": fitted.cv_results_["mean_score_time"]}
    return best, details, inner_rows, search_results
