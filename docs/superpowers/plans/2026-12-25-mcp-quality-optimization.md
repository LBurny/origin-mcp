# MCP Quality Optimization Implementation Plan

> **For agentic workers:** Implement this plan in the current session. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Optimize origin-mcp per mcp-builder best practices (schema/context efficiency, response transparency, error & annotation accuracy, bridge timeout recovery, MCP prompts, multi-hop evals) while keeping all 18 tool names and 291 existing parameter names backward-compatible.

**Architecture:** Parent MCP process (`MCPServer` from `mcp>=2.4.1`) keeps all tools registered via `register_tool` with `structured_output=False` and `CallToolResult` carrying compact JSON text + `structured_content` + optional PNG `Image` blocks. Origin COM stays isolated in the single-threaded `host_worker.py` child; `OriginBridge` serializes command dispatch, tracks active host requests independently of caller timeouts, and owns safe host-process restart.

**Tech Stack:** Python 3.12, `mcp==2.4.1` (`MCPServer`, `mcp_types`), Pydantic v2 (`Annotated[..., Field(...)]`), pytest, `originpro` COM (integration/evals only).

## Global Constraints

- Public surface: exactly 18 MCP tools (same names) + 2 resources (`origin://cheatsheet`, `origin://recipes`) + 4 new MCP prompts. No existing tool parameter removed or renamed.
- Every tool parameter keeps a top-level non-empty `description` in `inputSchema.properties` (`test_every_tool_parameter_has_description_and_pagination_constraints`).
- Read-only trio `origin_list_windows`, `origin_inspect`, `origin_search_templates` keep `read_only_hint=True`, `destructive_hint=False`, `idempotent_hint=True`. `origin_labtalk` and `origin_sheet_ops` keep `destructive_hint=True`. `is_error=True` semantics preserved.
- COM / `originpro` imported only in host child domain modules; parent `tools_*.py` / `bridge.py` / `server.py` never import `originpro`.
- Never close/kill a user's pre-existing Origin; never kill `Origin64.exe` from bridge recovery (`proc.kill()` only ever targets our own Python host child process). Never discard unsaved work silently.
- Never print to stdout in server/child code. Avoid `\f` form-feed escapes: Origin font escapes must be written `"\\f:"` in Python strings. Scan changed files for `"\x0c"`.
- Use `.venv/Scripts/python.exe` directly (do not run bare `python` or `uv run` while origin-mcp.exe might be running).
- Integration/eval scripts must record `pre_pids = origin_pids()` and end with `origin_pids() == pre_pids`.
- No git commit or push (user did not request it).

---

### Task 1: Schema Normalization, Compact JSON, Brief Recipe Catalog, and Description Slimming

**Files:**
- Modify: `src/origin_mcp/tools_common.py` (add `strip_null_defaults`, tighten `ColumnRefArg`/`SheetRefArg`/`SheetArg` descriptions)
- Modify: `src/origin_mcp/formatting.py:15-30` (`ok_result` compact JSON text)
- Modify: `src/origin_mcp/server.py:51-130` (post-registration schema normalization on `mcp._tool_manager.list_tools()` `.parameters`; compact `origin://recipes` JSON)
- Modify: `src/origin_mcp/tools_plot.py:60-165` (`origin_plot` description without inline 57-item dump, add `verbose: bool = False`, brief recipe items)
- Modify: `src/origin_mcp/tools_session.py`, `src/origin_mcp/tools_data.py`, `src/origin_mcp/tools_analysis.py`, `src/origin_mcp/tools_style.py`, `src/origin_mcp/tools_io.py` (tighten overly repetitive tool/param descriptions without removing constraints/examples)
- Test: `tests/test_mcp_quality.py` (new), `tests/test_tools_unit.py`, `tests/test_mcp_wire.py`

**Interfaces:**
- Produces:
  - `strip_null_defaults(schema: dict[str, Any]) -> dict[str, Any]` in `tools_common.py`: recursively removes `"default": null` entries from dicts (keeps non-null `default`), does not mutate input, leaves `description` and `anyOf`/`type` intact.
  - `brief_recipe_item(r: dict[str, Any]) -> dict[str, Any]` in `tools_plot.py`: returns `{"key", "label_zh", "category", "requires", "supports_multi_y"}`.
  - `origin_plot` new optional parameter `verbose: Annotated[bool, Field(description="plot_type='list' 时是否返回完整字段（aliases/source/notes）。默认 False 返回精简字段以节省上下文。")] = False`.
  - `origin_plot(plot_type='list')` returns `{"count": len(cat), "categories": all_cats, "recipes": [...], "verbose": verbose}` (all matching items returned, no default truncation; `count` stays 57 by default).

- [ ] **Step 1: Write failing tests in `tests/test_mcp_quality.py`**

Test cases to write (using `create_server()` without bridge; never starts Origin):
- `strip_null_defaults` drops nested `{"default": None}` and keeps `{"default": True}` and descriptions.
- `ok_result({"a": 1, "b": "散点"})`: `json.loads(res.content[0].text) == res.structured_content`, `"\n" not in res.content[0].text`, `res.structured_content == {"a": 1, "b": "散点"}`.
- `origin_plot(plot_type='list')`: `count == 57`, `recipes[0]` keys subset of brief keys (`aliases` not in `recipes[0]`), `any(r["key"] == "violin" ...)`; `verbose=True` has `aliases` and `notes`; `query='heatmap'` filters and keeps brief fields.
- Schema budget: serialize `[t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]` with `ensure_ascii=False`; assert `len(blob) < 42000` and `len(tools) == 18` and every param has top-level non-empty `description`, and no property schema has `"default": None`. Also assert `"plot_type"` schema description and `origin_plot` description do not inline all 57 keys (`"windrose" in plot_desc and "ribbon_3d" in plot_desc` replaced by short category examples, assert `len(origin_plot_desc) < 700`).

- [ ] **Step 2: Run new tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mcp_quality.py -v`
Expected: FAIL (`ImportError` for `strip_null_defaults` / missing `verbose` / size budget).

- [ ] **Step 3: Implement minimal code**

`tools_common.py`:
```python
def strip_null_defaults(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: strip_null_defaults(v) for k, v in schema.items() if not (k == "default" and v is None)}
    if isinstance(schema, list):
        return [strip_null_defaults(v) for v in schema]
    return schema
```
Tighten shared `Field` descriptions:
- `SheetRefArg`: `"工作表完整引用，如 '[Book1]1'（优先于 book/sheet）。"`
- `SheetArg`: `"工作表名或 1 基序号（配合 book 使用）。"`
- `ColumnRefArg`: `"列引用：列字母 'A'、1 基列号或列长名。"`

`formatting.py` `ok_result` line 18:
`text=json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)`

`server.py` after all `register_*_tools` calls (before resources is fine):
```python
    for t in mcp._tool_manager.list_tools():
        t.parameters = strip_null_defaults(t.parameters)
```
`origin://recipes` body `json.dumps(..., ensure_ascii=False, separators=(",", ":"))`.

`tools_plot.py`:
- `origin_plot` `description` ~400 chars: explains native graph + PNG preview, representative types, `plot_type='list'` local query with `query`/`category` filters (`verbose=True` full fields), `matrix` for matrix plots, `template` for custom, `target_graph` for overlay, default style + `style_preset`.
- `plot_type` Field description shortened (~110 chars).
- Add `verbose` param; in `if pt.casefold() in ("list", "catalog", "help", "?"):` build `recipes = cat if verbose else [brief_recipe_item(r) for r in cat]` and `ok_result({"count": len(cat), "categories": all_cats, "recipes": recipes, "verbose": bool(verbose)})`.

Tighten verbose tool descriptions (keep all option names and constraints, remove repeated sentences already in param Field descriptions) in `tools_style.py` (`origin_format` desc <= ~750 chars), `tools_analysis.py` (`origin_fit` desc <= ~600 chars; keep Gauss `w`/FWHM note concise), `tools_plot.py` (`origin_graph_layout`, `origin_annotate`), `tools_session.py` (`origin_session` desc <= ~280 chars), `tools_data.py` (`origin_sheet_ops` desc <= ~450 chars, mention `next_start_row`/`cols_truncated`).

