"""Reproducible Checkpoint C benchmark for iron_manufacturing (IR-C06 + 1k/10k/100k scaling).

Measures:
1. End-to-end training (120 rows) and prediction (30 rows) stage timings, fsync/replace
   syscalls, traced Python heap peak (MB), Windows OS RSS (MB), and artifact byte sizes across
   all three Waste V1 industrial processes (`eaf_meltshop`, `rebar_hot_rolling`,
   `scrap_yard_reception`) on a given Core baseline (`develop_5455cc8` or `wp05_27cce63`).
2. Matched small-artifact `read_verified_artifact_dataframe` allocation & timing after IR-C06
   bounded chunked reads.
3. Representative preprocessing stage scaling (1k / 10k / 100k rows) for SafeCsvReader,
   vectorized SI unit conversion (`convert_series_unit`), and EAF feature formulas. Full E2E
   registry/fsync workloads at 10k/100k rows are intentionally omitted because Core persists
   per-record atomic fsynced JSON manifests; all durability and authorization checks remain ON.

Usage:
    python docs/domains/iron_manufacturing/iron_checkpoint_c_benchmark.py \
        --baseline develop_5455cc8 \
        --output docs/domains/iron_manufacturing/IRON_C_Runtime_Benchmark.csv
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import ctypes
import io
import os
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd

from taqamind.core.contracts import DatasetPurpose
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces import (
    ArtifactFormat,
    ArtifactReference,
    DatasetArtifact,
    DatasetMetadata,
    PipelineContext,
    calculate_bytes_sha256,
)
from taqamind.core.registry import LocalDatasetArtifactStorage
from taqamind.domains.iron_manufacturing import (
    IronManufacturingPipeline,
    get_iron_task,
    make_synthetic_confirmation,
)
from taqamind.domains.iron_manufacturing._core_compat import (
    read_verified_artifact_dataframe,
)
from taqamind.domains.iron_manufacturing.common.synthetic import (
    generate_synthetic_dataset,
    generate_synthetic_eaf_dataset,
)
from taqamind.domains.iron_manufacturing.common.units import convert_series_unit
from taqamind.domains.iron_manufacturing.processes.eaf_meltshop import engineer_eaf_features


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _get_process_rss_mb() -> float:
    """Return current Windows OS WorkingSetSize in MiB, or -1.0 on non-Windows."""
    if os.name != "nt":
        return -1.0
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_ProcessMemoryCounters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    counters = _ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    handle = kernel32.GetCurrentProcess()
    if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return round(counters.WorkingSetSize / (1024 * 1024), 3)
    return -1.0


@contextlib.contextmanager
def _instrument_io() -> Iterator[dict[str, float]]:
    stats: dict[str, float] = {
        "fsync_calls": 0.0,
        "fsync_ms": 0.0,
        "replace_calls": 0.0,
        "replace_ms": 0.0,
    }
    orig_fsync = os.fsync
    orig_replace = os.replace

    def wrapped_fsync(fd: int) -> None:
        t0 = time.perf_counter()
        try:
            orig_fsync(fd)
        finally:
            stats["fsync_calls"] += 1
            stats["fsync_ms"] += (time.perf_counter() - t0) * 1000.0

    def wrapped_replace(src: Any, dst: Any) -> None:
        t0 = time.perf_counter()
        try:
            orig_replace(src, dst)
        finally:
            stats["replace_calls"] += 1
            stats["replace_ms"] += (time.perf_counter() - t0) * 1000.0

    os.fsync = wrapped_fsync  # type: ignore[assignment]
    os.replace = wrapped_replace  # type: ignore[assignment]
    try:
        yield stats
    finally:
        os.fsync = orig_fsync
        os.replace = orig_replace


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _measure_small_csv_read_ir_c06(tmp_dir: Path, baseline: str) -> dict[str, Any]:
    """Measure matched small verified CSV read allocation & timing after IR-C06."""
    st = LocalDatasetArtifactStorage(tmp_dir / "c06_small_read")
    task = get_iron_task("eaf_meltshop", confirmation=make_synthetic_confirmation())
    fid = uuid4()
    ctx = PipelineContext.from_task(
        factory_id=fid,
        dataset_revision_id=uuid4(),
        task=task,
        purpose=DatasetPurpose.TRAINING,
    )
    raw = b"a,b\n" + (b"1,2\n" * 200)
    ref = ArtifactReference(
        factory_id=fid,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(raw),
        size_bytes=len(raw),
    )
    st.put(factory_id=fid, reference=ref, stream=io.BytesIO(raw))
    art = DatasetArtifact(
        metadata=DatasetMetadata.create_raw(context=ctx, source_file_sha256=ref.content_sha256),
        reference=ref,
    )

    # Warm storage cache/imports once before timing
    _ = read_verified_artifact_dataframe(st, fid, art)

    tracemalloc.start()
    t0 = time.perf_counter()
    df_out = read_verified_artifact_dataframe(st, fid, art)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "workload": "small_verified_csv_read_ir_c06",
        "baseline": baseline,
        "process_id": "eaf_meltshop",
        "rows": len(df_out),
        "total_ms": round(elapsed_ms, 3),
        "train_ms": 0.0,
        "predict_ms": 0.0,
        "fsync_calls": 0,
        "fsync_ms": 0.0,
        "replace_calls": 0,
        "replace_ms": 0.0,
        "traced_peak_mb": round(peak_bytes / (1024 * 1024), 4),
        "process_rss_mb": _get_process_rss_mb(),
        "store_bytes": len(raw),
    }


def _measure_e2e_process(
    tmp_dir: Path,
    *,
    baseline: str,
    process_id: str,
) -> dict[str, Any]:
    train_df = generate_synthetic_dataset(process_id, n_rows=120, seed=42, include_target=True)
    pred_df = generate_synthetic_dataset(
        process_id,
        n_rows=30,
        seed=99,
        include_target=False,
        start_index=501,
        start_date="2026-04-01T06:00:00",
    )

    train_csv = tmp_dir / f"{process_id}_train.csv"
    pred_csv = tmp_dir / f"{process_id}_pred.csv"
    train_df.to_csv(train_csv, index=False)
    pred_df.to_csv(pred_csv, index=False)

    store_dir = tmp_dir / "s"
    if store_dir.exists():
        import shutil

        shutil.rmtree(store_dir, ignore_errors=True)
    pipe = IronManufacturingPipeline(storage_root=store_dir)
    conf = make_synthetic_confirmation()
    fid = uuid4()

    tracemalloc.start()
    with _instrument_io() as io_stats:
        t_train0 = time.perf_counter()
        t_out = pipe.train_initial(
            factory_id=fid,
            process_id=process_id,
            csv_path=train_csv,
            confirmation=conf,
        )
        train_ms = (time.perf_counter() - t_train0) * 1000.0
        assert t_out.status == "succeeded", t_out.blocked_reason

        t_pred0 = time.perf_counter()
        p_out = pipe.predict(
            factory_id=fid,
            process_id=process_id,
            csv_path=pred_csv,
            confirmation=conf,
        )
        pred_ms = (time.perf_counter() - t_pred0) * 1000.0
        assert p_out.status == "succeeded", p_out.blocked_reason

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "workload": "e2e_train_120_predict_30",
        "baseline": baseline,
        "process_id": process_id,
        "rows": 150,
        "total_ms": round(train_ms + pred_ms, 2),
        "train_ms": round(train_ms, 2),
        "predict_ms": round(pred_ms, 2),
        "fsync_calls": int(io_stats["fsync_calls"]),
        "fsync_ms": round(io_stats["fsync_ms"], 2),
        "replace_calls": int(io_stats["replace_calls"]),
        "replace_ms": round(io_stats["replace_ms"], 2),
        "traced_peak_mb": round(peak_bytes / (1024 * 1024), 3),
        "process_rss_mb": _get_process_rss_mb(),
        "store_bytes": _dir_bytes(store_dir),
    }


def _measure_scaling_preprocessing(baseline: str) -> list[dict[str, Any]]:
    """Measure SafeCsvReader + convert_series_unit + EAF feature formulas at 1k/10k/100k."""
    results: list[dict[str, Any]] = []
    base_df = generate_synthetic_eaf_dataset(n_rows=1000, seed=7, include_target=True)

    for n_rows in (1_000, 10_000, 100_000):
        repeats = n_rows // len(base_df)
        scaled_df = pd.concat([base_df] * repeats, ignore_index=True)
        csv_bytes = scaled_df.to_csv(index=False).encode("utf-8")
        reader = SafeCsvReader(max_bytes=50 * 1024 * 1024)
        kg_series = scaled_df["planned_scrap_mass_t"] * 1000.0

        tracemalloc.start()
        t0 = time.perf_counter()
        _parsed = reader.read(csv_bytes)
        _converted = convert_series_unit(kg_series, "kg", "metric_ton")
        _engineered = engineer_eaf_features(scaled_df)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        results.append(
            {
                "workload": f"preprocessing_csv_unit_fe_{n_rows}",
                "baseline": baseline,
                "process_id": "eaf_meltshop",
                "rows": n_rows,
                "total_ms": round(elapsed_ms, 2),
                "train_ms": 0.0,
                "predict_ms": 0.0,
                "fsync_calls": 0,
                "fsync_ms": 0.0,
                "replace_calls": 0,
                "replace_ms": 0.0,
                "traced_peak_mb": round(peak_bytes / (1024 * 1024), 3),
                "process_rss_mb": _get_process_rss_mb(),
                "store_bytes": len(csv_bytes),
            }
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Iron Checkpoint C Runtime & Memory Benchmark")
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--append", action="store_true")
    args = parser.parse_args()

    rows: list[dict[str, Any]] = []
    bm_base = Path("D:/tm_bm_c") if os.name == "nt" else Path(tempfile.gettempdir())
    bm_base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="c_", dir=str(bm_base)) as td:
        tmp_dir = Path(td)
        rows.append(_measure_small_csv_read_ir_c06(tmp_dir, args.baseline))
        for proc in ("eaf_meltshop", "rebar_hot_rolling", "scrap_yard_reception"):
            rows.append(_measure_e2e_process(tmp_dir, baseline=args.baseline, process_id=proc))
    rows.extend(_measure_scaling_preprocessing(args.baseline))

    fieldnames = [
        "workload",
        "baseline",
        "process_id",
        "rows",
        "total_ms",
        "train_ms",
        "predict_ms",
        "fsync_calls",
        "fsync_ms",
        "replace_calls",
        "replace_ms",
        "traced_peak_mb",
        "process_rss_mb",
        "store_bytes",
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if args.append and args.output.exists() else "w"
    with args.output.open(mode, newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        if mode == "w":
            writer.writeheader()
        writer.writerows(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
