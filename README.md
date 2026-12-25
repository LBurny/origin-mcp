# OriginPro MCP Server

A Model Context Protocol (MCP) server that drives OriginPro through the official originpro package and COM. It creates native, editable Origin worksheets, matrices, graphs, and fit curves from an MCP client.

Language: English, [简体中文](README.zh.md)

Plot and analyze in context. Create live Origin graphs, style them, fit or smooth data, export publication formats, and save projects directly from your MCP client.

## Features

- Native Origin objects: every graph, worksheet, matrix, curve, and fit curve is a live editable Origin object, never a static image.
- 57 plotting recipes: line, scatter, bar, column, box, violin, histogram, error bar, density, polar, ternary, contour, 3D, and offset stack plots.
- Layout and annotation: multi-panel merge, double Y, inset, axis linking, text, arrows, reference lines, and labels.
- Styling: default inward axis ticks and Times New Roman for English plus 宋体 for Chinese, with built-in presets and detailed controls for axes, curves, legend, fonts, and page layout.
- Data sources: CSV, TSV, text, Excel, npy, npz, conversation arrays, pasted tables, and existing Origin windows.
- Analysis: linear, polynomial, and nonlinear fits with live fit curves, searchable nonlinear model catalog, and smoothing that keeps source columns intact by default.
- Export and projects: PNG, JPG, TIF, BMP, GIF, PDF, EPS, SVG, EMF, PSD, and .opju save and open with unsaved change protection.
- Built-in workflows: 18 MCP tools, 2 MCP resources, and 4 MCP prompts for common scientific plotting tasks.
- Hidden by default: plotting runs in a dedicated hidden Origin instance without touching or popping up an existing Origin window; use `--visible` when you want to watch or edit interactively.
- Transports: stdio by default, and optional loopback streamable HTTP for sharing one Origin session.

## Requirements

- Windows 10 or 11, 64 bit
- OriginPro 2021 or later, 64 bit, verified with OriginPro 2027
- Python 3.12, 64 bit
- uv

## Installation

```bash
git clone https://github.com/LBurny/origin-mcp.git
cd origin-mcp
uv sync
uv pip install -e .
```

## Running with Claude Desktop or Claude Code

Add the server as a local command connector. Use a path like `C:\path\to\origin-mcp` that matches where you cloned the repository:

```json
{
  "mcpServers": {
    "origin-mcp": {
      "command": "C:\\path\\to\\origin-mcp\\.venv\\Scripts\\origin-mcp.exe",
      "args": ["--transport", "stdio"]
    }
  }
}
```

Or run directly:

```bash
.venv/Scripts/origin-mcp.exe --transport stdio            # hidden background Origin (default)
.venv/Scripts/origin-mcp.exe --transport stdio --visible  # show the Origin window
```

The server speaks MCP over stdio. See the `examples` directory for Cursor, VS Code, and streamable HTTP configurations.

Tool descriptions, parameter descriptions, server instructions, and prompt texts are written in Chinese, while tool names and parameter keys are English. MCP clients and models handle this cross-language metadata normally.

## Hidden mode (default)

By default the server plots silently in a hidden dedicated Origin instance. The first Origin call creates it with mode new, so it never attaches to or hides an existing Origin window. Plotting, fitting, and export tools work normally and return PNG previews. Use `origin_session(action="show")` to display the window when you want to inspect or edit interactively and `origin_session(action="hide")` to hide it again. The hidden instance closes when the server exits or when detached, provided its window is still hidden; if an external `.opju` double-click revealed its window, it is left open for you. Save the project with `origin_project(action="save", file="...")` before exit if you need to keep it.

To opt in to a visible Origin instead, start with `--visible` or set `ORIGIN_MCP_VISIBLE=1`:

```bash
.venv/Scripts/origin-mcp.exe --transport stdio --visible
```

`--hidden` (or `ORIGIN_MCP_VISIBLE=0`) is still accepted and explicitly selects hidden mode.

New plots use inward axis ticks, Times New Roman for English text, and 宋体 for Chinese text by default; `origin_format` can override these styles.

Origin registers itself as the DDE server for `.opju` files, so double-clicking a project while a hidden instance is running hands the open request to that hidden instance. origin-mcp watches the hidden instance's window title and modal dialogs and automatically shows the Origin window when an external open changes them, so the project becomes visible instead of appearing to do nothing. When `mode='new'` (or hidden mode) is requested while another Origin is already running, the server also starts a hidden normally launched companion Origin as a DDE target so external double-click opens are never swallowed by a COM-embedded process.

