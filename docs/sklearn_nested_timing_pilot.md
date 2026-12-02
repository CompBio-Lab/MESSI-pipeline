# Nextflow local pilot: fixed vs nested sklearn training

This branch implements a **pilot**, not a decision to change the paper's final evaluation protocol. Run the actual MESSI workflow on 1–4 new simulated datasets, using the normal tar.gz samplesheet, all five outer folds and the existing prediction/metrics path. Two independent local-executor workflows compare updated fixed tree settings against fold-local randomized search. Other methods, single-modality expansion, PCA50 and full-data feature-weight fitting are disabled in this pilot.

The prior standalone Python timing script in the manuscript repository is not the execution plan for this pilot.

## What changed

- `load_classifier_class.py`: an opt-in `parameter_profile="revision_tree_v1"`. The default `legacy` profile and existing full-data feature-selection callers keep their historical parameter definitions.
- `sklearn_cv_training.py`: generic fixed/search fitting for all supported classifier names; scaler/PCA are inside the estimator searched on each inner training fold. PCA caps its component count on each actual fit, including small inner folds. No outer test matrix or labels enter this function.
- `sklearn_train.py` and its Nextflow process: receive `runInnerCV`, model allowlist, search settings and allocated CPUs; write the fitted Pipeline plus per-fold parameter/timing records. Search uses one job, estimator/BLAS threads use `task.cpus`.
- `SKLEARN` subworkflow: stages helper sources as cache inputs and collects metadata in a separate merge process. Existing prediction and classification-metric calculations remain connected.
- `MERGE_SKLEARN_TRAINING_METADATA`: publishes fold-level records, timings and parameters separately from full-data model-selection outputs.
- `conf/sklearn_timing_local.config`: local executor, explicit resource/concurrency limits, only sklearn raw performance, trace/report/timeline.
- Runner and comparison scripts: execute two complete Nextflow runs and verify paired sample partitions and successful task counts before extrapolating.

Global `runInnerCV=false` still means fixed sklearn fitting. When true, only names in `sklearn_tune_models` are searched. `revision_tree_v1` is explicitly selected by the pilot config; the normal pipeline does not silently replace defaults or enable search. The main baseline/feature-weight protocol remains a separate decision.

## Model settings being timed

| Model | Fixed revision candidate | Inner search |
|---|---|---|
| RF | 500 trees, depth=None, max_features=sqrt, min_samples_leaf=1 | n_estimators=[100,300,500]; max_depth=[2,4,6,10,20] |
| XGBoost | 100 rounds, depth=3, learning_rate=0.1, min_child_weight=1, subsample=colsample_bytree=1 | Same tree/depth space; learning rate stays 0.1 |
| Logistic, optional | Existing C=1, L2/liblinear | Existing C~loguniform(1e-4,1e4); solver/penalty fixed |
| MLP, optional | Existing (64,), max_iter=500 | Existing layer choices and alpha~loguniform(1e-5,1e-1) |

Default pilot: two tree models, 10 candidate configurations, 3 inner stratified folds, shuffle=True, search/model/inner seeds42. RF/XGB sample the same 10 of 15 candidates. Best configurations may differ across models/folds. No early stopping, no GPU switch, no automatic library upgrade. XGBoost's installed-version tree-method default is retained and recorded.

Each fixed training task fits once. Each nested task fits 10×3+1=31 times, including refit on the full outer training set. With 3 datasets and 2 models, each workflow has **30 SKLEARN_TRAIN tasks**, not 930 Nextflow jobs; the nested workflow has 930 internal estimator fits. Four models give 60 training tasks per workflow. Resources and full workflow elapsed time, not only estimator time, are measured.

## Run on the machine with Nextflow

Use an allocated compute node or workstation; local executor runs child processes on that machine, not as individual Slurm jobs. For eventual Slurm deployment, use the normal cluster executor profile after selecting the final protocol. This local pilot does not measure Slurm queue delays, job arrays or cluster contention.

Use the same container images/library versions planned for production. Default sklearn image is the repository's `tonyliang19/eipy:latest`; record the actual local SIF/image digest externally because a mutable tag alone is not a reproducible version. The workflow also runs the existing input-preparation containers. Image downloads can inflate the first workflow's elapsed time; record this or pre-cache the same images before both timed runs.

1. Synchronize this branch in your MESSI-pipeline checkout. If the server checkout has newer local fixes, preserve them: cherry-pick this commit on your current branch instead of resetting to the old baseline. This change does not touch RGCCA.
2. Prepare a normal server samplesheet with **1–4 new inputs**. Suggested initial three cases: S0/dt1/rho0.5/rep01, S0/dt3/rho0.5/rep01, S1/dt3/rho0.5/rep01. Use actual IDs/paths from the new manifest. No need to manually extract tar.gz or provide fold files.
3. From the pipeline repository run:

```bash
python3 scripts/run_sklearn_timing_pilot.py \
  --samplesheet /ABS/PATH/samplesheet.pilot.csv \
  --out /ABS/PATH/pilot_trees_local \
  --container-profile apptainer \
  --models trees \
  --task-cpus 2 --max-concurrent 2 \
  --total-memory '16 GB' --task-memory '4 GB'
```

For Docker, change `--container-profile docker`. The launcher deliberately uses only the container profile plus the pilot config. **Do not add `simulated_data`, `sockeye`, `standard` or other executor profiles to these commands**: the simulated-data profile sets Slurm, job arrays and single-modality expansion. The dedicated pilot config supplies the simulation-relevant settings and disables those expansions.

The runner requires a new output directory, creates separate fixed/nested work and results directories, and does not use `-resume`. It runs both complete workflows sequentially; tasks within each workflow run concurrently. Allocated total CPU budget is `task-cpus × max-concurrent`, with auxiliary tasks sharing that budget. Memory and `maxForks` also constrain actual concurrency. Peak RSS is measured; these defaults are starting allocations, not guaranteed sufficient for every real dataset.

To time all four sklearn models, use `--models all` and a new output directory. This enables search for all four in the nested run only, without automatically changing the final study scope. `--order nested-first` can reverse the order for a repeat if startup/cache effects are material.

The underlying commands are ordinary Nextflow runs, e.g.:

```bash
nextflow run main.nf -profile apptainer \
  -c conf/sklearn_timing_local.config \
  -params-file /ABS/PATH/pilot_trees_local/nested/params.json \
  -work-dir /ABS/PATH/NEW_WORK_DIR \
  -with-trace /ABS/PATH/NEW_TRACE.tsv \
  -with-report /ABS/PATH/NEW_REPORT.html \
  -with-timeline /ABS/PATH/NEW_TIMELINE.html
```

Prefer the runner for the first comparison because it records resources, command lines, workflow duration, return status and expected task counts together. If a run fails, inspect its log, fix the cause, then use a new pilot output directory. Do not mix cached/retried/partial training tasks into the baseline timing comparison.

## Compare and return results

```bash
python3 scripts/summarize_sklearn_nextflow_pilot.py \
  --pilot /ABS/PATH/pilot_trees_local \
  --datasets 144 \
  --out /ABS/PATH/pilot_trees_comparison
```

Bring back:
- `pilot_manifest.json`;
- both workflows' `trace.tsv`, `report.html`, `timeline.html`, `nextflow.log`, `params.json`;
- both `results/sklearn_training_metadata/` directories;
- both `results/sklearn_training_tasks/` directories (per-task JSONs);
- the comparison directory, plus container identity and server allocation information.

Keep work directories on the server until reviewed; they contain inner split CSVs and task logs. They need not all be downloaded. This pilot produces ordinary prediction/metrics outputs, but it is a runtime/implementation study: do not select the final protocol based on which comparison gives favorable rankings.

Three different time quantities are reported:
1. Python fit time: fixed fit or search+refit, excluding loading/export.
2. Nextflow training `realtime`: task-script wall time, including Python startup/loading/export but normally excluding container setup/staging.
3. Whole workflow elapsed time: includes scheduling/dependencies, preparation, prediction, merging and startup overhead.

Raw trace durations are milliseconds and memory is bytes, per [Nextflow trace documentation](https://docs.seqera.io/nextflow/reference/config/trace). Local executor resource configuration follows the [executor settings](https://docs.seqera.io/nextflow/reference/config/executor). Extrapolated cumulative task-hours for 144 inputs are **not CPU core-hours or promised Slurm completion time**. Feature-weight fitting, other methods, PCA50 and differently sized real cohorts need separate budgets. Few simulated cases may not represent all signal/noise settings.

## Validation status

The local development machine has no usable Nextflow installation for this task; the user will execute Nextflow on another machine. Python tests cover legacy defaults, opt-in revision settings, RF/Logistic inner search, small-sample PCA50 inside CV, MLP interface, joblib round-trip, parameter inheritance, fold isolation and metadata merging. XGBoost integration is skipped when that package is absent. Actual Nextflow config/process/channel execution, real h5mu I/O and the production container still require this server pilot. No Slurm/local Nextflow runtime measurements have been claimed.

```bash
python3 tests/test_sklearn_cv_training.py
```
