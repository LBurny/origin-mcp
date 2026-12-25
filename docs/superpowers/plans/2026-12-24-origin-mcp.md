# OriginPro Plotting MCP Server Implementation Plan

> **For agentic workers:** Implement this plan in the current session. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local, generic stdio/streamable-http MCP server (`origin_mcp`) that drives OriginPro 2027 via the official `originpro` package so an LLM can create most scientific plots as native, interactively editable Origin graphs, style them, fit/smooth data, export publication formats, and save `.opju` projects.

**Architecture:** Python 3.12 managed by `uv`; `mcp>=2.4.1,<3` (`MCPServer`) for MCP tools; `originpro` (over `OriginExt` COM) for all Origin operations. All COM calls run exclusively on one dedicated worker thread (`OriginBridge`) and re-resolve windows/worksheets by name on every call (no cached COM pointers across calls). Plotting uses two channels: probe-verified curated `plot_type` recipes (aliases incl. Chinese) plus direct `template` passthrough over the ~536 installed `.otp/.otpu` templates, with `origin_labtalk` as a universal escape hatch.

**Tech Stack:** uv 0.13+, Python 3.12 (`.python-version`), `mcp>=2.4.1,<3`, `originpro>=1.1.15,<2` (`OriginExt>=1.2.6`), `numpy>=1.26`, `openpyxl>=3.1`, `pytest>=8` (dev).

## Global Constraints

- Workspace: `E:\Github\origin-mcp` (not a git repo; do not run `git init` or commit unless the user later asks).
- Platform: Windows x64; Origin 2027 (10.4) at `C:\Program Files\OriginLab\Origin2027\Origin64.exe`; User Files dir `C:\Users\<user>\Documents\OriginLab\User Files`.
- Default Python interpreter for uv env: `3.12` (`OriginExt` ships `cp312-none-win_amd64` wheels; `originpro` requires Python `>=3.8` and local Origin `>=2021`).
- MCP SDK is **v2** (`mcp 2.4.1`): `FastMCP` was removed (`import mcp.server.fastmcp` raises `ModuleNotFoundError`). Always use:
  - `from mcp.server import MCPServer` (also `Image` exported from `mcp.server` / `mcp.server.mcpserver`)
  - `from mcp_types import ToolAnnotations, CallToolResult, TextContent`
  - `from mcp.server.mcpserver.exceptions import ToolError`
  - `ToolAnnotations(title=..., read_only_hint=..., destructive_hint=..., idempotent_hint=..., open_world_hint=...)` — Python field names are **snake_case**.
- Every tool decorator uses `structured_output=False` and functions are `async def` returning `mcp_types.CallToolResult` built by `formatting.ok_result(data, image_path=None)`. This passes `content` (JSON text + optional PNG `ImageContent`) and `structured_content` through verbatim.
- **stdio purity:** never `print()` to stdout. All logging goes to stderr or a log file (`logging.basicConfig(stream=sys.stderr, ...)`).
- **COM thread confinement:** `originpro` and `OriginExt` are imported and called **only inside `OriginBridge`'s worker thread**. Parsers (`parsers.py`) are pure Python and never import `originpro`.
- **Never kill user's Origin:** detach via `app.Exit(True)` (`releaseonly=True`). Only an instance launched by us with `mode="new"` in test code may receive `app.Exit(False)` (real exit) after tests finish.
- **Never silently discard unsaved user work:** `origin_project` `new`/`open` refuse when Origin `IsModified` is true unless `discard_unsaved=True`. `close_graph`, `remove_layer`, `in_place` require explicit `confirm=True` / `in_place=True`.
- **Column reference contract (user-facing):** `int` is **1-based Origin column number** (`1` = col A); `str` is short name (`"A"`), long name (`"Intensity"`), or `"#"` (row number as X). Internal resolved index is **0-based `int`** which matches `originpro` (`add_plot`, `to_list`, `to_col_range`, `_col_index` all take 0-based ints). Tool result schemas for inspect/list also include both `col_index` (0-based) and `col` (letter, e.g. `"A"`).

## Architecture Amendment (2026-12-24, verified by experiment)

In-process single-thread COM bridge + in-process Python `DialogWatchdog` **does not work**: `OriginExt` is a SWIG C++ extension that **holds the Python GIL throughout blocking COM calls** (measured: Python tick thread ran only 2 iterations during a 0.99s `sec -p 1` COM call, vs ~100 expected). Hence an in-process watchdog thread is starved of the GIL whenever a modal box blocks COM.

