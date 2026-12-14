"""Fail CI when any discovered test is skipped, missing, or unsuccessful."""

import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest


class Collection:
    nodes: tuple[str, ...] = ()

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        self.nodes = tuple(item.nodeid for item in session.items)


def main() -> None:
    report, minimum, *selection = sys.argv[1:]
    collection = Collection()
    code = pytest.main(
        ["-q", "--tb=short", "-p", "no:cacheprovider", f"--junitxml={report}", *selection],
        plugins=[collection],
    )
    if code:
        raise SystemExit(code)
    results = ElementTree.parse(Path(report)).findall(".//testcase")
    nodes = collection.nodes
    if len(set(nodes)) != len(nodes) or len(nodes) < int(minimum) or len(results) != len(nodes):
        raise SystemExit(f"Unexpected inventory: {len(nodes)} collected, {len(results)} recorded")
    if any(case.find(tag) is not None for case in results for tag in ("failure", "error", "skipped")):
        raise SystemExit("Incomplete qualification: failed, errored or skipped case")
    print(f"Verified {len(results)} passes, no errors, failures or skips.")


if __name__ == "__main__":
    main()
