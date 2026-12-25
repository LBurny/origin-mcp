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
- 分析：线性、多项式和内置非线性拟合，拟合曲线保留为活数据；支持检索内置拟合函数目录；平滑默认不修改原始列。
- 导出与工程：PNG、JPG、TIF、BMP、GIF、PDF、EPS、SVG、EMF、PSD，以及 .opju 保存和打开，并带未保存修改保护。
- 内置工作流：18 个 MCP 工具、2 个 MCP 资源和 4 个常用科研绘图 MCP Prompt。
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

将该服务器作为本地命令连接器添加。把 `C:\path\to\origin-mcp` 替换为你实际克隆仓库的路径：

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

工具说明、参数说明、服务器 instructions 和 Prompt 文本使用中文撰写，工具名和参数键为英文。MCP 客户端和模型可以正常跨语言理解这些元数据。

## 隐式模式（默认）

默认在隐藏的独立 Origin 实例中静默绘图。首次需要 Origin 时会使用 mode new 创建它，绝不会附加到或隐藏用户已经打开的 Origin 窗口。绘图、拟合和导出工具照常工作并返回 PNG 预览。需要查看或交互时调用 `origin_session(action="show")` 显示窗口，再次隐藏调用 `origin_session(action="hide")`。隐藏实例在服务退出时或调用 detach 时自动关闭，前提是确认它的窗口仍处于隐藏状态；如果外部双击 `.opju` 已经把它的窗口显示出来了，则会保留给你继续使用。需要保留工程请在退出前调用 `origin_project(action="save", file="...")`。

如需显示 Origin 窗口，启动时加 `--visible`，或设置环境变量 `ORIGIN_MCP_VISIBLE=1`：

```bash
.venv/Scripts/origin-mcp.exe --transport stdio --visible
```

`--hidden`（或 `ORIGIN_MCP_VISIBLE=0`）仍然可用，用于显式选择隐式模式。

新建图默认坐标轴刻度朝内，英文使用 Times New Roman，中文使用宋体；可用 `origin_format` 覆盖这些样式。

Origin 注册了 `.opju` 文件的 DDE 服务，所以隐藏实例运行时双击工程文件，打开请求会交给这个隐藏实例。origin-mcp 会监视隐藏实例的窗口标题和模态对话框，外部打开导致它们变化时自动显示 Origin 窗口，让工程直接可见，而不是看起来没有反应。当已经有其它 Origin 在运行时请求 `mode='new'`（或隐式模式），服务还会启动一个隐藏的正常方式启动的伴随 Origin 作为 DDE 接收目标，避免外部双击打开的请求被 COM `-Embedding` 实例静默吞掉。

## 工具

服务器提供 18 个 MCP 工具。工具参数名采用严格校验：拼错或未在 schema 中声明的顶层参数会直接以工具错误拒绝，而不是被静默忽略。特殊图型专有的额外参数可以放在 `origin_plot` 的 `extra_options` 字典里传入。

- `origin_session`：查看状态、连接、显示、隐藏或断开 Origin；`action="restart_host"` 在先前 Origin 命令卡死时重启服务的 Python COM 宿主进程
- `origin_project`：查看状态、新建、打开、保存或另存 .opju 工程
- `origin_list_windows`：列出图、工作簿和矩阵；工作簿条目包含该簿全部工作表的 `sheet_names`
- `origin_inspect`：查看图、工作表或矩阵详情，可选返回预览；图曲线返回 `data_range`（源工作表范围）和 `color_rgb`，工作表结果报告 `has_more_columns`、`has_more_cols` 等截断标志
- `origin_search_templates`：搜索本机 Origin .otp 和 .otpu 模板（纯本地扫描，不启动 Origin）
- `origin_import_file`：导入 CSV、TSV、文本、Excel、npy 或 npz 文件；原生导入可通过 `sheet` 按名称或 1 基序号指定目标工作表
- `origin_write_data`：将列数组或粘贴的表格文本写入工作表
- `origin_write_matrix`：将二维数组写入矩阵簿
- `origin_sheet_ops`：读取、配置、排序、清空、添加或删除工作表数据；`action="read"` 支持 `cols`、`start_row`（0 基）和 `max_rows` 分页
- `origin_plot`：使用配方或模板创建原生图；`plot_type="list"` 查询本地配方目录，不启动 Origin
- `origin_add_plot`：向已有图添加曲线、双 Y 图层或内嵌图层
- `origin_graph_layout`：合并、排列、联动或添加图层（merge 用 `rows`/`cols` 和 `panel_labels`，`link_axes` 用 `target_layers`）
- `origin_annotate`：添加文字、线段、箭头或参考线
- `origin_format`：应用样式预设或细调坐标轴、曲线和图例
- `origin_fit`：线性、多项式（`method="polynomial"`）和内置非线性拟合，并保留活拟合曲线；`model="list"` 检索内置非线性函数目录并返回 `total_matched` 和 `has_more`
- `origin_smooth`：平滑数据，默认不修改原始列（`in_place=False`，`destructiveHint=False`）
- `origin_export`：导出图片、矢量或 PDF 格式的图（默认 `overwrite="replace"`，`destructiveHint=True`）
- `origin_labtalk`：兜底执行 LabTalk 或 X-Function 脚本；脚本执行失败时抛出工具错误（`isError=true`），不再静默返回成功

