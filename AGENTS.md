# AGENTS.md

## Project

`origin-mcp` is a local Windows MCP server that drives **OriginPro 2027** through the official
`originpro` package / COM (`OriginExt`) to create **native, live, editable Origin objects**
(worksheets, matrices, graph pages, curves, fit curves). Every plotting/modification tool
returns a JSON summary plus a PNG preview; never paste matplotlib-rendered images into Origin
and never replace native Origin objects with static images.

Public surface: 18 MCP tools + 2 resources (`origin://cheatsheet`, `origin://recipes`)
+ 4 MCP prompts (`origin-quick-plot`, `origin-fit-curves`, `origin-multi-panel-figure`,
`origin-open-existing-project`), 57 plotting recipes, multi-panel/layout/annotation,
styling presets, linear/poly/nonlinear fit and smoothing, import/export, project save/open.
Transports: MCP `stdio` (default) and optional loopback `streamable-http`.

## Repository Layout

- `src/origin_mcp/`
  - Parent MCP process: `server.py`, `cli.py`, `tools_*.py` (tool schemas/wrappers),
    `tools_common.py` (shared arg types, `strip_null_defaults`, `finalize_tool_schemas`),
    `prompts.py` (`register_prompts` — pure local prompt string builders, no bridge/COM),
    `bridge.py` (framed JSON IPC to child process), `watchdog.py`
    (`DialogWatchdog` + `origin_pids()`), `protocol.py`, `recipes.py`, `templates.py`,
    `formatting.py`, `errors.py`.
  - Origin COM host child ONLY: `host_worker.py` (entrypoint), `host_handlers.py`
    (lazy command dispatcher + `session.*` / `labtalk.exec`), and domain ops:
    `session.py`, `session_ops.py`, `data_ops.py`, `plotting.py`, `styling.py`,
    `analysis_ops.py`, `io_ops.py`, `lt_utils.py`, `parsers.py`; `hidden_guard.py`
    (`HiddenOriginGuard`, `snapshot_origin_windows`, `origin_window_visible`) watches hidden
    Origin windows via Win32 ctypes (no COM).
- `tests/` — unit/protocol tests by default; real-Origin tests marked `integration`.
- `evals/` — `prepare_eval_fixture.py`, `evaluation.xml` (10 multi-hop read-only QA pairs),
  `fixture_manifest.json`, `fixtures/origin_mcp_eval_fixture.opju`, `run_evals.py` (supports
  `--verify` and real OpenAI/Anthropic runs), `workflow_scenarios.py`; reports go to
  `evals/output/` (gitignored; `openai`/`anthropic` SDKs are optional, not in `pyproject.toml`).
- `examples/` — client config snippets (Claude Desktop, Cursor, VS Code, streamable HTTP).
- `scripts/` — ad-hoc Origin API/X-Function probe scripts; not shipped runtime code.
- `docs/superpowers/plans/2026-12-24-origin-mcp.md` — original design plan.
- `build/`, `.venv/`, caches — generated/ignored; integration PNGs go to
  `build/integration_report/pngs/`, workflow outputs to `build/workflow_outputs/`.

## Commands (Windows, Git Bash; use `uv` or `.venv/Scripts/python.exe` — bare `python` is a Store alias)

```bash
uv sync && uv pip install -e .                  # setup editable package (creates .venv/Scripts/origin-mcp.exe)

uv run pytest -q                               # unit + protocol tests (default addopts excludes integration)
.venv/Scripts/python.exe -m pytest -q          # same, avoids uv rebuild/reinstall while origin-mcp.exe is running

# Full real-Origin integration suite (all 10 tests, ~2 min; starts and closes a dedicated Origin):
ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest -m integration -o addopts= -v --tb=short -p no:cacheprovider

# Core 7 integration tests only:
ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest tests/test_integration_origin.py -m integration -o addopts= -v

# Evals / scenarios (sequential; each uses its own owned Origin and asserts no PID leaks):
uv run python evals/prepare_eval_fixture.py     # rebuild fixture .opju + evaluation.xml + manifest
uv run python evals/run_evals.py --verify       # expect 10/10 passed
uv run python evals/workflow_scenarios.py       # expect 4/4 scenarios OK

# Run server manually:
.venv/Scripts/origin-mcp.exe --transport stdio            # default hidden background Origin
.venv/Scripts/origin-mcp.exe --transport stdio --visible  # show Origin window (attach by default)
.venv/Scripts/origin-mcp.exe --transport streamable-http --host 127.0.0.1 --port 8765
```

