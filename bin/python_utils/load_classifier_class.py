# This script is imported for sklearn classifiers usage


import scipy.stats as stats
import importlib

print("This date should be shown as : 2026")


def load_classifier_class(model_name, random_state=42, probability=True):
    # Define models with their respective classes, default parameters, and distributions
    # Adopted from https://scikit-learn.org/stable/auto_examples/classification/plot_classifier_comparison.html
    # NOTE: keep to use SVC rather than LinearSVC class since the latter do not have predict_prob
    # https://stackoverflow.com/questions/33843981/under-what-parameters-are-svc-and-linearsvc-in-scikit-learn-equivalent

    # Common params
    # Logistic Regression
    C                   = stats.loguniform(1e-4, 1e4)

    # Ranadom Forest and XGBoost
    base_n_estimators        = 500 # Number of trees of RF and XGBoost
    min_samples_leaf_dist    = stats.randint(1,6)
    learning_rate_dist       = stats.uniform(0.01, 0.3)
    max_features_choices     = ["sqrt", "log2", 0.5]
    xgboost_depth_dist       = stats.randint(2, 7)
    n_jobs                   = 4

    # ---------------------------------------------------------------
    # Dict to store relevant information of sklearn classifiers

    # For logistic regression, it has built-in predict proba and coef
    logit_dict = {
            "class_path": "sklearn.linear_model.LogisticRegression",
            "default_params": {"C": 1.0, "penalty": "l2", "solver": "liblinear"},
            "params_dist": {"C": C, "penalty": ["l2"], "solver": ["liblinear"]}
        }
    # Use SVC with kernel linear and not LinearSVC, since the latter do not have predict_proba
    linear_svm_dict ={
            "class_path": "sklearn.svm.SVC",
            "default_params": {"C": 1.0, "kernel": "linear", "random_state": random_state, "probability": probability},
            "params_dist": {"C": C, "kernel": ["linear"] }
    }
    # Random Forest classifier, should in general work better than single decision tree
    random_forest_dict = {
            "class_path": "sklearn.ensemble.RandomForestClassifier",
            "default_params": {
                "n_estimators": base_n_estimators,
                "max_features": "sqrt",
                "max_depth": None, # Full depth tree, sklearn default
                "random_state": random_state,
                "n_jobs": n_jobs # Limit this, otherwise use all mem in big servers
            },
            "params_dist": {
                "max_features": max_features_choices, # Search through list of max num of features
                "min_samples_leaf": min_samples_leaf_dist
            }
    }

    # MLPClassifier is a neural network classifier
    mlp_dict = {
            "class_path": "sklearn.neural_network.MLPClassifier",
            "default_params": {
                "hidden_layer_sizes": (64,), "max_iter": 500,
                "random_state": random_state
            },
            "params_dist": {
                "hidden_layer_sizes": [(32,), (64,), (128,), (64, 32)],
                "alpha": stats.loguniform(1e-5, 1e-1)
            }
    }

    # Real xgboost
    xgboost_dict = {
            "class_path": "xgboost.XGBClassifier",
            "default_params": {
                "random_state": random_state ,
                "n_estimators": base_n_estimators,
		"learning_rate": 0.1, # pkg default is 0.3
                "max_depth": 3,
                "n_jobs": n_jobs,
                "objective": "binary:logistic"},
            "params_dist": {
                "learning_rate": learning_rate_dist, # This tunes through grids of lr defined above
                "max_depth": xgboost_depth_dist
            }
    }

    # ========================
    # Lastly merge all together into a single dictionary
    model_info = {
        "Logit": logit_dict,
        "Linear_SVM": linear_svm_dict,
        # RandomForest should in general work better than single decision tree
        "Random_Forest": random_forest_dict,
        # MLPClassifier is a neural network classifier
        "MLP": mlp_dict,
        # XGBoost goes here
        "XGBoost": xgboost_dict
    }

    # Check if valid name of model was input
    if model_name not in model_info:
        valid_models = list(model_info.keys())
        print(f"Valid models are: {valid_models}")
        raise ValueError(f"Model '{model_name}' not valid, check spelling")

    # Retrieve model info
    model = model_info[model_name]
    class_path = model["class_path"]
    default_params = model["default_params"]
    params_dist = model["params_dist"]

    # Import and return the classifier class
    module_path, class_name = class_path.rsplit(".", 1)
    classifier_class = getattr(importlib.import_module(module_path), class_name)
    print(f"class name is: {class_name}")
    return classifier_class, default_params, params_dist
