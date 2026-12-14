"""Local customer intake with mandatory independent platform scanning."""

import os
import socket
import stat
import struct
import subprocess
import sys
from pathlib import Path

from taqamind.backend.postgres_upload import InspectedCSV, LocalArtifactIntake
from taqamind.backend.services import BackendError


def _scan_linux(raw: bytes) -> None:
    """Stream bytes only to the operator-configured, private lab clamd socket."""
    endpoint = os.environ.get("TAQAMIND_BACKEND_LOCAL_CLAMD_SOCKET")
    if (
        not endpoint
        or os.environ.get("TAQAMIND_BACKEND_ENVIRONMENT") != "local_database_verification"
    ):
        raise BackendError(503)
    path = Path(endpoint)
    try:
        parent = path.parent.stat()
        if (
            not path.is_absolute()
            or parent.st_uid != os.getuid()
            or parent.st_mode & 0o077
            or not stat.S_ISSOCK(path.lstat().st_mode)
        ):
            raise BackendError(503)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(15)
            connection.connect(endpoint)
            connection.sendall(b"zINSTREAM\0")
            for i in range(0, len(raw), 65536):
                chunk = raw[i : i + 65536]
                connection.sendall(struct.pack("!I", len(chunk)) + chunk)
            connection.sendall(b"\0" * 4)
            with connection.makefile("rb") as stream:
                reply = stream.read(1025)
    except (OSError, ValueError):
        raise BackendError(503) from None
    if reply != b"stream: OK\0":
        raise BackendError(422 if reply.endswith(b" FOUND\0") else 503)


class CustomerIntake(LocalArtifactIntake):
    @staticmethod
    def check_bytes(raw: bytes) -> None:
        if not raw:
            raise BackendError(422)
        if len(raw) > 8 * 1024 * 1024:
            raise BackendError(503)
        if sys.platform == "linux":
            return _scan_linux(raw)
        if sys.platform != "win32":
            raise BackendError(503)
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(Path(__file__).with_name("windows_csv_scan.py"))],
                env={k: os.environ[k] for k in ("SystemRoot", "SystemDrive")},
                input=raw,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
        except (OSError, KeyError, subprocess.TimeoutExpired):
            raise BackendError(503) from None
        if result.returncode != 0:
            raise BackendError(422 if result.returncode == 1 else 503)

    def inspect(self, raw: bytes, filename: str) -> InspectedCSV:
        self.check_bytes(raw)
        return super().inspect(raw, filename)