No ruff/lint config is committed; if ruff is available, check for undefined names with
`ruff check --select F821,F823 src/origin_mcp evals tests`. Python is pinned to 3.12 (`pyproject.toml`,
`.python-version`). If a local MCP server is running from `.venv`, `uv run` may fail trying to replace
`.venv/Scripts/origin-mcp.exe` (`os error 32`); use `.venv/Scripts/python.exe` directly instead.

## Architecture Boundaries / Rules

- **COM isolation**: `originpro` / `OriginExt` must only be imported and called inside the host
  child (`host_worker.py` → `host_handlers.build_dispatcher()` → domain ops). Parent tools call
  `bridge.call(cmd, params, timeout=...)` only. `tools_common.bridge_result` wraps results into
  `CallToolResult` with JSON + `Image` blocks.
- **stdio cleanliness**: `host_worker.py` redirects `sys.stdout = sys.stderr` and writes protocol
  frames only via `os.write` on fd 1. Logs always stderr. Never print to stdout from server/child.
- **MCP SDK 2.x**: use `MCPServer` (`from mcp.server`), `ToolError`
  (`mcp.server.mcpserver.exceptions`), `structured_output=False`. Tools return `ok_result(...)` /
  `bridge_result(...)` which build `CallToolResult` (`structured_content` + compact JSON
  `TextContent` (`separators=(",", ":")`, `ensure_ascii=False`) + `Image` blocks via `bridge_result`
  `asyncio.to_thread`). In-process `server.call_tool` raises `ToolError` on failure; the wire returns
  `is_error=True`. Add a new tool by: wrapper in `tools_*.py` (register in `server.create_server`)
  → handler name in `host_handlers.LAZY_COMMANDS` → `fn(session, params)` in the relevant host
  domain module → unit test with `FakeBridge`. Keep total tool count 18 (`len(tools) == 18` tests).
- **Strict parameter schemas**: `server.create_server` calls `finalize_tool_schemas(mcp)` after
  registering all 6 tool groups: each `arg_model` is subclassed with `ConfigDict(extra="forbid")`,
  and `strip_null_defaults` removes ONLY `"default": None`. Never collapse `anyOf` into `type` arrays
  (`test_tools_unit.py` asserts `exp["width"]["anyOf"]`); schema budget test uses
  `ensure_ascii=False` compact JSON (`< 43,800` chars / `< 56,500` UTF-8 bytes). New top-level params
  must be explicitly declared in the wrapper signature (unknown ones are rejected); recipe-specific
  extras go in `origin_plot.extra_options`. `origin_plot(plot_type='list')` returns brief recipe dicts
  by default (`verbose=True` for full items) while keeping `"count": 57` for unfiltered calls.
- **Tool annotations and LabTalk/export errors**: `origin_smooth` is non-destructive by default
  (`in_place=False`, `destructiveHint=False`); `origin_export` defaults to `overwrite='replace'`
  (`destructiveHint=True`, optional `preview` param) and never uses interactive `ask`. `origin_labtalk`
  raises `OriginMcpError` when LabTalk `lt_exec` reports failure (`return_vars` read errors go to
  `warnings`). `origin_fit(model='list')` is a read-only catalog lookup (in evals allowed only with
  `model in ('list', 'models')`, and runs before any COM `_op()` fetch on fixture runs).
- **Bridge timeout / `restart_host` invariants**: commands serialize through FIFO `_call_lock` to the
  single-threaded host child. `_active_reqs` holds in-flight `(cmd, monotonic)` until matching `resp`;
  a caller timeout/cancel moves an unfinished `req_id` to `_overdue`, keeps `watchdog_active` set, and
  new non-shutdown calls fail fast after `min(ORIGIN_MCP_BUSY_GRACE(5s), timeout*0.25, 10s)` busy grace
  (`_skip_busy_check=True` bypasses for `__shutdown__`). Host child `origin_state` events track
  `{pid, owned, visible, dde_shield_pid}` in `_owned_state`. `origin_session(action='restart_host')`
  calls `bridge.restart_host()` in the parent (never dispatches to the stuck child) and never kills
  `Origin64.exe`. Note `.venv/Scripts/python.exe` on Windows (uv redirector) is a two-stage launcher:
  `b.process_pid` (`Popen.pid`) is the outer redirector PID whereas `os.getpid()` inside the worker is
  the inner Python PID; uv's Job Object ensures `proc.kill()` on the outer handle also terminates the
  inner Python (tests compare inner `worker_pid` to inner `worker_pid`).