- [ ] **Step 4: Run tests to verify pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mcp_quality.py tests/test_tools_unit.py tests/test_mcp_wire.py tests/test_formatting_errors.py -v`
Expected: all PASS (existing `structured_content` and `count == 57` assertions untouched and passing). Record actual `tools/list` serialized char size in test output or quick one-liner.

---

### Task 2: Inspection/Read Discoverability and Truncation Transparency

**Files:**
- Modify: `src/origin_mcp/session.py` (`list_windows` adds `sheet_names` for workbooks; `_inspect_worksheet` adds `sheet_names`, `preview_cols_shown`, `has_more_cols`, optional `note`; `_inspect_graph` plot entries add `data_range`, fix `color_rgb` to int list; add `plots_shown`, `has_more_plots` per layer)
- Modify: `src/origin_mcp/data_ops.py:395-423` (`sheet_ops` `read` adds `total_cols`, `returned_cols`, `cols_truncated`, `next_cols`, `next_start_row`)
- Modify: `src/origin_mcp/analysis_ops.py:185-200,290-292` (`list_fit_models` gains `limit: int | None = 80` param; `run_fit` list branch adds `total_matched`, `has_more`)
- Modify: `src/origin_mcp/tools_session.py` (`origin_inspect` description clarifies column/row preview limits and recommends `origin_sheet_ops(action='read')` for paging)
- Test: `tests/test_inspect_metadata.py` (new pure unit tests with fake worksheet/graph/session objects, no Origin)

**Interfaces:**
- `OriginSession._sheet_names_for_book_obj(self, wb: Any) -> list[str]`: uses `wb.obj.Layers` with `collection_count` + indexed `layers[i]` `.GetName()` (fallback `wb[i].name`); never uses `IEnumVARIANT` iteration.
- `list_windows` workbook items: `{"type": "workbook", "name", "long_name", "sheets", "sheet_names": [...]}` (matrix items unchanged).
- `_inspect_worksheet` adds:
  - `sheet_names`: names of all sheets in parent workbook.
  - `preview_cols_shown`: `shown_cols` (`min(ncols, 20)`).
  - `has_more_cols`: `bool(ncols > shown_cols)`.
  - `note`: included only when `ncols > shown_cols` or `nrows > k`, pointing to `origin_sheet_ops(action='read', sheet_ref=..., cols=[...], start_row=..., max_rows=...)`.
- `sheet_ops(action='read')` adds:
  - `total_cols`: `int(wks.cols)`; `returned_cols`: `len(c0s)`; `cols_truncated`: `bool(cols_arg is None and ncols_total > len(c0s))`.
  - `next_cols`: when `cols_truncated`, next slice of up to 30 letters starting at `len(c0s)` (helper `_col_letters_range(start0, count)` using existing `col_letter`), else `None` (or omit when not truncated — omit key or set `None`; choose omit when falsy to keep payloads small).
  - `next_start_row`: `(start_row + len(rows_out)) if (start_row + len(rows_out)) < nrows_total else None`.
- `_inspect_graph` each layer adds `plots_shown = len(plots_list)`, `has_more_plots = bool(n_plots > len(plots_list))`; each plot dict `{"plot_index", "range", "color_rgb": [int(r), int(g), int(b)] (or clean_value fallback), "data_range": str(p.obj.GetRange()) or "" (try/except "")}`. Explicitly `del` local `Plot` refs before returning (never across `expGraph`).
- `list_fit_models(session, query="", limit: int | None = 80)` returns filtered sorted list sliced to `limit` when `limit is not None` else full list; `run_fit` list branch computes `all_models = list_fit_models(session, query, limit=None)` and returns `{"models": all_models[:80], "count": min(len(all_models), 80), "total_matched": len(all_models), "has_more": len(all_models) > 80}`. Line ~530 `list_fit_models(session, query=...)` still works (default `limit=80`).

- [ ] **Step 1: Write failing tests in `tests/test_inspect_metadata.py`**

Use a `FakeWks` class (attributes `cols`, `rows`, `name`, `obj.Layers` fake indexed collection returning fake COM layers with `GetName()`, methods `to_list(i)`, `get_label(i, kind)`, `lt_range(False)`, `get_book()`) and a `FakeSession` subclassing or duck-typing `OriginSession` methods (`resolve_sheet`, `resolve_col`, `col_summary` — call real `OriginSession._inspect_worksheet(fake_self, ...)` via `OriginSession._inspect_worksheet(fake_self, ...)` passing a lightweight stub with `col_summary`, `resolve_sheet`, `_safe_sheet_ref`).
Test:
- `_inspect_worksheet` on 25-col, 10-row sheet (`sample_rows=5`) returns `preview_cols_shown == 20`, `has_more_cols is True`, `sheet_names` full list, `note` mentioning `origin_sheet_ops`, `columns` length 25, `preview[0]` has keys A..T (20 keys).
- `sheet_ops` `read` on 35-col fake session (`monkeypatch` `session.resolve_sheet` / `session.resolve_col` / `col_letter` / `clean_value`): without `cols`, `len(rows[0]) == 30`, `cols_truncated is True`, `total_cols == 35`, `returned_cols == 30`, `next_cols[0] == "AE"` (0-based col 30 = AE), `next_start_row` correct; with `cols=["AE"]`, `cols_truncated is False` and only column `AE` returned.
- `run_fit` list metadata via monkeypatched `list_fit_models` returning 95 fake models when `limit=None`: result `count == 80`, `total_matched == 95`, `has_more is True`. (Use monkeypatch on `origin_mcp.analysis_ops.list_fit_models` and fake session for `run_fit` list branch — verify `run_fit` list branch touches nothing before returning by reading `analysis_ops.py:284-302`).

- [ ] **Step 2: Run to verify fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_inspect_metadata.py -v`
Expected: FAIL on missing keys.

- [ ] **Step 3: Implement changes in `session.py`, `data_ops.py`, `analysis_ops.py`, `tools_session.py`**

Check `data_ops.py` `col_letter` import (already used at line 412). For `next_cols` compute letters for indices `len(c0s)` to `min(total_cols, len(c0s) + 30) - 1` using `col_letter(i)`.
For `_inspect_graph` `data_range` use `p.obj.GetRange()` inside try/except (verified signature `GetRange(self)` exists on `OriginExt.DataPlot`); format `color_rgb` as `[int(v) for v in rgb]` when `isinstance(rgb, (tuple, list))` and len >= 3. Ensure no `Plot` wrapper is stored in returned dict and delete loop refs before returning `layers_out`.

- [ ] **Step 4: Run tests**

Run: `.venv/Scripts/python.exe -m pytest tests/test_inspect_metadata.py tests/test_tools_unit.py tests/test_plotting_safety_unit.py tests/test_session_unit.py -v`
Expected: PASS.

---

### Task 3: Error Semantics, Annotations, LabTalk and Export Reliability

**Files:**
- Modify: `src/origin_mcp/host_handlers.py:91-128` (`labtalk_exec` raises `OriginMcpError` on `not ok`; adds `warnings` for failed `return_vars`)
- Modify: `src/origin_mcp/io_ops.py` (`default_export_dir` helper, `export_graphs` all-failed raises `OriginMcpError`, partial failure fields `failed_count`, `partial`, `failed` list)
- Modify: `src/origin_mcp/tools_io.py` (`origin_export` `destructive_hint=True` + accurate default-dir description; `origin_labtalk` truthful watchdog description + mention `is_error` on failure)
- Modify: `src/origin_mcp/tools_analysis.py` (`origin_smooth` `destructive_hint=False` via `ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)`)
- Modify: `src/origin_mcp/errors.py` (`as_tool_error` fallback hint when non-OriginMcpError has empty text or COM `0x` / `hr=` pattern — keep concise)
- Modify: `src/origin_mcp/bridge.py:284-291` (when child error `hint` empty and message looks like COM/exception chain, pass non-empty actionable `hint` to `OriginMcpError`)
- Test: `tests/test_errors_export.py` (new), `tests/test_tools_unit.py:151-155` (update `origin_smooth` annotation assertion)

**Interfaces:**
- `io_ops.default_export_dir(session: OriginSession) -> Path` in `io_ops.py`:
  1. `project_dir = session.status().get("project_dir")` (inside try/except) → if non-empty and dir exists, `Path(project_dir) / "origin_exports"`.
  2. `ORIGIN_MCP_EXPORT_DIR` env var if non-empty → `Path(val).expanduser()`.
  3. `Path.home() / "Documents" / "origin_exports"`; if `mkdir(parents=True, exist_ok=True)` raises `OSError`, fallback `Path(tempfile.gettempdir()) / "origin_exports"` (also `mkdir` in `export_graphs` as now, guarded so fallback works if `mkdir` fails).
  - Order: env var override `ORIGIN_MCP_EXPORT_DIR` takes precedence over project dir? Choose clear precedence: explicit `file`/`path`/`output_dir` param > `ORIGIN_MCP_EXPORT_DIR` env > saved project `origin_exports` > `~/Documents/origin_exports` (fallback tempdir). Document this exact precedence in `origin_export` description & README.
