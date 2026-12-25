"""Read-only evaluation runner for origin-mcp.

Modes:
1. Ground-truth verification (no LLM API key needed, deterministic):
       .venv/Scripts/python.exe evals/run_evals.py --verify
   Runs a read-only reference solver for each of the 10 questions in evaluation.xml
   through real MCP server tools (read-only enforcement active) against the fixture
   project opened in a dedicated mode='new' Origin instance, and checks that every
   answer in evaluation.xml matches EXACTLY.

2. Real LLM agent evaluation (requires an API key and the matching optional SDK):
       set OPENAI_API_KEY=... (and optionally OPENAI_BASE_URL / OPENAI_MODEL)
       uv pip install openai
       uv run python evals/run_evals.py --model gpt-4o
   or Anthropic:
       set ANTHROPIC_API_KEY=... (and optionally ANTHROPIC_BASE_URL / ANTHROPIC_MODEL)
       uv pip install anthropic
       uv run python evals/run_evals.py --provider anthropic --model claude-sonnet-4-5

   The LLM is given ONLY read-only tools and read-only resources (plus origin_fit
   restricted to model='list'). Every tool call is validated against a strict
   read-only allowlist BEFORE execution, so evaluation is non-destructive and
   idempotent on the opened fixture project.

Safety: Evaluation always runs in a dedicated `mode='new'` Origin instance created
and owned by this script, closed cleanly at teardown. Pre-existing user Origin
instances are never attached to or modified.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from origin_mcp.bridge import OriginBridge
from origin_mcp.server import create_server
from origin_mcp.watchdog import origin_pids

HERE = Path(__file__).resolve().parent
XML_PATH = HERE / "evaluation.xml"
MANIFEST_PATH = HERE / "fixture_manifest.json"

# Strict read-only policy enforced for EVERY call made during evaluation
READ_ONLY_TOOLS = {
    "origin_list_windows",
    "origin_inspect",
    "origin_search_templates",
    "origin_session",
    "origin_plot",
    "origin_sheet_ops",
    "origin_fit",
}
READ_ONLY_RESOURCES = {"origin://cheatsheet", "origin://recipes"}

EVAL_SYSTEM_SUFFIX = (
    "You are answering read-only evaluation questions about an open Origin project using ONLY the provided "
    "read-only tools and read_resource. Write/modify tools are blocked by policy and must never be attempted. "
    "Follow each question's output format instruction exactly: end your reply with only the exact requested value "
    "(string or integer), without extra explanation on the final line."
)


def load_qa() -> list[tuple[str, str]]:
    root = ET.parse(XML_PATH).getroot()
    pairs = []
    for qp in root.findall("qa_pair"):
        q = (qp.findtext("question") or "").strip()
        a = (qp.findtext("answer") or "").strip()
        pairs.append((q, a))
    return pairs


def assert_read_only_call(name: str, args: dict[str, Any]) -> None:
    args = args or {}
    if name == "read_resource":
        uri = str(args.get("uri") or "")
        if uri not in READ_ONLY_RESOURCES:
            raise RuntimeError(f"Read-only policy blocked resource URI: {uri}")
        return
    if name not in READ_ONLY_TOOLS:
        raise RuntimeError(f"Read-only policy blocked tool '{name}'")
    if name == "origin_session" and str(args.get("action", "status")).strip().casefold() != "status":
        raise RuntimeError("Read-only policy only allows origin_session(action='status')")
    if name == "origin_plot" and str(args.get("plot_type", "")).strip().casefold() not in ("list", "catalog"):
        raise RuntimeError("Read-only policy only allows origin_plot(plot_type='list')")
    if name == "origin_fit" and str(args.get("model", "")).strip().casefold() not in ("list", "models"):
        raise RuntimeError("Read-only policy only allows origin_fit(model='list')")
    if name == "origin_sheet_ops" and str(args.get("action", "")).strip().casefold() not in ("read", "read_data"):
        raise RuntimeError("Read-only policy only allows origin_sheet_ops(action='read')")


class ReadOnlyMCPExecutor:
    def __init__(self, server: Any) -> None:
        self.server = server
        self.tool_calls = 0

    def reset_counter(self) -> None:
        self.tool_calls = 0

    async def call(self, name: str, args: dict[str, Any]) -> Any:
        args = dict(args or {})
        assert_read_only_call(name, args)
        self.tool_calls += 1
        if name == "read_resource":
            return await self._read_resource_text(str(args["uri"]))
        if name == "origin_inspect":
            args["preview"] = False
        res = await self.server.call_tool(name, args)
        if getattr(res, "is_error", False):
            texts = [c.text for c in res.content if getattr(c, "type", None) == "text"]
            raise RuntimeError("\n".join(texts) or f"Tool {name} failed")
        if res.structured_content is not None:
            return res.structured_content
        texts = [c.text for c in res.content if getattr(c, "type", None) == "text"]
        return "\n".join(texts)

    async def _read_resource_text(self, uri: str) -> str:
        r = await self.server.read_resource(uri)
        items = r if isinstance(r, list) else getattr(r, "contents", [])
        parts = []
        for it in items:
            parts.append(getattr(it, "content", None) or getattr(it, "text", "") or "")
        return "\n".join(parts)


# ---------------------------------------------------------------------------
# Pure helpers for data_range parsing and text answer extraction
# ---------------------------------------------------------------------------


def _col_num_to_letter(n: int) -> str:
    out = ""
    n = int(n)
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _parse_y_col_from_data_range(data_range: str) -> str:
    """Extract the Y column letter from an Origin source range string such as '[SpecBook]1!(A,B)'."""
    s = (data_range or "").strip()
    if not s:
        raise ValueError("empty data_range")
    token = s
    if "(" in s and ")" in s:
        inner = s[s.rfind("(") + 1 : s.rfind(")")]
        parts = [p.strip() for p in inner.split(",") if p.strip()]
        if not parts:
            raise ValueError(f"no column inside parentheses in data_range: {data_range!r}")
        token = parts[-1]
    else:
        token = s.split("!")[-1].strip()
        token = [p.strip() for p in token.split(",") if p.strip()][-1]
    # Handle column index range like '2:2' -> take last segment's column
    token = token.split(":")[-1].strip()
    m = re.search(r"([A-Za-z]+)\s*$", token)
    if m:
        return m.group(1).upper()
    m_num = re.search(r"(\d+)\s*$", token)
    if m_num:
        return _col_num_to_letter(int(m_num.group(1)))
    raise ValueError(f"cannot parse Y column from data_range: {data_range!r}")


def _parse_source_sheet_from_data_range(data_range: str) -> str:
    """Extract a worksheet selector ('Book!Sheet') from an Origin source range string."""
    s = (data_range or "").strip()
    m = re.search(r"\[([^\]]+)\]([^!\[\]\(\s]+)!", s)
    if m:
        return f"{m.group(1)}!{m.group(2)}"
    head = s.split("!", 1)[0] if "!" in s else ""
    head = head.strip("[]")
    if head:
        return head
    raise ValueError(f"cannot parse source worksheet from data_range: {data_range!r}")


# ---------------------------------------------------------------------------
# Deterministic read-only reference solvers for --verify mode
# ---------------------------------------------------------------------------


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and abs(f) < 1e290 else None


async def _find_book_item(ex: ReadOnlyMCPExecutor, book_name: str) -> dict[str, Any]:
    wl = await ex.call("origin_list_windows", {"kind": "workbook", "limit": 100})
    for w in wl.get("items") or []:
        if w.get("name") == book_name:
            return w
    raise RuntimeError(f"workbook '{book_name}' not found in origin_list_windows")


async def _book_sheet_names(ex: ReadOnlyMCPExecutor, book_name: str) -> list[str]:
    item = await _find_book_item(ex, book_name)
    names = list(item.get("sheet_names") or [])
    if not names:
        ins = await ex.call("origin_inspect", {"target": "worksheet", "name": book_name})
        names = list(ins.get("sheet_names") or [])
    return names


def _col_for_long_name(ins: dict[str, Any], long_name: str) -> str | None:
    for c in ins.get("columns") or []:
        if str(c.get("long_name") or "") == long_name:
            return str(c["col"])
    return None


async def _read_all_pairs(
    ex: ReadOnlyMCPExecutor, sheet_ref: str, c1: str, c2: str
) -> list[tuple[Any, Any]]:
    rows_all: list[dict[str, Any]] = []
    start = 0
    for _ in range(20):
        d = await ex.call("origin_sheet_ops", {
            "action": "read", "sheet_ref": sheet_ref, "cols": [c1, c2],
            "start_row": start, "max_rows": 200,
        })
        rows_all.extend(d.get("rows") or [])
        nxt = d.get("next_start_row")
        if nxt is None:
            break
        start = int(nxt)
    return [(r.get(c1), r.get(c2)) for r in rows_all]


async def solve_qa(idx: int, ex: ReadOnlyMCPExecutor, manifest: dict[str, Any]) -> str:
    """Canonical read-only reference solver for questions 1..10.

    Shared by prepare_eval_fixture.py (to compute XML ground truths from real
    read-only MCP calls) and run_evals.py --verify (to verify them).
    """
    if idx == 1:
        names = await _book_sheet_names(ex, "ThermoBook")
        means: list[tuple[str, float, str, str]] = []
        for sname in names:
            sref = f"ThermoBook!{sname}"
            ins = await ex.call("origin_inspect", {"target": "worksheet", "name": sref})
            tcol = _col_for_long_name(ins, "Temp")
            rcol = _col_for_long_name(ins, "Rh")
            if not tcol or not rcol:
                continue
            pairs = await _read_all_pairs(ex, sref, tcol, rcol)
            temps = [v for t, _ in pairs if (v := _num(t)) is not None]
            rhs = [v for _, r in pairs if (v := _num(r)) is not None]
            if not temps or not rhs:
                continue
            means.append((sref, sum(temps) / len(temps), tcol, rcol))
        assert means, "No non-empty monthly sheets with Temp/Rh found"
        best_mean = min(m for _, m, _, _ in means)
        best_sheets = [(sref, tcol, rcol) for sref, m, tcol, rcol in means if abs(m - best_mean) < 1e-9]
        assert len(best_sheets) == 1, f"Non-unique min mean Temp: {best_sheets}"
        sref, tcol, rcol = best_sheets[0]
        d = await ex.call("origin_sheet_ops", {
            "action": "read", "sheet_ref": sref, "cols": [rcol], "start_row": 0, "max_rows": 1000,
        })
        rhs = [v for r in d.get("rows") or [] if (v := _num(r.get(rcol))) is not None]
        return str(int(round(max(rhs) - min(rhs))))

    if idx == 2:
        # Discover SpecBook worksheet and confirm it really contains a YErr role column
        ins = await ex.call("origin_inspect", {"target": "worksheet", "name": "SpecBook"})
        desigs = {str(c.get("designation") or "") for c in ins.get("columns") or []}
        assert "YErr" in desigs, f"SpecBook expected a YErr column, got designations {desigs}"
        # Confirm role mapping: YErr designation corresponds to lowercase recipe role 'yerr'
        role = "yerr" if "YErr" in desigs else ""
        d = await ex.call("origin_plot", {"plot_type": "list"})
        recipes = d.get("recipes") or []
        cnt = sum(
            1 for r in recipes
            if "y" in (r.get("requires") or [])
            and role in (r.get("requires") or [])
            and bool(r.get("supports_multi_y"))
        )
        return str(cnt)

    if idx == 3:
        q = str(manifest["template_query"])
        p1 = await ex.call("origin_search_templates", {
            "query": q, "limit": 20, "offset": 0, "include_internal": False,
        })
        p2 = await ex.call("origin_search_templates", {
            "query": q, "limit": 20, "offset": 20, "include_internal": False,
        })
        assert p2.get("items"), f"Template page 2 empty for query={q!r}, total={p2.get('total')}"
        if p1.get("items"):
            assert p1["items"][0]["name"] != p2["items"][0]["name"], "offset=20 did not advance page"
        return str(p2["items"][0]["name"])

    if idx == 4:
        qsub = str(manifest["fit_query"])
        req = list(manifest["fit_params"])
        d = await ex.call("origin_fit", {"model": "list", "query": qsub})
        models = d.get("models") or []
        matched = [
            m for m in models
            if qsub.casefold() in str(m.get("name") or "").casefold()
            and all(p in (m.get("params") or []) for p in req)
        ]
        assert len(matched) == 1, f"Expected unique fit model match, got {[m.get('name') for m in matched]}"
        return str(matched[0]["name"])

    if idx == 5:
        wl = await ex.call("origin_list_windows", {"kind": "graph", "limit": 100})
        hits: list[dict[str, Any]] = []
        for w in wl.get("items") or []:
            ins = await ex.call("origin_inspect", {"target": "graph", "name": w["name"]})
            if int(ins.get("n_layers") or 0) <= 1:
                continue
            for layer in ins.get("layers") or []:
                if str(layer.get("y_scale") or "").casefold() == "log10":
                    hits.append(layer)
                    break
        assert len(hits) == 1, f"Expected exactly one multi-layer graph with log10 y axis, got {len(hits)}"
        dr = hits[0]["plots"][0]["data_range"]
        assert dr, "Expected non-empty data_range on log10 layer first plot"
        return str(dr)

    if idx == 6:
        ins = await ex.call("origin_inspect", {"target": "worksheet", "name": "SpecBook"})
        sref = ins["sheet_ref"]
        pcol = _col_for_long_name(ins, "PeakA")
        xcol = _col_for_long_name(ins, "Wavenumber")
        assert pcol and xcol, f"PeakA/Wavenumber columns not found in {ins.get('columns')}"
        rows_all: list[dict[str, Any]] = []
        start = 0
        for _ in range(10):
            d = await ex.call("origin_sheet_ops", {
                "action": "read", "sheet_ref": sref, "cols": [pcol, xcol],
                "start_row": start, "max_rows": 20,
            })
            rows_all.extend(d.get("rows") or [])
            nxt = d.get("next_start_row")
            if nxt is None or len(rows_all) >= 20:
                break
            start = int(nxt)
        window = rows_all[10:20]
        assert len(window) == 10, f"Expected 10 rows in 11..20 window, got {len(window)}"
        pvals = [_num(r.get(pcol)) for r in window]
        assert all(v is not None for v in pvals), "Non-numeric PeakA in target window"
        mx = max(pvals)  # type: ignore[type-var]
        winners = [r for r, v in zip(window, pvals) if v == mx]
        assert len(winners) == 1, "PeakA max in rows 11..20 is not unique"
        wv = float(winners[0][xcol])
        return str(int(round(wv))) if abs(wv - round(wv)) < 1e-9 else f"{wv:g}"

    if idx == 7:
        wl = await ex.call("origin_list_windows", {"kind": "matrix", "limit": 50})
        assert wl.get("items"), "Expected a matrix in fixture project"
        mname = wl["items"][0]["name"]
        ins = await ex.call("origin_inspect", {"target": "matrix", "name": f"[{mname}]1"})
        shape = ins["shape"]
        rows, cols = int(shape[0]), int(shape[1])
        x1, x2, y1, y2 = (float(v) for v in ins["xymap"])
        dx = (x2 - x1) / (cols - 1)
        dy = (y2 - y1) / (rows - 1)
        prod = dx * dy
        return str(int(round(prod))) if abs(prod - round(prod)) < 1e-9 else f"{prod:.4f}".rstrip("0").rstrip(".")

    if idx == 8:
        ins = await ex.call("origin_inspect", {"target": "graph", "name": "SimpleScatter"})
        l1 = next(l for l in ins["layers"] if int(l["layer"]) == 1)
        dr = str(l1["plots"][0].get("data_range") or "")
        assert dr, "SimpleScatter first plot has empty data_range"
        ycol = _parse_y_col_from_data_range(dr)
        sref = _parse_source_sheet_from_data_range(dr)
        wins = await ex.call("origin_inspect", {"target": "worksheet", "name": sref})
        matches = [c for c in (wins.get("columns") or []) if str(c["col"]).upper() == ycol.upper()]
        assert len(matches) == 1, f"Column {ycol} not uniquely found in {sref}"
        units = str(matches[0].get("units") or "")
        assert units, f"Column {ycol} has empty units"
        return units

    if idx == 9:
        names = await _book_sheet_names(ex, "ThermoBook")
        peaks: list[tuple[str, float]] = []
        for sname in names:
            sref = f"ThermoBook!{sname}"
            ins = await ex.call("origin_inspect", {"target": "worksheet", "name": sref})
            dcol = _col_for_long_name(ins, "Day")
            tcol = _col_for_long_name(ins, "Temp")
            if not dcol or not tcol:
                continue
            pairs = await _read_all_pairs(ex, sref, dcol, tcol)
            odd_temps: list[float] = []
            for dv, tv in pairs:
                dn, tn = _num(dv), _num(tv)
                if dn is None or tn is None:
                    continue
                if float(dn) % 2 == 1:
                    odd_temps.append(tn)
            if not odd_temps:
                continue
            peaks.append((sname, max(odd_temps)))
        assert peaks, "No non-empty monthly sheets with odd Day values found"
        best_val = max(v for _, v in peaks)
        winners = [s for s, v in peaks if abs(v - best_val) < 1e-9]
        assert len(winners) == 1, f"Non-unique winner for odd-day max Temp: {winners}"
        wins = await ex.call("origin_inspect", {"target": "worksheet", "name": f"ThermoBook!{winners[0]}"})
        return str(wins["sheet_name"])

    if idx == 10:
        ins = await ex.call("origin_inspect", {"target": "graph", "name": "SpecMultiLayer", "layer": 1})
        l1 = next(l for l in ins["layers"] if int(l["layer"]) == 1)
        yt = str(l1.get("y_title") or "")
        assert yt.endswith("A"), f"Expected y_title ending with 'A', got {yt!r}"
        txt = await ex.call("read_resource", {"uri": "origin://cheatsheet"})
        assert "\\g(a)" in txt and "α" in txt, "Cheatsheet must document \\g(a) -> α"
        return yt[:-1] + "\\g(a)"

    raise ValueError(f"Unknown question index {idx}")


async def solve_reference(idx: int, ex: ReadOnlyMCPExecutor, manifest: dict[str, Any]) -> str:
    return await solve_qa(idx, ex, manifest)


# ---------------------------------------------------------------------------
# Text answer normalization & LLM agent runners
# ---------------------------------------------------------------------------


def extract_text_answer(text: str, expected: str = "") -> str:
    s = (text or "").strip()
    s = re.sub(r"^(?:答案|Answer)\s*(?:是|为)?\s*[:：]\s*", "", s, flags=re.IGNORECASE).strip()
    if s.startswith("```"):
        m = re.search(r"```(?:\w*\n)?(.*?)```", s, flags=re.DOTALL)
        if m:
            s = m.group(1).strip()
    s = s.rstrip("。").strip()
    s = s.strip("`").strip("*").strip('"').strip("'").strip()
    # If model gave a short explanation on one line and final value on the last line, take last non-empty line
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    if len(lines) > 1:
        last = lines[-1].strip("`").strip("*").strip('"').strip("'").rstrip("。").strip()
        if len(last) <= 120:
            s = last
    # Expected-aware integer normalization ('115.0' -> '115' when expected is '115')
    exp_s = (expected or "").strip()
    if exp_s and re.fullmatch(r"-?\d+", exp_s):
        try:
            f = float(s)
            if f.is_integer():
                return str(int(f))
        except ValueError:
            pass
    try:
        f = float(s)
        if f.is_integer() and "." not in s.lower().split("e")[0]:
            return str(int(f))
        return s
    except ValueError:
        pass
    return s


def tool_specs_openai(tools: list[Any]) -> list[dict[str, Any]]:
    specs = []
    for t in tools:
        if t.name in READ_ONLY_TOOLS:
            specs.append({"type": "function", "function": {
                "name": t.name, "description": t.description or "", "parameters": t.input_schema,
            }})
    specs.append({"type": "function", "function": {
        "name": "read_resource",
        "description": "Read a read-only MCP resource by URI (allowed URIs: origin://cheatsheet, origin://recipes). Returns text/JSON.",
        "parameters": {"type": "object", "properties": {"uri": {"type": "string", "enum": sorted(READ_ONLY_RESOURCES)}}, "required": ["uri"]},
    }})
    return specs


async def run_openai_model(model: str, qa: list[tuple[str, str]], ex: ReadOnlyMCPExecutor, server: Any) -> list[dict[str, Any]]:
    try:
        import openai
    except ImportError as exc:
        raise RuntimeError(
            "未安装 openai Python SDK，无法运行 OpenAI 评测。请先执行 `uv pip install openai` "
            "（或在临时虚拟环境安装 openai），然后重试；仅做本地确定性校验请用 --verify（无需 API Key / openai 包）。"
        ) from exc

    client = openai.AsyncOpenAI(
        api_key=os.environ.get("OPENAI_API_KEY"),
        base_url=os.environ.get("OPENAI_BASE_URL") or None,
    )
    tools_raw = await server.list_tools()
    tools = tool_specs_openai(tools_raw)
    system = (server.instructions or "") + "\n\n" + EVAL_SYSTEM_SUFFIX
    out = []
    for i, (q, expected) in enumerate(qa, 1):
        ex.reset_counter()
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": q},
        ]
        final_text = ""
        t0 = time.time()
        for _turn in range(30):
            resp = await client.chat.completions.create(model=model, messages=messages, tools=tools, tool_choice="auto")
            msg = resp.choices[0].message
            if msg.tool_calls:
                messages.append({
                    "role": "assistant", "content": msg.content or "",
                    "tool_calls": [{"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}} for tc in msg.tool_calls],
                })
                for tc in msg.tool_calls:
                    fname = tc.function.name
                    try:
                        fargs = json.loads(tc.function.arguments or "{}")
                        result = await ex.call(fname, fargs)
                        result_str = json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result
                    except Exception as exc:  # noqa: BLE001
                        result_str = f"Error: {exc}"
                    if len(result_str) > 20000:
                        result_str = result_str[:20000] + "\n...[truncated]"
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": result_str})
                continue
            final_text = msg.content or ""
            break
        pred = extract_text_answer(final_text, expected)
        out.append({
            "index": i, "question": q, "expected": expected, "raw": final_text,
            "predicted": pred, "ok": pred == expected,
            "seconds": round(time.time() - t0, 1), "tool_calls": ex.tool_calls,
        })
    return out


async def run_anthropic_model(model: str, qa: list[tuple[str, str]], ex: ReadOnlyMCPExecutor, server: Any) -> list[dict[str, Any]]:
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError(
            "未安装 anthropic Python SDK，无法运行 Anthropic 评测。请先执行 `uv pip install anthropic`，然后重试；"
            "仅做本地确定性校验请用 --verify（无需 API Key / anthropic 包）。"
        ) from exc

    client = anthropic.AsyncAnthropic(
        api_key=os.environ.get("ANTHROPIC_API_KEY"),
        base_url=os.environ.get("ANTHROPIC_BASE_URL") or None,
    )
    tools_raw = await server.list_tools()
    tools = []
    for t in tools_raw:
        if t.name in READ_ONLY_TOOLS:
            tools.append({"name": t.name, "description": t.description or "", "input_schema": t.input_schema})
    tools.append({
        "name": "read_resource",
        "description": "Read a read-only MCP resource by URI (allowed URIs: origin://cheatsheet, origin://recipes). Returns text/JSON.",
        "input_schema": {"type": "object", "properties": {"uri": {"type": "string", "enum": sorted(READ_ONLY_RESOURCES)}}, "required": ["uri"]},
    })
    system = (server.instructions or "") + "\n\n" + EVAL_SYSTEM_SUFFIX
    out = []
    for i, (q, expected) in enumerate(qa, 1):
        ex.reset_counter()
        messages: list[dict[str, Any]] = [{"role": "user", "content": q}]
        final_text = ""
        t0 = time.time()
        for _turn in range(30):
            resp = await client.messages.create(model=model, max_tokens=4096, system=system, tools=tools, messages=messages)
            blocks = list(resp.content)
            tool_uses = [b for b in blocks if getattr(b, "type", "") == "tool_use"]
            texts = [b.text for b in blocks if getattr(b, "type", "") == "text"]
            if tool_uses:
                messages.append({"role": "assistant", "content": [b.model_dump() for b in blocks]})
                results = []
                for tu in tool_uses:
                    is_err = False
                    try:
                        result = await ex.call(tu.name, dict(tu.input or {}))
                        result_str = json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result
                    except Exception as exc:  # noqa: BLE001
                        result_str = f"Error: {exc}"
                        is_err = True
                    if len(result_str) > 20000:
                        result_str = result_str[:20000] + "\n...[truncated]"
                    item: dict[str, Any] = {"type": "tool_result", "tool_use_id": tu.id, "content": result_str}
                    if is_err:
                        item["is_error"] = True
                    results.append(item)
                messages.append({"role": "user", "content": results})
                continue
            final_text = "\n".join(texts)
            break
        pred = extract_text_answer(final_text, expected)
        out.append({
            "index": i, "question": q, "expected": expected, "raw": final_text,
            "predicted": pred, "ok": pred == expected,
            "seconds": round(time.time() - t0, 1), "tool_calls": ex.tool_calls,
        })
    return out


async def main_async(args: argparse.Namespace) -> int:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    fixture_file = Path(manifest["fixture_file"])
    if not fixture_file.is_absolute():
        fixture_file = HERE.parent / fixture_file
    if not fixture_file.exists():
        raise SystemExit(f"Fixture project not found: {fixture_file}. Run `uv run python evals/prepare_eval_fixture.py` first.")

    qa = load_qa()
    if len(qa) != 10:
        raise SystemExit(f"Expected 10 QA pairs in {XML_PATH}, found {len(qa)}")

    pre_pids = set(origin_pids())
    os.environ["ORIGIN_MCP_MODE"] = "new"
    bridge = OriginBridge()
    server = create_server(bridge=bridge)
    rc = 0
    pid_leak = False
    try:
        st = await bridge.call("session.action", {"action": "connect", "mode": "new", "visible": bool(args.visible)}, timeout=180.0)
        print(f"Dedicated evaluation Origin started: pid={st['origin_pid']} (owned={st['owned']})")
        # Open fixture project in this dedicated owned Origin instance
        await bridge.call("project.op", {"action": "open", "file": str(fixture_file), "discard_unsaved": True}, timeout=180.0)
        ex = ReadOnlyMCPExecutor(server)

        if args.verify or (not args.model):
            results = []
            for i, (q, expected) in enumerate(qa, 1):
                ex.reset_counter()
                t0 = time.time()
                pred = await solve_qa(i, ex, manifest)
                ok = pred == expected
                results.append({
                    "index": i, "question": q, "expected": expected, "predicted": pred,
                    "ok": ok, "seconds": round(time.time() - t0, 2), "tool_calls": ex.tool_calls,
                })
                print(f"[{'PASS' if ok else 'FAIL'}] Q{i}: expected={expected!r} predicted={pred!r}")
            passed = sum(1 for r in results if r["ok"])
            avg_calls = round(sum(r["tool_calls"] for r in results) / len(results), 2)
            avg_secs = round(sum(r["seconds"] for r in results) / len(results), 2)
            print(f"Ground-truth verification: {passed}/{len(qa)} passed (avg_tool_calls={avg_calls}, avg_seconds={avg_secs})")
            out_dir = HERE / "output"
            out_dir.mkdir(exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            (out_dir / f"eval_verify_{ts}.json").write_text(
                json.dumps({"mode": "verify", "passed": passed, "total": len(qa), "avg_tool_calls": avg_calls, "results": results}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            rc = 0 if passed == len(qa) else 1
        else:
            try:
                if args.provider == "anthropic":
                    results = await run_anthropic_model(args.model, qa, ex, server)
                else:
                    results = await run_openai_model(args.model, qa, ex, server)
            except RuntimeError as exc:
                print(f"LLM eval error: {exc}")
                rc = 2
            else:
                passed = sum(1 for r in results if r["ok"])
                avg_calls = round(sum(r["tool_calls"] for r in results) / len(results), 2)
                avg_secs = round(sum(r["seconds"] for r in results) / len(results), 2)
                ts = time.strftime("%Y%m%d_%H%M%S")
                out_dir = HERE / "output"
                out_dir.mkdir(exist_ok=True)
                out_file = out_dir / f"eval_results_{args.provider}_{ts}.json"
                out_file.write_text(
                    json.dumps({
                        "model": args.model, "provider": args.provider, "passed": passed, "total": len(qa),
                        "avg_tool_calls": avg_calls, "avg_seconds": avg_secs, "results": results,
                    }, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                for r in results:
                    print(f"[{'PASS' if r['ok'] else 'FAIL'}] Q{r['index']}: expected={r['expected']!r} predicted={r['predicted']!r} ({r['seconds']}s, calls={r['tool_calls']})")
                print(f"LLM eval ({args.model}): {passed}/{len(qa)} passed, avg_tool_calls={avg_calls}, avg_seconds={avg_secs} -> {out_file}")
                rc = 0 if passed >= max(0, args.pass_threshold) else 1
    finally:
        try:
            await bridge.call("session.close_owned", {"confirm": True}, timeout=60.0)
        except Exception as exc:
            print("Evaluation Origin close_owned note:", exc)
        await bridge.aclose()
        os.environ.pop("ORIGIN_MCP_MODE", None)
        await asyncio.sleep(1.0)
        now_pids = set(origin_pids())
        if now_pids != pre_pids:
            pid_leak = True
            print(f"WARNING: Origin PID set differs after eval: now={now_pids}, pre={pre_pids}")
    if pid_leak and (args.verify or not args.model):
        return 2
    return rc


def main() -> None:
    p = argparse.ArgumentParser(description="origin-mcp read-only evaluation runner")
    p.add_argument("--verify", action="store_true", help="Verify ground-truth answers locally with deterministic read-only reference solvers (no API key needed)")
    p.add_argument("--provider", choices=("openai", "anthropic"), default=os.environ.get("EVAL_PROVIDER", "openai"))
    p.add_argument("--model", default=os.environ.get("OPENAI_MODEL") or os.environ.get("ANTHROPIC_MODEL") or "", help="Model name for LLM eval; omit to run --verify")
    p.add_argument("--visible", action="store_true", help="Show the dedicated evaluation Origin window (default hidden to stay unobtrusive)")
    p.add_argument("--pass-threshold", type=int, default=8, help="Minimum passing questions to exit 0 in LLM mode (default 8)")
    args = p.parse_args()
    raise SystemExit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
