
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
import xgboost

from xgboost import XGBClassifier
from sklearn.metrics import (
    accuracy_score, precision_score, recall_score,
    f1_score, roc_auc_score, average_precision_score,
    matthews_corrcoef, brier_score_loss, confusion_matrix
)

BASE = Path(__file__).parent

print("1. Loading train/test split...")
split = joblib.load(BASE / "train_test_split.joblib")

X_test = split["X_test"]
y_test = split["y_test"]
FEATURES = split["FEATURES"]

assert list(X_test.columns) == FEATURES

print("   Split loaded:", X_test.shape)

print("\n2. Loading research models...")

models = {
    "Logistic Regression": joblib.load(
        BASE / "logistic_regression.joblib"
    ),
    "Random Forest": joblib.load(
        BASE / "random_forest.joblib"
    )
}

xgb_model = XGBClassifier()
xgb_model.load_model(str(BASE / "xgboost_model.json"))
models["XGBoost"] = xgb_model

print("   All 3 models loaded.")

print("\n3. Verifying baseline predictions...")

saved_results = pd.read_csv(BASE / "baseline_results.csv")

for name, model in models.items():

    probabilities = model.predict_proba(X_test)[:, 1]
    predictions = (probabilities >= 0.50).astype(int)

    tn, fp, fn, tp = confusion_matrix(
        y_test, predictions
    ).ravel()

    actual = {
        "Accuracy": accuracy_score(y_test, predictions),
        "Precision": precision_score(y_test, predictions, zero_division=0),
        "Recall": recall_score(y_test, predictions, zero_division=0),
        "F1": f1_score(y_test, predictions, zero_division=0),
        "ROC_AUC": roc_auc_score(y_test, probabilities),
        "PR_AUC": average_precision_score(y_test, probabilities),
        "MCC": matthews_corrcoef(y_test, predictions),
        "Brier": brier_score_loss(y_test, probabilities),
        "TN": tn, "FP": fp, "FN": fn, "TP": tp
    }

    expected = saved_results[saved_results["Model"] == name].iloc[0]

    checks = []
    for metric, value in actual.items():
        checks.append(
            np.isclose(value, expected[metric], atol=1e-4)
        )

    print(f"\n{name}")
    print("Baseline metrics match:", all(checks))
    print("Accuracy:", round(actual["Accuracy"], 4))
    print("MCC:", round(actual["MCC"], 4))

    if not all(checks):
        raise AssertionError(f"Metric mismatch: {name}")

print("\n" + "=" * 50)
print("ALL WINDOWS VERIFICATION CHECKS PASSED")
print("XGBoost version:", xgboost.__version__)
print("=" * 50)