## Tools

The server exposes 18 MCP tools. Tool parameter names are strictly validated: misspelled or unknown top-level parameters are rejected with a tool error instead of being silently ignored. Extra parameters specific to a special recipe can be passed in the `extra_options` dictionary of `origin_plot`.

- `origin_session`: inspect status, connect, show, hide, or detach Origin; `action="restart_host"` restarts the Python COM host process when a previous Origin command is stuck
- `origin_project`: status, new, open, save, or save as .opju project
- `origin_list_windows`: list graphs, workbooks, and matrices; workbook entries include `sheet_names` for every worksheet in the book
- `origin_inspect`: inspect a graph, worksheet, or matrix, optionally with preview; graph plots include `data_range` (source worksheet range) and `color_rgb`, and worksheet results report truncation flags such as `has_more_columns` and `has_more_cols`
- `origin_search_templates`: search local Origin .otp and .otpu templates (pure local scan, never starts Origin)
- `origin_import_file`: import CSV, TSV, text, Excel, npy, or npz files; native import can target a worksheet by name or 1-based index via `sheet`
- `origin_write_data`: write columns or pasted table text to a worksheet
- `origin_write_matrix`: write a 2D array to a matrix book
- `origin_sheet_ops`: read, configure, sort, clear, add, or delete worksheet data; `action="read"` supports `cols`, `start_row` (0-based), `max_rows` pagination
- `origin_plot`: create a native graph from a recipe or template; `plot_type="list"` queries the local recipe catalog without starting Origin
- `origin_add_plot`: add a curve, double Y layer, or inset layer to an existing graph
- `origin_graph_layout`: merge, arrange, link, or add layers (`rows`/`cols` and `panel_labels` for merge, `target_layers` for `link_axes`)
- `origin_annotate`: add text, lines, arrows, or reference lines
- `origin_format`: apply style presets or detailed axis, plot, and legend formatting
- `origin_fit`: linear, polynomial (`method="polynomial"`), and nonlinear fits with live fit curves; `model="list"` searches Origin's built-in nonlinear function catalog and returns `total_matched` and `has_more`
- `origin_smooth`: smooth data without modifying source columns by default (`in_place=False`, `destructiveHint=False`)
- `origin_export`: export graphs in image, vector, or PDF formats (`overwrite="replace"` by default, `destructiveHint=True`)
- `origin_labtalk`: execute LabTalk or X-Function scripts as a fallback; a failed script raises a tool error (`isError=true`) rather than returning silent success

Resources:

- `origin://cheatsheet`: workflow, column references, recipe roles, Origin escape syntax, truncation fields, and recovery rules
- `origin://recipes`: structured JSON catalog of all 57 built-in recipes

Prompts:

In clients that surface MCP prompts as slash commands or prompt pickers, four built-in workflow prompts are available. All prompt arguments are optional strings.

- `origin-quick-plot` (`data_source`, `plot_type`, `style_preset`): create a native plot from data and iterate on its style using preview PNGs
- `origin-fit-curves` (`sheet_ref`, `target`): run a fit, keep live fit-curve columns, and interpret fitted parameters
- `origin-multi-panel-figure` (`layout_goal`, `graph_names`): compose multi-panel, double Y, or inset layouts with consistent journal styling
- `origin-open-existing-project` (`project_path`, `task`): safely open an existing `.opju` or `.opj` project without discarding unsaved work and continue editing

## Recipes and reading data

Use `origin_plot(plot_type="list")` (optionally with `query="..."` or `category="..."`) to query all 57 built-in recipes without starting Origin. By default it returns brief items with `key`, `label_zh`, `category`, `requires`, and `supports_multi_y` to save context; pass `verbose=True` for aliases, notes, and full recipe fields.

Column references can be 1-based integers, column letters, or column long names. `x="#"` uses the row number as X. `y` can be a single column or a list of columns.

When exploring an existing project, discover all worksheets in a workbook from `sheet_names` in `origin_list_windows(kind="workbook")` or `origin_inspect(target="worksheet", ...)`, then read exact ranges with `origin_sheet_ops(action="read", sheet_ref="[Book1]1", cols=["A","B"], start_row=0, max_rows=100)`. Sheet reads return `total_rows`, `total_cols`, `has_more`, `next_start_row` (`null` on the last page), and `cols_truncated` with `next_cols` when more than 30 columns exist and `cols` was omitted. `origin_inspect` worksheet previews show at most the first 20 columns (`preview_cols_shown`, `has_more_cols`) and up to `max_items` column descriptors (`has_more_columns`). On graphs, `plots[i].range` is the curve's index range inside the graph layer while `plots[i].data_range` is the source worksheet range (for example `[SpecBook]1!(A,B)`) useful for tracing which column a curve uses. See `origin://cheatsheet` for full examples.

