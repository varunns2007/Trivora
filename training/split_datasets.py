"""Group-aware dataset splitting by independent incident run (70% train / 15% val / 15% test)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold, StratifiedShuffleSplit


@dataclass
class DatasetSplits:
    train_runs: set[str]
    val_runs: set[str]
    test_runs: set[str]
    metadata: dict[str, Any]


def split_by_incident_run(
    eval_df: pd.DataFrame,
    *,
    random_state: int = 42,
) -> DatasetSplits:
    """Split windows strictly by independent run_id (70% train / 15% val / 15% test),
    stratified by fault_category so every partition covers all fault types with zero run leakage.
    """
    run_meta = (
        eval_df[eval_df["is_anomaly"] == 1][["run_id", "dataset", "fault_category"]]
        .drop_duplicates(subset=["run_id"])
        .sort_values("run_id")
        .reset_index(drop=True)
    )

    strat_key = run_meta["dataset"] + "::" + run_meta["fault_category"]
    run_ids = run_meta["run_id"].to_numpy()

    # First split: 70% train vs 30% temp (val + test)
    sss1 = StratifiedShuffleSplit(n_splits=1, test_size=0.30, random_state=random_state)
    train_idx, temp_idx = next(sss1.split(run_ids, strat_key))

    temp_runs = run_ids[temp_idx]
    temp_strat = strat_key.iloc[temp_idx]

    # Second split: 50% of 30% -> 15% val, 15% test
    sss2 = StratifiedShuffleSplit(n_splits=1, test_size=0.50, random_state=random_state)
    val_rel, test_rel = next(sss2.split(temp_runs, temp_strat))

    train_set = set(run_ids[train_idx].tolist())
    val_set = set(temp_runs[val_rel].tolist())
    test_set = set(temp_runs[test_rel].tolist())

    assert train_set.isdisjoint(val_set)
    assert train_set.isdisjoint(test_set)
    assert val_set.isdisjoint(test_set)

    return DatasetSplits(
        train_runs=train_set,
        val_runs=val_set,
        test_runs=test_set,
        metadata={
            "train_runs": len(train_set),
            "val_runs": len(val_set),
            "test_runs": len(test_set),
            "total_runs": len(run_ids),
            "leakage_verified_disjoint": True,
        },
    )
