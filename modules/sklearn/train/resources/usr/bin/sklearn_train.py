#!/usr/bin/env python
"""Fit a fixed or inner-CV sklearn model using ONLY the outer training fold."""
import argparse
import hashlib
from pathlib import Path
import time

import joblib
import pandas as pd

from combine_mdata2df import combine_mdata2df
from load_tr_te import load_tr_te
from sklearn_cv_training import fit_training_fold, write_json


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fold_path", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--dataset_name", required=True)
    parser.add_argument("--model_name", required=True)
    parser.add_argument("--reduction", default="empty", choices=["empty", "pca50"])
    parser.add_argument("--parameter_profile", default="legacy", choices=["legacy", "revision_tree_v1"])
    parser.add_argument("--run_inner_cv", action="store_true")
    parser.add_argument("--n_iter", type=int, default=10)
    parser.add_argument("--inner_folds", type=int, default=3)
    parser.add_argument("--cpus", type=int, default=1)
    parser.add_argument("--model_seed", type=int, default=42)
    parser.add_argument("--search_seed", type=int, default=42)
    parser.add_argument("--inner_seed", type=int, default=42)
    return parser.parse_args()


def main():
    args = parse_args()
    start = time.perf_counter()
    train_data, test_data = load_tr_te(args.fold_path)
    X, y, modalities = combine_mdata2df(train_data)
    train_ids = set(str(x) for x in X.index)
    test_ids = set(str(x) for x in test_data.mod[next(iter(test_data.mod))].obs_names)
    if train_ids.intersection(test_ids):
        raise ValueError("Outer train/test sample IDs overlap")
    for name, view in train_data.mod.items():
        if list(view.obs_names) != list(X.index):
            raise ValueError(f"Training modality sample order differs: {name}")
        expected = train_data.mod[modalities[0]].obs["response"].to_numpy()
        if not (view.obs["response"].to_numpy() == expected).all():
            raise ValueError(f"Training modality labels differ: {name}")
    load_seconds = time.perf_counter() - start
    best, details, inner_rows, search_results = fit_training_fold(
        X, y["response"], modalities, args.model_name,
        reduction=args.reduction, run_inner_cv=args.run_inner_cv,
        parameter_profile=args.parameter_profile, n_iter=args.n_iter,
        inner_folds=args.inner_folds, cpus=args.cpus,
        model_seed=args.model_seed, search_seed=args.search_seed, inner_seed=args.inner_seed)
    model_label = args.model_name.lower().replace(" ", "_")
    prefix = f"{args.label}-{model_label}-{args.reduction}"
    io_start = time.perf_counter()
    joblib.dump(best, f"{prefix}_model.pkl")
    test_data.write(f"{prefix}_test_data.h5mu")
    details.update(dataset=args.dataset_name, outer_fold=Path(args.fold_path).name,
                   method=f"sklearn-{args.model_name}-{args.reduction}", n_test=len(test_ids))
    details["timing"].update(load_and_convert_seconds=load_seconds,
                             model_and_test_write_seconds=time.perf_counter() - io_start)
    details["outer_test_samples_sha256"] = hashlib.sha256("\n".join(sorted(test_ids)).encode()).hexdigest()
    import load_classifier_class
    import sklearn_cv_training
    details["implementation_sha256"] = {
        Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
        for path in [__file__, load_classifier_class.__file__, sklearn_cv_training.__file__]}
    if inner_rows:
        pd.DataFrame(inner_rows).to_csv(f"{prefix}_inner_splits.csv", index=False)
        write_json(f"{prefix}_search_results.json", search_results)
    write_json(f"{prefix}_training_metadata.json", details)
    print(f"Mode={details['mode']}; profile={args.parameter_profile}; fit_seconds={details['timing']['fit_seconds']:.3f}; fit_count={details['timing']['fit_count']}")
    print("Selected parameters:", details["selected_parameters"])
    print("Warnings:", details["warnings"])


if __name__ == "__main__":
    main()