资源：

- `origin://cheatsheet`：工作流、列引用规则、配方角色、Origin 转义语法、截断字段说明和卡死恢复规则
- `origin://recipes`：57 种内置配方的结构化 JSON 目录

Prompt：

在支持把 MCP Prompt 显示为斜杠命令或提示词选择器的客户端中，可以直接使用内置的 4 个工作流 Prompt。所有 Prompt 参数都是可选字符串。

- `origin-quick-plot`（`data_source`、`plot_type`、`style_preset`）：从数据快速出图，并根据预览 PNG 迭代微调样式
- `origin-fit-curves`（`sheet_ref`、`target`）：执行拟合、保留活拟合曲线列，并解读拟合参数
- `origin-multi-panel-figure`（`layout_goal`、`graph_names`）：统一期刊样式并完成多面板、双 Y 或内嵌图排版
- `origin-open-existing-project`（`project_path`、`task`）：在不丢失未保存修改的前提下安全打开已有 `.opju` 或 `.opj` 工程并继续编辑

## 配方与读取数据

使用 `origin_plot(plot_type="list")`（可选配 `query="..."` 或 `category="..."`）可以查询全部 57 种内置配方，该调用不会启动 Origin。默认返回精简条目，只含 `key`、`label_zh`、`category`、`requires` 和 `supports_multi_y`，节省上下文；需要别名、备注和完整字段时传 `verbose=True`。

列引用支持从 1 开始的整数、列字母或列长名。`x="#"` 表示使用行号作为 X。`y` 可以是单列，也可以是多列列表。

浏览已有工程时，先从 `origin_list_windows(kind="workbook")` 或 `origin_inspect(target="worksheet", ...)` 返回的 `sheet_names` 发现工作簿里的所有工作表，再用 `origin_sheet_ops(action="read", sheet_ref="[Book1]1", cols=["A","B"], start_row=0, max_rows=100)` 读取精确范围。读取结果返回 `total_rows`、`total_cols`、`has_more`、`next_start_row`（最后一页为 `null`）；当工作表超过 30 列且未传 `cols` 时，还会返回 `cols_truncated=True` 和下一批列字母 `next_cols`。`origin_inspect` 的工作表预览每行最多给前 20 列（`preview_cols_shown`、`has_more_cols`），列描述最多给 `max_items` 条（`has_more_columns`）。图曲线的 `plots[i].range` 是该曲线在图图层内的索引范围，而 `plots[i].data_range` 是源数据范围（例如 `[SpecBook]1!(A,B)`），适合追溯曲线引用了哪一列。完整示例见 `origin://cheatsheet`。

## 导出行为

`origin_export` 接受 `graph_name` 或 `graph_names`（也支持 `graphs`）、`format`（`png`、`pdf`、`svg`、`tif`、`emf`、`eps` 等），以及 `width`（像素）或 `dpi` 之一（同时给时 `width` 优先）。光栅与 PDF 导出都通过 Origin 原生导出接口写文件。`overwrite` 默认为 `"replace"`，直接覆盖同名文件且不弹窗；可改为 `"rename"` 自动加编号另存，或 `"skip"` 跳过已存在文件。

当既不传 `file`（或别名 `path`）也不传 `output_dir` 时，文件写入默认导出目录，而不是当前工作目录（桌面客户端的工作目录常常没有写权限）。默认导出目录按以下优先级确定：环境变量 `ORIGIN_MCP_EXPORT_DIR`；已保存工程的 `<工程目录>/origin_exports`；未保存工程时的 `~/Documents/origin_exports`（若 `Documents` 不可创建则回退到系统临时目录）。大批量导出可传 `preview=False` 省去在响应里附带 PNG 图片。若所有图都导出失败，工具返回错误；部分失败通过 `partial`、`failed_count` 和 `skipped_count` 字段报告。

