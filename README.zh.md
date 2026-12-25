# OriginPro MCP Server

一个本地 Windows MCP 服务器，通过官方 originpro 包与 COM 驱动 OriginPro，在 MCP 客户端中创建原生可编辑的 Origin 工作表、矩阵、图和拟合曲线。

语言：简体中文，[English](README.md)

## 功能特性

- 原生对象：工作表、矩阵、图、曲线和拟合曲线均为可实时编辑的 Origin 对象，不使用静态图片。
- 绘图与排版：57 种绘图配方；支持多面板合并、双 Y、内嵌图、坐标轴联动、标注和样式预设。
- 数据：支持导入 CSV、TSV、文本、Excel、npy、npz、数组和粘贴表格。
- 分析：线性、多项式和非线性拟合（拟合曲线保留为活数据）；平滑默认不修改源列。
- 导出与工程：PNG、JPG、TIF、BMP、GIF、PDF、EPS、SVG、EMF、PSD；支持 `.opju` 保存/打开及未保存修改保护。
- 默认隐式：在独立隐藏 Origin 实例中后台绘图，不影响已有 Origin 窗口；`--visible` 可显示窗口。
- 18 个 MCP 工具、2 个资源和 4 个工作流 Prompt；默认 stdio，可选仅回环 streamable HTTP。

## 环境要求

- Windows 10/11，64 位
- OriginPro 2021 或更高版本，64 位（已在 OriginPro 2027 验证）
- Python 3.12，64 位
- uv

## 安装

```bash
git clone https://github.com/LBurny/origin-mcp.git
cd origin-mcp
uv sync
uv pip install -e .
```

## MCP 客户端配置

在 Claude Desktop、Claude Code、Cursor、VS Code 等客户端中添加本地 MCP 服务器，将 `C:\path\to\origin-mcp` 替换为实际克隆路径：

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

直接运行：

```bash
.venv/Scripts/origin-mcp.exe --transport stdio            # 默认隐式后台 Origin
.venv/Scripts/origin-mcp.exe --transport stdio --visible  # 显示 Origin 窗口
```

Cursor、VS Code 和 streamable HTTP 示例见 `examples`。工具说明和 Prompt 文本为中文，工具名与参数名为英文。

## 隐式模式（默认）

默认使用独立隐藏的 Origin 实例，不会附加到或隐藏已有 Origin。绘图、拟合、导出正常执行并返回 PNG 预览；`origin_session(action="show")` / `origin_session(action="hide")` 可切换窗口显示，`--visible` 或 `ORIGIN_MCP_VISIBLE=1` 启动可见窗口。新图默认坐标轴刻度朝内、英文 Times New Roman、中文宋体，可用 `origin_format` 覆盖。

隐藏实例在服务退出或 detach 时关闭（前提是窗口仍隐藏）。需要保留工程请调用 `origin_project(action="save", file="...")`。隐藏实例运行时外部双击 `.opju` 会自动显示窗口，不会被 COM `-Embedding` 实例静默吞掉。

## 工具

未声明或拼错的顶层参数会被严格拒绝；配方专属参数放在 `origin_plot.extra_options`。

- 会话与工程：`origin_session`、`origin_project`、`origin_list_windows`、`origin_inspect`、`origin_search_templates`
- 数据：`origin_import_file`、`origin_write_data`、`origin_write_matrix`、`origin_sheet_ops`
- 绘图与排版：`origin_plot`（`plot_type="list"` 不启动 Origin 直接列出 57 种配方）、`origin_add_plot`、`origin_graph_layout`、`origin_annotate`
- 样式与分析：`origin_format`、`origin_fit`（`model="list"` 列出非线性模型）、`origin_smooth`（默认不改源列）
- 导出与脚本：`origin_export`（默认 `overwrite="replace"`）、`origin_labtalk`（脚本失败返回工具错误）

资源：`origin://cheatsheet`、`origin://recipes`。Prompt：`origin-quick-plot`、`origin-fit-curves`、`origin-multi-panel-figure`、`origin-open-existing-project`。

列引用支持 1 基序号、列字母或列长名，`x="#"` 表示行号。用 `origin_list_windows(kind="workbook")` 或 `origin_inspect` 的 `sheet_names` 发现工作表，再用 `origin_sheet_ops(action="read", ...)` 分页读取（`total_rows`、`total_cols`、`has_more`、`next_start_row`）。

## 导出与配置

`origin_export` 接受 `graph_name`/`graph_names`/`graphs`、`format`、`width` 或 `dpi`（同时给时 `width` 优先）。未指定 `file`/`path`/`output_dir` 时写入 `ORIGIN_MCP_EXPORT_DIR`、`<工程目录>/origin_exports` 或 `~/Documents/origin_exports`（回退临时目录）；批量导出可传 `preview=False`。

命令行：`--transport`（`stdio`/`streamable-http`）、`--host`/`--port`/`--path`（默认 `127.0.0.1`、`8765`、`/mcp`）、`--mode`（`attach`/`new`）、`--hidden`（默认）、`--visible`、`--allow-remote`（仅可信网络；关闭 HTTP DNS 重绑定保护）、`--log-level`。

环境变量：`ORIGIN_MCP_VISIBLE`、`ORIGIN_MCP_MODE`、`ORIGIN_MCP_PREVIEW_DIR`、`ORIGIN_MCP_EXPORT_DIR`、`ORIGIN_MCP_BUSY_GRACE`、`ORIGIN_MCP_HTTP_MAX_BODY_MB`、`ORIGIN_MCP_RUN_INTEGRATION`。

## 开发

```bash
uv sync && uv pip install -e .
uv run pytest -q
ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest -m integration -o addopts= -v --tb=short -p no:cacheprovider
uv run python evals/run_evals.py --verify
uv run python evals/workflow_scenarios.py
```

若 `.venv` 中的 `origin-mcp.exe` 正在运行，`uv run` 可能因替换可执行文件报 `os error 32`，此时直接用 `.venv/Scripts/python.exe -m pytest -q`。`evals/` 包含 10 道只读评测题、fixture 构建脚本及可选真实 LLM 评测（`openai`/`anthropic` SDK 为可选依赖）。

## 架构与安全

- `originpro`/`OriginExt` 只在独立宿主子进程中运行，父进程通过带长度前缀的 JSON IPC 通信，命令按 FIFO 串行发给单线程 COM 宿主。超时未完成的命令会被跟踪，看门狗保持开启，新命令在短暂宽限后快速报错；`origin_session(action="restart_host")` 只重启 Python 宿主进程，绝不杀 `Origin64.exe`。
- 对话框看门狗只处理目标 Origin PID 的 `#32770` 模态对话框，只点击安全的确定/取消/稍后按钮，绝不点保存/是/否/新建，也不发送 WM_CLOSE。
- 不会关闭或终止用户已有的 Origin。detach/退出只释放 COM；仅关闭窗口仍隐藏的自有隐藏实例。`origin_project` 在存在未保存修改时阻止 `new`/`open`，除非提供 `save_path` 或 `discard_unsaved=True`。
- `origin_labtalk` 可执行任意脚本；HTTP 传输无认证且所有客户端共享同一个 Origin 会话，默认仅允许回环地址，只有显式传入 `--allow-remote` 才会绑定非回环地址（仅限可信网络）。
