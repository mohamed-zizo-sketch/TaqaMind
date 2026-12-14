"""Local customer intake with mandatory independent Windows scanning."""

import os
import subprocess
import sys
from pathlib import Path

from taqamind.backend.postgres_upload import InspectedCSV, LocalArtifactIntake
from taqamind.backend.services import BackendError


class CustomerIntake(LocalArtifactIntake):
    @staticmethod
    def check_bytes(raw: bytes) -> None:
        if not raw:
            raise BackendError(422)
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
        return super().inspect(raw,filename)