## 配置

命令行参数：

- `--transport`：默认 `stdio`，或 `streamable-http`
- `--host`、`--port`、`--path`：streamable HTTP 监听设置，默认 `127.0.0.1`、`8765`、`/mcp`
- `--mode`：可见模式下的连接模式：`attach`（配合 `--visible` 时默认）或 `new`；隐式模式始终强制 `new`
- `--hidden`：使用隐藏的独立 Origin 实例（默认），等价于 `ORIGIN_MCP_VISIBLE=0`
- `--visible`：显示 Origin 窗口，遵循 `--mode` / `ORIGIN_MCP_MODE`（等价于 `ORIGIN_MCP_VISIBLE=1`）
- `--allow-remote`：允许绑定非回环 HTTP 地址（会关闭 HTTP DNS 重绑定保护并暴露无认证的脚本执行接口，仅限可信网络使用）
- `--log-level`：日志级别，写入 stderr，默认 `INFO`

环境变量：

- `ORIGIN_MCP_MODE`：默认连接模式（`attach` 或 `new`，仅在可见模式下生效；隐式模式始终强制 `new`）
- `ORIGIN_MCP_VISIBLE`：默认隐式；设为 `1`、`true`、`yes` 或 `on` 显示 Origin 窗口
- `ORIGIN_MCP_PREVIEW_DIR`：自定义预览 PNG 保存目录
- `ORIGIN_MCP_EXPORT_DIR`：`origin_export` 未指定输出路径时的默认导出目录
- `ORIGIN_MCP_BUSY_GRACE`：前一条 Origin 命令超时未完成时，新命令最多等待多少秒（默认 `5`）后快速报错；该等待还受新命令 `timeout` 的 25% 和上限 10 秒约束
- `ORIGIN_MCP_HTTP_MAX_BODY_MB`：streamable HTTP 最大请求体大小（MiB），默认 `32`，夹在 4 到 128 之间
- `ORIGIN_MCP_RUN_INTEGRATION`：设为 `1` 以运行真实 Origin 集成测试

## 开发

```bash
uv sync
uv pip install -e .
uv run pytest -q
```

在 Windows 上，如果已有来自 `.venv` 的 `origin-mcp.exe` 进程正在运行，`uv run` 可能因替换可执行文件失败而报 `os error 32`。这时直接用 `.venv/Scripts/python.exe -m pytest -q` 即可。

真实 Origin 集成测试：

```bash
ORIGIN_MCP_RUN_INTEGRATION=1 .venv/Scripts/python.exe -m pytest -m integration -o addopts= -v --tb=short -p no:cacheprovider
```

评测集包含 10 道相互独立的多跳只读题，基于一个确定性 fixture 工程（`ThermoBook` 有 4 个月度工作表外加一个故意清空的默认空白表，`SpecBook` 有 60 行以及 X/Y/YErr/单位元数据，一个带显式 X/Y 映射的矩阵，以及 3 个图窗口，其中包含 log10 双 Y 图和散点图）。所有标准答案都由共享参考解通过真实只读 MCP 工具调用计算得出。

构建 fixture 并在本地验证标准答案（无需 API Key）：

```bash
uv run python evals/prepare_eval_fixture.py
uv run python evals/run_evals.py --verify
```

`run_evals.py --verify` 会在专属自有 Origin 中打开 fixture，在只读工具策略下运行参考解，与 `evaluation.xml` 做精确字符串比对，并在结束后检查当前 Origin 进程集合与运行前完全一致，同时把汇总 JSON 写入 `evals/output/`（已被 gitignore）。出现答案不一致或 Origin 进程残留时以非零码退出。

工作流场景测试（4 个端到端场景，PNG 输出在 `build/workflow_outputs/`）：

```bash
uv run python evals/workflow_scenarios.py
```

真实 LLM 评测（可选，需要 API Key 以及默认依赖未包含的可选 SDK）：

`openai` 和 `anthropic` 两个 Python 包是可选依赖，没有写进 `pyproject.toml` 的依赖列表。运行 LLM 评测前按需把对应 SDK 安装到你的环境里即可（不需要修改锁文件）；`--verify` 模式完全不会 import 这两个包。

OpenAI 示例：

```bash
uv pip install openai
set OPENAI_API_KEY=your-key
uv run python evals/run_evals.py --provider openai --model gpt-4o
```

Anthropic 示例：