- **Session resolution**: `OriginSession` lives only in the host child and re-resolves
  worksheets/graphs/layers/plots by name on each call; never cache long-lived COM page/plot
  wrappers across commands.
- **Silent/hidden mode (default)**: hidden mode is the default (`env_flag("ORIGIN_MCP_VISIBLE", False)`,
  `OriginSession(default_visible=False)`, `resolve_connection_defaults`); `--hidden`/`ORIGIN_MCP_VISIBLE=0`
  also force it and `--visible`/`ORIGIN_MCP_VISIBLE=1` opt into a visible Origin. Hidden mode always forces
  `mode='new'` (a dedicated hidden instance) so it never attaches to or hides the user's open Origin.
  `OriginSession.connect(visible=False)` must call `_apply_visible(False)` even when
  already connected; `op.set_show(False)` hides the window while tools keep working normally.
  `shutdown_cleanup()` and `detach()` close an owned hidden instance (no invisible orphan) but only
  detach attached/visible Origins, and only when `_owned_window_actually_hidden()` confirms its window
  is still hidden (an external `.opju` double-click may have revealed it).
- **Origin launch path (important)**: when no Origin is running, `OriginSession.connect` launches
  `Origin64.exe` normally (`find_origin_executable()` -> `_launch_normal_origin_and_attach()`) and
  attaches via `ApplicationSI()`, verifying the exact PID. In hidden mode it launches with `SW_HIDE`
  and temporarily sets Origin's `HKCU\SOFTWARE\OriginLab\Origin <ver>\NoSplash=1` registry value
  (`_begin_no_splash` / `_end_no_splash`, restored once the main window is ready): `SW_HIDE` alone
  still makes Origin display its startup splash dialog on the desktop, while `NoSplash=1` suppresses
  it. `ForegroundRestoreGuard` (`hidden_guard.py`) also restores the user's previous foreground window
  if the hidden Origin steals focus during startup. Do not revert to pure COM activation
  (`OriginExt.Application()`/`ApplicationSI()` when none running): it starts `-Embedding`, which
  silently swallows shell `.opju` DDE double-click opens. When `mode='new'` is requested while another
  Origin is already running, the dedicated MCP instance is still COM-activated, then
  `_spawn_hidden_dde_shield()` starts a hidden normally-launched companion Origin as the DDE target;
  `hidden_guard` reveals it on external project open and cleanup leaves visible companions running.
- **Native objects only**: fitted/smoothed curves are written as new worksheet columns and
  plotted as live Origin data; keep source columns intact unless explicitly requested.
- **Default plot style**: new graphs/layers use inward axis ticks (`gl.obj.SetNumProp("tickstyle", 2)`),
  Times New Roman for Latin text, and 宋体/SimSun for Chinese runs wrapped as Origin rich-text
  `\f:宋体(...)` (`styling.apply_default_graph_style`, `lt_utils.wrap_cjk_font`). Apply it on plot
  creation, merge and new layers; explicit `origin_format` args/presets override it. Avoid wrapping
  text that already contains `\f:`.

## Critical Origin 2027 / COM Gotchas

- **Never hold `_OriginExt` `DataPlot`/`Plot` wrappers across `expGraph` preview export**
  (`GPage.save_fig` / `render_graph_preview`): drop local `main_plots`/`p`/`pl`/`pls` references and
  call `gc.collect()` immediately before `_preview_and_summary`. `render_graph_preview` re-resolves
  a fresh `GraphPage` with `originpro.find_graph(name)`. Holding a Plot wrapper alive during export
  corrupts Origin's internal curve entry and later causes COM errors / `Origin64.exe` AV crashes.
  Keeping `GraphPage`/`GraphLayer` wrappers alive is safe.
- **Avoid `IEnumVARIANT` collection iteration**: use `session.collection_count` /
  `collection_items` (indexed `col[i]`) and `session.indexed_plots` (`gl.obj.DataPlots[i]`).
  Collection indexing is 0-based on `_OriginExt` layers (`gp[i]` / `gp(i)`).