- `export_graphs` failure handling at end (after loop, before return):
  - `skipped_count = sum(1 for e in exported if e.get("skipped"))`
  - `failed_items = [e for e in exported if not e.get("ok") and not e.get("skipped")]`
  - If `failed_items and ok_count == 0`: raise `OriginMcpError(f"导出失败（{len(failed_items)}/{len(names)} 个图均未生成文件）", hint=f"确认图窗口存在且输出目录可写（目录: {base_dir}）；首个错误: {str(failed_items[0].get('error') or 'expGraph 未生成文件')[:200]}")`
  - Return dict adds `"skipped_count": skipped_count, "failed_count": len(failed_items), "partial": bool(ok_count > 0 and failed_items)` (keep `exported`, `format`, `output_dir`, `requested_count`, `exported_count`).
  - `overwrite == "skip"` and all items skipped: `ok_count == 0` but `failed_items` empty → returns normally (skip is intentional).
- `labtalk_exec`: when `not ok`, raise `OriginMcpError("LabTalk 脚本执行失败（Origin 返回失败状态）", hint=f"检查脚本语法或 X-Function 参数（可用 .OXF 规范核对）；脚本开头: {script.strip()[:120]!r}。可先用 origin_session(action='show') 检查是否有未关闭的报错弹窗")` (include `return_vars` values in message only if helpful — omit for clean text). When `ok` and any `return_vars[name]` is `dict` with `"error"`, add `out["warnings"] = [f"{k}: {v['error']}" ...]`.

- [ ] **Step 1: Write failing tests**

`tests/test_errors_export.py`:
- `labtalk_exec` failure: call `build_dispatcher()`? `build_dispatcher` constructs `OriginSession` and `HiddenOriginGuard` — `HiddenOriginGuard` only starts when `set_event_sender` called (`host_handlers.py:195`), so `build_dispatcher()` does not start threads or connect Origin! Get `dispatch, cleanup, set_sender = build_dispatcher()` and monkeypatch `session.ensure_connected`, `session._op`, `session._po`? `session` is local closure — instead refactor `labtalk_exec` body into module-level function `run_labtalk(session, params)` in `host_handlers.py` (pure logic, takes session) and `handlers["labtalk.exec"] = lambda p: run_labtalk(session, p)`. Then unit test `run_labtalk(fake_session, ...)` directly with fake `op` (`lt_exec` returns `False` or `True`, `get_lt_str`) and `po` (`LT_evaluate`). Call `cleanup` not needed since no guard started — assert directly on `run_labtalk`.
- `default_export_dir` & `export_graphs` failure tests: fake `session` with `status()` returning `{"project_dir": ""}`, `ensure_connected()` no-op, `_op()` stub, `resolve_graph` returning fake `gp` whose `save_fig` raises `RuntimeError("boom")` and `lt_exec` does nothing → `export_graphs` raises `OriginMcpError`; `monkeypatch.setenv("ORIGIN_MCP_EXPORT_DIR", str(tmp_path/"exp"))` → `base_dir` equals that dir; all items `overwrite="skip"` pre-created file → returns `skipped_count == 1` without raising; partial failure (one fake `gp` saves file, other fails) → `partial is True`, `failed_count == 1`, `ok_count == 1`.
- Annotations: `origin_smooth.destructive_hint is False`, `origin_export.destructive_hint is True`, `origin_export.idempotent_hint is True`, `origin_labtalk.destructive_hint is True`, RO trio unchanged.

Update `tests/test_tools_unit.py:154`:
```python
        for de in ("origin_labtalk", "origin_sheet_ops"):
            assert by_name[de].annotations.destructive_hint is True
        assert by_name["origin_smooth"].annotations.destructive_hint is False
        assert by_name["origin_export"].annotations.destructive_hint is True
```

