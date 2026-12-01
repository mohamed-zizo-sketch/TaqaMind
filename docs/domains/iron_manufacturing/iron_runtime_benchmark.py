"""Reproducible stage-level runtime & memory benchmark for Iron Manufacturing.

Original Checkpoint B benchmark source (preserved cleanly for Checkpoint C auditability).
"""

from __future__ import annotations

import csv
import ctypes
import os
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from uuid import uuid4

from taqamind.domains.iron_manufacturing import (
    IronManufacturingPipeline,
    make_synthetic_confirmation,
)
from taqamind.domains.iron_manufacturing.common.synthetic import generate_synthetic_dataset


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def get_process_rss_mb() -> float:
    counters = _PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
        ctypes.c_ulong,
    ]
    psapi.GetProcessMemoryInfo.restype = ctypes.c_bool
    handle = kernel32.GetCurrentProcess()
    ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
    if not ok:
        return -1.0
    return counters.WorkingSetSize / (1024.0 * 1024.0)


def run_benchmark(baseline_label: str, out_csv: Path, append: bool) -> None:
    import taqamind

    imported_path = str(taqamind.__file__)
    conf = make_synthetic_confirmation()
    bm_tmp_root = Path("D:/tm_bm_r12")
    bm_tmp_root.mkdir(exist_ok=True)

    io_stats = {"fsync_count": 0, "fsync_ms": 0.0, "replace_count": 0, "replace_ms": 0.0}
    orig_fsync = os.fsync
    orig_replace = os.replace

    def timed_fsync(fd: int) -> None:
        t0 = time.perf_counter()
        try:
            orig_fsync(fd)
        finally:
            io_stats["fsync_count"] += 1
            io_stats["fsync_ms"] += (time.perf_counter() - t0) * 1000.0

    def timed_replace(src: object, dst: object) -> None:
        t0 = time.perf_counter()
        try:
            orig_replace(src, dst)  # type: ignore[arg-type]
        finally:
            io_stats["replace_count"] += 1
            io_stats["replace_ms"] += (time.perf_counter() - t0) * 1000.0

    os.fsync = timed_fsync  # type: ignore[assignment]
    os.replace = timed_replace  # type: ignore[assignment]

    def reset_io() -> None:
        io_stats["fsync_count"] = 0
        io_stats["fsync_ms"] = 0.0
        io_stats["replace_count"] = 0
        io_stats["replace_ms"] = 0.0

    rows: list[dict[str, object]] = []
    try:
        for proc in ("eaf_meltshop", "rebar_hot_rolling", "scrap_yard_reception"):
            with tempfile.TemporaryDirectory(prefix="r12_", dir=str(bm_tmp_root)) as td:
                root = Path(td)
                tr_csv = root / f"{proc}_tr.csv"
                pr_csv = root / f"{proc}_pr.csv"
                generate_synthetic_dataset(proc, n_rows=120, seed=42, include_target=True).to_csv(
                    tr_csv, index=False
                )
                generate_synthetic_dataset(
                    proc,
                    n_rows=30,
                    seed=99,
                    include_target=False,
                    start_index=501,
                    start_date="2026-04-01T06:00:00",
                ).to_csv(pr_csv, index=False)

                pipe = IronManufacturingPipeline(storage_root=root / "s")
                fid = uuid4()
                stage_ms: dict[str, float] = {}

                def wrap(obj: object, attr: str, key: str, _s: dict[str, float] = stage_ms) -> None:
                    orig = getattr(obj, attr)

                    def wrapped(*args: object, **kwargs: object) -> object:
                        t0 = time.perf_counter()
                        try:
                            return orig(*args, **kwargs)
                        finally:
                            _s[key] = _s.get(key, 0.0) + ((time.perf_counter() - t0) * 1000.0)

                    setattr(obj, attr, wrapped)

                wrap(pipe.ingestion, "ingest", "ingestion")
                wrap(pipe.column_mapper, "propose_mapping", "mapping")
                wrap(pipe.column_mapper, "apply_mapping", "mapping")
                wrap(pipe.semantic_validator, "validate", "semantic_validation")
                wrap(pipe.data_cleaner, "clean", "cleaning")
                wrap(pipe.feature_engineer, "engineer", "feature_engineering")
                wrap(pipe.readiness_checker, "assess", "readiness")
                wrap(pipe.splitter, "split", "splitting")
                wrap(pipe.leakage_validator, "validate", "leakage_validation")
                wrap(pipe.model_trainer, "train", "automl_train")
                wrap(pipe.prediction_engine, "predict", "prediction_engine")
                if pipe.core.membership_builder is not None:
                    wrap(pipe.core.membership_builder, "build_and_register", "lineage_membership")

                import taqamind.domains.iron_manufacturing.services.prediction_service as ps_mod
                import taqamind.domains.iron_manufacturing.services.training_service as ts_mod

                orig_ts_lin = ts_mod.register_dataset_lineage
                orig_ps_lin = ps_mod.register_dataset_lineage

                def wrapped_ts_lin(
                    *args: object,
                    _orig: object = orig_ts_lin,
                    _s: dict[str, float] = stage_ms,
                    **kwargs: object,
                ) -> object:
                    t0 = time.perf_counter()
                    try:
                        return _orig(*args, **kwargs)  # type: ignore[operator]
                    finally:
                        _s["lineage_membership"] = _s.get("lineage_membership", 0.0) + (
                            (time.perf_counter() - t0) * 1000.0
                        )

                def wrapped_ps_lin(
                    *args: object,
                    _orig: object = orig_ps_lin,
                    _s: dict[str, float] = stage_ms,
                    **kwargs: object,
                ) -> object:
                    t0 = time.perf_counter()
                    try:
                        return _orig(*args, **kwargs)  # type: ignore[operator]
                    finally:
                        _s["pred_lineage"] = _s.get("pred_lineage", 0.0) + (
                            (time.perf_counter() - t0) * 1000.0
                        )

                ts_mod.register_dataset_lineage = wrapped_ts_lin  # type: ignore[assignment]
                ps_mod.register_dataset_lineage = wrapped_ps_lin  # type: ignore[assignment]

                stage_ms.clear()
                reset_io()
                rss_before = get_process_rss_mb()
                tracemalloc.start()
                t0 = time.perf_counter()
                tr = pipe.train_initial(
                    factory_id=fid, process_id=proc, csv_path=tr_csv, confirmation=conf
                )
                train_e2e_ms = (time.perf_counter() - t0) * 1000.0
                _, train_tm_peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                rss_after_train = get_process_rss_mb()
                train_stages = dict(stage_ms)
                train_io = dict(io_stats)

                stage_ms.clear()
                reset_io()
                tracemalloc.start()
                t0 = time.perf_counter()
                pr = pipe.predict(
                    factory_id=fid, process_id=proc, csv_path=pr_csv, confirmation=conf
                )
                pred_e2e_ms = (time.perf_counter() - t0) * 1000.0
                _, pred_tm_peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                rss_after_pred = get_process_rss_mb()
                pred_stages = dict(stage_ms)
                pred_io = dict(io_stats)

                ts_mod.register_dataset_lineage = orig_ts_lin
                ps_mod.register_dataset_lineage = orig_ps_lin

                rows.append(
                    {
                        "baseline": baseline_label,
                        "imported_package": imported_path,
                        "process": proc,
                        "n_train": 120,
                        "n_pred": 30,
                        "train_status": tr.status,
                        "pred_status": pr.status,
                        "selected_family": (
                            tr.active_model_entry.version.candidate.family.value
                            if tr.active_model_entry
                            else ""
                        ),
                        "active_bundle_bytes": (
                            tr.active_model_entry.version.artifact.size_bytes
                            if tr.active_model_entry
                            else 0
                        ),
                        "train_e2e_ms": round(train_e2e_ms, 2),
                        "train_ingest_ms": round(train_stages.get("ingestion", 0.0), 2),
                        "train_map_ms": round(train_stages.get("mapping", 0.0), 2),
                        "train_validate_ms": round(train_stages.get("semantic_validation", 0.0), 2),
                        "train_clean_ms": round(train_stages.get("cleaning", 0.0), 2),
                        "train_fe_ms": round(train_stages.get("feature_engineering", 0.0), 2),
                        "train_lineage_ms": round(train_stages.get("lineage_membership", 0.0), 2),
                        "train_readiness_split_leak_ms": round(
                            train_stages.get("readiness", 0.0)
                            + train_stages.get("splitting", 0.0)
                            + train_stages.get("leakage_validation", 0.0),
                            2,
                        ),
                        "train_automl_ms": round(train_stages.get("automl_train", 0.0), 2),
                        "train_fsync_count": train_io["fsync_count"],
                        "train_fsync_ms": round(train_io["fsync_ms"], 2),
                        "train_replace_count": train_io["replace_count"],
                        "train_replace_ms": round(train_io["replace_ms"], 2),
                        "pred_e2e_ms": round(pred_e2e_ms, 2),
                        "pred_ingest_map_val_clean_fe_ms": round(
                            pred_stages.get("ingestion", 0.0)
                            + pred_stages.get("mapping", 0.0)
                            + pred_stages.get("semantic_validation", 0.0)
                            + pred_stages.get("cleaning", 0.0)
                            + pred_stages.get("feature_engineering", 0.0),
                            2,
                        ),
                        "pred_lineage_ms": round(pred_stages.get("pred_lineage", 0.0), 2),
                        "pred_engine_ms": round(pred_stages.get("prediction_engine", 0.0), 2),
                        "pred_fsync_count": pred_io["fsync_count"],
                        "pred_fsync_ms": round(pred_io["fsync_ms"], 2),
                        "pred_replace_count": pred_io["replace_count"],
                        "pred_replace_ms": round(pred_io["replace_ms"], 2),
                        "train_tracemalloc_peak_mb": round(train_tm_peak / (1024.0 * 1024.0), 3),
                        "pred_tracemalloc_peak_mb": round(pred_tm_peak / (1024.0 * 1024.0), 3),
                        "process_rss_before_mb": round(rss_before, 2),
                        "process_rss_after_train_mb": round(rss_after_train, 2),
                        "process_rss_after_pred_mb": round(rss_after_pred, 2),
                    }
                )
    finally:
        os.fsync = orig_fsync
        os.replace = orig_replace

    mode = "a" if (append and out_csv.exists()) else "w"
    with out_csv.open(mode, newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        if mode == "w":
            writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows for {baseline_label} to {out_csv}")


if __name__ == "__main__":
    run_benchmark(
        sys.argv[1],
        Path(sys.argv[2]),
        append=(len(sys.argv) > 3 and sys.argv[3] == "append"),
    )
