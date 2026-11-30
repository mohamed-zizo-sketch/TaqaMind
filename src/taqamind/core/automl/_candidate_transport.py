"""Bounded JSON-lines exchange for authorized WP05 input snapshots."""

import json
from datetime import date, datetime
from hashlib import sha256
from math import isfinite
from pathlib import Path
from time import monotonic

import numpy as np
import pandas as pd

from taqamind.core.automl.candidate_preprocessing import (
    PREPROCESSING_VERSION,
    _validate_predictors,
    _ValidatedPredictors,
    predictor_schema,
)
from taqamind.core.contracts.dataset import DatasetContract

_VERSION = 1
_MAX_LINE = 8 * 1024**2


class TransportDeadline(TimeoutError):
    """The typed input exceeded the coordinator's remaining admission window."""


def _strict_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON object key: {key!r}")
        obj[key] = value
    return obj


def _strict_json_loads(raw: bytes | str) -> object:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw

    def _reject_constant(token: str) -> object:
        raise ValueError(f"Non-finite JSON constant rejected: {token}")

    return json.loads(
        text,
        object_pairs_hook=_strict_object_pairs,
        parse_constant=_reject_constant,
    )


def _field(value):
    if pd.isna(value):
        return None
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    return value


def stage_partition(
    path: Path,
    snapshot: _ValidatedPredictors,
    target: np.ndarray,
    *,
    byte_limit: int,
    deadline: float,
    partition: str,
) -> tuple[int, str]:
    fields = [feature for feature in snapshot.schema if feature.name in snapshot.columns]
    if len(target) != len(snapshot):
        raise ValueError("Transport target count mismatch")
    digest = sha256()
    size = 0
    with path.open("xb") as sink:

        def write(value):
            nonlocal size
            if monotonic() >= deadline:
                raise TransportDeadline("Training budget exhausted during transport staging")
            line = (
                json.dumps(
                    value, ensure_ascii=True, separators=(",", ":"), allow_nan=False
                ).encode()
                + b"\n"
            )
            if len(line) > _MAX_LINE or size + len(line) > byte_limit:
                raise ValueError("Typed transport allocation exceeds its byte limit")
            sink.write(line)
            digest.update(line)
            size += len(line)

        write(
            [
                _VERSION,
                PREPROCESSING_VERSION,
                partition,
                len(snapshot),
                [[f.name, f.data_type] for f in fields],
            ]
        )
        columns = [snapshot.columns[f.name] for f in fields]
        for row in zip(*columns, target, strict=True):
            write([_field(value) for value in row])
    return size, digest.hexdigest()


def read_partition(
    path: Path,
    descriptor: tuple[int, str],
    contract: DatasetContract,
    *,
    byte_limit: int,
    partition: str,
    expected_rows: int,
) -> tuple[_ValidatedPredictors, np.ndarray]:
    size, expected_digest = descriptor
    if not 0 < size <= byte_limit or path.stat().st_size != size:
        raise ValueError("Invalid transport size")
    digest = sha256()
    schema = predictor_schema(contract)
    bytes_read = 0
    with path.open("rb") as source:

        def read():
            nonlocal bytes_read
            line = source.readline(min(_MAX_LINE, size - bytes_read) + 1)
            bytes_read += len(line)
            if not line.endswith(b"\n") or len(line) > _MAX_LINE or bytes_read > size:
                raise ValueError("Invalid typed transport framing")
            digest.update(line)
            return _strict_json_loads(line)

        header = read()
        if not isinstance(header, list) or len(header) != 5:
            raise ValueError("Invalid transport header")
        if (
            type(header[0]) is not int
            or type(header[1]) is not int
            or type(header[2]) is not str
            or type(header[3]) is not int
            or header[:4] != [_VERSION, PREPROCESSING_VERSION, partition, expected_rows]
        ):
            raise ValueError("Transport identity mismatch")
        encoded = header[4]
        if not isinstance(encoded, list) or any(
            not isinstance(field, list) or len(field) != 2 or type(field[0]) is not str
            for field in encoded
        ):
            raise ValueError("Invalid transport predictor schema")
        names = {field[0] for field in encoded}
        if len(names) != len(encoded):
            raise ValueError("Duplicate transport predictor definition")
        fields = [feature for feature in schema if feature.name in names]
        if encoded != [[field.name, field.data_type] for field in fields]:
            raise ValueError("Unexpected transport predictor schema")
        columns = [[] for _ in fields]
        targets = []
        for _ in range(expected_rows):
            row = read()
            if not isinstance(row, list) or len(row) != len(fields) + 1:
                raise ValueError("Invalid transport row")
            target = row[-1]
            if type(target) not in (int, float) or not isfinite(target):
                raise ValueError("Invalid transport target")
            for value, column, field in zip(row[:-1], columns, fields, strict=True):
                allowed = {
                    "integer": (int,),
                    "float": (int, float),
                    "boolean": (bool,),
                    "string": (str,),
                    "category": (str,),
                    "datetime": (str,),
                    "date": (str,),
                }.get(field.data_type)
                if value is not None and (
                    type(value) not in (allowed or ())
                    or (type(value) is float and not isfinite(value))
                ):
                    raise ValueError("Invalid transport predictor scalar")
                column.append(value)
            targets.append(target)
        if bytes_read != size or source.read(1) or digest.hexdigest() != expected_digest:
            raise ValueError("Typed transport digest mismatch")
    frame = pd.DataFrame(
        {
            field.name: pd.Series(column, dtype=object)
            for field, column in zip(fields, columns, strict=True)
        },
        index=pd.RangeIndex(expected_rows),
    )
    return _validate_predictors(frame, schema), np.asarray(targets, dtype=np.float64)
