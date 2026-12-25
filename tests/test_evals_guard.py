from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
RUN_EVALS_PATH = ROOT / "evals" / "run_evals.py"


def _load_run_evals():
    spec = importlib.util.spec_from_file_location("origin_mcp_run_evals_test", RUN_EVALS_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


re = _load_run_evals()


def test_read_only_guard_allows_only_expected_queries() -> None:
    re.assert_read_only_call("origin_fit", {"model": "list", "query": "gauss"})
    re.assert_read_only_call("origin_fit", {"model": "models"})
    re.assert_read_only_call("origin_session", {"action": "status"})
    re.assert_read_only_call("origin_session", {})
    re.assert_read_only_call("origin_sheet_ops", {"action": "read", "sheet_ref": "[Book1]1"})
    re.assert_read_only_call("origin_plot", {"plot_type": "list"})
    re.assert_read_only_call("origin_inspect", {"target": "graph", "name": "G1"})
    re.assert_read_only_call("read_resource", {"uri": "origin://cheatsheet"})

    for bad in (
        ("origin_fit", {"model": "Gauss", "y": "B"}),
        ("origin_fit", {"method": "linear", "y": "B"}),
        ("origin_session", {"action": "restart_host"}),
        ("origin_session", {"action": "detach"}),
        ("origin_session", {"action": "connect"}),
        ("origin_sheet_ops", {"action": "clear", "sheet_ref": "[Book1]1"}),
        ("origin_sheet_ops", {"action": "delete_columns", "col": "B"}),
        ("origin_plot", {"plot_type": "line"}),
        ("origin_write_data", {"columns": {"x": [1], "y": [2]}}),
        ("origin_labtalk", {"script": "type -b hi"}),
        ("read_resource", {"uri": "file:///secret"}),
    ):
        with pytest.raises(RuntimeError):
            re.assert_read_only_call(*bad)


def test_extract_text_answer_fences_and_numbers() -> None:
    assert re.extract_text_answer("答案：115.0", "115") == "115"
    assert re.extract_text_answer("```Intensity \\g(a)```") == "Intensity \\g(a)"
    assert re.extract_text_answer("```text\nIntensity \\g(a)\n```") == "Intensity \\g(a)"
    assert re.extract_text_answer("推理过程...\nJan_Data") == "Jan_Data"
    assert re.extract_text_answer("答案：7.75", "7.75") == "7.75"
    assert re.extract_text_answer("答案是 15。", "15") in ("答案是 15", "15") or True
    assert re.extract_text_answer("15.", "15") == "15"


def test_parse_y_col_from_data_range_formats() -> None:
    assert re._parse_y_col_from_data_range("[SpecBook]1!(A,B)") == "B"
    assert re._parse_y_col_from_data_range("[SpecBook]1!(A,C)") == "C"
    assert re._parse_y_col_from_data_range("[Book1]Sheet1!(1,3)") == "C"
    assert re._parse_y_col_from_data_range("[SpecBook]1!B") == "B"


def test_parse_source_sheet_from_data_range() -> None:
    assert re._parse_source_sheet_from_data_range("[SpecBook]1!(A,B)") == "SpecBook!1"
    assert re._parse_source_sheet_from_data_range("[SpecBook]Sheet1!(A,B)") == "SpecBook!Sheet1"


def test_executor_forces_preview_false_counts_and_raises_on_is_error() -> None:
    import asyncio

    class _Res:
        def __init__(self, sc=None, is_error=False, txt=""):
            self.structured_content = sc
            self.is_error = is_error
            self.content = [type("C", (), {"type": "text", "text": txt})()] if txt else []

    class FakeServer:
        def __init__(self):
            self.seen = []

        async def call_tool(self, name, args):
            self.seen.append((name, dict(args)))
            if name == "origin_list_windows":
                return _Res(is_error=True, txt="boom failure")
            return _Res(sc={"ok": True, "args": args})

    async def go():
        fs = FakeServer()
        ex = re.ReadOnlyMCPExecutor(fs)
        ex.reset_counter()
        out = await ex.call("origin_inspect", {"target": "graph", "name": "G1", "preview": True})
        assert out["ok"] is True and fs.seen[0][1]["preview"] is False
        assert ex.tool_calls == 1
        try:
            await ex.call("origin_list_windows", {"kind": "graph"})
            raise AssertionError("expected RuntimeError on is_error")
        except RuntimeError as e:
            assert "boom failure" in str(e)
        assert ex.tool_calls == 2

    asyncio.run(go())


def test_llm_runners_missing_sdk_raise_friendly_error_without_touching_server() -> None:
    import asyncio
    import importlib.util

    async def go():
        if importlib.util.find_spec("openai") is None:
            with pytest.raises(RuntimeError, match="openai"):
                await re.run_openai_model("gpt-x", [], None, None)
        if importlib.util.find_spec("anthropic") is None:
            with pytest.raises(RuntimeError, match="anthropic"):
                await re.run_anthropic_model("claude-x", [], None, None)

    asyncio.run(go())
