#!/usr/bin/env Rscript

doc <- "This script is for running one single cv on full portion of data
to select relevant features out from caret_multimodal for downstream comparisons with
other methods selected features.

Usage:
  caret_multimodal_select_feature.R [options]

Options:
  --data_path=DATA_PATH     Path to read the full data in
  --dataset_name=DNAME      Dataset name used as identification
  --output_ext=EXT          Extension of output table to save [default: csv]
  --nfolds=NFOLDS           Number of folds to perform CV to perform feature selection [default: 5]
  --criteria_order=CRT      Variable to sort feature coeffcients, one of standardized_coef or coef [default: coef]
"
# Parse cli docs
opt <- docopt::docopt(doc)

# Load libraries
library(here)
library(MultiAssayExperiment)
library(tidyr)
library(dplyr)
library(magrittr)
library(tibble)
library(caret)
library(jsonlite)

bin_dir <- Sys.getenv("PATH") |> 
  strsplit(":") |>
  unlist() |>
  tail(1)

# Determine if running on cluster deploy mode or local mode
is_scratch <- stringr::str_detect(bin_dir, pattern = "scratch")
if (is_scratch) {
  pipeline_dir <- gsub("/bin", "", bin_dir)
} else {
  pipeline_dir <- ""
}


# Source custom functions
source(here(pipeline_dir, "bin/rhelpers.R")) # This is included in nextflow bin path
# Loading generic utils from directories
load_utils(here(pipeline_dir, "bin/logging"))
load_utils(here(pipeline_dir, "bin/misc_utils"))
load_utils(here(pipeline_dir, "bin/plotting"))

# Stacking helpers (ported from caret_multimodal_train.R) ====================

# Save the objects needed to reproduce/debug a caret_stack failure.
# Returns the normalized path of the debug file.
.save_stack_debug <- function(base_models, target, tuneGrid, trControl,
                              error_msg, label) {
  debug_file <- paste0(label, "-caret_stack_debug.rds")
  saveRDS(
    list(
      base_models = base_models,
      target = target,
      tuneGrid = tuneGrid,
      trControl = trControl,
      rng_state = .Random.seed,
      error = error_msg
    ),
    file = debug_file
  )
  normalizePath(debug_file, mustWork = FALSE)
}

# glmnet refuses exactly zero-variance predictors (C++ error 7777), which is
# what happens when the base models carry no signal: caret selects a
# degenerate intercept-only lambda, the OOF predictions become constant, and
# the stack glmnet crashes -> caret stops with "Stopping".
#
# caret_stack() recomputes its OOF features from the base models' stored
# `pred` data frames, so we nudge constant class-probability columns there by
# a tiny deterministic offset (+/- epsilon, no RNG involved). Only the
# probability columns are touched -- never alpha/lambda, which caret uses as
# join keys when extracting the best-tune predictions.
#
# Returns list(base_models, nudged_columns).
.nudge_constant_oof <- function(base_models, epsilon = 1e-6) {
  nudged_cols <- character(0)
  for (i in seq_along(base_models)) {
    m <- base_models[[i]]
    p <- m$pred
    prob_cols <- intersect(m$levels, names(p))
    const_cols <- prob_cols[vapply(
      prob_cols,
      function(cl) length(unique(p[[cl]])) == 1,
      logical(1)
    )]
    if (length(const_cols)) {
      nudge <- rep(c(-1, 1), length.out = nrow(p)) * epsilon
      for (cl in const_cols) {
        p[[cl]] <- p[[cl]] + nudge
      }
      base_models[[i]]$pred <- p
      nudged_cols <- c(nudged_cols, paste0(names(base_models)[i], ".", const_cols))
    }
  }
  list(base_models = base_models, nudged_columns = nudged_cols)
}

# Fit the stacked model with a safety net for no-signal data:
# 1st attempt: plain caret_stack (the normal path, unchanged).
# On error:    save debug objects, nudge constant OOF columns, retry
#              caret_stack itself, and tag the result with a
#              `stack_fallback` attribute so downstream code can
#              identify the retried model.
# If the retry also fails, stop with a message pointing to the debug file.
.stack_with_fallback <- function(base_models, tuneGrid, trControl, target, label) {
  stack_model <- tryCatch(
    {
      caretMultimodal::caret_stack(
        caret_list = base_models,
        method = "glmnet",
        tuneGrid = tuneGrid,
        trControl = trControl
      )
    },
    error = function(e) {
      debug_file <- .save_stack_debug(
        base_models = base_models,
        target = target,
        tuneGrid = tuneGrid,
        trControl = trControl,
        error_msg = conditionMessage(e),
        label = label
      )

      nudged <- .nudge_constant_oof(base_models)

      retried <- tryCatch(
        {
          caretMultimodal::caret_stack(
            caret_list = nudged$base_models,
            method = "glmnet",
            tuneGrid = tuneGrid,
            trControl = trControl
          )
        },
        error = function(e2) {
          stop(
            "Stacking failed again after nudging constant OOF predictions: ",
            conditionMessage(e2),
            "\nDebug objects saved to: ", debug_file,
            call. = FALSE
          )
        }
      )

      attr(retried, "stack_fallback") <- list(
        reason = conditionMessage(e),
        nudged_columns = nudged$nudged_columns,
        debug_file = debug_file
      )

      warning(
        "\nStacking failed: ", conditionMessage(e),
        "\nRetried caret_stack on nudged (near-constant) OOF predictions.",
        "\nDebug objects saved to: ", debug_file
      )

      retried
    }
  )
  stack_model
}