- **Multi-layer styling**: `styling._apply_axes_style` presets include `axes.margins`; applying
  margins resets each layer's `left/top/width/height` to the page-margin box. Only apply margins
  for single-layer graphs or explicit `axes.margins`; otherwise merged panels / double-Y / inset
  layers collapse onto the same rect.
- **`list_windows` kind normalization**: `session_ops.list_windows` `kind_map` must accept both
  singular and plural (`workbook`/`workbooks`, `matrix`/`matrices`, `graph`/`graphs`); missing keys
  silently fall back to `all`. Workbook entries and worksheet `origin_inspect` include `sheet_names`
  (use `OriginSession.collection_count` + indexed `layers[i]` for sheet discovery, never hardcode
  sheet names or `'1'`). Sheet reads (`origin_sheet_ops(action='read')`) return `total_cols`,
  `cols_truncated`, `next_cols`, `next_start_row`; `origin_inspect` worksheet previews show at most 20
  columns per row.
- **`data_range` vs `range` on plots**: `p.lt_range()` and `_OriginExt` `p.obj.GetRange()` both return
  graph-internal plot references (e.g. `[Graph1]1!1` or `[Graph1]1!Plot(1)`), NOT source data ranges.
  To build source `data_range`, match `p.obj.GetDatasetName()` (e.g. `'SpecBook_B'`) against
  `wks.obj[ci].GetDatasetName()` via indexed iteration (prefix-filter workbook pages via
  `self._po().GetWorksheetPages()`, then `self._op().find_book('w', bname)` — `GetWorksheetPages`
  lives on `_po()` COM Application while `find_book` lives on `_op()` originpro module), and format
  `f"{wks.lt_range(False)}!(X,Y)"` (or `!Y` when no X). Drop COM references and clear local caches
  before preview export as usual.
- **Standalone COM probe scripts have NO DialogWatchdog**: scripts that create `OriginSession`
  directly in their own process run without the parent watchdog. Never run `type -n ...` or untested
  `LT_execute` strings there — interactive LabTalk errors pop a modal `'注意!'` dialog (`是/否`) and
  hang COM calls. Probe through `OriginBridge` + `labtalk.exec` (watchdog-protected) or pure COM
  getters, run Python with `-u`, and clean up only verified owned Origin PIDs gracefully via WM_CLOSE.
- **DialogWatchdog safety**: parent-process watchdog only touches `#32770` modal dialogs of the
  exact target Origin PID while a bridge request is in flight. Conservative policy: click only a
  single safe OK / Cancel / defer button, never Save/Yes/No/Create, never WM_CLOSE. In
  `_dismiss_nonblocking`, run structural guards first, then fetch `_child_texts(hwnd)` before
  deciding; do not call `plan_dismiss_action([])` as a pre-check.
- **Official X-Function specs** live in UTF-8 XML at
  `C:\Program Files\OriginLab\Origin2027\X-Functions\<Category>\<name>.OXF`. Verified semantics:
  `merge_graph graphs` string is LF-separated (`char(10)$`), `row`/`col` grid, `leftmg/rightmg/topmg/bottommg`
  margins, `labeltext` = `none|capitalA|a|custom`; `laylink destlayers` accepts a colon range
  (`"1:3"`) or single index (`"2"`), not space-separated lists. Check `.OXF` before guessing params.
- **Never attach a debugger that blanket-`DBG_CONTINUE`s exceptions** when diagnosing Origin:
  it alters Origin's internal `COKPageManager` state and creates artificial deterministic crashes.
  Validate stability with real integration runs without a debugger.
- **`.opju` double-click / COM `-Embedding`**: `OriginExt.Application()`, and `ApplicationSI()` when no
  Origin exists, start `Origin64.exe -Embedding`; embedded instances accept shell `.opju` DDE opens
  but silently ignore them (no title/window change, no new PID). A normally launched `Origin64.exe`
  handles the open, even when hidden (`@VIS=0`), and reveals the project. `ApplicationSI()` attaches
  to the oldest normal Origin, not the newest/foreground one; always verify the attached PID before
  hiding or closing. Parent `bridge.py` handles `hidden_external_open` events from `hidden_guard` by
  calling `session.action show`; host `host_worker` sets a `command_busy` event around dispatch so the
  guard ignores MCP's own opens. DDE shield companions are started with `SW_HIDE`; if still hidden and
  unmodified they receive `WM_CLOSE` on cleanup, while visible ones are left running for the user.

