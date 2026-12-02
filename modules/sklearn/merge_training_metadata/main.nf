process MERGE_SKLEARN_TRAINING_METADATA {
    label 'sklearn'
    label 'process_single'
    publishDir path: "${params.outdir}/sklearn_training_metadata", mode: 'copy', overwrite: true
    input:
    path(metadata_files)
    output:
    path('sklearn_training_metadata.json'), emit: metadata_json
    path('sklearn_training_timings.csv'), emit: timing_csv
    path('sklearn_training_parameters.csv'), emit: parameters_csv
    script:
    """
    merge_training_metadata.py --input-dir .
    """
}