- [ ] **Step 2: Run tests to verify fail, Step 3: implement, Step 4: run tests to verify pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_errors_export.py tests/test_tools_unit.py tests/test_formatting_errors.py -v`

---

### Task 4: Bridge Timeout Protection, Self-Healing Grace, and Safe `restart_host`

**Files:**
- Modify: `src/origin_mcp/bridge.py` (`_active_reqs`, `_call_lock`, `_idle_event`, `_owned_state` tracking from `origin_state` events, `restart_host()`, timeout raises `OriginMcpError`, child error fallback hint)
- Modify: `src/origin_mcp/host_handlers.py` (`on_pid_change` + `session_action` emit `origin_state` event with `pid`, `owned`, `visible`, `dde_shield_pid`; pass `busy_event` unchanged)
- Modify: `src/origin_mcp/tools_session.py` (`origin_session` `action` Literal adds `"restart_host"`, description updated, parent-side routing to `bridge.restart_host()`)
- Modify: `tests/fixtures/echo_worker.py` (handle `cmd == "__shutdown__"` for fast clean exit; add `hang` sleeping 30s, `report_state` emitting `origin_state` event)
- Test: `tests/test_bridge.py` (update timeout assertion to `OriginMcpError`; keep existing FIFO/crash/watchdog/external-open tests green; add grace self-heal, overdue fail-fast, `restart_host` hard-kill tests), `tests/test_tools_unit.py` (`FakeBridge` add `async def restart_host(self) -> dict[str, Any]` + test `origin_session(action='restart_host')` calls it and never touches bridge `call`), `tests/test_errors_export.py` or `tests/test_bridge.py` (test `evals` not here — put read-only guard test in Task 6).

**Interfaces:**
- `OriginBridge` new internals:
  - `self._active_reqs: dict[int, tuple[str, float]] = {}` (guarded by `self._pending_lock`)
  - `self._idle_event = asyncio.Event()` initialized `set()` (loop-safe; created lazily or in `__init__` — Python 3.12 `asyncio.Event()` has no loop binding at creation)
  - `self._call_lock: asyncio.Lock | None = None` created lazily in `start()` / `_get_call_lock()` bound to current running loop (handle loop change between `asyncio.run` calls by checking stored loop via `_lock_loop`)
  - `self._overdue: set[int] = set()` (req_ids whose caller timed out and are still in `_active_reqs`)
  - `self._owned_state: dict[str, Any] = {}` storing latest `{"pid", "owned", "visible", "dde_shield_pid"}` from child `origin_state` events, reset on respawn / `aclose()`.
- `_reader_loop`: on `"resp"`, pop `rid` from `_pending` AND from `_active_reqs` and `_overdue`; if `_active_reqs` becomes empty, call `self._idle_event.set()` (note: `_reader_loop` runs on background thread — `asyncio.Event.set()` is NOT thread-safe! Use `self._loop.call_soon_threadsafe(self._idle_event.set)` where `self._loop` captured in `start()`/`call()`; or use `threading.Event` + poll in `asyncio.sleep(0.1)` loop — **use `threading.Event` (`self._host_idle_event`) and poll `await asyncio.sleep(0.05)` with deadline** for simplicity and thread safety!). Similarly `watchdog_active` set/clear from `_reader_loop` thread via existing `_update_watchdog_locked()` (threading.Event is thread-safe). Track `_loop: asyncio.AbstractEventLoop | None` set in `start()`.
- `_active_reqs` management in `call()`:
  - Before writing frame: under `_pending_lock`, add `self._active_reqs[req_id] = (cmd, time.monotonic())`, clear `_host_idle_event` if set, update watchdog_active (`_inflight > 0 or _active_reqs`).
  - On `resp` in `_reader_loop`: pop from `_pending` and `_active_reqs`/`_overdue`; if `_active_reqs` empty → `_host_idle_event.set()`, and set `watchdog_active` only if `_inflight > 0`.
  - On caller timeout (`asyncio.TimeoutError` / `TimeoutError`): under lock add `req_id` to `_overdue` (it is still in `_active_reqs` because `resp` hasn't arrived — if it already arrived and future completed right at deadline, `fut.done()` check avoids marking overdue). Keep `req_id` OUT of `_pending` (already popped in finally) — late response in `_reader_loop` finds no `_pending` future, still pops `_active_reqs[rid]` and `_overdue.discard(rid)`. Pop `dlg_texts` from watchdog. Raise `OriginMcpError(f"Origin 操作超时（>{timeout}s，命令 {cmd}）：{exc or '等待宿主响应超时'}{hint_extra}", hint="宿主仍在后台执行该命令（弹窗看门狗仍在工作，若只是弹窗阻塞，处理后会自动恢复）。可先调用 origin_session(action='show') 查看是否有未关闭弹窗；若确认卡死，可调用 origin_session(action='restart_host') 恢复宿主进程（不会关闭用户的 Origin）。")` — do NOT re-wrap `hint_extra` twice (`message` already appended `hint_extra` once).
  - In `call()` around send+wait (inside `self._call_lock` so FIFO order preserved):
    1. Acquire `self._call_lock` (FIFO fairness keeps `test_bridge_out_of_process_serial_fifo` `r1["order"] == 1 and r2["order"] == 2` passing).
    2. Once lock acquired, check `self._overdue` non-empty (under `_pending_lock`): if non-empty, wait for overdue completion up to `grace = max(0.0, min(self._busy_grace(), timeout * 0.25, 10.0))` (`self._busy_grace` from env `ORIGIN_MCP_BUSY_GRACE` default `5.0`), polling `await asyncio.sleep(0.05)` while `self._overdue` non-empty and deadline not passed. If still non-empty after grace: raise `OriginMcpError(f"宿主进程仍在执行先前超时未完成的 Origin 命令（已阻塞超过宽限期 {grace:.1f}s），为避免指令堆积本次调用未发送", hint="请先 origin_session(action='show') 检查并处理 Origin 弹窗；若 Origin 已卡死，调用 origin_session(action='restart_host') 重启宿主 Python 进程（不影响用户 Origin）。")`.
    3. Ensure `is_alive` (spawn if needed), register `_pending`/`_active_reqs`, send via `asyncio.to_thread`, `await asyncio.wait_for(asyncio.wrap_future(fut), timeout=timeout)`.
    4. Release lock in `async with` exit. On timeout caller no longer holds lock while host finishes — subsequent callers enter lock, see `_overdue` non-empty, do bounded grace wait (not full `timeout`) — prevents pipe pileup and 180s cascade!
- `OriginBridge.restart_host(self) -> dict[str, Any]`:
  - Skip acquiring `_call_lock` (host may be stuck) — but guard with `self._restart_lock = asyncio.Lock()` so two concurrent restarts don't race.
  - Snapshot `old_pid = self.origin_pid`, `state = dict(self._owned_state)`, `was_alive = self.is_alive`, `worker_pid = self.process_pid`, `proc = self._proc`.
  - Mark `self._closing = True` temporarily? No — set `self._closing = False` for respawn; set `self._restarting = True` or simply:
    1. If `proc` alive: try `await self.call("__shutdown__", {}, timeout=5.0)` — must bypass overdue grace check! Add private kwarg `_skip_busy_check: bool = False` to `call()` (internal only) so `__shutdown__` and `restart_host` never get blocked by `_overdue` grace. Also `aclose()` uses `self.call("__shutdown__", {}, timeout=8.0, _skip_busy_check=True)`.
    2. `old_host_killed = False`: after graceful attempt, if `proc is not None and proc.poll() is None`: `proc.kill()` (only Python child process!), `await asyncio.to_thread(proc.wait, 5.0)` best-effort, `old_host_killed = True`.
    3. Under `_pending_lock`: collect pending futures (`self._pending.values()`), clear `_pending`, `_active_reqs.clear()`, `_overdue.clear()`, `_inflight = 0`, `_host_idle_event.set()`, `watchdog_active` cleared; fail remaining futures with `OriginMcpError("Origin 宿主进程已重启，请重试该操作")`. Set `self._proc = None`, `self.origin_pid = None`, `self._owned_state = {}`.
    4. Close old pipes (`stdin`/`stdout`/`stderr` best-effort) so old reader thread exits; cancel/await `_watch_task` and restart clean watch loop on next `start()` (or leave `_watch_task` running — it loops on `self._closing` and `self._external_open_event`, safe to keep running as long as `self._closing` False; just leave it, `_ensure_watch_task` dedupes).
    5. Owned-hidden cleanup (`_cleanup_orphaned_hidden_origin(old_pid, state) -> tuple[bool, int | None]`):
       - Candidate PIDs to check: `(old_pid if state.get("owned") else None, state.get("dde_shield_pid"))` — filter non-None ints, must still be in `origin_pids()`.
       - For each candidate: if `origin_window_visible(pid)` is True → leave running (`kept_open_origin_pid = pid` if main else None; do NOT touch visible windows).
       - Compute `snap = snapshot_origin_windows(pid)` → `main_hwnd`; if none → continue.
       - If shield (`pid == state.get("dde_shield_pid")`): check title guard same as `_cleanup_dde_shield` — if title indicates a user-opened project (non-UNTITLED change from initial title, if initial title known) → leave running.
       - Send `ctypes.windll.user32.PostMessageW(int(main_hwnd), 0x0010, 0, 0)` (`WM_CLOSE`), poll up to 3.0s checking `pid not in origin_pids()` and checking `snapshot_origin_windows(pid).dialog_hwnds`.
       - If dialog appears or timeout expires with PID still running: `ctypes.windll.user32.ShowWindow(int(main_hwnd), 5)` (`SW_SHOW`) → reveal Origin to user instead of losing data; record `kept_open_origin_pid = pid`. Only count `closed_owned_hidden_origin = True` if main `old_pid` actually exited.
       - Guard all Win32 calls in `try/except Exception` so non-Windows or test environments never crash (on non-nt skip silently).
    6. Return `{"restarted": True, "old_host_running_before": was_alive, "old_host_killed": old_host_killed, "worker_pid_before": worker_pid, "closed_owned_hidden_origin": closed_owned, "kept_open_origin_pid": kept_pid, "message": "宿主 Python 进程已重启；用户已有的或可见的 Origin 实例不会被关闭。下次调用工具时会自动建立新连接。"}`.
- `host_handlers.py` event emission:
  - Helper `emit_origin_state()` builds `{"type": "event", "name": "origin_state", "pid": session.origin_pid, "owned": bool(session.owned), "visible": bool(session._last_visible), "dde_shield_pid": session._dde_shield_pid}` and calls `event_sender[0](msg)` inside try/except.
  - `on_pid_change(pid)` calls existing `origin_pid` event AND `emit_origin_state()`.
  - `session_action(params)` wraps result of non-status actions (`connect`, `show`, `hide`, `detach`, `close_owned`) with `emit_origin_state()` before returning (so `show`/`hide` update `visible` immediately; `status` also emits — harmless and keeps state fresh).
- `tools_session.py` `origin_session`:
  - Add `"restart_host"` to `action` `Literal` and Field description.
  - In wrapper `try` block, before other actions: `if action == "restart_host": b = get_bridge(); fn = getattr(b, "restart_host", None); if fn is None: raise OriginMcpError(...); res = await fn(); return ok_result(res)` (import `ok_result` already imported in `tools_session.py` — yes line 16).

- [ ] **Step 1: Update `tests/fixtures/echo_worker.py` and write failing tests**

`echo_worker.py` additions:
- `if msg.get("type") == "shutdown" or msg.get("cmd") == "__shutdown__":` send `{"type":"resp","id":msg.get("id"),"ok":True,"result":{"bye":True}}` then `break` (fast clean `aclose()` — eliminates 6s wait per bridge test).
- `elif cmd == "hang": time.sleep(float(params.get("sec", 30)))` → `res = {"hung": True, "worker_pid": os.getpid()}`.
- `elif cmd == "report_state":` write event `{"type": "event", "name": "origin_state", **params}` → `res = {"reported": True}`.

`tests/test_bridge.py`:
- Update `test_bridge_timeout_and_crash_recovery_respawns_child`: expect `OriginMcpError` on timeout (`with pytest.raises(OriginMcpError): await b.call("slow", {"sec": 0.5}, timeout=0.08)`), then `r = await b.call("echo", {"after": "timeout"}, timeout=3.0)` still succeeds via grace (0.5s total < grace 5s) and `assert "echo" in r["echo"]` — note `r["echo"]` is params dict `{"after": "timeout"}`, keep original assertion `r["echo"] == {"after": "timeout"}`.
- New test `test_bridge_overdue_failfast_and_watchdog_stays_active`:
  - Use `echo_worker` `hang` (`sec=2.0`) with `timeout=0.1` → raises `OriginMcpError` mentioning `超时` or `restart_host` in `str(e)`.
  - Immediately after timeout assert `b.watchdog_active.is_set()` is True (host still executing).
  - Set env `ORIGIN_MCP_BUSY_GRACE="0.2"` (monkeypatch.setenv + bridge reads env dynamically via `env_flag`/float getter so no rebuild needed): call `b.call("echo", {"x": 1}, timeout=5.0)` → fails fast with `OriginMcpError` (grace 0.2s << 2s hang) and message mentions `仍在执行` or `restart_host`.
  - Then sleep ~1.8s (total past 2.0s) so hang finishes; assert `b.watchdog_active.is_set()` becomes False and next `b.call("echo", {"ok": True})` succeeds — self-healed without restarting host!
- New test `test_bridge_restart_host_kills_only_stuck_python_child_and_respawns`:
  - Start bridge on `echo_worker`, get `worker_pid_1 = b.process_pid`.
  - Call `report_state` with `{"pid": 999999999, "owned": False, "visible": True}` (non-existent Origin PID so cleanup skips it) and verify `b._owned_state["owned"] is False`.
  - Start `hang` task with `timeout=10` (`t = asyncio.create_task(b.call("hang", {"sec": 30}, timeout=20))` — note: when `restart_host` fails pending futures with `OriginMcpError`, task `t` completes with `OriginMcpError` instead of hanging 20s!). Wrap `await t` in `pytest.raises(OriginMcpError)` or `try/except OriginMcpError`.
  - Call `res = await b.restart_host()` while `hang` is running (graceful `__shutdown__` won't be read by worker stuck in `hang`, so after 5s timeout `proc.kill()` kills only Python child → `old_host_killed is True`). (To keep unit test fast, make `restart_host` graceful timeout `min(3.0, ...)` = 3.0s default, configurable param `graceful_timeout: float = 3.0`; pass `graceful_timeout=0.3` in unit test!)
  - Assert `res["restarted"] is True`, `old worker_pid_1` process no longer alive (`psutil` not needed: `b.process_pid != worker_pid_1` after next call).
  - `r = await b.call("echo", {"after": "restart"}, timeout=5.0)` → succeeds, `r["worker_pid"] != worker_pid_1`, `b.is_alive` True. `await b.aclose()`.
- New test `origin_session(action='restart_host')` via `FakeBridge.restart_host` returns `{"restarted": True}` and records call (no `bridge.call` issued).

- [ ] **Step 2: Run tests to verify fail, implement `bridge.py` + `host_handlers.py` + `tools_session.py`, run to pass**

Commands:
- `.venv/Scripts/python.exe -m pytest tests/test_bridge.py tests/test_tools_unit.py tests/test_hidden_guard_unit.py tests/test_watchdog_unit.py -v`
- Also `.venv/Scripts/python.exe -m pytest tests/test_integration_origin.py -k nothing` no — integration run deferred to Task 7.

---

### Task 5: Four MCP Prompts and Cheatsheet Sync

**Files:**
- Create: `src/origin_mcp/prompts.py` (`register_prompts(mcp: Any) -> None`)
- Modify: `src/origin_mcp/server.py` (import and call `register_prompts(mcp)`; `SERVER_INSTRUCTIONS` trimmed slightly and mention prompts/`restart_host` if useful — keep instructions lean ~1400 chars)
- Modify: `src/origin_mcp/templates.py` (`CHEATSHEET_MD` sections 1 & 3 updated: `plot_type="list"` brief default + `verbose=True` for aliases/notes, sheet discovery via `sheet_names` and paged reading via `origin_sheet_ops(action="read")` with `next_start_row`/`next_cols`, `origin_inspect` `data_range` vs `range` distinction, LabTalk failure raises tool error, watchdog true policy, `origin_session(action="restart_host")`)
- Test: `tests/test_prompts.py` (new unit + stdio wire test using `mcp.Client` / `ClientSession` checking `list_prompts` and `get_prompt` over real stdio without launching Origin, asserting `origin_pids()` unchanged).

**Interfaces:**
Prompt names (exact):
1. `origin-quick-plot` — title `"从数据快速出图并微调"`, args `data_source: str = ""`, `plot_type: str = ""`, `style_preset: str = ""` (all default `""` so optional in MCP `arguments`).
2. `origin-fit-curves` — title `"曲线拟合与参数解读"`, args `sheet_ref: str = ""`, `target: str = ""` (e.g. `"Gauss"` or analysis goal).
3. `origin-multi-panel-figure` — title `"多面板/双Y 科研图排版"`, args `layout_goal: str = ""`, `graph_names: str = ""`.
4. `origin-open-existing-project` — title `"打开已有 Origin 工程并继续编辑"`, args `project_path: str = ""`, `task: str = ""`.

Each prompt function is a plain sync `def` returning a Chinese multi-line `str` prompt that:
- references exact existing tool names and parameter conventions (`sheet_ref='[Book1]1'`, column refs, `preview=False` for batch steps, `origin_session(action='show')` to reveal window, safety rules: save before `origin_project` open/new on modified project, never touch user Origin),
- incorporates non-empty user arguments into the text (test asserts custom argument substring appears in rendered text),
- never imports `originpro` or calls bridge.

Prompt argument schema check: `mcp.prompt` uses `Prompt.from_function` which builds `arguments` from function signature via `func_metadata` — plain `str = ""` params become prompt arguments with `required=False` and description from docstring? Verify `Prompt.from_function` extracts descriptions (it uses `func_metadata` `arg_model` JSON schema — ensure each arg has `Annotated[str, Field(description=...)] = ""` so prompt argument descriptions are non-empty too — add unit test asserting `p.arguments` non-empty and each argument has description or at least names/required as expected). Also confirm `mcp` wire `arguments` `required` is False for defaults (test over stdio or via `mcp.list_prompts()`).

`tests/test_prompts.py`:
- Unit: `s = create_server()`, `prompts = await s.list_prompts()` → `len == 4`, expected names set; for each, `res = await s.get_prompt(name, arguments={...})` returns `GetPromptResult` with `messages` non-empty, `messages[0].content.text` contains provided argument value. (`MCPServer.get_prompt(name, arguments)` signature verified earlier: `async def get_prompt(self, name: str, arguments: dict[str, Any] | None = None, ...)`.)
- Wire (stdio via `StdioServerParameters(command=sys.executable, args=["-m", "origin_mcp", "--transport", "stdio"], cwd=ROOT)`): `await client.list_prompts()` (check `mcp.Client` method name — in `test_mcp_wire.py` they use `mcp.Client`; `Client` in mcp 2.x has `list_prompts` / `get_prompt` — verify via `dir(Client)` before writing test or use `ClientSession` as in our ad-hoc script where `s.list_prompts()` worked). Assert `origin_pids()` unchanged.

---

### Task 6: Multi-Hop Read-Only Evals, Reference Solvers, and Runner Improvements

**Files:**
- Modify: `evals/prepare_eval_fixture.py` (enrich fixture deterministically, compute 10 answers via real read-only MCP tool calls using shared solver, write `.opju`, `evaluation.xml`, `fixture_manifest.json`)
- Modify: `evals/run_evals.py` (read-only guard additions incl. `origin_fit` `model='list'`, `solve_reference` 1..10 shared logic, `extract_text_answer` improvements, LLM runners include `server.instructions` + metrics + `ANTHROPIC_BASE_URL` + `max_tokens=4096` + `is_error` on failed `tool_result` + report written to `evals/output/`, `max_turns=30`)
- Regenerate: `evals/evaluation.xml`, `evals/fixture_manifest.json`, `evals/fixtures/origin_mcp_eval_fixture.opju` (via `.venv/Scripts/python.exe evals/prepare_eval_fixture.py` on real Origin — do this ONCE after code Tasks 1-5 are complete so fixture uses final `list_windows` `sheet_names`, `data_range`, etc.)
- Test: `tests/test_evals_guard.py` (new pure unit tests importing `evals/run_evals.py` via `importlib.util.spec_from_file_location` — `evals/` is not a package, load by file path; tests for `assert_read_only_call` and `extract_text_answer`, no Origin launched).

**Shared solver architecture (DRY between `prepare_eval_fixture.py` and `run_evals.py`):**
- Put canonical `async def solve_qa(idx: int, ex: Any, manifest: dict[str, Any]) -> str` in `evals/run_evals.py` (imported by `prepare_eval_fixture.py` via `importlib.util.spec_from_file_location` — careful: `run_evals.py` top-level imports only `origin_mcp.*` + stdlib, no side effects at import; `main()` guarded by `if __name__ == "__main__"`). `prepare_eval_fixture.py` imports `solve_qa` from `run_evals.py` by file path so the 10 reference answers are computed by the exact same solver used by `--verify`, then asserts extra fixture invariants (uniqueness, non-trivial sheet counts) before writing XML! That guarantees `prepare_eval_fixture.py` and `run_evals.py --verify` can never drift on solver logic, and XML answers come from actual read-only MCP calls rather than hand-typed constants.

**Fixture additions (keeping existing objects/names valid):**
1. After creating/renaming `ThermoBook` (`ThermoBook!1` initially written then cleared with `origin_sheet_ops(action='clear', sheet_ref=...)` — check `data_ops.py:513` `clear` action behavior in implementation to ensure `n_rows` or numeric rows are empty afterwards; reference solver skips sheets with zero numeric rows):
   - Sheets `Jan_Data`, `Feb_Data`, `Mar_Data`, `Apr_Data` each written via `origin_write_data` `mode="new_sheet", book="ThermoBook", sheet=<name>` with columns:
     - `Day` (`designation="X"`, `units="day"`): `list(range(1, 11))`
     - `Temp` (`designation="Y"`, `units="degC"`, `long_name` set via column spec `"name": "Temp"` — note `origin_write_data` `columns` list dicts use key `"name"` as long name per `SpecBook` example lines 83-86):
       - Jan `[15, 18, 22, 19, 25, 30, 28, 24, 20, 16]`, Rh `[45, 43, 40, 42, 38, 35, 36, 39, 44, 46]`
       - Feb `[12, 14, 17, 21, 19, 23, 27, 26, 22, 18]`, Rh `[50, 48, 47, 45, 46, 44, 42, 43, 49, 51]`
       - Mar `[20, 23, 26, 29, 31, 30, 28, 25, 24, 22]`, Rh `[40, 42, 45, 50, 55, 53, 48, 44, 41, 39]`
       - Apr `[24, 26, 27, 28, 32, 34, 33, 30, 29, 27]`, Rh `[55, 56, 58, 60, 62, 61, 59, 57, 54, 52]`
     - `Rh` (`designation="Y"`, `units="%"`)
   - Assert via `origin_list_windows(kind='workbook')` that `ThermoBook` entry `sheet_names` contains all 4 month names (verifies Task 2 discovery in real Origin!).
2. `SpecBook` (60 rows, 5 columns, then rename short name `SpecBook` as before):
   - `Wavenumber` (X, units `"cm-1"`): `[100 + 15 * i for i in range(60)]`
   - `PeakA` (Y, units `"counts"`): `[round(120.0 * math.exp(-((100 + 15*i - 400) / 90.0) ** 2) + 5.0 + ((i * 7) % 5), 3) for i in range(60)]`
   - `PeakB` (Y, units `"mV"`): `[round(95.0 * math.exp(-((100 + 15*i - 700) / 110.0) ** 2) + 5.0 + ((i * 3) % 4), 3) for i in range(60)]`
   - `SD` (YErr, units `"counts"`): `[2 + (i % 4) for i in range(60)]`
   - `Background` (Y, units `"a.u."`): `[round(5.0 + 0.02 * (100 + 15*i), 3) for i in range(60)]`
3. `EvalGrid` matrix: same 3×4 values, `x_range=[10, 25]`, `y_range=[20, 26]` → `dx=(25-10)/(4-1)=5`, `dy=(26-20)/(3-1)=3`, product `15`.
4. Graphs:
   - `SpecMultiLayer` (`line` A→B + `double_y` A→C, renamed as before): set layer 1 axes `{"x_title": "Wavenumber (cm-1)", "y_title": "Intensity A", "y_scale": "linear", "y_from": 0, "y_to": 150}`, layer 2 axes `{"y_title": "Intensity B", "y_scale": "log10", "y_from": 1, "y_to": 1000}` via `origin_format(..., preview=False)`. Assert via `origin_inspect` that layer 2 `y_scale` string equals `"log10"` (if Origin normalizes name e.g. `"log10"`, verify from `SCALE_CODE_TO_NAME` — check `session.py` `SCALE_CODE_TO_NAME` maps scale code for log10 to `"log10"` in implementation and adapt assertion/question to actual returned string!).
   - `SimpleScatter`: `scatter` A→B, `x_title="Voltage"`, `y_title="Current"`, renamed to `SimpleScatter` (same as before).
   - `CompareLines` (new 3rd graph): `line` `x="A", y=["B", "C"]`, `x_title="Raman (cm-1)"`, `y_title="Signal"`, renamed to `CompareLines` (`win -r`). Manifest `graphs` adds `"compare": "CompareLines"` while keeping `"multi"` and `"scatter"`.

**10 QA pairs (exact strings to generate in `prepare_eval_fixture.py`; answers computed via `solve_qa`):**
- Q1: `工作簿 ThermoBook 中包含若干个工作表（其中有空白表）。请只用只读方式（如 origin_list_windows、origin_inspect、origin_sheet_ops(action='read')）发现它的所有工作表，跳过读取不到数值行的空白表，分别读取每个非空表中长名为 Temp 和 Rh 的列（先用列信息确认它们对应的列字母）。找出 Temp 平均值最低的那个工作表，计算该表中 Rh 列的最大值减去最小值（极差）。只回答极差这个整数。` → `solve_qa(1)` discovers sheets from `list_windows` `sheet_names` (fallback `inspect` `sheet_names`), reads each via `origin_inspect` columns (long_name→col letter, `n_rows`) and `origin_sheet_ops(action='read', cols=[tcol, rcol], max_rows=500)`, skips sheets with no numeric Temp rows, computes mean Temp per sheet, picks argmin sheet (assert unique min), returns `str(int(round(max(rh)-min(rh))))`. Expected `"9"`.
- Q2: `用只读方式查看工作簿 SpecBook 首个数据工作表的各列信息（origin_inspect 返回的 columns）。找到 designation 为 'YErr' 的列，将它代表的误差角色对应到内置绘图配方 requires 列表里使用的小写角色名（即 'yerr'）。统计内置绘图配方目录（origin_plot(plot_type='list') 或 origin://recipes）中，requires 同时包含角色 'y' 和 'yerr'，且 supports_multi_y 为 True 的配方共有多少个。只回答整数。` → `solve_qa(2)` inspects SpecBook (verify a `YErr` column exists), calls `origin_plot(plot_type='list')` (brief has `requires` and `supports_multi_y` — perfect test of brief catalog usefulness!) or `read_resource` `origin://recipes`, counts `r` with `"y" in r["requires"] and "yerr" in r["requires"] and r["supports_multi_y"]`, returns `str(cnt)`.
- Q3 (query chosen dynamically at fixture build from `("line", "scatter", "plot", "")` first with `total > 25` at `limit=20, include_internal=False`; store chosen `query` in manifest `template_query` and interpolate into question):
  `使用只读工具 origin_search_templates，以默认 include_internal=False、每页 limit=20、query='{q}' 分页搜索模板。分别读取第 1 页（offset=0）和第 2 页（offset=20）。第 2 页 items 中排在第一位的模板（即全部匹配结果里 1 基第 21 个）的精确 name（区分大小写）是什么？只回答该模板 name。` → `solve_qa(3)` calls `origin_search_templates` with `query=manifest["template_query"], limit=20, offset=20` (and `offset=0` cross-check that `items[0]` differs from `page1["items"][0]` or `offset` respected), returns `str(page2["items"][0]["name"])`.
