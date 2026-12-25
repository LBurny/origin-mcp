"""Read-only evaluation runner for origin-mcp.

Modes:
1. Ground-truth verification (no LLM API key needed, deterministic):
       uv run python evals/run_evals.py --verify
   Runs a read-only reference solver for each of the 10 questions in evaluation.xml
   through real MCP server tools (read-only enforcement active) against the fixture
   project opened in a dedicated mode='new' Origin instance, and checks that every
   answer in evaluation.xml matches EXACTLY.

2. Real LLM agent evaluation (requires an API key):
       set OPENAI_API_KEY=... (and optionally OPENAI_BASE_URL / OPENAI_MODEL)
       uv run python evals/run_evals.py --model gpt-4o
   or Anthropic:
       set ANTHROPIC_API_KEY=...
       uv run python evals/run_evals.py --provider anthropic --model claude-sonnet-4-5

   The LLM is given ONLY read-only tools and read-only resources. Every tool call
   is validated against a strict read-only allowlist BEFORE execution, so evaluation
   is non-destructive and idempotent on the opened fixture project.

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


def load_qa() -> list[tuple[str, str]]:
    root = ET.parse(XML_PATH).getroot()
    pairs = []
    for qp in root.findall("qa_pair"):
        q = (qp.findtext("question") or "").strip()
        a = (qp.findtext("answer") or "").strip()
        pairs.append((q, a))
    return pairs


# Strict read-only policy enforced for EVERY call made during evaluation
READ_ONLY_TOOLS = {"origin_list_windows", "origin_inspect", "origin_search_templates", "origin_session", "origin_plot", "origin_sheet_ops"}
READ_ONLY_RESOURCES = {"origin://cheatsheet", "origin://recipes"}


def assert_read_only_call(name: str, args: dict[str, Any]) -> None:
    if name == "read_resource":
        uri = str(args.get("uri") or "")
        if uri not in READ_ONLY_RESOURCES:
            raise RuntimeError(f"Read-only policy blocked resource URI: {uri}")
        return
    if name not in READ_ONLY_TOOLS:
        raise RuntimeError(f"Read-only policy blocked tool '{name}'")
    if name == "origin_session" and str(args.get("action", "status")) != "status":
        raise RuntimeError("Read-only policy only allows origin_session(action='status')")
    if name == "origin_plot" and str(args.get("plot_type", "")).strip().casefold() not in ("list", "catalog"):
        raise RuntimeError("Read-only policy only allows origin_plot(plot_type='list')")
    if name == "origin_sheet_ops" and str(args.get("action", "")).strip().casefold() not in ("read", "read_data"):
        raise RuntimeError("Read-only policy only allows origin_sheet_ops(action='read')")
    if name == "origin_inspect":
        # Force preview off so inspection doesn't even write temporary preview PNG files
        args = dict(args)
        args["preview"] = False


class ReadOnlyMCPExecutor:
    def __init__(self, server: Any) -> None:
        self.server = server

    async def call(self, name: str, args: dict[str, Any]) -> Any:
        args = dict(args or {})
        assert_read_only_call(name, args)
        if name == "read_resource":
            return await self._read_resource_text(str(args["uri"]))
        if name == "origin_inspect":
            args["preview"] = False
        res = await self.server.call_tool(name, args)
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
# Deterministic read-only reference solvers for --verify mode
# ---------------------------------------------------------------------------

async def solve_reference(idx: int, ex: ReadOnlyMCPExecutor, manifest: dict[str, Any]) -> str:
    if idx == 1:
        d = await ex.call("read_resource", {"uri": "origin://recipes"})
        data = json.loads(d) if isinstance(d, str) else d
        return str(sum(1 for r in data["recipes"] if r["category"] == "bar_column" and r["supports_multi_y"]))
    if idx == 2:
        d = json.loads(await ex.call("read_resource", {"uri": "origin://recipes"}))
        return str(sum(1 for r in d["recipes"] if "yerr" in r["requires"]))
    if idx == 3:
        d = json.loads(await ex.call("read_resource", {"uri": "origin://recipes"}))
        return str(sum(1 for r in d["recipes"] if r["category"] == "polar_special" and not r["supports_multi_y"]))
    if idx == 4:
        d = json.loads(await ex.call("read_resource", {"uri": "origin://recipes"}))
        keys = [r["key"] for r in d["recipes"] if r["category"] == "statistical" and "color" in r["requires"] and not r["supports_multi_y"]]
        assert len(keys) == 1
        return str(keys[0])
    if idx == 5:
        d = await ex.call("origin_search_templates", {"query": "ternary", "limit": 20})
        return str(d["items"][0]["name"])
    if idx == 6:
        d = await ex.call("origin_search_templates", {"query": "windrose"})
        return str(d["total"])
    if idx == 7:
        txt = await ex.call("read_resource", {"uri": "origin://cheatsheet"})
        m = re.search(r"`\\g\(l\)`\s*->\s*λ", txt)
        assert m, "Expected \\g(l) -> λ mapping in cheatsheet"
        return "\\g(l)"
    if idx == 8:
        wl = await ex.call("origin_list_windows", {"kind": "workbook", "limit": 50})
        books = {w["name"] for w in wl["items"]}
        assert "ThermoBook" in books
        # Discover sheets via worksheet inspection and sheet read on candidates
        best: tuple[str, float] | None = None
        for sheet_candidate in ("Jan_Data", "Feb_Data", "1"):
            try:
                rows_d = await ex.call("origin_sheet_ops", {
                    "action": "read", "sheet_ref": f"ThermoBook!{sheet_candidate}", "cols": ["B"], "max_rows": 200,
                })
                vals = [r["B"] for r in rows_d.get("rows", []) if isinstance(r.get("B"), (int, float))]
                if not vals:
                    continue
                ins = await ex.call("origin_inspect", {"target": "worksheet", "name": f"ThermoBook!{sheet_candidate}"})
                sname = str(ins["sheet_name"])
                mx = max(vals)
                if best is None or mx > best[1]:
                    best = (sname, mx)
            except Exception:
                continue
        assert best is not None
        return best[0]
    if idx == 9:
        ins_all = await ex.call("origin_inspect", {"target": "graph", "name": "SpecMultiLayer"})
        ins_l1 = await ex.call("origin_inspect", {"target": "graph", "name": "SpecMultiLayer", "layer": 1})
        n_layers = int(ins_all["n_layers"])
        l1_plots = next(l for l in ins_l1["layers"] if l["layer"] == 1)["n_plots"]
        return str(n_layers + int(l1_plots))
    if idx == 10:
        wl = await ex.call("origin_list_windows", {"kind": "matrix", "limit": 50})
        assert wl["items"], "Expected a matrix in fixture project"
        mname = wl["items"][0]["name"]
        ins = await ex.call("origin_inspect", {"target": "matrix", "name": f"[{mname}]1"})
        val = float(ins["z_min"]) + float(ins["z_max"])
        return str(int(val)) if val.is_integer() else str(round(val, 6))
    raise ValueError(f"Unknown question index {idx}")


# ---------------------------------------------------------------------------
# LLM agent runners
# ---------------------------------------------------------------------------

def extract_text_answer(text: str) -> str:
    s = (text or "").strip()
    s = re.sub(r"^(答案|Answer)\s*[:：]\s*", "", s, flags=re.IGNORECASE).strip()
    if "```" in s:
        m = re.search(r"```(?:\w+)?\n?(.*?)```", s, flags=re.DOTALL)
        if m:
            s = m.group(1).strip()
    s = s.strip("`").strip("*").strip('"').strip("'").strip()
    # If model gave a short explanation on one line and final value on the last line, take last non-empty line
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    if len(lines) > 1:
        last = lines[-1].strip("`").strip("*").strip('"').strip("'").strip()
        if len(last) <= 60:
            s = last
    # Numeric normalization (e.g. '8.0' vs '8')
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
    import openai

    client = openai.AsyncOpenAI(
        api_key=os.environ.get("OPENAI_API_KEY"),
        base_url=os.environ.get("OPENAI_BASE_URL") or None,
    )
    tools_raw = await server.list_tools()
    tools = tool_specs_openai(tools_raw)
    system = (
        "You are answering evaluation questions using ONLY the provided read-only MCP tools and read_resource. "
        "Do not attempt any write/modify tools (they are blocked). Give concise answers ending with the exact single requested value."
    )
    out = []
    for i, (q, expected) in enumerate(qa, 1):
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": q},
        ]
        final_text = ""
        t0 = time.time()
        for _turn in range(20):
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
        pred = extract_text_answer(final_text)
        out.append({"index": i, "question": q, "expected": expected, "raw": final_text, "predicted": pred, "ok": pred == expected, "seconds": round(time.time() - t0, 1)})
    return out


async def run_anthropic_model(model: str, qa: list[tuple[str, str]], ex: ReadOnlyMCPExecutor, server: Any) -> list[dict[str, Any]]:
    import anthropic

    client = anthropic.AsyncAnthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))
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
    system = (
        "You are answering evaluation questions using ONLY the provided read-only MCP tools and read_resource. "
        "Do not attempt any write/modify tools (they are blocked). Give concise answers ending with the exact single requested value."
    )
    out = []
    for i, (q, expected) in enumerate(qa, 1):
        messages: list[dict[str, Any]] = [{"role": "user", "content": q}]
        final_text = ""
        t0 = time.time()
        for _turn in range(20):
            resp = await client.messages.create(model=model, max_tokens=2000, system=system, tools=tools, messages=messages)
            blocks = list(resp.content)
            tool_uses = [b for b in blocks if getattr(b, "type", "") == "tool_use"]
            texts = [b.text for b in blocks if getattr(b, "type", "") == "text"]
            if tool_uses:
                messages.append({"role": "assistant", "content": [b.model_dump() for b in blocks]})
                results = []
                for tu in tool_uses:
                    try:
                        result = await ex.call(tu.name, dict(tu.input or {}))
                        result_str = json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result
                    except Exception as exc:  # noqa: BLE001
                        result_str = f"Error: {exc}"
                    if len(result_str) > 20000:
                        result_str = result_str[:20000] + "\n...[truncated]"
                    results.append({"type": "tool_result", "tool_use_id": tu.id, "content": result_str})
                messages.append({"role": "user", "content": results})
                continue
            final_text = "\n".join(texts)
            break
        pred = extract_text_answer(final_text)
        out.append({"index": i, "question": q, "expected": expected, "raw": final_text, "predicted": pred, "ok": pred == expected, "seconds": round(time.time() - t0, 1)})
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
    try:
        st = await bridge.call("session.action", {"action": "connect", "mode": "new", "visible": bool(args.visible)}, timeout=180.0)
        print(f"Dedicated evaluation Origin started: pid={st['origin_pid']} (owned={st['owned']})")
        # Open fixture project in this dedicated owned Origin instance
        await bridge.call("project.op", {"action": "open", "file": str(fixture_file), "discard_unsaved": True}, timeout=180.0)
        ex = ReadOnlyMCPExecutor(server)

        if args.verify or (not args.model):
            results = []
            for i, (q, expected) in enumerate(qa, 1):
                pred = await solve_reference(i, ex, manifest)
                ok = pred == expected
                results.append({"index": i, "question": q, "expected": expected, "predicted": pred, "ok": ok})
                print(f"[{'PASS' if ok else 'FAIL'}] Q{i}: expected={expected!r} predicted={pred!r}")
            passed = sum(1 for r in results if r["ok"])
            print(f"Ground-truth verification: {passed}/{len(qa)} passed")
            return 0 if passed == len(qa) else 1

        if args.provider == "anthropic":
            results = await run_anthropic_model(args.model, qa, ex, server)
        else:
            results = await run_openai_model(args.model, qa, ex, server)
        passed = sum(1 for r in results if r["ok"])
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_file = HERE / f"eval_results_{args.provider}_{ts}.json"
        out_file.write_text(json.dumps({"model": args.model, "provider": args.provider, "passed": passed, "total": len(qa), "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
        for r in results:
            print(f"[{'PASS' if r['ok'] else 'FAIL'}] Q{r['index']}: expected={r['expected']!r} predicted={r['predicted']!r} ({r['seconds']}s)")
        print(f"LLM eval ({args.model}): {passed}/{len(qa)} passed -> {out_file}")
        return 0 if passed >= max(0, args.pass_threshold) else 1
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
            print(f"WARNING: Origin PID set differs after eval: now={now_pids}, pre={pre_pids}")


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