## Safety Rules (non-negotiable)

- **Never close/kill a user's pre-existing Origin**. Only close an Origin created by this service
  (`session.owned == True`) via `session.close_owned(confirm=True)` / its own COM handle. Default
  `attach`/shutdown/detach releases COM (`Exit(True)`) and never closes the user's Origin; the
  exception is an owned **hidden** instance (silent mode) whose window is actually hidden, which
  `detach()` / `shutdown_cleanup()` close on purpose so it does not leak as an invisible process.
  `find_origin_executable()` launches normally only when no Origin is running; when another Origin is
  already running, never attach to or hide it for `mode='new'`/`--hidden`.
- **Never discard unsaved work**: `origin_project(action='new'/'open')` blocks when `IsModified`
  unless `save_path` is provided or `discard_unsaved=True` is explicit. `bridge.restart_host()` and
  `bridge.aclose()` kill ONLY our own Python host process(es), never `Origin64.exe`. Orphaned
  hidden-origin cleanup on `restart_host` posts WM_CLOSE only when owned + actually hidden and never
  clicks Save/Yes; on a modal dialog or close timeout it calls `ShowWindow(SW_SHOW)` to reveal the
  window to the user instead of discarding data.
- **Eval safety**: `evals/run_evals.py` enforces `assert_read_only_call` on every tool call
  (blocks `origin_session` except `status`, so `restart_host`/`detach`/`connect` are blocked in evals;
  `origin_sheet_ops` `read` only; `origin_plot` `list` only; `origin_fit` `list`/`models` only) and
  forces `origin_inspect` `preview=False`. `prepare_eval_fixture.py` and `--verify` share `solve_qa`
  in `run_evals.py` (loaded via `importlib.util.spec_from_file_location`); ground-truth XML answers
  come from real read-only MCP calls, never hand-typed constants.
- Integration tests must record `pre_pids = origin_pids()`, close only the owned test PID, and
  assert `origin_pids() == pre_pids` after teardown. Use `origin_pids()` (Toolhelp snapshot, not
  fragile psutil). On the local machine there may be a user Origin running; never force-kill
  unknown Origin processes. If Origin auto-spawns `/restart` UNTITLED recovery instances from
  crashed test runs, close only those specific PIDs gracefully via `CloseMainWindow()` (WM_CLOSE),
  never `taskkill /F`.
- No secrets/tokens in repo or memory files.

## Conventions / Verification

- Python 3.12, `from __future__ import annotations`, type hints; user-facing errors are
  `OriginMcpError(message, hint=...)` (Chinese messages/hints) converted with `as_tool_error`.
  Logging goes through `logging` to stderr; never stdout.
- Domain functions run in host child and return JSON-safe dicts (numpy scalars/arrays normalized by
  `host_worker._sanitize_json`). Lazy imports keep child startup fast and avoid importing `originpro`
  in parent.
- Unit tests use `FakeBridge`/fake sessions and must not launch Origin. Real-Origin tests require
  `pytest.mark.integration` and `ORIGIN_MCP_RUN_INTEGRATION=1`; `tests/conftest.py` skips them
  otherwise. `test_hidden_guard_origin.py` skips itself when a pre-existing Origin is running; it
  verifies hidden mode still auto-shows on an external title change. Keep `test_tools_unit.py` /
  `test_mcp_wire.py` read-only tool annotations and `is_error=True` semantics intact (`origin_smooth`
  has `readOnlyHint=False` and `destructiveHint=False` by default; `origin_export` has
  `destructiveHint=True`; 4 prompts asserted by `tests/test_prompts.py` without launching Origin).
  Current baseline: 140 unit tests, 10 integration tests, 10/10 evals (+ independent black-box
  read-only subagent verification), 4/4 workflow scenarios.
- When changing plotting/layout/styling/preview code, run the full integration suite and visually
  inspect updated PNGs in `build/integration_report/pngs/` (and `build/workflow_outputs/Graph*.png`
  after `workflow_scenarios.py`). Read `README.md` or `README.zh.md` architecture/safety sections
  before modifying `session.py`, `bridge.py`, or `watchdog.py`.