# Helper functions to run cv, fit final model, and extract features
run_caret_multimodal_cv <- function(X, Y, nfolds=5, label="data") {
  # NOTE: this is not the same as the normal train process, as it has different parameters here
  # Caret relies on tuneGrid and trainControl for hyperparameter tuning
  message("Running without inner cross-validation, using default hyperparameters")
  # Default with no inner cv, simple train-test 
  trControl <- caret::trainControl(
    method = "cv",
    number = nfolds,
    classProbs = TRUE,
    summaryFunction = caret::twoClassSummary,
    savePredictions = "final"
  )
  # Default hyperparameters
  #alpha_vals <- c(0.7, 0.775, 0.850, 0.925, 1)
  #   lambda_vals <- seq(0.001, 0.1, by = 0.01)
  alpha_vals <- c(0) # Ridge regression only, no Lasso or elastic-net, since we have many features and want to keep them all
  lambda_vals <- 10^seq(-4, 3, length = 20) # Use log space lambda values
  tuneGrid <- expand.grid(alpha = alpha_vals, lambda = lambda_vals)
  # =========================================================
  # First fit individual models for each modality
  message("Fitting base models for each modality...")
  base_models <- caretMultimodal::caret_list(
    target = Y,
    data_list = X,
    method = "glmnet",
    tuneGrid = tuneGrid,
    trControl = trControl
  )
  # Then fit the ensemble model (with a retry safety net for no-signal data)
  message("Fitting stacked model...")
  stack_model <- .stack_with_fallback(
    base_models = base_models,
    tuneGrid = tuneGrid,
    trControl = trControl,
    target = Y,
    label = label
  )
  # Return the stacked model
  return(stack_model)
}

get_seed <- function(dataset_name) {
  d_int <- utf8ToInt(dataset_name) # Convert dataset name to integer
  seed  <- sum(d_int)
  message("\nSeed used:  ", seed)
  return(seed)
}

# Main entrance of the script
main <- function(mae_path, dataset_name, nfolds, criteria_order="coef") {
  seed <- get_seed(dataset_name) # Set seed based on dataset name for reproducibility
  set.seed(seed)
  # ---------------------------------------------------------------------------
  # PARAMS
  # ---------------------------------------------------------------------------
  method <- "caret_multimodal"
  # ---------------------------------------------------------------------------
  # IMPLEMENTATION
  # ---------------------------------------------------------------------------
  # Log the params used
  args_used <- c(as.list(environment()))
  logging_params(args_used)
  # Load the mae and extract to X and y comp, this would transpose it to n x P_i
  data_list <- loadHDF5MultiAssayExperiment(mae_path) |> extract_Xy(verbose_target=TRUE)
  # Split them to X and Y (and factor this)
  X <- data_list$X
  Y <- as.factor(data_list$Y)
  # Get the first 10 rownames and colnames, and print it to file as sanity check
  logging_head_names(X=X, n = 10)
  # TODO: Run a cv on X and Y to get hyperparameters
  # Then fit the model
  cv_model <- run_caret_multimodal_cv(X, Y, nfolds = nfolds, label = dataset_name)
  # Get tuned summary
  tuning_summary <- as.data.frame(summary(cv_model))
  # TODO: Extract the features out from your final model and wrangle to df for downstream usage
  feature_weights <- caretMultimodal:::compute_feature_contributions.caret_stack(cv_model, n_features = Inf)
  feats_df <- feature_weights %>%
              dplyr::rename(
                "view" = "Model",
                "coef" = "Relative Contribution"
              ) %>%
              dplyr::rename_with(tolower) %>%
              as_tibble() %>%
              # Add more metadata
              mutate(method = method,
                    dataset_name = dataset_name
              ) %>%
              group_by(view) %>%
              # Sort by descending order of some weights
              arrange(desc(abs( !!sym( criteria_order ) ))) %>%
              # These are the required columns for downstream process
              dplyr::select(feature, view, coef, method, dataset_name)

  # write it to disk
  comb_name <- paste(method, dataset_name, sep = "-")
  output_format <- "csv"
  feats_file <- paste0(comb_name , "_", "features_selected", ".", output_format)
  write.csv(x=feats_df, file=feats_file, row.names=FALSE)
  # And the hyperparams section as well
  tuning_summary <- as.data.frame(summary(cv_model))

  lambda_grid <- sort(unique(10^seq(-4, 3, length = 20)))

  hyperparameter_record <- list(
    run_id = paste(method, dataset_name, sep = "-"),
    dataset = dataset_name,
    method = method,
    analysis_stage = "model_selection",

    selection = list(
      strategy = "cross_validated_late_fusion_stacking",
      folds = nfolds,

      selected_model_summary = tuning_summary
    ),

    parameters = list(
      base_learner = list(
        value = "glmnet",
        treatment = "fixed"
      ),
      stack_learner = list(
        value = "glmnet",
        treatment = "fixed"
      ),
      alpha = list(
        value = 0,
        treatment = "fixed"
      ),
      lambda = list(
        value = list(
          candidate_values = lambda_grid,
          selected_models = tuning_summary
        ),
        treatment = "tuned"
      ),
      seed = list(
        value = seed,
        treatment = "data-derived"
      )
    )
  )

  hyperparameter_file <- paste0(
    method, "-", dataset_name,
    "_selected_hyperparameters.json"
  )

  jsonlite::write_json(
    hyperparameter_record,
    path = hyperparameter_file,
    pretty = TRUE,
    auto_unbox = TRUE,
    dataframe = "rows",
    na = "null"
  )

  return(feats_df)
}



# Then call the function above
main(
  mae_path=opt$data_path, 
  dataset_name=opt$dataset_name,
  nfolds=as.numeric(opt$nfolds),
  criteria_order=opt$criteria_order
)