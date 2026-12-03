"""Internal atomic JSON persistence helpers for local registries."""

import errno
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic_core import to_jsonable_python

_DIR_FSYNC_UNSUPPORTED_ERRNOS = frozenset(
    {
        errno.EINVAL,
        errno.EBADF,
        errno.EACCES,
        errno.EPERM,
        getattr(errno, "ENOTSUP", errno.EINVAL),
        getattr(errno, "EOPNOTSUPP", errno.EINVAL),
    }
)


def _strip_long_prefix(path: Path) -> Path:
    raw = str(path)
    if raw.startswith("\\\\?\\"):
        if raw.startswith("\\\\?\\UNC\\"):
            return Path("\\\\" + raw[8:])
        return Path(raw[4:])
    return path


def _to_long_path(path: Path) -> Path:
    """Apply Windows extended-length prefix when resolved path approaches MAX_PATH."""
    if os.name != "nt":
        return path
    resolved = _strip_long_prefix(path).resolve()
    raw = str(resolved)
    if len(raw) < 240:
        return resolved
    if raw.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + raw.lstrip("\\"))
    return Path("\\\\?\\" + raw)


def safe_resolve(root: Path, *parts: str) -> Path:
    """Resolve a relative path inside root and reject path traversal."""
    resolved_root = root.resolve()
    target = resolved_root.joinpath(*parts).resolve()
    try:
        _strip_long_prefix(target).relative_to(_strip_long_prefix(resolved_root))
    except ValueError as exc:
        raise ValueError("Resolved registry path escapes root directory.") from exc
    return target


def fsync_directory(directory: Path) -> None:
    """Flush directory entry metadata where supported by the host OS and filesystem."""
    o_directory = getattr(os, "O_DIRECTORY", None)
    if o_directory is None:
        return
    try:  # pragma: no cover - exercised on POSIX/Linux platforms
        dir_fd = os.open(str(directory), os.O_RDONLY | o_directory)
    except OSError as exc:
        if exc.errno in _DIR_FSYNC_UNSUPPORTED_ERRNOS:
            return
        raise
    try:  # pragma: no cover
        os.fsync(dir_fd)
    except OSError as exc:
        if exc.errno not in _DIR_FSYNC_UNSUPPORTED_ERRNOS:
            raise
    finally:  # pragma: no cover
        os.close(dir_fd)


def atomic_write_text(path: Path, content: str, *, fsync: bool = True) -> None:
    """Write text atomically via same-directory temp file, flush/fsync, and os.replace."""
    long_target = _to_long_path(path)
    long_parent = long_target.parent
    long_parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=long_parent)
    tmp_path = _to_long_path(Path(raw_tmp))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            if fsync:
                os.fsync(handle.fileno())
        os.replace(tmp_path, long_target)
        if fsync:
            fsync_directory(long_parent)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def write_marker_text(path: Path, content: str) -> None:
    """Durably write an internal recovery/journal marker without using atomic_write_text."""
    atomic_write_text(path, content, fsync=True)


def _strip_computed_fields(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return {
            field_name: _strip_computed_fields(getattr(value, field_name))
            for field_name in type(value).model_fields
        }
    if isinstance(value, (list, tuple)):
        return [_strip_computed_fields(item) for item in value]
    if isinstance(value, dict):
        return {k: _strip_computed_fields(v) for k, v in value.items()}
    return value


def dump_json_model(model: BaseModel) -> str:
    """Serialize a Pydantic model excluding @computed_field keys for strict reload."""
    stripped = _strip_computed_fields(model)
    return json.dumps(to_jsonable_python(stripped), indent=2)


def load_json_model[TModel: BaseModel](path: Path, model_type: type[TModel]) -> TModel:
    """Load and validate a Pydantic model from a JSON file."""
    return model_type.model_validate_json(path.read_text(encoding="utf-8"))


def iter_json_models[TModel: BaseModel](directory: Path, model_type: type[TModel]) -> list[TModel]:
    """Load all JSON model files directly under directory in sorted filename order."""
    if not directory.is_dir():
        return []
    paths = sorted(
        path
        for path in directory.iterdir()
        if path.is_file()
        and path.suffix == ".json"
        and not path.name.startswith(".tmp-")
        and not path.name.startswith(".pending_")
    )
    return [load_json_model(path, model_type) for path in paths]
