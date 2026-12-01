"""Verify all 7 prior archives + repo baseline, write manifest, and package Final Publication Gate ZIP."""

from __future__ import annotations

import hashlib
import subprocess
import zipfile
from pathlib import Path

BASE_DIR = Path(r"C:\t\Food_Beverage_Data_Research_Final_Publication_Gate")
OUT_ZIP = Path(r"C:\t\FOOD_BEVERAGE_Research_Final_Publication_Gate.zip")
MANIFEST_PATH = BASE_DIR / "FB_Final_Publication_Gate_Manifest.md"
REPO_DIR = Path(r"C:\t\fb_wp10")
EXPECTED_COMMIT = "d912bfded3197d07ff0e0dcb7a07ee3654d13dcd"

PRIOR_ARCHIVES = [
    ("FOOD_BEVERAGE_Research_Checkpoint_A.zip", 646017, "3c6feda83ed1392c48953a4a0e14bae4f331ae4d117cbf45f3f7f1b265a85638"),
    ("FOOD_BEVERAGE_Research_Checkpoint_B.zip", 383183, "6165e0c4eab7aa81ef4b7154c1771dbbd8bca4e7bf74fbaa7c84e47117ba50eb"),
    ("FOOD_BEVERAGE_Research_Checkpoints_A_and_B.zip", 1029178, "b15d3f17617a0323c1dd078bdd3994f38f6369b0c99b5d041405005e06a0778e"),
    ("FOOD_BEVERAGE_Research_Checkpoint_C.zip", 169636, "accfac8cbafcdbe9a45d78205571bde86566770a9935e281118fbf1d6c6c64de"),
    ("FOOD_BEVERAGE_Research_Checkpoint_D.zip", 183355, "92f5dfe29ae2fe2e878a410dc87a74a73ff2e25765db452bbde98225fbe0342c"),
    ("FOOD_BEVERAGE_Research_Checkpoint_F.zip", 186036, "c33fd319d297b9030aa61add249bc238483a8f1bff8c7df85e9cae7e9ded31f6"),
    ("FOOD_BEVERAGE_Research_Final_Assurance.zip", 33551, "4b667f645150cb37cd039ae2ac8d38d5fade4aa4f3f8ecec5a38aae6a661add2"),
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_prior_archives() -> list[tuple[str, int, str]]:
    verified = []
    for name, expected_size, expected_sha in PRIOR_ARCHIVES:
        p = Path(r"C:\t") / name
        actual_size = p.stat().st_size
        actual_sha = sha256_file(p)
        if actual_size != expected_size or actual_sha != expected_sha:
            raise RuntimeError(f"Mismatch for {name}: size={actual_size}/{expected_size}, sha={actual_sha}/{expected_sha}")
        verified.append((name, actual_size, actual_sha))
    return verified


def verify_repo_clean() -> tuple[str, str]:
    head = subprocess.check_output(["git", "-C", str(REPO_DIR), "rev-parse", "HEAD"], text=True).strip()
    if head != EXPECTED_COMMIT:
        raise RuntimeError(f"Unexpected HEAD in {REPO_DIR}: {head} != {EXPECTED_COMMIT}")
    diff_unstaged = subprocess.check_output(["git", "-C", str(REPO_DIR), "diff", "--name-only"], text=True).strip()
    diff_staged = subprocess.check_output(["git", "-C", str(REPO_DIR), "diff", "--cached", "--name-only"], text=True).strip()
    if diff_unstaged or diff_staged:
        raise RuntimeError(f"Tracked files modified in {REPO_DIR}:\n{diff_unstaged}\n{diff_staged}")
    return head, "NO_TRACKED_MODIFICATIONS"


def collect_files() -> list[Path]:
    return [
        p for p in sorted(BASE_DIR.rglob("*"))
        if p.is_file() and p != MANIFEST_PATH and "__pycache__" not in p.parts and p.suffix != ".pyc"
    ]


def write_manifest(prior_verified: list[tuple[str, int, str]], head: str, status: str, files: list[Path]) -> None:
    lines = [
        "# Food & Beverage Final Publication Gate Manifest",
        "",
        "## 1. Production Repository Baseline",
        f"- **Worktree**: `{REPO_DIR}`",
        f"- **Commit**: `{head}`",
        f"- **Status**: `{status}` (`git diff --name-only` and `git diff --cached --name-only` empty)",
        "",
        "## 2. Deliverable Files (`C:\\t\\Food_Beverage_Data_Research_Final_Publication_Gate`)",
        "| Relative Path | Size (bytes) | SHA-256 |",
        "| :--- | ---: | :--- |",
    ]
    for p in files:
        rel = p.relative_to(BASE_DIR).as_posix()
        lines.append(f"| `{rel}` | {p.stat().st_size} | `{sha256_file(p)}` |")

    lines.extend([
        "",
        "## 3. Preserved Prior Research Archives (Byte-for-Byte Verified)",
        "| Archive | Size (bytes) | SHA-256 | Status |",
        "| :--- | ---: | :--- | :--- |",
    ])
    for name, sz, h in prior_verified:
        lines.append(f"| `{name}` | {sz} | `{h}` | `VERIFIED_UNCHANGED` |")
    lines.append("")
    MANIFEST_PATH.write_text("\n".join(lines), encoding="utf-8")


def build_zip(files: list[Path]) -> tuple[int, int, str]:
    all_files = sorted(files + [MANIFEST_PATH], key=lambda p: p.relative_to(BASE_DIR).as_posix())
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in all_files:
            arcname = f"Food_Beverage_Data_Research_Final_Publication_Gate/{p.relative_to(BASE_DIR).as_posix()}"
            zf.write(p, arcname=arcname)
    return len(all_files), OUT_ZIP.stat().st_size, sha256_file(OUT_ZIP)


def main() -> int:
    prior_verified = verify_prior_archives()
    head, status = verify_repo_clean()
    files = collect_files()
    write_manifest(prior_verified, head, status, files)
    member_count, zip_size, zip_sha = build_zip(files)
    print(f"REPO_BASELINE: head={head} status={status}")
    print(f"PRIOR_ARCHIVES_VERIFIED: count={len(prior_verified)}")
    print(f"MANIFEST_ENTRIES: {len(files)}")
    print(f"ZIP_PATH: {OUT_ZIP}")
    print(f"ZIP_MEMBERS: {member_count}")
    print(f"ZIP_SIZE_BYTES: {zip_size}")
    print(f"ZIP_SHA256: {zip_sha}")
    print("PACKAGE_PUBLICATION_GATE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