```bash
uv pip install anthropic
set ANTHROPIC_API_KEY=your-key
uv run python evals/run_evals.py --provider anthropic --model claude-sonnet-4-5
```

同样支持可选环境变量 `OPENAI_BASE_URL`、`ANTHROPIC_BASE_URL`、`OPENAI_MODEL`、`ANTHROPIC_MODEL` 以及 `EVAL_PROVIDER`。LLM 模式下，模型会收到 `server.instructions` 加上只读策略补充说明，并且只暴露只读工具（`origin_fit` 仅限 `model="list"`，`origin_session` 仅限 `action="status"`，`origin_sheet_ops` 仅限 `action="read"`，`origin_plot` 仅限 `plot_type="list"`，以及 `origin_inspect`、`origin_search_templates`，外加只能读 `origin://cheatsheet` 和 `origin://recipes` 的 `read_resource`）。每题最多 30 轮对话。失败的工具调用会作为错误反馈给模型（Anthropic 的 `tool_result` 块带 `is_error=true`）。评测报告写入 `evals/output/eval_results_<provider>_<timestamp>.json`，包含准确率、平均工具调用次数和平均每题耗时；`--pass-threshold`（默认 8）决定退出码为 0 所需的最低通过题数。

## 架构与安全

- COM 隔离：originpro 和 OriginExt 只在独立的宿主子进程中运行，MCP 服务器通过带长度前缀的 JSON IPC（单帧上限 128 MiB）与它通信，Origin 繁忙时父进程仍能保持响应。父进程侧的模板目录扫描和表格输入解析放到线程中执行，不阻塞事件循环。
- 串行命令执行与超时保护：命令按 FIFO 顺序发给单线程 COM 宿主。若某条命令在调用方超时但子进程仍在执行，服务会继续跟踪这条超时未完成（overdue）的命令、保持对话框看门狗开启，新命令在短暂宽限后快速报错而不是无限排队；等旧命令完成后，后续命令无需重启 Origin 即可自动恢复执行。
- 宿主恢复（`restart_host`）：当宿主进程彻底卡死时，`origin_session(action="restart_host")` 只关闭服务自己的 Python 宿主进程（先尝试优雅 `__shutdown__`，再只杀 Python 进程，绝不杀 `Origin64.exe`），并在下次调用时拉起新宿主。对于变成无响应的自有隐藏 Origin，清理逻辑只在确认没有模态保存对话框时才发送 WM_CLOSE，且绝不点击保存/是/否；一旦弹出对话框或关闭超时，会把窗口显示给用户，绝不丢弃未保存工作。附加或可见的 Origin 绝不会被这套清理逻辑关闭。
- 对话框看门狗：父进程只处理有 bridge 请求执行期间（包括超时后子进程仍在跑的命令期间）目标 Origin PID 自己的 `#32770` 模态对话框；只在恰好一个安全按钮（确定、取消或稍后）时点按，绝不点保存、是、否、新建，也绝不发送 WM_CLOSE。
- 用户 Origin 保护：服务器不会关闭或终止不是由它创建的已有 Origin 实例。默认 detach 和退出只释放 COM 连接；默认隐式模式下由服务自建且窗口仍处于隐藏状态的 Origin 会在退出或 detach 时关闭（若窗口已被外部双击打开显示出来，则保留窗口），避免残留不可见进程。
- 未保存修改保护：当 Origin 有未保存修改时，`origin_project` 默认拒绝打开或新建工程，除非提供 `save_path` 或 `discard_unsaved=True`。
- LabTalk 失败语义：`origin_labtalk` 在 LabTalk 返回失败时抛出工具错误。由于脚本中排在前面的语句可能已经执行，错误提示会建议用 `origin_inspect` 或 `origin_list_windows` 核对现场状态。单独某个 `return_vars` 变量取回失败不会让整次调用失败，而是记入返回的 `warnings` 列表。
- 本地安全与 streamable HTTP：`origin_labtalk` 可以执行任意 LabTalk 脚本。HTTP 传输是有状态的（MCP 会话状态保存在服务端），没有身份认证，所有连接的 HTTP 客户端共享同一个 `OriginBridge` 和同一个 Origin 会话，调用通过 bridge 的 FIFO 锁串行执行。回环地址 HTTP 保留针对回环域名的 DNS 重绑定保护，默认请求体上限 32 MiB。未传 `--allow-remote` 时拒绝绑定非回环地址；`--allow-remote` 同时会关闭 DNS 重绑定保护，因此只能在可信的隔离网络中使用。