- Q4 (`(qsub, params_req)` chosen dynamically at fixture build from candidates below — first candidate where `origin_fit(model='list', query=qsub)` returns `has_more is False` and exactly one model has `all(p in m["params"] for p in params_req)` and `qsub` in `m["name"]`; candidates: `("ExpDec", ["y0", "A1", "A2"])`, `("ExpDec", ["y0", "A1", "A2", "A3"])`, `("Gauss", ["y0", "xc", "w", "A"])`, `("Lorentz", ["y0", "xc", "w", "A"])`, `("ExpGrow", ["y0"])` — for Gauss/Lorentz many share params so candidates must be specific enough to yield unique match; builder loops over a list of 6+ candidate `(qsub, required_param_subset)` pairs and picks first with unique match and `has_more=False`, then writes chosen `qsub` and `required_params` into question):
  `在 Origin 内置非线性拟合函数目录中（用 origin_fit 传 model='list' 检索，可用 query='{qsub}' 筛选），找出函数名包含 '{qsub}' 且 params 参数名列表同时包含 {params_list_zh} 的模型（满足条件的模型唯一）。只回答该函数的精确 name 字符串。` → `solve_qa(4)` calls `origin_fit` with `{"model": "list", "query": manifest["fit_query"]}` (reads `models` — if `has_more` True paginates by narrower queries not needed because fixture asserted False), filters `m` by `manifest["fit_query"].casefold() in m["name"].casefold()` and all `p in m["params"] for p in manifest["fit_params"]`, asserts `len(matched) == 1`, returns `str(matched[0]["name"])`.
