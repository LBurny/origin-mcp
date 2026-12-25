# OriginPro MCP Server

一个基于 Model Context Protocol (MCP) 的服务器，通过官方 originpro 包与 COM 驱动 OriginPro，从 MCP 客户端创建原生可编辑的 Origin 工作表、矩阵、图和拟合曲线。

语言：简体中文，[English](README.md)

在对话中完成科研绘图与分析。直接创建可交互的 Origin 图，调整样式，拟合或平滑数据，导出出版格式，并保存工程。

## 功能特性

- 原生 Origin 对象：图、工作表、矩阵、曲线和拟合曲线都是可实时编辑的 Origin 对象，不是静态图片。
- 57 种绘图配方：折线、散点、柱状、条形、箱线、小提琴、直方图、误差棒、密度、极坐标、三元相图、等高线、3D 曲面和偏移堆叠谱图等。
- 布局与标注：多面板合并、双 Y 图、内嵌图、坐标轴联动、文字、箭头、参考线和标签。
- 样式：默认坐标轴刻度朝内，英文 Times New Roman、中文宋体；内置预设，以及坐标轴、曲线、图例、字体和页面布局的细项控制。
- 数据来源：CSV、TSV、文本、Excel、npy、npz、对话数组、粘贴表格和已有 Origin 窗口。
- 分析：线性、多项式和内置非线性拟合，拟合曲线保留为活数据；平滑默认不修改原始列。
- 导出与工程：PNG、JPG、TIF、BMP、GIF、PDF、EPS、SVG、EMF、PSD，以及 .opju 保存和打开，并带未保存修改保护。
- 默认隐式：默认在隐藏的独立 Origin 实例中后台绘图，不影响、不弹出已有的 Origin 窗口；需要观察或交互时用 `--visible`。
- 传输方式：默认 stdio，也支持仅本机回环的 streamable HTTP，用于多个客户端共享同一个 Origin 会话。

## 环境要求

- Windows 10 或 11，64 位
- OriginPro 2021 或更高版本，64 位，已在 OriginPro 2027 验证
- Python 3.12，64 位
- uv

## 安装

```bash
git clone https://github.com/LBurny/origin-mcp.git
cd origin-mcp
uv sync
uv pip install -e .
```

## 在 Claude Desktop 或 Claude Code 中使用

将该服务器作为本地命令连接器添加：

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

也可以直接运行：

```bash
.venv/Scripts/origin-mcp.exe --transport stdio            # 默认隐式后台 Origin
.venv/Scripts/origin-mcp.exe --transport stdio --visible  # 显示 Origin 窗口
```

服务器通过 stdio 协议与 MCP 客户端通信。Cursor、VS Code 和 streamable HTTP 配置见 `examples` 目录。

## 隐式模式（默认）

默认在隐藏的独立 Origin 实例中静默绘图。首次需要 Origin 时会使用 mode new 创建它，绝不会附加到或隐藏用户已经打开的 Origin 窗口。绘图、拟合和导出工具照常工作并返回 PNG 预览。需要查看或交互时调用 `origin_session(action="show")` 显示窗口，再次隐藏调用 `origin_session(action="hide")`。隐藏实例在服务退出时，或在仍处于隐藏状态时调用 detach 时自动关闭；需要保留工程请在退出前调用 `origin_project(action="save", file="...")`。

如需显示 Origin 窗口，启动时加 `--visible`，或设置环境变量 `ORIGIN_MCP_VISIBLE=1`：

```bash
.venv/Scripts/origin-mcp.exe --transport stdio --visible
```

`--hidden`（或 `ORIGIN_MCP_VISIBLE=0`）仍然可用，用于显式选择隐式模式。

新建图默认坐标轴刻度朝内，英文使用 Times New Roman，中文使用宋体；可用 `origin_format` 覆盖这些样式。

Origin 注册了 `.opju` 文件的 DDE 服务，所以隐藏实例运行时双击工程文件，打开请求会交给这个隐藏实例。origin-mcp 会监视隐藏实例的窗口标题和模态对话框，外部打开导致它们变化时自动显示 Origin 窗口，让工程直接可见，而不是看起来没有反应。

## 工具

服务器提供 18 个 MCP 工具：