## Export behavior

`origin_export` accepts `graph_name` or `graph_names` (also `graphs`), `format` (`png`, `pdf`, `svg`, `tif`, `emf`, `eps` and more), and either `width` (pixels) or `dpi` (`width` wins if both are given). For raster and PDF export, files are written via native Origin export. `overwrite` defaults to `"replace"` and overwrites existing files without prompting; use `"rename"` to write a numbered copy or `"skip"` to leave existing files untouched.

When neither `file` (or alias `path`) nor `output_dir` is provided, exported files are saved to the default export directory rather than the current working directory, which under desktop clients is often unwritable. The default export directory is resolved in this order: `ORIGIN_MCP_EXPORT_DIR` environment variable, `<project_dir>/origin_exports` for a saved project, then `~/Documents/origin_exports` (falling back to the system temp directory if `Documents` cannot be created). Pass `preview=False` during large batch exports to skip attaching PNG images to the response. If every graph fails to export, the tool returns an error; partial failures are reported with `partial`, `failed_count`, and `skipped_count` fields.

## Configuration

CLI options:

- `--transport`: `stdio` by default, or `streamable-http`
- `--host`, `--port`, `--path`: streamable HTTP bind settings, defaults `127.0.0.1`, `8765`, `/mcp`
- `--mode`: connection mode when visible: `attach` (default with `--visible`) or `new`; hidden mode always forces `new`
- `--hidden`: hidden dedicated Origin instance (default), equivalent to `ORIGIN_MCP_VISIBLE=0`
- `--visible`: show the Origin window, honoring `--mode` / `ORIGIN_MCP_MODE` (equivalent to `ORIGIN_MCP_VISIBLE=1`)
- `--allow-remote`: allow non-loopback HTTP binding (disables HTTP DNS rebinding protection and exposes unauthenticated script execution; use only on trusted networks)
- `--log-level`: log level written to stderr, default `INFO`

Environment variables:

- `ORIGIN_MCP_MODE`: default connection mode (`attach` or `new`, used only when visible; hidden mode always forces `new`)
- `ORIGIN_MCP_VISIBLE`: hidden mode is the default; set to `1`, `true`, `yes`, or `on` to show the Origin window
- `ORIGIN_MCP_PREVIEW_DIR`: custom preview PNG directory
- `ORIGIN_MCP_EXPORT_DIR`: default directory for `origin_export` when no output path is given
- `ORIGIN_MCP_BUSY_GRACE`: maximum seconds (default `5`) a new command waits for an overdue timed-out Origin command to finish before failing fast (also capped at 25% of the new command timeout and at most 10 seconds)
- `ORIGIN_MCP_HTTP_MAX_BODY_MB`: maximum HTTP request body size in MiB for streamable HTTP (default `32`, clamped to 4 to 128)
- `ORIGIN_MCP_RUN_INTEGRATION`: set to `1` to run real Origin integration tests

## Development

```bash
uv sync
uv pip install -e .
uv run pytest -q
```

If an `origin-mcp.exe` process from `.venv` is already running on Windows, `uv run` may fail with `os error 32` while replacing the executable. Use `.venv/Scripts/python.exe -m pytest -q` directly in that case.

Real Origin integration tests:

```bash
ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest -m integration -o addopts= -v --tb=short -p no:cacheprovider
```

The evaluation suite has 10 independent, multi-hop read-only questions over a deterministic fixture project (`ThermoBook` with 4 monthly sheets plus an intentionally blank default sheet, `SpecBook` with 60 rows and X/Y/YErr/units metadata, a matrix with explicit X/Y mapping, and three graphs including a log10 double-Y graph and a scatter plot). Answers are computed by real read-only MCP tool calls through a shared reference solver.

Build the fixture and verify ground truth locally (no API key needed):

```bash
uv run python evals/prepare_eval_fixture.py
uv run python evals/run_evals.py --verify
```

`run_evals.py --verify` opens the fixture in a dedicated owned Origin, runs the reference solvers under the read-only tool policy, checks exact string match with `evaluation.xml`, verifies that the set of running Origin processes is unchanged afterwards, and writes a summary JSON to `evals/output/` (gitignored). It exits non-zero on any mismatch or leaked Origin process.