- Q5: `在 Origin 当前工程中找出“总图层数大于 1、且至少有一个图层的 y_scale 为 'log10'”的那个图窗口（先用 origin_list_windows(kind='graph') 列出所有图，再用 origin_inspect 查看各图详情）。读取该图窗口该 log10 纵轴图层的 plots 列表，返回其中第一个元素（第 1 条曲线）的 data_range 字段原样字符串（即该曲线引用的源数据范围）。只回答该 data_range 字符串本身。` → `solve_qa(5)` lists graphs, inspects each, finds unique graph with `n_layers > 1` and a layer `y_scale == 'log10'`, returns `layer["plots"][0]["data_range"]` (non-empty string asserted at fixture build; if `data_range` is empty in real Origin, builder fails loudly so we see and fix extraction instead of silently passing bad data).
- Q6: `在 SpecBook 工作簿的数据工作表中，先用列信息确认长名为 PeakA 和 Wavenumber 的列各对应哪个列字母。用 origin_sheet_ops(action='read') 按行分页读取（例如每次 max_rows=20 并用返回的 next_start_row 继续），取出 1 基行号第 11 行到第 20 行（含两端）共 10 个数据点；找出这 10 个点里 PeakA 数值最大的那一行，该行的 Wavenumber 值是多少？只回答该 Wavenumber 整数值（不带小数点）。` → `solve_qa(6)` reads `SpecBook` worksheet columns (via `origin_inspect` on manifest `sheets["spec"]` or discovered sheet_ref) mapping `long_name` `"PeakA"`/`"Wavenumber"` to `col` letters, pages with `origin_sheet_ops(action='read', sheet_ref=..., cols=[pcol, xcol], max_rows=20, start_row=...)` using `next_start_row` until rows 0..19 covered (use `max_rows=20` two pages), takes rows indices 10..19 (0-based) of concatenated rows, asserts unique max PeakA, returns `str(int(round(w_val)))`. Builder also asserts `PeakA` slice max is unique. Expected e.g. `"235"` (computed dynamically).
- Q7: `当前工程里有一个矩阵对象。请通过 origin_list_windows(kind='matrix') 找到它，再用 origin_inspect(target='matrix', name=...) 读取其 shape 和 xymap（xymap 格式为 [x1, x2, y1, y2]）。假设 X、Y 方向均按格点均匀分布，X 方向步长 dx = (x2 - x1) / (列数 - 1)，Y 方向步长 dy = (y2 - y1) / (行数 - 1)，其中 shape = [行数, 列数]。请计算 dx * dy，只回答该数值（若是整数则不带小数点）。` → `solve_qa(7)` lists matrix windows, inspects `f"[{name}]1"` (or `matrix_ref` from manifest), computes `shape[1]` cols, `shape[0]` rows, `dx=(xymap[1]-xymap[0])/(cols-1)`, `dy=(xymap[3]-xymap[2])/(rows-1)`, product `p = dx*dy`, returns `str(int(round(p))) if abs(p - round(p)) < 1e-9 else f"{p:.4f}".rstrip("0").rstrip(".")` → `"15"`.
- Q8 (data lineage via `data_range` — parse Y column from `data_range` format verified on real Origin):
  `用 origin_inspect 查看图窗口 SimpleScatter 第 1 图层 plots 列表中第 1 条曲线（plot_index 为 0）的 data_range 字段（该曲线引用的源数据范围字符串，例如 [工作簿]工作表!(X列,Y列) 或类似格式，以实际返回为准）。从 data_range 中解析出该曲线使用的 Y 数据列（不要取 X 列），再只读检查该源工作表的 columns 信息，返回这个 Y 列的 units 字符串。只回答该 units 字符串本身。`
  - `solve_qa(8)`: inspect `SimpleScatter`, get `l1["plots"][0]["data_range"]` (`dr`); parse Y column via regex: if `(` and `)` present take inner part split by `,` or `:` last token's letter part, else last `!` token; strip non-letters (`re.sub(r"[^A-Za-z]", "", token)`). Verify parsed col exists in worksheet `columns`; find its `units`. To identify source worksheet from `dr` reliably: regex `\[(?P<book>[^\]]+)\](?P<sheet>\d+)` or `([^!]+)!` — builder verifies `origin_inspect(target='worksheet', name=...)` resolves and the found column's `long_name` is `"PeakA"` and `units` non-empty (`"counts"`); if real `data_range` string format differs, adjust `_parse_y_col_from_data_range` helper in `run_evals.py` (pure function, unit-tested in `tests/test_evals_guard.py` once real format known from fixture run!). Question phrasing kept general ("以实际返回为准") so it matches real `data_range` format.
