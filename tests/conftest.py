from __future__ import annotations

import os

import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get("ORIGIN_MCP_RUN_INTEGRATION") == "1":
        return
    skip = pytest.mark.skip(reason="real Origin integration tests disabled (set ORIGIN_MCP_RUN_INTEGRATION=1)")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)
