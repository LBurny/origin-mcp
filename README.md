# OriginPro MCP Server

A Model Context Protocol (MCP) server that drives OriginPro through the official originpro package and COM. It creates native, editable Origin worksheets, matrices, graphs, and fit curves from an MCP client.

Language: English, [简体中文](README.zh.md)

Plot and analyze in context. Create live Origin graphs, style them, fit or smooth data, export publication formats, and save projects directly from your MCP client.

## Features

- Native Origin objects: every graph, worksheet, matrix, curve, and fit curve is a live editable Origin object, never a static image.
- 57 plotting recipes: line, scatter, bar, column, box, violin, histogram, error bar, density, polar, ternary, contour, 3D, and offset stack plots.
- Layout and annotation: multi-panel merge, double Y, inset, axis linking, text, arrows, reference lines, and labels.
- Styling: built-in presets and detailed controls for axes, curves, legend, fonts, and page layout.
- Data sources: CSV, TSV, text, Excel, npy, npz, conversation arrays, pasted tables, and existing Origin windows.
- Analysis: linear, polynomial, and nonlinear fits with live fit curves, plus smoothing that keeps source columns intact by default.
- Export and projects: PNG, JPG, TIF, BMP, GIF, PDF, EPS, SVG, EMF, PSD, and .opju save and open with unsaved change protection.
- Silent mode: create a hidden dedicated Origin instance for background plotting without touching an existing Origin instance.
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

Add the server as a local command connector:

```json
{
  "mcpServers": {
    "origin-mcp": {
      "command": "C:\\path\\to\\origin-mcp\\.venv\\Scripts\\origin-mcp.exe",
      "args": ["--transport", "stdio", "--mode", "attach"]
    }
  }
}
```

Or run directly:

```bash
.venv/Scripts/origin-mcp.exe --transport stdio --mode attach
```

The server speaks MCP over stdio. See the `examples` directory for Cursor, VS Code, and streamable HTTP configurations.

## Silent mode

Start the server with `--hidden` or set `ORIGIN_MCP_VISIBLE=0`:

```bash
.venv/Scripts/origin-mcp.exe --transport stdio --hidden
```

The first Origin call creates a dedicated hidden Origin instance with mode new, even when attach mode is configured. Plotting, fitting, and export tools work normally and return PNG previews. The hidden instance closes when the server exits or when detached while still hidden. Use `origin_session(action="show")` to display it and `origin_session(action="hide")` to hide it again. Save the project with `origin_project(action="save", file="...")` before exit if you need to keep it.

Origin registers itself as the DDE server for `.opju` files, so double-clicking a project while a hidden instance is running hands the open request to that hidden instance. origin-mcp watches the hidden instance's window title and modal dialogs and automatically shows the Origin window when an external open changes them, so the project becomes visible instead of appearing to do nothing.

## Tools

The server exposes 18 MCP tools:

- `origin_session`: connect, inspect status, show, hide, or detach Origin
- `origin_project`: status, new, open, save, or save as .opju project
- `origin_list_windows`: list graphs, workbooks, and matrices
- `origin_inspect`: inspect a graph, worksheet, or matrix, optionally with preview
- `origin_search_templates`: search local Origin .otp and .otpu templates
- `origin_import_file`: import CSV, TSV, text, Excel, npy, or npz files
- `origin_write_data`: write columns or pasted table text to a worksheet
- `origin_write_matrix`: write a 2D array to a matrix book
- `origin_sheet_ops`: read, configure, sort, clear, add, or delete worksheet data
- `origin_plot`: create a native graph from a recipe or template
- `origin_add_plot`: add a curve, double Y layer, or inset layer to an existing graph
- `origin_graph_layout`: merge, arrange, link, or add layers
- `origin_annotate`: add text, lines, arrows, or reference lines
- `origin_format`: apply style presets or detailed axis, plot, and legend formatting
- `origin_fit`: linear, polynomial, and nonlinear fits with live fit curves
- `origin_smooth`: smooth data without modifying source columns by default
- `origin_export`: export graphs in image, vector, or PDF formats
- `origin_labtalk`: execute LabTalk or X-Function scripts as a fallback

Resources:

- `origin://cheatsheet`: workflow, column references, recipe roles, and Origin escape syntax
- `origin://recipes`: structured catalog of all 57 built-in recipes

## Recipes

Use `origin_plot(plot_type="list")` to list all 57 built-in recipes without starting Origin. Recipes cover basic line and scatter, bar and column, statistical and distribution, density, polar and ternary, matrix and contour, 3D surface, and offset stack plots. Use `origin_plot(plot_type="...", sheet_ref="[Book1]1", x="A", y="B")` or pass a template name directly.

Column references can be 1-based integers, column letters, or column long names. `x="#"` uses the row number as X. See the `origin://cheatsheet` resource for details.

## Configuration

CLI options:

- `--transport`: `stdio` by default, or `streamable-http`
- `--host`, `--port`, `--path`: streamable HTTP bind settings, defaults `127.0.0.1`, `8765`, `/mcp`
- `--mode`: `attach` by default, or `new`
- `--hidden`: hidden dedicated Origin instance, equivalent to `ORIGIN_MCP_VISIBLE=0`
- `--allow-remote`: allow non-loopback HTTP binding
- `--log-level`: log level, default `INFO`

Environment variables:

- `ORIGIN_MCP_MODE`: default connection mode
- `ORIGIN_MCP_VISIBLE`: set to `0`, `false`, `no`, or `off` for silent mode
- `ORIGIN_MCP_PREVIEW_DIR`: custom preview PNG directory
- `ORIGIN_MCP_RUN_INTEGRATION`: set to `1` to run real Origin integration tests

## Development

```bash
uv sync
uv pip install -e .
uv run pytest -q
```

Real Origin integration tests:

```bash
ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest -m integration -o addopts= -v --tb=short -p no:cacheprovider
```

Evaluation scripts:

```bash
uv run python evals/prepare_eval_fixture.py
uv run python evals/run_evals.py --verify
uv run python evals/workflow_scenarios.py
```

## Architecture and safety

- COM isolation: originpro and OriginExt run only in a dedicated host child process. The MCP server communicates with it over framed JSON IPC, keeping the parent responsive while Origin is busy.
- Dialog watchdog: the parent process safely dismisses only modal dialogs belonging to the target Origin PID while a request is in flight.
- User Origin protection: the server never closes or kills an existing Origin instance. Default detach and shutdown only release COM. An owned hidden instance from silent mode is closed on exit or detach to avoid an invisible process.
- Unsaved work protection: `origin_project` refuses to open or create projects when Origin has unsaved changes unless `save_path` or `discard_unsaved=True` is provided.
- Local security: `origin_labtalk` executes arbitrary LabTalk scripts. HTTP transport binds to loopback by default and refuses non-loopback addresses unless `--allow-remote` is set.