- Q9: `在 ThermoBook 工作簿的所有非空月度工作表中（跳过空白表），只读读取每张表的 Day 与 Temp 列（先用列信息确认对应列字母）。对每张表只保留 Day 数值为奇数的行，计算这些行的 Temp 最大值；再比较所有非空表的“奇数日最高温”，找出其中最高的那个工作表，用 origin_inspect 确认并返回它的 sheet_name。只回答该 sheet_name。` → `solve_qa(9)` discovers ThermoBook `sheet_names`, reads Day & Temp columns (`max_rows=500`), skips sheets without numeric Day/Temp rows, filters rows where `float(day) % 2 == 1`, computes max Temp per sheet, asserts unique argmax sheet, resolves its `origin_inspect` `sheet_name` (or exact `sheet_name` from inspecting `ThermoBook!<sheet>`), returns it (`"Apr_Data"`).
- Q10: `用 origin_inspect 查看图窗口 SpecMultiLayer 第 1 图层的 y_title 原文（以实际读到的字符串为准）。同时阅读 MCP 资源 origin://cheatsheet 中的希腊字母转义规则，查出小写希腊字母 α（alpha）对应的 Origin 转义写法。将该图层 y_title 原文末尾的大写字母 'A' 替换为这个 α 转义字符串（其余字符、空格均保持不变），只回答替换后的完整字符串本身。` → `solve_qa(10)` inspects `SpecMultiLayer` `layer=1`, finds `layers` entry `layer == 1` `y_title` (assert endswith `"A"`), reads cheatsheet text (`assert "\\g(a)" in txt` and `α` in txt), replaces final `"A"` with `"\\g(a)"` (`yt[:-1] + "\\g(a)"`), returns result (`"Intensity \\g(a)"`).

`run_evals.py` changes:
- `READ_ONLY_TOOLS` add `"origin_fit"`.
- `assert_read_only_call`:
  - `origin_fit`: only allow `str(args.get("model", "")).strip().casefold() in ("list", "models")`; else raise `RuntimeError("Read-only policy only allows origin_fit(model='list')")`.
  - `origin_session`: `action == "status"` only (unchanged — `restart_host` automatically blocked!).
  - `origin_plot`: `plot_type` in `("list", "catalog")` only (unchanged).
  - `origin_sheet_ops`: `action` in `("read", "read_data")` only (unchanged).
  - `origin_inspect`: `preview=False` forced in executor (unchanged).
- `ReadOnlyMCPExecutor`:
  - Add `self.tool_calls = 0`, `self.reset_counter()` setting `self.tool_calls = 0`; `call()` increments `self.tool_calls += 1`.
  - Catch `ToolError` from `self.server.call_tool(name, args)`? In-process `server.call_tool` raises `ToolError` — let caller's `try/except` catch it (runners already catch `Exception`), and for unit testing `solve_qa` never triggers errors on valid fixture. In `call`, when `res.structured_content is not None` return it (unchanged); note `res.is_error` check: if `res.is_error` raise `RuntimeError(text)` so runners treat failed tool calls uniformly.