Workflow scenario tests (4 end-to-end scenarios with PNG outputs in `build/workflow_outputs/`):

```bash
uv run python evals/workflow_scenarios.py
```

Real-LLM evaluation (optional, requires API keys and optional SDKs not included in default dependencies):

The `openai` and `anthropic` Python packages are optional and are not part of `pyproject.toml` dependencies. Install whichever SDK you plan to evaluate with into your environment before running LLM mode (no changes to the lockfile are required). `--verify` mode never imports these packages.

OpenAI example:

```bash
uv pip install openai
set OPENAI_API_KEY=your-key
uv run python evals/run_evals.py --provider openai --model gpt-4o
```

Anthropic example:

```bash
uv pip install anthropic
set ANTHROPIC_API_KEY=your-key
uv run python evals/run_evals.py --provider anthropic --model claude-sonnet-4-5
```

Optional base URL and model environment variables `OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL`, `OPENAI_MODEL`, and `ANTHROPIC_MODEL` (and `EVAL_PROVIDER`) are also honored. In LLM mode the model receives `server.instructions` plus a read-only policy suffix and only the read-only tools (`origin_fit` restricted to `model="list"`, `origin_session` restricted to `action="status"`, `origin_sheet_ops` restricted to `action="read"`, `origin_plot` restricted to `plot_type="list"`, plus `origin_inspect` and `origin_search_templates`, and `read_resource` limited to `origin://cheatsheet` and `origin://recipes`). Up to 30 turns are allowed per question. Failed tool calls are reported back to the model as tool errors (`is_error=true` on Anthropic `tool_result` blocks). Reports are written to `evals/output/eval_results_<provider>_<timestamp>.json` and include accuracy, average tool calls, and average seconds per question; `--pass-threshold` (default 8) controls the minimum score needed to exit 0.

## Architecture and safety

- COM isolation: originpro and OriginExt run only in a dedicated host child process. The MCP server communicates with it over framed JSON IPC (128 MiB frame limit), keeping the parent responsive while Origin is busy. Parent-side file scanning and input parsing run off the event loop.
- Serial command execution and timeout protection: commands are sent to the single-threaded COM host in FIFO order. If a command times out on the caller side while still running in the host child, its overdue state is tracked, the dialog watchdog stays active, and new commands fail fast after the short busy grace period instead of queuing indefinitely. Once the old command finishes, subsequent commands run normally without restarting Origin.
- Host recovery (`restart_host`): when the host child is truly stuck, `origin_session(action="restart_host")` closes only the server's own Python host process (graceful shutdown attempt first, then kill of the Python process only, never `Origin64.exe`) and restarts a fresh host on the next call. For an owned hidden Origin that became unresponsive without a visible window, cleanup posts WM_CLOSE only after confirming it has no modal save dialog and never clicks Save/Yes; if a dialog appears or closing times out, the window is shown to the user so unsaved work is preserved. Attached or visible Origins are never closed by this cleanup.
- Dialog watchdog: the parent process touches only `#32770` modal dialogs belonging to the exact target Origin PID while a bridge request is in flight (including overdue commands still executing in the child). It clicks only a single safe OK, Cancel, or defer button, never Save, Yes, No, or Create, and never sends WM_CLOSE.
- User Origin protection: the server never closes or kills an existing Origin instance it did not create. Default detach and shutdown release COM only. An owned hidden Origin from default silent mode is closed on exit or detach when its window is still hidden.
- Unsaved work protection: `origin_project` refuses to open or create projects when Origin has unsaved changes unless `save_path` or `discard_unsaved=True` is provided.
- LabTalk failure semantics: `origin_labtalk` raises a tool error when LabTalk reports failure. Because earlier statements in a script may already have run, the error hint suggests checking state with `origin_inspect` or `origin_list_windows`. Failures reading individual `return_vars` entries do not fail the whole call and are listed in `warnings`.
- Local security and streamable HTTP: `origin_labtalk` executes arbitrary LabTalk scripts. HTTP transport is stateful (MCP session state is kept on the server), runs no authentication, and shares one `OriginBridge` and one Origin session across all connected HTTP clients, with calls serialized through the bridge FIFO lock. Loopback HTTP keeps DNS rebinding protection enabled for loopback hosts and defaults to a 32 MiB request body limit. Non-loopback binding is refused unless `--allow-remote` is passed; `--allow-remote` also turns off DNS rebinding protection, so use it only on trusted, isolated networks.