**Revised architecture:**
- `OriginBridge` (in MCP server process) spawns and manages a persistent child process `python -m origin_mcp.host_worker`, communicating via 4-byte big-endian length-prefixed JSON frames over stdin/stdout pipes (`protocol.py` framing helpers). Parent `sys.executable` guarantees same `.venv` packages. Child redirects Python `sys.stdout` to `sys.stderr` and writes frames via `os.write(1, ...)` so library `print` can never corrupt protocol; child stderr is drained continuously to logger.
- Commands are named JSON handlers (`"session.connect"`, `"data.write_columns"`, `"plot.create"`, etc.) with plain `dict` params/results (no pickling closures). Child `session` emits `{"type":"event","name":"origin_pid","pid":...}` so parent tracks the target Origin process PID in real time.
- `DialogWatchdog` runs in the **parent process** (its GIL is never held by child COM), and is only allowed to dismiss visible `#32770` dialogs of `origin_pid` **while at least one request is in flight** (`active_event` set when inflight > 0). Dismissal uses non-blocking `PostMessageW` (`VK_RETURN` verified to close Origin's custom `注意!` dialog whose OK button is not `IDOK=1`, plus real `GetDlgCtrlID` button clicks). Captured dialog text is appended to error messages / returned as `origin_dialogs` so the LLM sees Origin's native Chinese message instead of hanging.
- On child EOF/crash: all pending futures fail promptly with actionable error; next `call` auto-respawns a fresh child. On clean `aclose()`: parent sends `"__shutdown__"`, child detaches (`Exit(True)`, never closes user Origin), exits; parent force-kills only the child Python process if it fails to exit in time. Preview PNGs and exported files are written to shared filesystem paths and returned by absolute path (no binary blobs through pipe).

## File Structure (locked decomposition)

- `pyproject.toml`, `.python-version`, `.gitignore`, `.mcp.json`, `README.md`
- `src/origin_mcp/__init__.py` (`__version__`), `__main__.py`, `cli.py` (argparse + transport startup)
- `src/origin_mcp/errors.py` — `OriginMcpError(message, hint="")`, `as_tool_error(exc) -> ToolError`
- `src/origin_mcp/formatting.py` — `ok_result(data, image_path=None)`, `page_slice(items, offset, limit, key="items")` -> `(page_dict)`, `preview_file(graph_name)` -> temp path
- `src/origin_mcp/bridge.py` — `OriginBridge` single worker thread + FIFO queue; `async start()`, `async call(fn, *, timeout=120.0)`, `async aclose()`
- `src/origin_mcp/session.py` — `OriginSession` (runs only in worker thread): COM attach/new/show/hide/detach/status; `resolve_sheet`, `resolve_matrix`, `resolve_graph`, `resolve_layer`, `resolve_col`, `resolve_cols`, `col_summary`, `project_guard`, `list_windows`, `inspect_target`
- `src/origin_mcp/parsers.py` — pure-Python delimited/inline/Excel/npy parsing and designation normalization; returns plain dicts
- `src/origin_mcp/templates.py` — scan `.otp/.otpu` in Origin program dir + User Files + user templates; keyword/category search with pagination; `CHEATSHEET_MD`
- `src/origin_mcp/recipes.py` — `PLOT_RECIPES: dict[str, Recipe]`, `ALIAS_MAP`, `find_recipe(name) -> Recipe`, `recipe_catalog()`; only recipes verified by `scripts/probe_origin.py` carry `verified=True`
- `src/origin_mcp/data_ops.py` — Origin-side worksheet/matrix writes, column config, formula columns, paginated read (executed on worker thread)
- `src/origin_mcp/plotting.py` — Origin-side `create_plot`, `add_plot_to_graph`, `graph_layout`, `annotate_graph` + overlay helper used by fit/smooth
- `src/origin_mcp/styling.py` — Origin-side `apply_format` (axes, plots, fonts, page/frame) and `STYLE_PRESETS`
- `src/origin_mcp/analysis_ops.py` — Origin-side `run_fit` (linear/poly via exact math + `LinearFit` cross-check, nonlinear via `NLFit`) and `run_smooth` (`smooth` XF)
- `src/origin_mcp/io_ops.py` — Origin-side `export_graphs` (`expGraph` XF) and `run_labtalk`
- `src/origin_mcp/tools_*.py` — tool registration modules grouped by domain (`session`, `data`, `plot`, `style`, `analysis`, `io`), each exposing `register(mcp, bridge)`
- `src/origin_mcp/server.py` — `create_server(bridge: OriginBridge | None = None) -> MCPServer` wires all `tools_*.py` and resources; `mcp.run(transport=...)`
- `scripts/probe_origin.py` — one-off real-Origin 2027 capability probe in isolated `Origin.Application` instance (closes only its own instance)
- `tests/` — unit tests (no Origin required) + `tests/test_origin_integration.py` (marked `integration`, skipped unless `ORIGIN_MCP_RUN_INTEGRATION=1`)
- `evals/` — `evaluation.xml` (10 read-only QA pairs), `run_evals.py` (seeds isolated Origin fixture then solves & verifies via read-only MCP tools), `workflow_scenarios.py` (10 multi-tool real-Origin plotting workflows)

---

### Task 1: uv Scaffold, Errors, Formatting, and Single-Thread COM Bridge

**Files:**
- Create: `pyproject.toml`, `.python-version`, `.gitignore`, `src/origin_mcp/{__init__,__main__,cli,errors,formatting,bridge}.py`
- Test: `tests/test_bridge.py`, `tests/test_formatting_errors.py`

**Interfaces:**
- Produces:
  - `OriginMcpError(message: str, hint: str = "")` with `.message`, `.hint`; `as_tool_error(exc: BaseException) -> ToolError` (includes `hint` and logs traceback of unexpected errors to stderr logger, never stdout).
  - `ok_result(data: dict[str, Any], image_path: Path | None = None) -> CallToolResult`
  - `OriginBridge()`: `async start() -> None`, `async call(fn: Callable[[], T], *, timeout: float = 180.0) -> T`, `async aclose() -> None`, `.thread_id: int | None`, `.is_alive -> bool`. Bridge itself never imports `originpro` (the `fn` closure does, or calls `OriginSession` methods on the worker thread).

- [ ] **Step 1: Create project config and sync deps with uv**

`pyproject.toml` essentials:
```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "origin-mcp"
version = "0.1.0"
description = "Local MCP server for interactive scientific plotting in OriginPro via originpro"
requires-python = ">=3.12,<3.13"
dependencies = [
    "mcp>=2.4.1,<3",
    "originpro>=1.1.15,<2",
    "numpy>=1.26",
    "openpyxl>=3.1",
]

[project.scripts]
origin-mcp = "origin_mcp.cli:main"

[dependency-groups]
dev = ["pytest>=8.0"]

[tool.pytest.ini_options]
testpaths = ["tests"]
markers = ["integration: tests that drive a real Origin 2027 instance"]
addopts = "-m 'not integration'"

[tool.hatch.build.targets.wheel]
packages = ["src/origin_mcp"]
```
Run:
```bash
cd /e/Github/origin-mcp
printf '3.12\n' > .python-version
uv sync --python 3.12
```
Expected: `.venv` created with CPython 3.12, `originpro`, `OriginExt` cp312 wheel, `mcp` 2.x, `numpy`, `openpyxl`, `pytest` installed without build errors.
Verify imports and `Client` stdio signature for later tasks:
```bash
uv run python -c "from mcp.server import MCPServer, Image; from mcp_types import ToolAnnotations, CallToolResult, TextContent; from mcp.server.mcpserver.exceptions import ToolError; import originpro, OriginExt, mcp; print('ok', mcp.__file__)"
```
Expected: prints `ok ...`. Also run a tiny inspection of `mcp.client.stdio` (`StdioServerParameters` presence) and `Client.__init__` signature so Task 4 tests use exact names.

- [ ] **Step 2: Write failing tests for bridge and formatting/errors**

`tests/test_bridge.py`:
```python
import threading
import pytest
from origin_mcp.bridge import OriginBridge

@pytest.mark.asyncio
async def test_bridge_runs_all_jobs_on_one_dedicated_thread_in_order():
    b = OriginBridge()
    await b.start()
    try:
        async def job(i):
            return await b.call(lambda i=i: (threading.get_ident(), i))
        results = await asyncio.gather(*(job(i) for i in range(10)))
        assert [r[1] for r in results] == list(range(10))
        assert len({r[0] for r in results}) == 1
        assert results[0][0] != threading.get_ident()
        assert b.is_alive
    finally:
        await b.aclose()
    assert not b.is_alive

@pytest.mark.asyncio
async def test_bridge_propagates_exception_and_survives():
    b = OriginBridge()
    await b.start()
    try:
        with pytest.raises(ValueError, match="boom"):
            await b.call(lambda: (_ for _ in ()).throw(ValueError("boom")))
        assert await b.call(lambda: 42) == 42
    finally:
        await b.aclose()
```
(Add `import asyncio`.)

`tests/test_formatting_errors.py`: assert `ok_result({"a": 1})` has `structured_content == {"a": 1}`, 1 `TextContent` with `"a": 1` JSON; with a tiny valid PNG file written to `tmp_path` it adds a second content item of type `"image"` with `mime_type == "image/png"`; `as_tool_error(OriginMcpError("no sheet", "use origin_import_file"))` is a `ToolError` whose `str()` contains both `"no sheet"` and `"origin_import_file"`.

- [ ] **Step 3: Run tests to confirm RED**

Run: `uv run pytest tests/test_bridge.py tests/test_formatting_errors.py -q`
Expected: FAIL (`ModuleNotFoundError: No module named 'origin_mcp'` or missing symbols).

- [ ] **Step 4: Implement errors, formatting, bridge, minimal package/cli**

`bridge.py` core implementation (complete logic to use):
```python
class OriginBridge:
    def __init__(self) -> None:
        self._q: queue.Queue[tuple[Callable[[], Any], concurrent.futures.Future] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self.thread_id: int | None = None
        self._lock = threading.Lock()
        self._on_worker_cleanup: list[Callable[[], None]] = []

    def add_cleanup(self, fn: Callable[[], None]) -> None:
        self._on_worker_cleanup.append(fn)

    async def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._q = queue.Queue()
            self._thread = threading.Thread(target=self._run, name="origin-com-worker", daemon=True)
            self._thread.start()
        for _ in range(100):
            if self.thread_id is not None:
                return
            await asyncio.sleep(0.01)

    def _run(self) -> None:
        self.thread_id = threading.get_ident()
        while True:
            item = self._q.get()
            if item is None:
                break
            fn, fut = item
            if fut.set_running_or_notify_cancel():
                try:
                    fut.set_result(fn())
                except BaseException as exc:
                    fut.set_exception(exc)
        for fn in reversed(self._on_worker_cleanup):
            try:
                fn()
            except Exception:
                logger.exception("bridge worker cleanup failed")

    async def call(self, fn: Callable[[], Any], *, timeout: float = 180.0) -> Any:
        await self.start()
        assert self._thread is not None
        if threading.get_ident() == self.thread_id:
            return fn()  # never deadlock if already on worker thread
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self._q.put((fn, fut))
        return await asyncio.wait_for(asyncio.wrap_future(fut), timeout=timeout)

    async def aclose(self) -> None:
        t = self._thread
        if t is None or not t.is_alive():
            self._thread = None
            return
        self._q.put(None)
        await asyncio.to_thread(t.join, 15.0)
        self._thread = None
        self.thread_id = None
```
`cli.py`: `argparse` with `--transport {stdio,streamable-http}` (default `stdio`), `--host` (`127.0.0.1`), `--port` (`8765`), `--log-level` (`INFO`), builds `create_server()` and calls `server.run(transport=..., host=..., port=...)` for HTTP or `server.run()` for stdio. Register `bridge.add_cleanup(...)` later so session detaches on worker shutdown. Note: on shutdown, `MCPServer` lifespan (`@asynccontextmanager`) in `server.py` must `await bridge.aclose()` on exit and never exit Origin.

- [ ] **Step 5: Run tests to confirm GREEN + check uv lock**

Run: `uv run pytest tests/test_bridge.py tests/test_formatting_errors.py -q`
Expected: all pass. Confirm `uv.lock` exists and `.venv\Scripts\origin-mcp.exe` is created.

---

### Task 2: Pure Python Data Parsers and Real-Origin Capability Probe

**Files:**
- Create: `src/origin_mcp/parsers.py`, `scripts/probe_origin.py`
- Test: `tests/test_parsers.py`, `tests/test_probe_origin.py` (integration marker)

**Interfaces:**
- `parsers.py` (pure Python, imports only `csv, io, math, pathlib, re, openpyxl, numpy`):
  - `Designation` strings: `"X", "Y", "Z", "YErr", "XErr", "Label", "Group", "None"` and `normalize_designation(s: str) -> str` mapping aliases (`"E"->"YErr"`, `"M"->"XErr"`, `"ED"->"YErr"`, `"YERR"->"YErr"`, `"err"`/`"error"`/`"误差"` -> `"YErr"`, `"x"`->`"X"`, `"y"`->`"Y"`, `"L"`->`"Label"`, etc.).
  - `to_origin_value(v: Any) -> float | str | None`: `None`/`""`/`"NaN"`/`"--"` -> `float("nan")` for numeric contexts or `None` for Origin `SetData` missing values (probe confirms whether `None` or `float('nan')` yields `--` in Origin; store constant `MISSING = float("nan")` and adjust after probe). Clean `inf` -> `nan`.
  - `parse_delimited_text(text, *, delimiter="auto", skip_rows=0, header_row="auto", comment_prefixes=("#",)) -> dict` returning `{"headers": list[str], "columns": list[list[Any]], "n_rows": int}`. Auto-delimiter scores candidates `[',', '\t', ';', ' ']` for consistent field count across non-skipped data rows; `header_row="auto"` treats row 0 as header if any cell fails numeric conversion and a later row is numeric, otherwise synthesizes `Col1..ColN`. Ragged rows padded with `None`. Raises `OriginMcpError` with `hint` if 0 data rows.
  - `read_data_file(path: str | Path, *, sheet: int | str = 0, delimiter="auto", skip_rows=0, header_row="auto", encoding="auto") -> dict` handling `.csv/.tsv/.txt/.dat` (`encoding="auto"` tries `utf-8-sig`, `utf-8`, `gb18030`, `cp1252`, `latin1` on decode errors), `.xlsx/.xlsm` via `openpyxl.load_workbook(..., read_only=True, data_only=True)` (`sheet` by name or 0-based index; `skip_rows` skips leading rows), `.npy` (1D -> single Y col; 2D -> N columns), `.npz` (sorted keys -> columns named after keys). Raises `OriginMcpError` for missing file, unsupported ext (`.xls` -> hint to use `native=True` Origin Data Connector import), empty sheet.
  - `columns_from_input(columns: list[dict] | dict | None, table_text: str | None, *, has_header: bool | str = "auto", delimiter: str = "auto") -> tuple[list[dict], list[list[Any]]]` normalizing inline input into `specs=[{"name", "long_name", "units", "designation"}], data_cols` with equal padded lengths (numeric values converted via float when possible, strings kept for Label/Group/categorical columns).

- [ ] **Step 1: Write failing parser tests** covering: comma/TSV/semicolon auto-detect, GBK-encoded `.csv` bytes read via `encoding="auto"`, `skip_rows=2` skipping instrument preamble lines, non-header numeric file synthesizes names, non-numeric first row detected as header, ragged rows padded to `NaN`/missing, Excel `.xlsx` written with `openpyxl` read back with named sheet and header, `.npy`/`.npz` roundtrip, inline dict `{"x": [1,2,3], "y": [2,4,6]}` yields designations `["X", "Y"]`, Chinese designation aliases `"Y误差"`/`"YErr"` normalize properly, error on nonexistent file carries `.hint`.

- [ ] **Step 2: Run tests to confirm RED**

Run: `uv run pytest tests/test_parsers.py -q` -> Expected: FAIL (`ModuleNotFoundError` / `ImportError`).

- [ ] **Step 3: Implement `parsers.py` and confirm GREEN**

Run: `uv run pytest tests/test_parsers.py -q` -> Expected: all pass.

- [ ] **Step 4: Build & run real-Origin capability probe (read-only discovery in isolated instance)**

Write `scripts/probe_origin.py` using stdlib + installed `OriginExt`/`originpro` inside a single plain thread (script itself runs in one thread — simple synchronous script, no asyncio needed):
1. Record existing `Origin64.exe` PIDs via `subprocess` (`tasklist` / PowerShell `Get-Process`) before launch so probe never touches pre-existing instances.
2. `import OriginExt`; `app = OriginExt.Application()`; `app.LT_execute('sec -poc')`; `app.Visible = 1` (or `MAIN` visible enum via `op.set_show(True)`).
3. Wrap every probe case in `try/except` and record `{"ok": bool, "detail": ..., "error": str(e)}` into a results dict; never abort whole probe on one failure. Probe items:
   - `session`: `op.lt_int('@V')`, `op.path('e')`, `op.path('u')`, `app.Visible` before/after `set_show`, `getattr(app, 'IsModified', None)`, `app.IsModified` setter behavior.
   - `worksheet`: `op.new_sheet()`; `from_list` with `axis='X'`, `'Y'`, `'Z'`, `'E'`, `'M'`, `'L'` on separate cols; record each `wks.obj[i].GetType()` / `wks.get_int` / column `type` value so we map designation <-> internal column type int accurately. Test `wks.from_list` with `None` vs `float('nan')` -> read `to_list` back (check `math.isnan` or `0xFFFFFFFF` missing sentinel) and `wks.obj` missing value behavior. Record `wks.lt_range(False)`, `wks.cols`, `wks.rows`, `wks.get_labels('L')` or `get_labels()` return structure, `wks.set_labels`. Test setting formula `wks.obj[4]` or LabTalk `[Book]1!col(C)=...` (`wks.lt_exec('col(C)=col(A)^2;')` and `wks.obj` recalc via `wks.method_int('recalculate')` / LabTalk `recalc` — record which updates computed column values).
   - `matrix`: `ms = op.new_sheet('m')`, `ms.from_np(np.array([[1,2],[3,np.nan]], dtype=np.float64))`, `ms.xymap = (-1, 1, 0, 10)` then read back `ms.xymap`, `ms.to_np2d()` shape & values, `ms.get_missing_value()`, `ms.lt_range(False)`.
   - `plotting & recipes`: for each candidate recipe tuple `(key, source_kind, template, strategy, plot_code, iy_kind)`, try creating graph in dedicated instance, plotting simple synthetic data (20 rows x/y/yerr/z/matrix) via candidate strategies:
     - Strategy `add_plot`: `gp = op.new_graph(template=tpl)` (catch `None` -> template load failed) -> `gl = gp[0]` -> `gl.add_plot(wks, coly=..., colx=..., colz=..., type=plot_code, colyerr=..., colxerr=...)` (or for group/box/indexed templates try `plotxy` with `template` / XF `plotgboxraw`, `plot_binnedscatter` etc. as fallback).
     - Strategy `plotxy`: `op.lt_exec(f'plotxy iy:={wks.to_xy_range(cx, cy, cyerr, cxerr)} plot:={plot_code} ogl:=[<new template:={tpl} name:={gname}>] legend:=1 rescale:=1')` and multi-Y variant loop with `ogl:=[{gname}]1!` for subsequent series.
     - Strategy `plotxyz`: `plotxyz iz:=[B]1!(1,2,3) plot:=<code or 230> ogl:=[<new template:={tpl} name:={gname}>] rescale:=1`.
     - Strategy `matrix` (`plotm`): `plotm im:=[M]1!1 plot:=<code> ogl:=[<new template:={tpl} name:={gname}>] rescale:=1` for candidate codes (probe codes: heatmap 226? contour 226? 3D surface 103 / 104 / 105 / 240? Use `add_mplot` + `new_graph(template='contour'/'Heat_Map'/'glCMAP'/'3D')` variants too — record which combo yields `len(gp) >= 1` and `len(gp[0].plot_list()) >= 1` and non-error export).
     After each plot candidate: call `gp.rescale()` if present, `gp.save_fig(png_path, type='png', width=800)` and check returned string non-empty AND file size > 2000 bytes AND PNG signature `\x89PNG\r\n\x1a\n` AND dimensions > 0. Save PNGs for a small subset to `build/probe_pngs/` so we can inspect visually. Record `gp.name`, `len(list(gp))` (layers count via `gp.obj.Layers` or `sum(1 for _ in gp)` — probe `len(gp)` from `BasePage.__len__`!), plot counts per layer `len(gl.plot_list())`. Destroy each test graph immediately after (`gp.destroy()` or `po.DestroyPage`) to keep instance clean, and close temp workbooks too.
   - `styles & annotations & layout` (probe exact property/method names on Origin 2027):
     - Axis: `ax = gl.axis('x')`; `ax.scale='log10'`, `ax.set_limits(1, 100, ...)`, `ax.title='Time'`; record working `gl.set_int(...)`/`gl.obj.SetNumProp` or layer-scoped LabTalk `layer.x...` for tick direction (`in`=1/`out`=0? test reading `x.ticks` or `x.majorTicks`), minor ticks count, major/minor grid lines (`x.majorGrid`/`x.grid` properties), reverse axis, axis title font size (via `gl.label('xb')` object `fontSize`/`fsize` — inspect `dir(label)`/`get_float` candidates and `label.text`).
     - Frame/box mode: top/right axes visibility property on layer (`showaxes` bit mask / `gl.obj.GetNumProp` probe candidates) and `laysetscale`/`laysetfont` options read from their `.OXF` files (`C:\Program Files\OriginLab\Origin2027\X-Functions\Graph Manipulation\laysetfont.OXF`, `laysetscale.OXF`) — parse `.OXF` XML in probe to print exact var names + `comboString` + `syntax` for `laysetfont`, `laysetscale`, `laylink`, `legendupdate`, `newinset`, `fitpoly`, `fitLR`, `smooth`, `plotgboxraw`, `plotxyz`, `plotm` into `build/oxf_reference.json` so subsequent code reads real names.
     - Plot styling: `p.color = '#ff0000'` then `p.color` getter; `p.symbol_size`, `p.symbol_kind` probe mapping for circle/square/triangle/diamond (set `kind` 1..8 and check symbol preview or Origin docs values); `p.transparency = 30`; `p.set_cmd('-w 20')` / `('-w 2')` vs line width getter — find how line width and line style (`-d`) map to points (record via `gl.obj.LT_execute('range rr=...; get rr -w ...')` or `set_cmd` + read back).
     - Layers: `gp.add_layer(2)` vs `layadd igp:=<name> type:=2` (and `type:=righty` string — test which succeeds) for right-Y layer; `layarrange igp:=<name> row:=2 col:=2` return bool and resulting layers count; `addline type:=1 value:=5` (vertical=0? horizontal=1? probe records which axis range changed!) — critical: check `addline` `type` mapping against line x1/y1 coordinates; `lay.add_label("α \\+(2)", ...)` via `op.lt_exec` with Origin escape `r"\g(a)\+(2)"` and export PNG to visually confirm Greek α superscript 2 renders; legend show/hide via `gl.label('legend')` `show` property and position via `x`/`y` or `legendupdate` options from `.OXF`.
   - `fit & smooth`:
     - `LinearFit`: `lr = op.LinearFit(); lr.set_data(wks, 0, 1); rr = lr.result()` -> dump JSON-serializable structure keys of `rr` (converted via custom default=str) so we know exact key path for slope/intercept/errors/R².
     - `fitpoly` via LabTalk into new columns: test `wks.lt_exec('fitpoly iy:=(1,2) polyorder:=2 oy:=(4,5);')` (or `fitpoly (1,2) 2 ...` from syntax) and check whether columns 4,5 populate without opening dialogs. Prefer pure numpy `polyfit` + `polyval` if dialog-free path differs — record result.
     - `NLFit('Gauss')`: `m = op.NLFit('Gauss'); m.set_data(wks, 0, 1); m.param_box(); m.fit(); res = m.result()` -> dump key paths for `y0, xc, w, A` values and `R2`/COD; then test curve extraction without permanent report books: call `m2.report()` on a fresh `NLFit` -> returns `(r_range, c_range)` -> inspect `op.find_sheet('w', c_range)` shape/columns and how to find its book page (`wks.get_book()`) to `.destroy()` temp curve/report workbooks cleanly (record exact cleanup calls that work and leave no extra workbooks!).
     - `smooth`: `wks.lt_exec('smooth iy:=(1,2) method:=sg npts:=11 polyorder:=2 oy:=(4,5);')` -> verify columns 4 and 5 filled (or default `oy` if omitted creates new columns automatically — probe both `oy:=` omitted and explicit output new columns via LabTalk `wks.add_col()`/`cols` increment then `to_col_range`).
   - `export & project & lifecycle`:
     - `expGraph` formats via `gp.save_fig` for `png, jpg, tif, bmp, pdf, eps, svg, emf` (check extension and non-empty bytes; record `tr1` DPI property names by exporting PNG/TIF with `tr1.Resolution:=600` vs `width` and reading PNG IHDR pixel dims via `struct.unpack('>II', data[16:24])`).
     - `op.save(path_opju)` -> returns True; `IsModified` true/false before and after save; `app.Exit(True)` (`releaseonly=True`) on a second `ApplicationSI` handle while first instance running -> confirm Origin process still running after release, then re-attach with `OriginExt.ApplicationSI()` -> works.
4. Cleanup: `try: app.Exit(False)` (this `app` was created by probe via `Origin.Application` multi-instance COM; verify with `tasklist` diff that ONLY PIDs created after probe start are terminated and any pre-existing Origin PIDs are untouched).

Run: `uv run python scripts/probe_origin.py` (may take 2–6 minutes for dozens of plot recipes and exports; set Bash timeout to 600000 ms).
Expected: exits 0, writes `build/probe_results.json` and `build/oxf_reference.json`, no leftover `Origin64.exe` processes that weren't running before, `build/probe_pngs` contains real Origin renders.
Read key sections of `build/probe_results.json` and `build/oxf_reference.json` and view 3–4 sample PNGs with `Read` tool to lock exact recipe strategies, type IDs, designation type ints, line width units, symbol codes, grid/frame property names, fit result keys, and curve-sheet cleanup procedure.

---

### Task 3: Templates Catalog and Verified Recipes Registry

**Files:**
- Create: `src/origin_mcp/templates.py`, `src/origin_mcp/recipes.py`
- Test: `tests/test_templates_recipes.py`

**Interfaces:**
- `templates.py`:
  - `CATEGORY_KEYWORDS: dict[str, tuple[str, ...]]` for categories `basic`, `bar_column`, `stats_distribution`, `heatmap_contour`, `3d_surface`, `polar_ternary`, `specialized`, `multi_axis_panel`, `fitting_analysis`, `other`.
  - `curated_template_hints() -> dict[str, dict]` mapping known template base names (case-insensitive) to `{"category", "roles_hint", "description_zh"}` for ~120 common templates (from the verified 536 list).
  - `scan_template_files(dirs: list[Path]) -> list[dict]` pure function scanning `.otp`/`.otpu` files in given directories (dedup by casefold stem), returns `{"name", "file", "extension", "category", "roles_hint", "description"}`.
  - `search_templates(templates: list[dict], *, query: str = "", category: str = "all", limit: int = 30, offset: int = 0) -> dict` with ranked matching (exact stem match first, prefix next, substring in name/description next), returns `{"total": ..., "count": ..., "offset": ..., "items": [...], "has_more": bool, "next_offset": int | None}`.
  - `CHEATSHEET_MD: str` — Origin escape sequences (`\g(a)` α, `\g(D)` Δ, `\+(2)` superscript, `\-(2)` subscript, `\b(...)`, `\i(...)`, `\f:Arial(...)`), line width / symbol tips, and workflow recipe examples for `origin_plot` (3+ concrete JSON examples).
- `recipes.py`:
  - `Recipe` frozen dataclass: `key: str`, `aliases: tuple[str, ...]`, `label_zh: str`, `category: str`, `source: str` (`"worksheet" | "matrix"`), `strategy: str` (`"add_plot" | "plotxy" | "plotxyz" | "plotm"`), `template: str`, `plot_code: int` (Origin plot type id, `230` = auto from template), `default_mapping` / `requires` (e.g. `("x", "y")`, `("x", "y", "y_err")`, `("x", "y", "z")`, `("z",)`), `supports_multi_y: bool = True`, `verified: bool = True` (only include recipes that passed probe!). Also optional `extra_labtalk` hook name for special multi-role plots (e.g. bubble size/color column designation handling).
  - `PLOT_RECIPES` ordered dict of verified recipes (target ~45–60 depending on probe pass rate, spanning line/scatter/line_symbol/spline/step/area/stacked_area/drop_line/errorbar_y/errorbar_xy/column/bar/stacked_column/grouped_column/stacked_bar/percent_column/floating_column/bar_error/box/box_data/violin/violin_box/histogram/hist_stacked/pareto/pie/donut/bubble/lollipop/heatmap/heatmap_xy/contour/contour_line/tricontour/surface_3d/wireframe_3d/scatter_3d/bar_3d/waterfall_3d/offset_stack/polar_line/polar_scatter/polar_bar/radar/wind_rose/ternary/ternary_line/vector/qq/hexbin — only those passing real-Origin probe).
  - `find_recipe(plot_type: str) -> Recipe` (casefold, strip spaces/hyphens, lookup in `ALIAS_MAP` including Chinese names; unknown -> raise `OriginMcpError` listing top close matches via `difflib.get_close_matches` and hint to use `origin_search_templates` + `template=`).
  - `recipe_catalog() -> list[dict]` summary for resource/tool descriptions.

- [ ] **Step 1: Write failing tests** for `scan_template_files` (tmp dir with `.otp`, `.otpu`, duplicates), `search_templates` (exact match ranks first, query `"violin"` finds `Violin`, category filter, `limit=2, offset=2` pagination fields `total/has_more/next_offset`), `find_recipe` canonical + alias (`"Scatter"`, `"散点图"`, `"box_plot"`, `"heat_map"` after alias normalization) and unknown recipe raising `OriginMcpError` whose `.message`/`.hint` mentions `origin_search_templates`, plus invariant test: every `Recipe` in `PLOT_RECIPES` has `verified is True` and non-empty `template` or valid `strategy`, no duplicate aliases mapping to different recipes (or deterministic explicit override).

- [ ] **Step 2: RED -> Implement `templates.py` & `recipes.py` using probe results -> GREEN**

Run:
```bash
uv run pytest tests/test_templates_recipes.py -q
```
Expected: all pass. Note `recipes.py` descriptions for `plot_type` in `origin_plot` docstring are generated dynamically from `PLOT_RECIPES` keys so schema description matches code exactly.

---

### Task 4: OriginSession (COM Session, Resolution, Guards, Inspect)

**Files:**
- Create: `src/origin_mcp/session.py`
- Test: `tests/test_session_unit.py` (pure unit with fakes), `tests/test_session_origin.py` (`integration`)

**Interfaces (all `OriginSession` methods run on bridge worker thread unless pure):**
- `OriginSession(default_mode: str = "attach")`
  - `connect(mode: str | None = None, visible: bool = True) -> dict` — `mode="attach"`: if current `po._app` alive reuse after verifying `LT_execute`/`LT_get_var('@V')` works; else create `OriginExt.ApplicationSI()` and assign `originpro.config.po._app = app`, `app.LT_execute('sec -poc')` (or poll `app.LT_get_var('@V')` until non-error), `po.Exit` not called. `mode="new"`: create `OriginExt.Application()`, `app.LT_execute('sec -poc')`, set `po._app = app`. Track `self.owned = (mode == "new")` and `self.mode`. On both: `if visible: op.set_show(True)`; set `self.connected=True`. On any connect failure clear `po._app = None` and raise `OriginMcpError` with actionable hints (Origin installed? license dialog open? try `mode='new'`).
  - `ensure_connected(visible: bool | None = None)` — if not connected or `LT_get_var('@V')` fails, auto-connect using `self.mode` (`visible` default `True` unless configured hidden). Called at start of every Origin-touching op.
  - `show(visible: bool)`, `detach() -> dict` (calls `app.Exit(True)` if `po._app` non-None; sets `po._app=None`; `self.connected=False`; never kills Origin), `close_owned() -> dict` (only if `self.owned and self.connected` and explicit call -> `app.Exit(False)`, else `OriginMcpError` explaining it refuses to close non-owned Origin).
  - `status() -> dict` — `connected`, `mode`, `owned`, `visible`, `origin_version` (`op.lt_float('@V')` when connected), `user_files_dir` (`op.path('u')`), `exe_dir` (`op.path('e')`), `project_path` (`op.path('p')` — handle invalid/empty safely), `is_modified` (`bool(app.IsModified)` via safe getattr), `counts` (`graphs`, `workbooks`, `matrices` counted via `po.GetGraphPages()` / `GetWorksheetPages()` / `GetMatrixPages()` iterable lengths — probe confirms iterable protocol; fallback `op.graph_list('p')`).
  - `list_windows(kind="all", limit=50, offset=0) -> dict` — `kind` in `all/graph/workbook/matrix`; items include `type`, `name` (short), `long_name`, `layers` or `sheets`/`cols`, `is_active`. Paginated via `page_slice`.
  - `resolve_sheet(ref: str | None = None, sheet: str | int | None = None) -> Any` (`WSheet`) — accepts `None` (active sheet), `"Book1"`, `"[Book1]1"`, `"Book1!Sheet2"`, or `(book, sheet_name_or_1based_index)`; builds Origin range ref string and calls `op.find_sheet('w', ref)`; fallback `op.find_sheet('w', book)` then index via book `Layers(sheet-1)` (`wb.Layers` or `wb._sheet` — use `wks.get_book()` / `op.find_book` `Layers` verified in probe). Raises `OriginMcpError` listing currently open workbook names on failure.
  - `resolve_matrix(ref: str | None = None, matrix: str | int | None = None) -> Any` — `op.find_sheet('m', ref)` with clear error listing matrix books.
  - `resolve_graph(name: str = "active") -> Any` — `name=="active"` uses `op.find_graph('')` (active graph); else `op.find_graph(name)`; raises `OriginMcpError` listing open graph names when missing.
  - `resolve_layer(gp, layer: int | str = 1)` — `layer` 1-based int or `"active"` -> `gp[0]` for 1 (`gp[layer-1]`); validate `1 <= layer <= layer_count(gp)` (`len(gp)` verified `__len__` returns `self.obj.Layers` count — check `int(self.obj.Layers)` works in probe; else `sum(1 for _ in gp)`).
  - `resolve_col(wks, ref: int | str, *, allow_row_number: bool = True) -> int | str` — `bool` rejected explicitly (Python bool is int subclass!). `int`: must be `>= 1` and `<= max(wks.cols, ref)`? Allow columns up to `wks.cols` (or `wks.cols` current count; reject `> max(wks.cols, 1)`? For `x`/`y` plotting require existing column: `1 <= ref <= wks.cols`, else error with available range and long names). Returns `ref - 1` (0-based int). `str`: strip; `"#"` -> if `allow_row_number` return `"#"` else error; else `idx = wks._col_index(ref)` (probe: `wks._col_index` works on real WSheet via `FindCol`); if `idx < 0` raise `OriginMcpError(f"列 '{ref}' 在 {sheet_ref} 中不存在", hint=...)` listing first 40 columns `"A(long_name)[X]"`. Return `int(idx)` (0-based).
  - `resolve_y_list(wks, y_spec) -> list[int | str]` — `None` -> auto all columns with Y designation (`col_type` for Y) else all non-X columns `1..cols`; single `int|str` -> `[resolve_col]`; list -> flattened resolved list. Similarly `resolve_first_col` / `resolve_opt_col` for optional `y_err`, `x_err`, `z`, `size`, `group`, `label`.
  - `designation_of(wks, col0: int) -> str` — map Origin column type int (from probe, e.g. `{1: 'Y', 2: 'X', ...}` filled from real probe values) to label (`"X"`, `"Y"`, `"YErr"`, `"XErr"`, `"Z"`, `"Label"`, `"Group"`, `"None"`); set designation via `wks.from_list` / column `SetDesignation` — probe exact API (`wks.obj[col0].SetDesignation` or `wks.lt_exec(f'wks.col{n}.type={code}')` — use probe-verified method!). Put `set_col_designation(wks, col0, designation: str)` in `session.py`/`data_ops.py` using probe-verified method.
  - `sheet_ref_of(wks) -> str` -> `wks.lt_range(False)` (probe format e.g. `[Book1]1`).
  - `col_summary(wks, *, max_cols: int = 60) -> list[dict]` — for each col: `col_index` (0-based), `col_num` (1-based), `col` (Excel-style letters `A`, `B`...`AA`), `long_name`, `units`, `comments`, `designation`, `n_rows`. Use `wks.obj[i].GetLongName()` / `wks.get_label(i, 'L')` and `GetUnits()`/`GetComments` (probe exact getters on `WColumn` COM object — verified in `originpro` source `SetLongName`, `SetUnits`, `SetComments` -> getters `GetLongName`, `GetUnits`, `GetComments`).
  - `inspect_target(target, name="", layer=None, sample_rows=5, max_items=200) -> dict`:
    - `graph`: `graph_name`, `long_name`, `n_layers`, layers (each: `layer` 1-based, `name`, `x`/`y` `{"from","to","step","scale"}` via `gl.axis('x')` props, axis titles via `gl.label('xb').text` / `yl` safe try, `plots`: `[{"plot_index": 0-based, "lt_range": p.lt_range(), "color_rgb": p.color, "group": p.group}]`); optional `layer` filter; include `x2`/`y2` axis ranges for multi-Y layers if present (safe try).
    - `worksheet`: `sheet_ref`, `book`, `cols`, `n_rows` (`wks.rows`), `columns` (from `col_summary` truncated to `max_items`), `preview` (first `min(sample_rows, n_rows, 50)` rows as list of dicts keyed by column letter, values converted NaN->`None`).
    - `matrix`: `sheet_ref`, `rows`, `cols`/`dim` (`ms.shape` — verify attribute on `MSheet` from `base.py` `shape`), `xymap` (`list(ms.xymap)`), `z_range` (`min`/`max` of finite values from `ms.to_np2d()` without dumping full matrix; for big matrices compute via numpy on `to_np2d()`).

- [ ] **Step 1: Write unit tests with fake `WSheet`/`WBook`/`Graph` objects** (simple Python fakes implementing `_col_index`, `cols`, `rows`, `obj[i]` with `GetLongName`, etc.) verifying:
  - `resolve_col` `1 -> 0`, `"B" -> 1`, `"#"` -> `"#"`, `True` raises `OriginMcpError` (bool trap), `0` raises with `hint` explaining 1-based, missing `"ZZ"` raises listing available columns.
  - `resolve_y_list` auto-select picks Y-designated columns (uses monkeypatched `designation_of`).
  - `resolve_layer` 1-based indexing and out-of-range error listing layer count.
- [ ] **Step 2: RED -> implement `session.py` -> unit tests GREEN**
  Run: `uv run pytest tests/test_session_unit.py -q` -> PASS.
- [ ] **Step 3: Write integration test `tests/test_session_origin.py` and verify on real Origin**
  - Launches dedicated `OriginSession` with `mode="new"`, checks `status()` (`connected=True`, `origin_version` >= 10.4, `owned=True`), creates sheet with X/Y/YErr designations, `inspect_target` reports correct column letters/designations/preview, `show(False)` then `show(True)`, `detach()` leaves Origin process running, reconnect via `attach` works, final cleanup closes only this owned test instance (`close_owned()`).
  Run: `ORIGIN_MCP_RUN_INTEGRATION=1 uv run pytest tests/test_session_origin.py -q -m integration` (in Git Bash set env via `ORIGIN_MCP_RUN_INTEGRATION=1 uv run ...`). Expected: PASS. (`conftest.py` provides `skipif` based on env var.)

---

### Task 5: Server Skeleton, Session/Project/Template Tools, MCP Protocol Tests

**Files:**
- Create: `src/origin_mcp/tools_common.py` (shared decorator/helper `origin_tool(mcp, name, title, annotations_kwargs)` wrapping async handler with consistent error mapping via `as_tool_error`), `src/origin_mcp/tools_session.py`, `src/origin_mcp/server.py`
- Modify: `src/origin_mcp/bridge.py` if needed for cleanup hook already present (`add_cleanup`)
- Test: `tests/test_mcp_tools_session.py`, `tests/test_stdio_protocol.py`

**Interfaces:**
- `tools_common.py`:
```python
def register_tool(mcp: MCPServer, *, name: str, title: str,
                  read_only: bool = False, destructive: bool = False,
                  idempotent: bool = False, open_world: bool = False):
    ann = ToolAnnotations(title=title, read_only_hint=read_only,
                          destructive_hint=destructive,
                          idempotent_hint=idempotent, open_world_hint=open_world)
    def deco(fn):
        @mcp.tool(name=name, title=title, annotations=ann, structured_output=False)
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                out = await fn(*args, **kwargs)
            except ToolError:
                raise
            except Exception as exc:  # noqa: BLE001 - map to actionable tool error
                raise as_tool_error(exc) from exc
            if isinstance(out, CallToolResult):
                return out
            return ok_result(out)
        return wrapper
    return deco
```
Note: verify `@mcp.tool` + `functools.wraps` preserves signature for MCP 2 `func_metadata` (it uses `inspect`/`get_type_hints` which follow `__wrapped__` via `inspect.signature` default — test in this task; if signature breaks, apply `mcp.tool(...)(wrapper)` without `functools.wraps` and set `wrapper.__name__ = name`, `wrapper.__doc__ = fn.__doc__`, `wrapper.__annotations__ = fn.__annotations__` — verify with `await server.list_tools()` asserting non-empty parameter properties!).
- Also helper `async def run_origin(bridge: OriginBridge, fn: Callable[[], T], *, timeout: float = 180.0) -> T: return await bridge.call(fn, timeout=timeout)`.
- `create_server(bridge: OriginBridge | None = None) -> MCPServer`:
  - `bridge = bridge or OriginBridge()`
  - lifespan `@asynccontextmanager async def app_lifespan(app)` yields `{"bridge": bridge}` and on exit calls `session_manager.detach_safely()` via worker if bridge alive, then `await bridge.aclose()`.
  - `mcp = MCPServer("origin_mcp", title="OriginPro Plotting MCP", version=__version__, instructions=INSTRUCTIONS, lifespan=app_lifespan, log_level="INFO")` — `instructions` (short, high-signal Chinese/English workflow guide for LLMs: 1. default `attach` visible Origin; 2. import/write data -> `sheet_ref` -> `origin_plot` -> returns `graph_name` + PNG preview -> use `origin_inspect` to see indices then `origin_format`/`origin_add_plot`/`origin_annotate` -> `origin_export`/`origin_project save`; 3. column refs 1-based ints or letters/short names/long names; 4. Origin escape sequences for Greek/superscripts).
  - `session = OriginSession()` bound inside worker via `lambda` closures (create `OriginSession` on first call inside worker or instantiate plain Python object — safe either way as its COM attributes are only touched inside methods run by `bridge.call`).
  - Registers `tools_session.register(mcp, bridge, session)` and `origin://cheatsheet` & `origin://recipes` resources (`@mcp.resource("origin://cheatsheet", mime_type="text/markdown")`).
  - `cli.main()` creates `server = create_server()` and runs.

- Tools in `tools_session.py`:
  1. `origin_session(action: Literal["status","connect","show","hide","detach"]="status", mode: Literal["attach","new"]|None=None, visible: bool|None=None) -> dict` — read-only only when `action=="status"` (`readOnlyHint` must be False on the tool overall because other actions modify session; note that in description).
  2. `origin_project(action: Literal["new","open","save","save_as"], path: str|None=None, readonly: bool=False, discard_unsaved: bool=False) -> dict` — `destructive_hint=True` (can discard unsaved project only with explicit flag). Worker logic: check `is_modified` when `action in ("new", "open")`: if modified and not `discard_unsaved` -> raise `OriginMcpError("当前 Origin 工程有未保存的修改", hint="先调用 origin_project(action='save', path='...opju') 保存，或明确传 discard_unsaved=True 丢弃")`; call `op.new()` / `op.open(path, readonly=readonly, asksave=False)` (when safe or after explicit discard) -> check `bool` return for `open` (False -> raise `OriginMcpError` with path & hint); `save`/`save_as`: `op.save(path or '')` — `path` optional for `save` if project already has filename (wrap `op.save('')` ValueError into `OriginMcpError` asking for `.opju` path); validate `.opju` extension and parent dir exists (create parent dirs with `Path(path).parent.mkdir(parents=True, exist_ok=True)` after path check).
  3. `origin_list_windows(kind: Literal["all","graph","workbook","matrix"]="all", limit: int=50 (1..200), offset: int=0 (>=0)) -> dict` — `read_only=True, destructive=False, idempotent=True`.
  4. `origin_inspect(target: Literal["graph","worksheet","matrix"]="graph", name: str="", layer: int|None=None (>=1), sample_rows: int=5 (0..50), max_items: int=200 (1..1000)) -> dict` — `read_only=True`.
  5. `origin_search_templates(query: str="", category: str="all", limit: int=30 (1..100), offset: int=0) -> dict` — `read_only=True`; template dirs from `origin_session` `exe_dir`/`user_files_dir` (or static fallback `C:\Program Files\OriginLab\Origin2027` + `Documents\OriginLab\User Files` when Origin not yet running — **important**: `origin_search_templates` should work WITHOUT launching Origin! Compute scan dirs from registry (`HKCU\SOFTWARE\OriginLab\Origin 10.4\International` `Executable Path`/`Path` or default path) via pure stdlib `winreg` when session not connected, and cache list once. Then `origin_search_templates` is pure read-only local filesystem search, never launches Origin, fast and safe).

- [ ] **Step 1: Write failing tests**
  - `test_mcp_tools_session.py`: build server with a `FakeBridge` (its `async def call(fn, timeout=...)` runs `fn()` in a Python `ThreadPoolExecutor(max_workers=1)` or directly; records that calls go through `bridge`) and monkeypatched `OriginSession` methods -> `asyncio.run(server.list_tools())` (or `await server.call_tool("origin_inspect", {"target": "worksheet", "name": "Book1"})` — confirmed `MCPServer.call_tool(name, arguments)` and `list_tools()` exist on `MCPServer` instance from wheel source!). Assert tool schemas have `properties` (non-empty params for `origin_inspect`), all 5 tools present with `origin_` prefix, `readOnlyHint`/`destructiveHint` serialized in `tool.model_dump(by_alias=True)` (`readOnlyHint` True for inspect/list/search, False for session/project), `structured_output` doesn't wrap result: `call_tool` returns `CallToolResult` with `structured_content` containing expected dict and `is_error=False`. Error case: `OriginSession.resolve_graph` raising `OriginMcpError("not found", "check origin_list_windows")` -> `await server.call_tool(...)` returns `is_error is True` and content text contains both strings (verify `MCPServer.call_tool` behavior from source: it raises `ToolError` — docstring said `call_tool` raises `ToolError` on unknown/tool failure, whereas wire `_lowlevel_server` catches it into `is_error=True`! Check `mcp/server/mcpserver/tools/tool_manager.py` in Task 1 inspection so test uses the right assertion: if `server.call_tool` raises `ToolError`, assert `pytest.raises(ToolError)` at in-process level, and assert `is_error=True` over real stdio transport in `test_stdio_protocol.py`. Record exact behavior from Task 1's inspection output and write test accordingly).
  - `test_stdio_protocol.py`: use MCP 2 stdio client (`StdioServerParameters` / `stdio_client` or `mcp.Client` stdio factory — exact imports verified in Task 1) to spawn `[sys.executable, "-m", "origin_mcp"]` (`env` with `PYTHONPATH=src` or cwd project root using installed editable package from `uv sync`), call `list_tools`, read resource `origin://cheatsheet`, and call `origin_search_templates(query="violin", limit=3)` **without launching Origin** -> assert result not error and items found, assert `Origin64.exe` was not newly spawned by the stdio call. This tests real wire serialization of `ToolAnnotations` and `CallToolResult`.
