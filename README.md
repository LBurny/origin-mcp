# OriginPro MCP Server

A local Windows MCP server that drives OriginPro through the official originpro package and COM, creating native, editable Origin worksheets, matrices, graphs, and fit curves from an MCP client.

Language: English, [简体中文](README.zh.md)

## Features

- Native Origin objects: worksheets, matrices, graphs, curves, and fit curves are live editable objects, never static images.
- Plotting and layout: 57 plotting recipes, multi-panel merge, double Y, inset, axis linking, annotations, and styling presets.
- Data: import CSV, TSV, text, Excel, npy, npz, arrays, and pasted tables.
- Analysis: linear, polynomial, and nonlinear fits with live fit curves; smoothing keeps source columns intact by default.
- Export and projects: PNG, JPG, TIF, BMP, GIF, PDF, EPS, SVG, EMF, PSD; `.opju` save/open with unsaved-change protection.
- Hidden by default: plots in a dedicated hidden Origin instance without touching an existing window; use `--visible` to show it.
- 18 MCP tools, 2 resources, and 4 workflow prompts; stdio by default, optional loopback streamable HTTP.

## Requirements

- Windows 10/11, 64-bit
- OriginPro 2021 or later, 64-bit (verified on OriginPro 2027)
- Python 3.12, 64-bit
- uv

## Installation

```bash
git clone https://github.com/LBurny/origin-mcp.git
cd origin-mcp
uv sync
uv pip install -e .
```

## MCP Client Configuration

Add this to Claude Desktop, Claude Code, Cursor, VS Code, or another MCP client. Replace `C:\path\to\origin-mcp` with your clone path:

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

Run directly:

```bash
.venv/Scripts/origin-mcp.exe --transport stdio            # hidden background Origin (default)
.venv/Scripts/origin-mcp.exe --transport stdio --visible  # show the Origin window
```

See `examples` for Cursor, VS Code, and streamable HTTP snippets. Tool descriptions and prompt text are in Chinese; tool and parameter names are English.

## Silent Mode

By default the server uses a dedicated hidden Origin instance and never attaches to or hides an existing Origin. Plotting, fitting, and export work normally and return PNG previews. Use `origin_session(action="show")` or `origin_session(action="hide")` to toggle the window; `--visible` or `ORIGIN_MCP_VISIBLE=1` starts visible. New graphs default to inward ticks, Times New Roman for Latin text, and 宋体 for Chinese; `origin_format` overrides them.

The hidden instance closes on server exit or detach while its window is still hidden. Save the project with `origin_project(action="save", file="...")` to keep it. Double-clicking an `.opju` while a hidden instance runs auto-shows the window via DDE, and external opens are not swallowed by a COM-embedded instance.

## Tools

Unknown or misspelled top-level parameters are rejected. Recipe-specific extras go in `origin_plot.extra_options`.

- Session and project: `origin_session`, `origin_project`, `origin_list_windows`, `origin_inspect`, `origin_search_templates`
- Data: `origin_import_file`, `origin_write_data`, `origin_write_matrix`, `origin_sheet_ops`
- Plot and layout: `origin_plot` (`plot_type="list"` lists 57 recipes without starting Origin), `origin_add_plot`, `origin_graph_layout`, `origin_annotate`
- Style and analysis: `origin_format`, `origin_fit` (`model="list"` lists nonlinear models), `origin_smooth` (non-destructive by default)
- Export and scripting: `origin_export` (`overwrite="replace"` by default), `origin_labtalk` (failed scripts return tool errors)

Resources: `origin://cheatsheet` and `origin://recipes`. Prompts: `origin-quick-plot`, `origin-fit-curves`, `origin-multi-panel-figure`, `origin-open-existing-project`.

Column references accept 1-based indices, letters, or long names; `x="#"` uses row numbers. Discover sheet names from `sheet_names` in `origin_list_windows(kind="workbook")` or `origin_inspect`, then read data with `origin_sheet_ops(action="read", ...)` (`total_rows`, `total_cols`, `has_more`, `next_start_row`).

## Export and Configuration

`origin_export` accepts `graph_name`/`graph_names`/`graphs`, `format`, and `width` or `dpi` (`width` wins). Without `file`/`path`/`output_dir`, output goes to `ORIGIN_MCP_EXPORT_DIR`, `<project_dir>/origin_exports`, or `~/Documents/origin_exports` (temp fallback). Use `preview=False` for large batches.

CLI: `--transport` (`stdio`/`streamable-http`), `--host`/`--port`/`--path` (defaults `127.0.0.1`, `8765`, `/mcp`), `--mode` (`attach`/`new`), `--hidden` (default), `--visible`, `--allow-remote` (trusted networks only; disables HTTP DNS rebinding protection), `--log-level`.

Environment: `ORIGIN_MCP_VISIBLE`, `ORIGIN_MCP_MODE`, `ORIGIN_MCP_PREVIEW_DIR`, `ORIGIN_MCP_EXPORT_DIR`, `ORIGIN_MCP_BUSY_GRACE`, `ORIGIN_MCP_HTTP_MAX_BODY_MB`, `ORIGIN_MCP_RUN_INTEGRATION`.

## Development

```bash
uv sync && uv pip install -e .
uv run pytest -q
ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest -m integration -o addopts= -v --tb=short -p no:cacheprovider
uv run python evals/run_evals.py --verify
uv run python evals/workflow_scenarios.py
```

Use `.venv/Scripts/python.exe -m pytest -q` if an `origin-mcp.exe` process is running (`uv run` can hit `os error 32`). `evals/` contains the 10-question read-only suite, fixture builder, and optional real-LLM runs (`openai` and `anthropic` SDKs are optional).

## Architecture and Safety

- `originpro`/`OriginExt` run only in a dedicated host child; the parent talks to it over framed JSON IPC with FIFO-serialized commands. Timeout recovery tracks overdue commands, keeps the watchdog active, and fails new commands fast after a short busy grace; `origin_session(action="restart_host")` restarts only the Python host, never `Origin64.exe`.
- The dialog watchdog only touches `#32770` dialogs of the target Origin PID and only clicks safe OK/Cancel/defer buttons, never Save/Yes/No/Create or WM_CLOSE.
- Existing user Origins are never closed or killed. Detach/shutdown releases COM; only an owned hidden instance whose window is still hidden is closed. `origin_project` blocks `new`/`open` with unsaved changes unless `save_path` or `discard_unsaved=True`.
- `origin_labtalk` executes arbitrary scripts. HTTP transport is unauthenticated and shared across clients; loopback only by default, and `--allow-remote` disables DNS rebinding protection, so use it only on trusted networks.