- `extract_text_answer(text: str, expected: str = "") -> str`:
  - Strip code fences safely: if `s` starts with `"```"` and ends with `"```"`, strip first fence line via `re.sub(r"^```[^\n]*\n", "", s)` when it has newline, else strip leading/trailing ``` only (`s[3:-3]`). Never eat first word on single-line fence: implement:
    ```python
    m = re.search(r"```(?:\w*\n)?(.*?)```", s, flags=re.DOTALL)
    if m and s.strip().startswith("```"):
        s = m.group(1).strip()
    ```
    For single-line `` ```Intensity \g(a)``` ``: `re.search` with `(?:\w*\n)?` matches ``` then optional `\w*\n` doesn't match (no newline) → group 1 captures `Intensity \g(a)` — fixed!
  - Strip trailing Chinese period `s = s.rstrip("。").strip()` and surrounding quotes/backticks.
  - Expected-aware numeric normalization: if `expected` non-empty and `re.fullmatch(r"-?\d+", expected.strip())`: try `f = float(s)` → if `f.is_integer()` return `str(int(f))`. Otherwise keep existing integer normalization behavior.
- `run_openai_model` and `run_anthropic_model`:
  - `system = (server.instructions or "") + "\n\n" + EVAL_SYSTEM_SUFFIX` (`server` param available in both functions; add `EVAL_SYSTEM_SUFFIX` constant containing read-only instructions + answer format).
  - Track `tool_calls` per question via `ex.reset_counter()` before each question loop and record `"tool_calls": ex.tool_calls` in result dict.
  - Turns `range(30)`.
  - Anthropic: `anthropic.AsyncAnthropic(api_key=..., base_url=os.environ.get("ANTHROPIC_BASE_URL") or None)`, `max_tokens=4096`, on tool exception append `"is_error": True` to `tool_result` dict.
  - `main_async`: write LLM report to `out_dir = HERE / "output"` (`mkdir(exist_ok=True)` — `evals/output/` already in `.gitignore`), print summary including `avg_tool_calls` and `avg_seconds` and accuracy `passed/10`. Also for `--verify` mode add `solve_reference` wrapper calling `solve_qa` so existing `solve_reference(i, ex, manifest)` name still exists (in case anything imports it) delegating to `solve_qa`.
- `main_async` PID safety at line 373-375: currently prints `WARNING` when `now_pids != pre_pids` — keep printing and make `--verify` return non-zero if leaked? Better: keep behavior non-breaking for LLM runs but assert/exit non-zero on leak for `--verify` (`if now_pids != pre_pids: print(...); return 2` when `args.verify or not args.model`). Note pre-existing user Origin in `pre_pids` preserved.

`tests/test_evals_guard.py`:
- Load `evals/run_evals.py` via `importlib.util.spec_from_file_location("origin_mcp_run_evals", path)`.
- Test `assert_read_only_call` allows `origin_fit` with `model='list'` / `'Gauss'` blocked (`pytest.raises(RuntimeError)`), `origin_session` `restart_host`/`detach`/`connect` blocked, `status` allowed, `origin_sheet_ops` `read` allowed and `clear`/`delete_columns` blocked, `origin_plot` `line` blocked, unknown write tools (`origin_write_data`) blocked.
- Test `extract_text_answer`: `extract_text_answer("答案：115.0", "115") == "115"`, `extract_text_answer("```Intensity \\g(a)```") == "Intensity \\g(a)"`, `extract_text_answer("推理过程...\nJan_Data") == "Jan_Data"`, `extract_text_answer("答案：7.75", "7.75") == "7.75"`.

Verification of Task 6:
1. Run unit tests `.venv/Scripts/python.exe -m pytest tests/test_evals_guard.py -v`.
2. Run `.venv/Scripts/python.exe evals/prepare_eval_fixture.py` (real Origin, dedicated `mode='new'`, asserts `origin_pids()` returns to `pre_pids`). Inspect printed `10 QA answers` and check `data_range` format from solver run (print it during builder or a tiny probe) to finalize `_parse_y_col_from_data_range`.
3. Run `.venv/Scripts/python.exe evals/run_evals.py --verify` → expect `10/10 passed`, exit code 0.
4. Independent black-box LLM verification (subagents, no source reading): spawn 2 general-purpose subagents (Q1–Q5 and Q6–Q10). Give each ONLY the questions and instruct: solve using ONLY read-only MCP-equivalent calls against a dedicated owned hidden Origin opened on the fixture (provide a small helper script path they may run via Bash that calls read-only MCP tools on a persistent server, OR run their own read-only Python one-liners via `.venv/Scripts/python.exe -c` using `create_server` + `OriginBridge` restricted to `assert_read_only_call`), forbid reading `src/origin_mcp` and `evals/run_evals.py` and `prepare_eval_fixture.py` (only `tools/list` descriptions/schemas and `instructions` allowed — they may query `server.list_tools()` to read descriptions and schemas, `read_resource`, and call tools). Collect their 5 answers each and compare exact string equality to `evaluation.xml` answers. Close their Origin cleanly via `session.close_owned` confirm True and verify `origin_pids()` unchanged.

---

### Task 7: Docs Sync and Full Verification

**Files:**
- Modify: `README.md` and `README.zh.md` (keep in sync, pyspy-mcp plain prose style: no emoji, badges, arrows `->` in prose decorations, or decorative tables; keep comma language line exactly `Language: English, [简体中文](README.zh.md)` and `语言：简体中文，[English](README.md)`)
  - Update Features/Tools sections where relevant: mention 4 built-in MCP prompts and their names (slash command usage in supporting clients), `origin_plot(plot_type='list')` brief default with `verbose=True`, `origin_inspect` now returns `data_range` and workbook `sheet_names`, truncation metadata on sheet reads, accurate `origin_export` default export directory precedence (`ORIGIN_MCP_EXPORT_DIR` env added to Configuration section; default `replace` overwrite behavior), `origin_session(action='restart_host')` and bridge timeout behavior, updated evaluation section (10 multi-hop read-only questions, `--verify`, real-LLM command examples with `OPENAI_API_KEY`/`ANTHROPIC_API_KEY` and `evals/output/` reports).
  - No machine-specific absolute paths: examples keep `C:\path\to\origin-mcp` placeholder.
- Modify: `AGENTS.md` (public surface line: `18 MCP tools + 2 resources (origin://cheatsheet, origin://recipes) + 4 MCP prompts (origin-quick-plot, origin-fit-curves, origin-multi-panel-figure, origin-open-existing-project)`; `src/origin_mcp` layout bullet add `prompts.py`; conventions/evals baseline updated to measured numbers after test run; note `origin_smooth` non-destructive default `destructiveHint=False` and `origin_export` `destructiveHint=True`).

**Verification commands (in order):**
1. `ruff check --select F821,F823 src/origin_mcp evals tests` (if ruff installed — check via `.venv/Scripts/python.exe -m ruff --version` or `where ruff`; skip cleanly if unavailable).
2. Scan all changed `.py` files for `"\x0c"`: Python check raising if found.
3. `.venv/Scripts/python.exe -m pytest -q` → record passed count (baseline was 100 unit; expect ~100 + ~45 new ≈ 145+ passed, 0 failed).
4. Full integration suite (~2 min, real Origin):
   `ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest -m integration -o addopts= -v --tb=short -p no:cacheprovider`
   (Note `test_hidden_guard_origin.py` may skip by design if a pre-existing user Origin is running — report exact pass/skip counts honestly.) Visually inspect key updated PNGs in `build/integration_report/pngs/` with `Read` (e.g. `line.png` or a few representative graphs — verify rendering still native, inward ticks, fonts intact; since we didn't change rendering pipeline, preview PNGs should be identical in style).
5. `.venv/Scripts/python.exe evals/prepare_eval_fixture.py` (if not already run after final tweaks) and `.venv/Scripts/python.exe evals/run_evals.py --verify` → expect `10/10 passed`.
6. `.venv/Scripts/python.exe evals/workflow_scenarios.py` → expect `4/4` OK, and inspect `build/workflow_outputs/Graph*.png` with `Read`.
7. `git status --short` and `git diff --stat` review: confirm no unintended files, no `.mcp.json` tracked, no secrets, no commits.