- `origin_session`：连接、查看状态、显示、隐藏或断开 Origin
- `origin_project`：查看状态、新建、打开、保存或另存 .opju 工程
- `origin_list_windows`：列出图、工作簿和矩阵
- `origin_inspect`：查看图、工作表或矩阵详情，可选返回预览
- `origin_search_templates`：搜索本机 Origin .otp 和 .otpu 模板
- `origin_import_file`：导入 CSV、TSV、文本、Excel、npy 或 npz 文件
- `origin_write_data`：将列数组或粘贴的表格文本写入工作表
- `origin_write_matrix`：将二维数组写入矩阵簿
- `origin_sheet_ops`：读取、配置、排序、清空、添加或删除工作表数据
- `origin_plot`：使用配方或模板创建原生图
- `origin_add_plot`：向已有图添加曲线、双 Y 图层或内嵌图层
- `origin_graph_layout`：合并、排列、联动或添加图层
- `origin_annotate`：添加文字、线段、箭头或参考线
- `origin_format`：应用样式预设或细调坐标轴、曲线和图例
- `origin_fit`：线性、多项式和内置非线性拟合，并保留活拟合曲线
- `origin_smooth`：平滑数据，默认不修改原始列
- `origin_export`：导出图片、矢量或 PDF 格式的图
- `origin_labtalk`：兜底执行 LabTalk 或 X-Function 脚本

资源：

- `origin://cheatsheet`：工作流、列引用规则、配方角色和 Origin 转义语法
- `origin://recipes`：57 种内置配方的结构化目录

## 配方

使用 `origin_plot(plot_type="list")` 可以列出全部 57 种内置配方，该调用不会启动 Origin。配方覆盖基础折线散点、柱状条形、统计分布、密度、极坐标与三元相图、矩阵与等高线、3D 曲面和偏移堆叠谱图等。调用示例：`origin_plot(plot_type="...", sheet_ref="[Book1]1", x="A", y="B")`，也可以直接传模板名。

列引用支持从 1 开始的整数、列字母或列长名。`x="#"` 表示使用行号作为 X。详细说明见资源 `origin://cheatsheet`。

## 配置

命令行参数：

- `--transport`：默认 `stdio`，或 `streamable-http`
- `--host`、`--port`、`--path`：streamable HTTP 监听设置，默认 `127.0.0.1`、`8765`、`/mcp`
- `--mode`：可见模式下的连接模式：`attach`（配合 `--visible` 时默认）或 `new`；隐式模式始终强制 `new`
- `--hidden`：使用隐藏的独立 Origin 实例（默认），等价于 `ORIGIN_MCP_VISIBLE=0`
- `--visible`：显示 Origin 窗口，遵循 `--mode` / `ORIGIN_MCP_MODE`（等价于 `ORIGIN_MCP_VISIBLE=1`）
- `--allow-remote`：允许绑定非回环 HTTP 地址
- `--log-level`：日志级别，默认 `INFO`

环境变量：

- `ORIGIN_MCP_MODE`：默认连接模式
- `ORIGIN_MCP_VISIBLE`：默认隐式；设为 `1`、`true`、`yes` 或 `on` 显示 Origin 窗口
- `ORIGIN_MCP_PREVIEW_DIR`：自定义预览 PNG 保存目录
- `ORIGIN_MCP_RUN_INTEGRATION`：设为 `1` 以运行真实 Origin 集成测试

## 开发

```bash
uv sync
uv pip install -e .
uv run pytest -q
```

真实 Origin 集成测试：

```bash
ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest -m integration -o addopts= -v --tb=short -p no:cacheprovider
```

评测脚本：

```bash
uv run python evals/prepare_eval_fixture.py
uv run python evals/run_evals.py --verify
uv run python evals/workflow_scenarios.py
```

## 架构与安全

- COM 隔离：originpro 和 OriginExt 只在独立的宿主子进程中运行，MCP 服务器通过带长度前缀的 JSON IPC 与它通信，Origin 繁忙时父进程仍能保持响应。
- 对话框看门狗：父进程只在有请求执行期间，安全处理目标 Origin PID 的模态对话框。
- 用户 Origin 保护：服务器不会关闭或终止已有的 Origin 实例，默认 detach 和退出只释放 COM 连接。默认隐式模式下由服务自建的隐藏实例会在退出或 detach 时关闭，避免留下不可见进程。
- 未保存修改保护：当 Origin 有未保存修改时，`origin_project` 默认拒绝打开或新建工程，除非提供 `save_path` 或 `discard_unsaved=True`。
- 本地安全：`origin_labtalk` 可以执行任意 LabTalk 脚本。HTTP 传输默认只绑定回环地址，未设置 `--allow-remote` 时拒绝绑定非回环地址。