- [ ] **Step 2: RED -> implement -> GREEN**
  Run: `uv run pytest tests/test_mcp_tools_session.py tests/test_stdio_protocol.py -q` -> PASS.

---

### Task 6: Data Tools (`origin_import_file`, `origin_write_data`, `origin_write_matrix`, `origin_sheet_ops`)

**Files:**
- Create: `src/origin_mcp/data_ops.py`, `src/origin_mcp/tools_data.py`
- Modify: `src/origin_mcp/server.py` (register data tools)
- Test: `tests/test_data_tools_unit.py`, integration cases appended to `tests/test_data_origin.py` (`integration`)

**Interfaces:**
- `data_ops.py` functions run inside worker and use `OriginSession` helpers (`data_ops` receives `session: OriginSession`):
  - `write_columns_to_sheet(session, *, specs: list[dict], data_cols: list[list], book: str | None = None, sheet: str | int | None = None, mode: str = "new") -> dict`:
    - Modes: `"new"` (`wks = op.new_sheet('w', lname=book or '')`), `"new_sheet"` (`wks` found by `book`, `add_sheet` via `wb.add_sheet(name)` — `BasePage`/`WBook` `_add_sheet` or `add_sheet`? In `base.py` methods list we saw `_add_sheet`; probe exact public add-sheet method or LabTalk `newsheet` — fallback `wks.lt_exec('newsheet')` on active book after activating book — record probe result), `"replace_sheet"` (clear existing sheet via `wks.clear()`? Probe `WSheet` methods from `worksheet.py` regex like we did for `MSheet` — run quick `re.findall` on `worksheet.py` in implementation setup; if `clear`/`clear_sheet` exists use it, else delete and recreate columns via LabTalk `wks.deleteAllCols()` or `wks.cols = 0` then set cols — use probe-verified method), `"append_columns"` (start at `wks.cols`, preserve existing columns).
    - Write each col with `wks.from_list(col0, cleaned_values, lname=long_name or '', units=units or '', comments=..., axis=axis_code)` where `axis` param of `originpro` `from_list` is single char (`'X','Y','Z','E','M','L'` or `''` for None/Group — map our designation -> originpro char using probe mapping: `X->'X'`, `Y->'Y'`, `Z->'Z'`, `YErr->'E'`, `XErr->'M'`, `Label->'L'`, `Group`/`None`->'' and then set internal type if Group designation code known from probe). For text/categorical columns pass strings directly to `from_list` (Origin supports string dataset columns; verify `from_list` with strings in probe — yes `SetData` handles strings). Default designation for new data when spec omits: col 0 `"X"` (unless `mode="append_columns"`), subsequent `"Y"` (unless header says otherwise).
    - `wks.lname` or `lname` setter for long name (probe `wks.get_book().lname = ...`); keep short name auto-generated by Origin unless `book` valid identifier (`wks.obj` book `.SetName`? Only set short name via LabTalk `page.name$` when safe — or leave Origin auto `BookN` and always return actual `book_name` and `sheet_ref` to caller, which is safer and Origin-idiomatic!). **Design choice:** never force Origin short names; let Origin assign `Book1`, `Graph2` etc., and return actual names + set `long_name` (Long Name displays nicely in UI). Optional `name` parameter sets Long Name. This avoids `_is_good_sn` name restrictions!
    - Return concise dict: `book_name` (short name, `wks.get_book().name`), `sheet_name`, `sheet_ref` (`wks.lt_range(False)`), `mode`, `n_rows`, `columns` (`col_summary` list). Never dump all data.
  - `write_matrix_to_book(session, *, data: list[list], name: str = "", x_range: list[float] | None = None, y_range: list[float] | None = None) -> dict`:
    - Rectangular validation: non-empty rows, all rows same length (else `OriginMcpError` telling user matrix rows must have equal length), convert to `np.asarray` float64 with NaN for `None`/empty, replace NaN with Origin missing value if probe requires (`ms.get_missing_value()`), `ms = op.new_sheet('m', lname=name or '')`, `ms.from_np(arr)`; if `x_range` `[xmin, xmax]` and `y_range` `[ymin, ymax]` given -> `ms.xymap = (xmin, xmax, ymin, ymax)` (verify axis ordering `[ymin,ymax]` matches rows vs cols in probe by plotting heatmap and reading back!). Return `matrix_ref` (`ms.lt_range(False)` or book/sheet ref accepted by `op.find_sheet('m', ...)` — probe `ms.lt_range(False)` format), `matrix_book`, `shape`, `xymap`, `z_min`, `z_max`.
  - `sheet_ops(session, *, action, book, sheet, columns=None, formulas=None, start_row=0, max_rows=200, offset=0)`:
    - `configure_columns`: `columns` list of `{column: int|str (1-based int or name), designation?, long_name?, units?, comments?}` -> apply via `wks.from_list`? No — changing designation/labels without rewriting data: use `wks.set_label(col0, val, type_)` (`set_labels` in source loops `self.set_label(ii + offset, val, type_)` — verified `set_label` exists on `WSheet`!) for labels (`'L'` long name, `'U'` units, `'C'` comments) and probe-verified designation setter for `designation`. Return updated `col_summary` for touched columns.
    - `set_formula`: `formulas` list of `{target: int|str, formula: str (e.g. "col(B)^2" or "col(2)*sin(col(1))"), long_name?}` — set column formula via LabTalk scoped to worksheet: probe verified syntax (`wks.lt_exec(f'col({col_letter})={formula};')` — note LabTalk `col(A)` refers to active worksheet's column! Must activate worksheet `wks.activate()` or use full range `wcol` / `[%s]%s!col(A)=...` — verify in probe how to run formula on non-active worksheet without touching user's active sheet; safest: scope via LabTalk range `range rw = [Book]Sheet!; rw.col...` or `win -a` save/restore active page — implement save/restore active page around `wks.activate()` so user's active window is restored afterwards!). Trigger recalculation (`recalc` / `wks.method_int(...)`) and return first 5 computed values per formula column for verification.
    - `read`: `columns` optional list of refs (default all columns up to `max_columns=30`), `start_row` (0-based row offset) and `max_rows` (1..5000, default 200); return `columns` metadata, `start_row`, `n_returned`, `total_rows` (`wks.rows`), `has_more`, `next_offset`, `data` as list of column-major or row-oriented arrays — choose `rows: list[list]` row-major matching column order with `column_keys` header list (explicit and compact).

- Tools in `tools_data.py` (all `async def`, file parsing via `await asyncio.to_thread(parsers...)` before `bridge.call`):
  6. `origin_import_file(file_path: str, sheet: int | str = 0, delimiter: str = "auto", skip_rows: int = 0, header_row: int | str = "auto", encoding: str = "auto", designations: list[str] | None = None, long_names: list[str] | None = None, units: list[str] | None = None, book_name: str = "", native: bool = False, into_book: str = "") -> dict` — `read_only=False, destructive=False, open_world=True`. When `native=True` (or `.xls` fallback): worker calls `wks = op.new_sheet('w', lname=book_name or '')` then `wks.from_file(str(path), keep_DC=False)` (probe `sel` syntax for Excel sheet selection if given; else default sheet). Then apply optional `designations`/`long_names`/`units` overrides on imported columns and return concise metadata + 3-row preview. Primary `native=False` path uses `parsers.read_data_file` (deterministic, no Origin dialogs) -> `write_columns_to_sheet`.
  7. `origin_write_data(columns: list[dict] | dict | None = None, table_text: str | None = None, delimiter: str = "auto", has_header: bool | str = "auto", book: str | None = None, sheet: str | int | None = None, mode: Literal["new","new_sheet","replace_sheet","append_columns"] = "new") -> dict` — Pydantic validation via union `list[dict] | dict` (or `list[ColumnSpecModel] | dict[str, list[Any]]` with Pydantic models in `models.py`? Keep plain typed `list[dict[str, Any]] | dict[str, Any] | None` with Field description and validate in `parsers.columns_from_input` raising `OriginMcpError` on malformed specs — robust and avoids JSON Schema `anyOf` complexity for some clients; mcp-builder likes Pydantic validation which happens in both input schema + explicit validator).
  8. `origin_write_matrix(data: list[list[float | int | None]], name: str = "", x_range: list[float] | None = None, y_range: list[float] | None = None) -> dict` — `destructive=False, open_world=False`.
  9. `origin_sheet_ops(action: Literal["configure_columns","set_formula","read"], book: str | None = None, sheet: str | int | None = None, sheet_ref: str | None = None, columns: list[dict] | list[int | str] | None = None, formulas: list[dict] | None = None, start_row: int = 0, max_rows: int = 200) -> dict` — to keep schema clean, split input types per action carefully: `columns` can be list of column refs for `"read"` or list of dicts for `"configure_columns"` (type `list[Any]` with clear Field description; validate in handler and raise helpful `OriginMcpError` if wrong shape). `read` is non-destructive though overall tool `read_only=False` (only annotate `readOnlyHint=True` on dedicated read tools; document `action="read"` in description).

- [ ] **Steps: RED unit tests (mock worker data_ops with fake WSheet, real parsers for import) -> implement -> GREEN -> real-Origin integration test covering CSV/GBK/TSV/XLSX/npy/inline/matrix/formula/read-back/pagination/designation preservation.**
  Run: `uv run pytest tests/test_data_tools_unit.py -q` and `ORIGIN_MCP_RUN_INTEGRATION=1 uv run pytest tests/test_data_origin.py -m integration -q` -> PASS.

---

### Task 7: Plotting Tools (`origin_plot`, `origin_add_plot`, `origin_graph_layout`, `origin_annotate`)

**Files:**
- Create: `src/origin_mcp/plotting.py`, `src/origin_mcp/tools_plot.py`, `src/origin_mcp/style_presets.py` (or inside `styling.py` created here so Task 8 imports it — put `STYLE_PRESETS` and `apply_style_preset(gp, preset)` in `styling.py` and create minimal `styling.py` in this task, expanded in Task 8)
- Modify: `src/origin_mcp/server.py`
- Test: `tests/test_plotting_unit.py` (pure mapping/range helpers, graph/layer dispatch on fakes), `tests/test_plotting_origin.py` (`integration`, iterates every recipe in `PLOT_RECIPES`)

**Interfaces:**
- `plotting.py` (worker-side, takes `session: OriginSession`):
  - `build_plot_summary(gp) -> dict`: `graph_name` (`gp.name`), `long_name` (`gp.lname`), `layers` (`[{"layer": i+1, "n_plots": len(gl.plot_list()), "plots": [{"plot_index": j, "lt_range": p.lt_range()}]}]`) — compact, accurate.
  - `export_preview_png(gp, width: int = 900) -> Path`: `preview_dir = Path(tempfile.gettempdir()) / "origin_mcp_previews"` (`mkdir` once, prune `*.png` older than 24h on first call), `fname = f"{gp.name}_{uuid4().hex[:8]}.png"`, `out = gp.save_fig(str(path), type='png', width=max(300, min(width, 2000)))`; if `not out or not path.exists()` raise `OriginMcpError("预览导出失败", hint=...)`; return `path`.
  - `create_plot(session, *, plot_type, sheet=None, matrix=None, origin_range=None, mapping=None, template=None, graph_name="", graph_long_name="", title="", x_label="", y_label="", x_scale=None, y_scale=None, x_range=None, y_range=None, colors=None, colormap=None, symbol_size=None, line_width=None, transparency=None, style_preset="origin_default", show_legend=True, rescale=True, activate=True, export_path=None, export_format="png", preview=True, preview_width=900) -> tuple[dict, Path | None]`:
    - Recipe resolution: if `plot_type` normalizes to `"template"`/`"auto"` (or `template` given and `plot_type` empty/`"template"`), use generic template recipe (`strategy` chosen by source/matrix/x_err/z/y_err: matrix -> matrix path, xyz/ternary etc. -> `add_plot` `type='?'` (`plot_code=230`, template auto) into `op.new_graph(template=template)`; for template with special XF like `plotgroup` allow `origin_range` or LabTalk).
    - Validate required mapping roles per `recipe.requires` before touching Origin (e.g. `errorbar` needs `y` + `y_err` (or `x_err`); `z` required for ternary/3d_xyz/tricontour; `matrix` source required for matrix recipes unless worksheet XYZ given) — missing role raises `OriginMcpError` with concrete example of valid `mapping` for that `plot_type`! This saves huge trial-and-error tokens.
    - Data source: `origin_range` (Origin range string for `add_plot(ranges, type)` — `GLayer.add_plot` accepts a `str` DataRange directly as `obj`! Verified in `graph.py` source: `if isinstance(obj, (origin_class('DataRange'), str)): dp = self._add_plot(obj, type)`); else `sheet` -> `wks = session.resolve_sheet(sheet)`, else `matrix` -> `ms = session.resolve_matrix(matrix)`.
    - Worksheet path creates graph:
      - For `strategy` in `("add_plot",)` or template override: `gp = op.new_graph(template=tpl or recipe.template)` -> if `None` raise `OriginMcpError(f"无法加载 Origin 模板 '{tpl}'", hint="用 origin_search_templates 搜索可用模板名")`. Layer 0 `gl = gp[0]`.
      - Add plots: for each `cy` in `y_list` (or single z path), call `gl.add_plot(wks, coly=cy, colx=cx, colz=cz or -1, type=recipe.plot_code if recipe.strategy != 'auto' else '?', colyerr=cyerr or -1, colxerr=cxerr or -1)`. Check return `None` -> collect failure and raise `OriginMcpError` with details (rather than silently returning empty graph!). Note `-1` is originpro's sentinel for "not specified" in `add_plot` (`coly=-1` etc. — verified signature defaults `-1`, and `_to_lt_str(-1)` returns `''`; so pass `-1` not `None`!). **Critical detail:** `add_plot` `_to_lt_str` checks `if col < 0: return ''` so `None` would hit `if not isinstance(col, int): raise ValueError('invalid column specification')`! Always normalize missing optional col args to `-1` before calling `add_plot`. For `'#'` `_to_lt_str('#')` returns `'#'`.
      - Special recipes requiring group/label/size designations (box indexed, bubble, grouped scatter/bar): before plotting apply temporary or explicit column designation mapping (or use probe-verified strategy e.g. set group column designation to `'G'`? Probe column designation codes / XF `plotgroup`/`plot_bubble` — use exact probe-verified path, and restore designations after plot if we temporarily changed them so user's worksheet designations aren't unexpectedly mutated unless `set_designations` requested!). Keep this clean: only change designations via explicit `origin_sheet_ops` or inside recipe when documented, and record in `recipes.py` which recipes use worksheet X/Y designations vs explicit mapping.
      - For `plotxy`/`plotxyz`/`plotm` strategies: build exact XF command strings with range strings from `wks.to_xy_range(...)` (verified returns `[Book]1!(1, 2)` 1-based indices) and `ogl` target `str` — either `ogl:=[<new template:={tpl} name:={page_name_hint}>]` (syntax from `plotxy.OXF` example 7 — note if `plotxy` ignores `name:=` inside `<new>` and auto-names `Graph1`, read active graph after creation via `op.find_graph('')` when `name` not found — probe tests this! Always resolve the created `gp` robustly by `op.find_graph` diff of graph names before/after call if needed: `before = set(all graph short names); lt_exec(...); after ... -> new names -> find_graph(new[0])`. **Snapshot-before/after graph-name diff is the most robust way to find the exact newly created GraphPage** regardless of `name:=` support — use this pattern for `plotxy`/`plotxyz`/`plotm`/template recipes!). Then check `ogl` existing-layer target when plotting multiple Y groups so all series land in layer 1 (or intended layer).
    - Apply quick styling & preset (`apply_style_preset(gp, style_preset)` then explicit overrides `title` label via `gp[0].add_label(title, ...)` positioned near top center in scale coords, `x_label`/`y_label` via `gl.axis('x').title = x_label`, `x_scale`/`y_scale` via `.scale`, `x_range`/`y_range` via `set_limits(begin, end, step)` (`len` 2 or 3 list validated), `colors` per plot via `p.color = colors[i % len(colors)]`, `colormap` via `p.colormap`, `symbol_size`, `line_width` (probe-verified conversion to `set` units), `transparency`, `show_legend` via legend object show flag verified in probe, `rescale` via `gl.rescale()` — apply rescale before manual `x_range`/`y_range` so explicit limits win!).
    - `activate`: `gp.activate()` (verified method in `BasePage`).
    - `export_path`: call `export_graphs` helper (Task 10 — define minimal `export_single(gp, path, fmt='png', width=...)` in `io_ops.py` now or local `save_fig` call: `gp.save_fig(str(path), type=export_format, width=...)` works for all formats — use `io_ops.export_one` implemented cleanly and imported by both).
    - Return `(summary_dict, preview_png_path_or_None)`.
  - `add_plot_to_graph(...)`: graph ref `name` (`"active"` supported), target mode: existing `layer` (1-based, default 1) or `new_layer_type` in `None | "right_y" | "top_x" | "left_y" | "top_x_right_y" | "bottom_x_right_y" | "inset" | "inset_with_data" | "no_axes"` (mapped to probe-verified `layadd` call with `linkto` and axis link settings from probe — for right-Y: link X scale to layer 1 straight, independent Y; `gp.add_layer(2)` originpro doc also mentions `add_layer(2)` for righty — probe compares both and uses reliable one). Add plot(s) via `gl.add_plot` (or `plotxy ogl:=[<g>]<layer>!`) with `plot_type` restricted to overlay-friendly recipe or int code, apply per-series `color`/`colors`, `line_style` (`solid`/`dash`/`dot`/`dashdot`), `line_width`, `symbol_size`, `symbol_kind`, `transparency`; optional `rescale` (default True — careful not to rescale other axis unexpectedly; `rescale('y')`/`gl.rescale()` as appropriate); optional `auto_legend` update (`legendupdate` via probe) so new curve appears in legend; return updated layer/plot counts + preview.
  - `graph_layout(...)`: actions from design (`arrange`, `add_layer`, `remove_layer` (`confirm=True` required), `link_axes`, `inset`, `duplicate`, `rename`, `activate`, `close` (`confirm=True` required)) implemented with probe-verified `layarrange`/`laylink`/`layadd`/`gp.duplicate()`/`gp.name`/`gp.lname`/`gp.activate()`/`gp.destroy()` and returning updated `graph_name`, `n_layers`, layer layout positions if relevant, plus preview on non-destructive actions when `preview=True`.
  - `annotate_graph(...)`: actions `text` (`layer.add_label(text, x, y)` official; set `label.set_int('attach', 0)` for scale coords (default in `add_label` is 0 = scale — verified source!), for `coordinate_type='page'` use `attach=1` and normalized page coords verified in probe; set `fontSize` (`label.set_float('fontSize', font_size)` or property verified in probe), `color` via `op.ocolor`, `rotate` (`rotation` prop verified), `name` for later deletion), `line` (`orientation` `"vertical"|"horizontal"` + `value` via `addline` with probe-verified `type` int and layer target, or `points=[x1,y1,x2,y2]` via `layer.add_line(x1,y1,x2,y2)` official — set `.color`, `.width` probe-verified units and dashed style via `line.set_int('linestyle', ...)` or `set_cmd`), `legend` (`show` bool, `position` preset -> move legend text object to computed layer coords (`top_left`, `top_right`, `bottom_left`, `bottom_right`, `outside_right`), `font_size`, `frame` none/box -> probe-verified `label` border/frame property), `remove` (`layer.remove_label(name)` or `obj.remove()` from `base.py` methods — verified `remove` and `remove_label` exist).

- Tool registration in `tools_plot.py` with rich docstrings and `Field` descriptions (all parameters `Annotated[..., Field(description=..., examples=[...])]` — note MCP 2 `func_metadata` uses `get_type_hints` and Pydantic; `typing.Annotated` works cleanly). Decorator `@register_tool(mcp, name="origin_plot", title="Create Origin Graph", destructive=False, open_world=False)` with `structured_output=False` inherited from `register_tool`, returning `ok_result(summary, preview_path)`.

- [ ] **Steps: RED unit tests (validation of missing mapping roles, `-1` sentinel normalization, graph before/after diff helper logic) -> implement -> GREEN -> write `tests/test_plotting_origin.py` that loops over EVERY key in `PLOT_RECIPES` with synthetic data tailored to `recipe.requires`/`source`, asserts graph exists, expected plot count > 0, and preview PNG valid; run against real Origin 2027, inspect failures, fix recipes/strategies until 100% pass; test `origin_add_plot` right-Y & inset, `arrange` 2x2 & link axes, `duplicate`, `annotate` text/line/legend.**
  Commands:
  - `uv run pytest tests/test_plotting_unit.py -q` -> PASS
  - `ORIGIN_MCP_RUN_INTEGRATION=1 uv run pytest tests/test_plotting_origin.py -m integration -q` -> PASS (allow up to 600s timeout)
  - Use `Read` tool on at least 8 exported sample PNGs (box, violin, heatmap, contour, 3D surface, polar, ternary, errorbar, double-Y) to check visual quality.

---

### Task 8: Styling Tools (`origin_format`)

**Files:**
- Modify: `src/origin_mcp/styling.py` (expand with full `apply_format`)
- Create: `src/origin_mcp/tools_style.py`
- Modify: `src/origin_mcp/server.py`
- Test: `tests/test_styling_unit.py`, `tests/test_styling_origin.py` (`integration`)

**Interfaces:**
- `STYLE_PRESETS = {"origin_default": {}, "clean": {...}, "nature": {...}, "acs": {...}}` with probe-verified property calls (e.g. `nature`: font Arial, tick direction in, four-side box frame on, line width ~1.0–1.2 pt, symbol size ~6–7 pt, axis width ~1 pt, reasonable margins — store parameters in semantic points/mm and convert using probe-verified unit factors!). `apply_style_preset(gp, preset: str)` applies preset across layers (`layer="all"` logic reused).
- `apply_format(session, *, graph="active", layer=1 (int or "all"), axes=None, plots=None, font_name=None, font_size=None, frame_mode=None, page_width_mm=None, page_height_mm=None, background=None) -> tuple[dict, Path | None]`:
  - `axes`: list of dicts `{axis: "x"|"y"|"z"|"x2"|"y2", title, scale, from (use alias or key from_ in Python? dict keys come from user JSON so key "from" is fine inside dict — validate keys explicitly!), to, step, reverse, tick_direction ("in"|"out"|"both"|"none"), show_labels (bool), minor_ticks (int), major_grid (bool), minor_grid (bool), font_size}` — implement via probe-verified layer/axis properties and `Axis` setters (`gl.axis(ax).set_limits(...)` / `.scale` / `.title`), ensuring for `axis="y2"` on a right-Y layer the layer's Y axis is configured appropriately (in Origin 2nd layer's Y axis is y/y2 naming depending on layer; probe verifies on `righty` layer which names work and document `axis` per layer so users pass `layer=2, axis="y"` or `axis="y2"` — support both by resolving `y2` to layer's primary Y when layer index > 1 if `y2` prop missing, verified via probe).
  - `plots`: list of `{plot_index: int | "all" (0-based matching origin_inspect output!), color, line_style, line_width (semantic points, e.g. 1.5), symbol_kind (int or name in circle/square/triangle_up/triangle_down/diamond/cross/plus/star mapped to probe-verified integer codes), symbol_size, symbol_interior ("solid"|"open"|"dot"|"none"), transparency (0..100), colormap, fill_color, zlevels (dict)}` — use `originpro` `Plot` properties where available (`color`, `symbol_size`, `symbol_kind`, `symbol_interior`, `transparency`, `colormap`, `zlevels`) and `plot.set_cmd(...)` with probe-verified flags/units for line width/style and bar width/gap/fill color. Validate `0 <= plot_index < len(pl)` else `OriginMcpError` telling valid range and how many plots exist in that layer.
  - `font_name`/`font_size`: apply via `laysetfont` XF with exact options from `build/oxf_reference.json` (or layer label font properties verified in probe) to tick labels & axis titles & legend.
  - `frame_mode`: `"box"` (all four axes lines), `"left_bottom"` (top/right axis lines hidden but labels off), `"left_bottom_ticks"` if applicable — use probe-verified layer property (`showAxes` / `x.showAxes` / `layer -s` command found in probe).
  - `page_width_mm`/`page_height_mm`: set page size in physical units via probe-verified `page.width`/`page.height` unit conversion or `page -s` LabTalk; keep layer aspect ratio or call `layarrange` only if requested (don't unexpectedly rearrange layers).
  - Always `preview` optional (`preview=True` default for `origin_format` so model immediately sees visual result after formatting!) -> returns `(summary_of_applied_changes_and_state, preview_png)`.

- `origin_format(graph: str = "active", layer: int | str = 1, axes: list[dict] | None = None, plots: list[dict] | None = None, font_name: str | None = None, font_size: float | None = None, frame_mode: Literal["box","left_bottom"] | None = None, page_width_mm: float | None = None, page_height_mm: float | None = None, background: str | None = None, preview: bool = True, preview_width: int = 900) -> CallToolResult` — `destructive=False, idempotent=True` (formatting same values twice has no extra effect!).

- [ ] **Steps: RED unit tests (index bounds check, line_width/symbol name mapping, `from`/`to` validation `to > from` error message) -> implement -> GREEN -> integration test on real Origin checking axis limits/log scale changed (`ax.sfrom`/`ax.sto` readback), plot color readback `p.color`, preset renders without overlap; visually inspect 4 PNGs via `Read` and tune preset sizes/margins.**
  Run: `uv run pytest tests/test_styling_unit.py -q` and `ORIGIN_MCP_RUN_INTEGRATION=1 uv run pytest tests/test_styling_origin.py -m integration -q` -> PASS.

---

### Task 9: Fitting & Smoothing (`origin_fit`, `origin_smooth`)

**Files:**
- Create: `src/origin_mcp/analysis_ops.py`, `src/origin_mcp/tools_analysis.py`
- Modify: `src/origin_mcp/server.py`
- Test: `tests/test_analysis_unit.py` (pure math linear/poly fit & stats, curve overlay column naming), `tests/test_analysis_origin.py` (`integration`)

**Interfaces:**
- `analysis_ops.py`:
  - Pure helpers: `linear_fit_weighted(x, y, yerr=None, fix_intercept=None, fix_slope=None) -> dict` returning `slope, intercept, slope_err, intercept_err, rsq, rmse, n` via weighted least squares with exact handling of fixed intercept (`b=fix_intercept` -> slope = sum(w*x*(y-b))/sum(w*x^2) — note formula: `slope = sum(w*x*(y-b))/sum(w*x**2)`; fixed slope `m` -> intercept = mean weighted `(y - m*x)`; covariance on free parameters) — pure numpy, fast, unit-testable, zero COM! Also run Origin's official `LinearFit` in `analysis_ops.run_fit` for linear (or cross-check `lr.result()` values — use Origin `LinearFit.result()` as primary for linear because user expects Origin fitting engine values, with recursive key finder `find_param(tree, name)` robust to case/nesting, falling back to numpy lstsq if `LinearFit` raises; both tested on real Origin so we know which keys `rr` has from probe!).
  - Polynomial: `numpy.polynomial.polynomial.polyfit(x, y, deg, w=...)` (or `np.polyfit(x, y, deg)` returning high->low order coefficients — normalize to named `c0, c1, ... cn` (constant first) + `coefficients_high_to_low` for clarity, compute `rsq` = `1 - ss_res/ss_tot` and `adj_rsq`, `rmse`). Polynomial curve evaluated on `np.linspace(min(x), max(x), n_points)`.
  - Nonlinear via `originpro.analysis.NLFit`:
    - `m = NLFit(func)` (catch invalid func -> `OriginMcpError(f"Origin 不存在拟合函数 '{func}'", hint="常用内置函数：Gauss, GaussAmp, Lorentz, ExpDec1, ExpDec2, ExpGrow1, ExpGrow2, Logistic, Boltzmann, Sigmoidal, Power, Hyperbola, Voigt, Rational0...；可在 Origin 拟合函数浏览器确认拼写（区分大小写）")`).
    - `m.set_data(wks, x0, y0, yerr=yerr0 if yerr0 is not None else '')` (0-based ints).
    - Apply `init_params` (`m.set_param(k, float(v))`), `fixed_params` (`m.fix_param(k, v)` — `v=False` unfixes per source!), bounds (`m.set_lbound(k, '>', v)` / `set_ubound(k, '<', v)`).
    - `m.param_box()` then `m.fit()` (exact sequence from originpro `NLFit.fit` docstring & probe).
    - Results: if `make_report=True` call `r_range, c_range = m.report()` first (remember source docstring warning: **must call `report()` BEFORE `result()`** — calling `result()` first sets `_ended=True` and then `report()` raises `ValueError('You must call report() before calling result().')`! Respect this exact order!). Then `res = m.result()`. If `make_report=False`: call `r_range, c_range = m.report()` to get fitted curve columns (`c_sheet = op.find_sheet('w', c_range)`), extract curve X,Y lists, then destroy temporary curve and report workbooks via their book `.destroy()` (probe-verified exact cleanup on book pages, ensuring source data workbook untouched!), and no `m.result()` needed after `report()` because `report` already ended fitting — but we still need parameter values: read them BEFORE `report()`? From probe: `m._get` on `tr` after `nlfit` before `nlend` or `m.result()` first then compute curve via `po.EvaluateFDF` / `m.report()` alternative: safest sequence verified in probe — probe tests **both** sequences (`report` first then `result`, vs `result` then evaluate curve via `EvaluateFDF` or `nlnfit` curve output) and picks the one that returns both full parameter dict AND fitted curve values cleanly without temp clutter. Use probe-verified sequence in code and test it in `test_analysis_origin.py`!
    - Extract `params` dict `{param_name: {"value": ..., "error": ...}}` from `res` tree via recursive key search for parameter nodes containing `Value`/`Error` (inspect probe dump of `m.result()` structure to write exact extractor plus unit test on captured real dict shape saved in `tests/fixtures/nlfit_result_sample.json` — save probe's real result dict to that fixture file so unit test validates parser on real Origin output!).
  - Curve overlay (`overlay_fit_curve`): write curve X & Y into source worksheet (or dedicated sheet `"FitCurves"` in same book when source is far away — putting into source book's existing or new `"FitData"` sheet avoids disturbing user's active data sheet columns! Default `curve_sheet_mode="new_sheet_in_source_book"` or explicit `target_sheet` param: write curve columns into a dedicated sheet named `"FitCurves"` (reuse existing sheet of that name if present to avoid proliferation, appending new curve columns with clear long names `f"{func}_fit(x)"`/`f"{func}_fit"`) — clean Origin project hygiene!). Then if `add_to_graph` is `"new"` create new graph or given graph name/`"active"` target graph: add curve as native line plot (`gl.add_plot(curve_wks, coly=cy0, colx=cx0, type=200)`) with `curve_color` (default `"Red"`/`#E41A1C`), `curve_style` (`"dash"` default for smooth overlay so raw scatter still visible, `"solid"` default for fit — configurable), `line_width` -> returns `curve_sheet_ref` and plot index. Update legend via probe-verified `legendupdate` or set legend entry.
  - `run_smooth`: compute target output columns on worksheet:
    - Use `smooth` X-Function into explicit new columns so input is never modified: allocate output Y columns by incrementing `wks.cols` (or `wks.add_col()` if available — use probe-verified new column method) and for multi-Y smooth each Y into its own new column (`cy_out0` = 0-based index of new column -> LabTalk 1-based `cy_out1 = cy_out0 + 1`, `iy` range from `wks.to_xy_range(cx, cy, -1)` or explicit `[book]sheet!(x, y)` string via `wks.to_xy_range(cx, cy, -1)` (`colyerr=-1` -> `colyerr` '' -> `(x, y)` — verified `to_xy_range` source!), output `oy` range string from `wks.lt_range(False)` + `!(col_x_out, col_y_out)` or `oy:=<range_of_output_y>` — probe verified `smooth` `oy` XYRange expects `(x, y)` or `col` range: test `oy:=<sheet>!(<xcol>,<ycol>)` vs `<sheet>!colN` in probe and use what works without dialog).
    - Method mapping `sg/aav/pf/fft/lw/le/bm` with kwargs per method from `smooth.OXF` (`npts` for aav/sg/pf/bm, `polyorder` for sg (use XF param name verified: earlier XML showed both `order` and `polyorder` — syntax example #4 uses `polyorder:=3`! Use `polyorder` and `npts` confirmed in syntax examples), `boundary`, `span` for lowess/loess (`span` or `npts` per OXF), `cutoff` for fft).
    - Read back new column values into numpy to return quality stats `input_points`, `output_points`, `std_before`/`std_after` (residual std reduction!) and ensure no NaN corruption of all points. Set long name/units on new columns (inherit units from source Y column). Optional `in_place=True` (explicit only) writes smoothed Y back to original column via `wks.from_list(col0, vals)`.

- Tools:
  - `origin_fit(method: Literal["linear","polynomial","nonlinear"]="linear", sheet: str|None=None, x: int|str|None=None, y: int|str, y_err: int|str|None=None, polyorder: int=2 (2..9), fix_intercept: float|None=None, fix_slope: float|None=None, func: str="Gauss", init_params: dict[str,float]|None=None, fixed_params: dict[str,float]|None=None, lower_bounds: dict[str,float]|None=None, upper_bounds: dict[str,float]|None=None, add_to_graph: str|None="active", curve_color: str="#E41A1C", curve_style: str="solid", line_width: float=2.0, curve_n_points: int=300, make_report: bool=False, preview: bool=True) -> CallToolResult` (`add_to_graph=None` means compute only without adding curve; `preview` only when curve added).
  - `origin_smooth(sheet: str|None=None, x: int|str|None=None, y: int|str|list|None=None, method: Literal["sg","aav","pf","fft","lw","le","bm"]="sg", npts: int=11 (3..501), polyorder: int=2 (1..5), boundary: str="none", span: float|None=None, cutoff: float|None=None, in_place: bool=False, add_to_graph: str|None=None, curve_color: str="#D62728", curve_style: str="dash", line_width: float=2.0, preview: bool=True) -> CallToolResult` (`destructive_hint=in_place` static False on tool? `in_place=True` modifies data -> annotate `destructive_hint=True` for `origin_smooth` to be honest to clients; `origin_fit` `destructive_hint=False` additive).

- [ ] **Steps: RED unit tests for WLS math (exact line recovery, weighted vs unweighted, fixed intercept/slope cases, poly fit on exact cubic, residual R²), fixture-based NLFit result parser test using `tests/fixtures/nlfit_result_sample.json` -> implement -> GREEN -> real-Origin integration tests (`y = 2.5x + 1.2 + noise` linear slope within 2*SE, R² > 0.95; Gauss curve `y0 + A*exp(...)` recovers `xc` within tolerance; SG smoothing reduces residual noise std; overlay curves exist as native plots on target graph and `make_report=False` leaves no leftover report books).**
  Run: `uv run pytest tests/test_analysis_unit.py -q` and `ORIGIN_MCP_RUN_INTEGRATION=1 uv run pytest tests/test_analysis_origin.py -m integration -q` -> PASS. Visually inspect one fit overlay PNG via `Read`.

---

### Task 10: Export & LabTalk Escape Hatch (`origin_export`, `origin_labtalk`)

**Files:**
- Create: `src/origin_mcp/io_ops.py`, `src/origin_mcp/tools_io.py`
- Modify: `src/origin_mcp/server.py` (now all 18 tools registered)
- Test: `tests/test_io_unit.py`, `tests/test_io_origin.py` (`integration`)

**Interfaces:**
- `export_graphs(session, *, graph="active", graphs=None, format="png", path=None, width=1600, dpi=300, ratio=100, on_exists="replace", preview=False) -> tuple[dict, list[Path]]`:
  - Supported formats: `png, jpg, tif, bmp, gif, pdf, eps, svg, emf` (all confirmed in `expGraph.OXF` `type` `comboString` — pass format keyword directly like `type:=png`, `type:=pdf`, `type:=svg`, `type:=eps` which `expGraph` accepts per its comboString keys!).
  - Path resolution: `graphs` list or `[graph]` resolved to `GPage` objects first (missing graph -> `OriginMcpError` before exporting any). `path` optional: if multiple graphs -> treat as directory (default `Path.cwd() / "origin_exports"`); single graph: if `path` has extension matching format or any known image ext -> exact file path; if `path` is dir / no suffix -> `<dir>/<graph_short_name>.<format>`; if `None` -> `Path.cwd() / "origin_exports" / f"{gp.name}.{fmt}"`. Create parent dirs (`mkdir(parents=True, exist_ok=True)`).
  - `on_exists`: `"replace"` (`overwrite:=replace`), `"rename"` (`overwrite:=rename`), `"error"` (pre-check `p.exists()` -> raise `OriginMcpError` suggesting different path or `on_exists='replace'`). Never use `overwrite:=ask` (would block on dialog!).
  - Build `expGraph` command explicitly with active page targeting: activate `gp.activate()` first (save/restore previously active graph if batch and restore at end), then `expGraph type:=<fmt> path:="<dir_with_trailing_sep>" filename:="<stem>" overwrite:=<mode>` plus image size options verified in probe (`tr1.Unit:=2 tr1.Width:=<px>` for pixel width and/or DPI `tr1` resolution fields from probe — use probe-verified string!). Use `po.LT_execute(exp)` / `gp.obj.LT_execute(exp)` and verify file exists & non-empty; if `LT_execute` returns False or file missing -> fallback to `gp.save_fig(str(p), type=fmt, width=width if raster else 0, ratio=ratio if vector else 0)` (official `save_fig` also silent with `-sw`), and raise `OriginMcpError` only if both fail.
  - Return `{"count": ..., "files": [{"graph": gp.name, "path": str(p.resolve()), "format": fmt, "bytes": p.stat().st_size}]}`, plus list of PNG paths to attach as `Image` blocks (for `preview=True` on png format attach PNGs up to max 4 images to avoid giant responses, note omitted count in text).

- `run_labtalk(session, *, script: str, return_vars: list[str] | None = None, timeout_note=None) -> dict`:
  - Validate `script.strip()` non-empty; length cap e.g. 50_000 chars -> clear error if exceeded.
  - Run via `po.LT_execute(script)` (originpro `lt_exec` uses `po.LT_execute` and returns its bool — use `op.lt_exec(script)` which returns `po.LT_execute` result bool).
  - Read `return_vars` values safely: for each `v`: try `po.LT_get_str(v)` if string variable (`v.endswith('$')` or `%...` or quoted) else `po.LT_evaluate(v)` (float); implement: if `v.strip().endswith('$')` -> string via `op.get_lt_str(v)`, else try numeric `po.LT_evaluate(v)` (`math.isnan` -> check `op.get_lt_str(v + '$')` fallback for string variables not ending in `$`? Standard LabTalk string variables end with `$` — document `return_vars` numeric var names like `["slope", "n"]` or string vars with `$` like `["%C", "fname$"]`; catch per-var errors and put `{"error": ...}` for just that var instead of failing whole call).
  - If `ok` is False -> raise `OriginMcpError("LabTalk 脚本执行返回失败", hint="用分号 ; 分隔语句并去掉多余换行；可用 origin_inspect 先确认目标窗口存在；通过 return_vars=['%Z'] 或简单变量调试输出", )` (include first 200 chars of script in message). If True -> return `{"executed": True, "return_vars": values, "hint": "结果图窗可能已变化，可用 origin_list_windows / origin_inspect 查看"}`.

- [ ] **Steps: RED unit tests (path resolution for single file vs dir vs None, `on_exists='error'` precheck, batch multi-graph path must be dir, `return_vars` typing logic) -> implement -> GREEN -> real-Origin integration export test: for every format `png/jpg/tif/pdf/eps/svg/emf` assert file exists & size>0 and magic bytes (`.png` `\x89PNG`, `.pdf` `%PDF`, `.eps` `%!PS`, `.svg` contains `<svg`, `.emf` valid non-text binary >10KB); PNG `width=1234` -> read IHDR via `struct.unpack('>II', data[16:24])` assert width == 1234 (adjust width logic per probe if `expGraph` vs `save_fig` behaves differently); `on_exists='error'` raises; LabTalk compute `a=3; b=4; c=a+b;` with `return_vars=["c"]` returns `7.0`.**

---

### Task 11: Full Real-Origin Integration Suite, Visual Quality Pass, Client Config, Evaluations & Final Verification

**Files:**
- Create: `.mcp.json`, `README.md`, `tests/conftest.py` (if not earlier), `tests/test_full_suite_origin.py` (`integration` — cross-tool end-to-end workflows + lifecycle safety), `evals/evaluation.xml`, `evals/run_evals.py`, `evals/workflow_scenarios.py`
- Modify: tool docstrings/descriptions (`server.py` `instructions`, recipe docstring auto-summary) based on integration learnings.
- Test: full unit + integration + MCP stdio/streamable-http client checks + eval verification.

**Details:**

1. **`tests/conftest.py`**: `integration` skip logic (`pytest_collection_modifyitems` skips `integration` tests unless `ORIGIN_MCP_RUN_INTEGRATION=1`); session-scoped `origin_server` fixture starting `OriginSession(mode="new")` inside bridge worker (or direct worker thread fixture for `OriginSession` integration tests) and closing ONLY its owned instance at teardown (`close_owned()` / `app.Exit(False)` after `detach` — verify `tasklist` pre-existing PIDs never touched). Also safety assertion: record `Origin64.exe` PIDs before session and after teardown -> zero leaked processes, pre-existing PIDs unchanged.

2. **`tests/test_full_suite_origin.py` (real Origin 2027 via MCP `server.call_tool` or in-process MCP client over stdio):**
   - Run an MCP **stdio subprocess** session for several end-to-end workflows so we test the actual wire protocol, not just Python calls:
     - Flow A (publication X-Y + errorbar + nonlinear fit): write inline X/Y/YErr -> `origin_plot(plot_type="scatter", y_err=...)` -> `origin_fit(method="nonlinear", func="Gauss", add_to_graph=graph)` -> `origin_format` colors/axis labels with Greek `\g(a)` -> `origin_export` PNG+PDF+SVG -> inspect PNG via `Read`.
     - Flow B (double-Y + inset + reference line): two Y series different magnitudes -> `origin_plot(line_symbol)` -> `origin_add_plot(..., new_layer_type="right_y")` -> `origin_graph_layout(action="inset")` or `origin_add_plot(new_layer_type="inset_with_data")` -> `origin_annotate(action="line", orientation="horizontal", value=...)` -> format right layer y axis title & range (`layer=2`) -> preview PNG visually check right axis ticks colored/labeled and inset not covering legend.
     - Flow C (multi-panel 2×2 grid + duplicate): 4 datasets -> 4 graphs -> `origin_plot` each -> test `origin_graph_layout` merge/arrange OR if arrange requires graphs on one page use `merge_graph` XF (`merge_graph` in Graph Manipulation list! Parse `merge_graph.OXF` during implementation to add `origin_graph_layout(action="merge", graphs=[...], rows=..., cols=...)` — multi-panel figures in Origin are usually built by `merge_graph` merging separate graphs into one multi-layer page then `layarrange`! **Important domain detail:** `layarrange` arranges *layers already on the same graph page*; 4 separate `Graph` windows need `merge_graph` first! Add `action="merge"` to `origin_graph_layout` using `merge_graph` XF with exact options read from `merge_graph.OXF` — test on real Origin and verify a 4-layer graph results!). Then `layarrange` + `link_axes` + `style_preset='nature'` via `origin_format(layer="all")` -> export PNG -> inspect via `Read`.
     - Flow D (project save/open & safety guard): modify sheet, try `origin_project(action="open", path=..., discard_unsaved=False)` on modified unsaved project -> assert `is_error=True` and unsaved workbook still intact; `origin_project(action="save_as", path=tmp.opju)` -> `origin_project(action="new")` (now `is_modified` False -> succeeds) -> `origin_project(action="open", path=tmp.opju)` -> verify saved graphs/workbooks all restored.
     - Flow E (`attach` and `detach` non-destructive): spawn server subprocess -> launch a visible test Origin first externally (owned by test harness) -> connect `origin_session(action="connect", mode="attach")` -> plot -> stop MCP subprocess (close stdin / client exit) -> assert test Origin process STILL ALIVE and graph still open -> harness cleans up its own Origin process. Proves MCP exit never closes or kills user's Origin!

3. **`.mcp.json` at project root** (works out of the box for ZCode/other clients supporting `.mcp.json`):
   ```json
   {
     "mcpServers": {
       "origin": {
         "type": "stdio",
         "command": "D:\\Code\\UV\\uv.exe",
         "args": ["run", "--directory", "E:\\Github\\origin-mcp", "origin-mcp"]
       }
     }
   }
   ```
   (Confirm `D:\Code\UV\uv.exe` via `where uv`; also test direct `.venv\Scripts\origin-mcp.exe` stdio startup via MCP client so README's alternative is verified working.)

4. **`README.md`** (Chinese, comprehensive but well organized):
   - 简介与设计亮点（原生 Origin 图、交互微调、536+ 模板、单线程 COM 桥、未保存工程保护、图片自检预览）
   - 环境要求（Windows、Origin 2021+/本机已验证 Origin 2027、uv、Python 3.12 由 uv 管理无需手动装）
   - 安装与自测命令（`uv sync --python 3.12`；`uv run origin-mcp --help`；单元测试 `uv run pytest`；集成测试 `ORIGIN_MCP_RUN_INTEGRATION=1 uv run pytest -m integration`）
   - 客户端接入（全部经过实际测试的启动命令）：
     - 通用 stdio JSON（`uv` 绝对路径 + `.venv\Scripts\origin-mcp.exe` 直接启动两种，说明 GUI 客户端 PATH 问题与为什么给绝对路径）
     - ZCode（项目 `.mcp.json` 或用户配置说明）、Claude Desktop（`claude_desktop_config.json` 片段）、Cursor / VS Code（`mcp.json` 片段）、Cherry Studio（填 `command`/`args` 表格说明）
     - Streamable HTTP 多客户端共享模式：`uv run origin-mcp --transport streamable-http --host 127.0.0.1 --port 8765`，客户端 URL `http://127.0.0.1:8765/mcp`（用 MCP client `streamable_http` transport 实际连一次 `list_tools` 验证 URL 路径 `/mcp` 正确！）
   - 18 个工具完整表格与典型提示词示例（10 个贴近科研场景的中文提示词：画误差棒并做高斯拟合、双 Y 轴加内嵌图、2×3 多面板组图、XRD 堆叠偏移图、三元相图、热图带真实坐标范围、把 Origin 里已改数据读回重画、批量导出 TIFF 600dpi 和 PDF、用自定义模板画山脊图、在现有工程工作表上重画）
   - 列引用规则、列设计类型、文本上下标希腊字母速查、会话与工程安全模型（`attach` vs `new`、`detach`、为何 MCP 退出不会关掉 Origin）
   - 常见问题排查（Origin 首次启动许可/弹窗、为什么点在 Origin 的 X 时行为、端口占用、日志位置、LabTalk 超时）。

5. **Evaluations (`evals/`)**:
   - `evals/evaluation.xml`: exactly `<evaluation>` with 10 `<qa_pair>` items, all **read-only, independent, non-destructive, stable** against a deterministic seeded fixture created by `run_evals.py` in an isolated test Origin instance (`mode="new"`). Answers are single values (strings/ints/booleans) specified with exact format instructions in question text (e.g. "Answer with a single integer only", "Answer True or False").
     - Fixture contents (deterministic, fixed seeds): Workbook `"OpticalData"` (Long Name `"Absorption Spectra Batch A"`) with cols: A `Wavelength` (nm, X), B `Sample_A` (a.u., Y), C `Err_A` (YErr), D `Sample_B` (a.u., Y); Matrix book `"GridMatrix"` (Z values from exact formula so min/max known); 3 graph pages with known short/long names, known plot counts, known axis scales (e.g. one graph log10 Y, fixed known y range) and fixed layer counts.
     - 10 questions require 2+ tool calls (combining `origin_list_windows` -> `origin_inspect` -> `origin_sheet_ops(action='read')` -> `origin_search_templates` -> `origin_session(action='status')`) and answers verified by running the actual MCP tools via MCP client and computing expected answers programmatically from the tool outputs, then comparing with literal strings in `evaluation.xml` (mcp-builder "solve them yourself and verify" step — `run_evals.py --verify-answers` executes read-only solver logic per QA item and checks exact match against XML `<answer>`).
   - `evals/workflow_scenarios.py`: runs 10 realistic end-to-end plotting workflows (distinct from `evaluation.xml` which is read-only) via MCP stdio client against dedicated test Origin instance, asserting tool success, non-empty plot counts, and expected exported files; prints JSON report summary.

6. **Skill-required final gates:**
   - Before claiming completion, invoke `Skill(skill="verification-before-completion")` and follow it: run fresh verification commands in foreground with captured exit codes and outputs:
     - `uv run pytest -q` (all unit tests)
     - `ORIGIN_MCP_RUN_INTEGRATION=1 uv run pytest -m integration -q` (all real Origin tests)
     - `uv run python evals/run_evals.py` (10/10 read-only QA verified against live MCP server)
     - `uv run python evals/workflow_scenarios.py` (10/10 workflows pass)
     - `uv run python -m compileall -q src` (syntax compile check)
     - `uvx ruff check src tests` (lint — fix or clean findings; run `uv run ruff` if added to dev deps, simplest `uv add --dev ruff` in Task 1 or run via `uvx ruff@latest check src tests`)
     - Check `tasklist` / PowerShell `Get-Process Origin64` after tests: no orphaned test Origin processes left running, and any pre-existing user Origin processes untouched.

- [ ] **Step 1: Add `merge_graph` support to `graph_layout` + tests; run all integration tests and fix issues**
- [ ] **Step 2: Write `.mcp.json` and `README.md`; verify stdio (`uv run origin-mcp`, `.venv\Scripts\origin-mcp.exe`) and `streamable-http` (`http://127.0.0.1:8765/mcp`) handshakes via MCP `Client`**
- [ ] **Step 3: Write `evals/evaluation.xml`, `evals/run_evals.py`, `evals/workflow_scenarios.py` and run them to 100% pass on real Origin**
- [ ] **Step 4: Invoke `verification-before-completion` skill and execute all fresh verification commands + process cleanup check + final user summary**
