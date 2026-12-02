include { getPublishPath } from "${modulesDir}/functions"

process SKLEARN_TRAIN {
    tag "${dataset_name}-${fold_path.name}-${model_name}-${reduction}"
    label 'sklearn'
    label 'process_medium'
    publishDir path: "${params.outdir}/${getPublishPath(task.process)}/${dataset_name}/${fold_path.name}", mode: 'copy', overwrite: true

    input:
    tuple val(dataset_name), path(data_path), path(fold_path)
    each(reduction)
    each(model_name)
    val(training_options)
    path(training_helpers)

    output:
    tuple val(dataset_name), val(fold_path.name), val("${model_name}-${reduction}"), path('*.pkl'), emit: model
    tuple val(dataset_name), val(fold_path.name), val("${model_name}-${reduction}"), path('*_test_data.h5mu'), emit: test_data
    tuple val(dataset_name), val(fold_path.name), val("${model_name}-${reduction}"), path('*.log'), emit: log
    path('*_training_metadata.json'), emit: training_metadata
    path('*_search_results.json'), optional: true, emit: search_results
    path('*_inner_splits.csv'), optional: true, emit: inner_splits

    script:
    if (!(training_options.tune_models instanceof Collection))
        error 'sklearn_tune_models must be a list (use a config or params JSON)'
    def tuning = training_options.run_inner_cv && training_options.tune_models.contains(model_name)
    def tuningFlag = tuning ? '--run_inner_cv' : ''
    def data_label = "${dataset_name}-${fold_path.name}"
    """
    export PYTHONPATH="\$PWD:\${PYTHONPATH:-}"
    export OMP_NUM_THREADS=${task.cpus}
    export OPENBLAS_NUM_THREADS=${task.cpus}
    export MKL_NUM_THREADS=${task.cpus}
    sklearn_train.py \\
      --fold_path="${fold_path}" --label="${data_label}" --dataset_name="${dataset_name}" \\
      --model_name="${model_name}" --reduction="${reduction}" \\
      --parameter_profile="${training_options.parameter_profile}" ${tuningFlag} \\
      --n_iter=${training_options.n_iter} --inner_folds=${training_options.inner_folds} \\
      --model_seed=${training_options.model_seed} --search_seed=${training_options.search_seed} \\
      --inner_seed=${training_options.inner_seed} --cpus=${task.cpus} \\
      > "${data_label}-${model_name}-${reduction}-train.log" 2>&1
    """
}
