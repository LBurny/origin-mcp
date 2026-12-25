# origin-mcp — OriginPro 交互式科研绘图 MCP 服务

`origin-mcp` 是一个运行在 Windows 本地的 MCP（Model Context Protocol）服务器，基于 **OriginLab 官方 `originpro` Python 包** 与 COM 接口驱动本机 **OriginPro**。

它的核心目标与 matplotlib 有本质区别：**所有图形、工作表、拟合曲线都是原生 Origin 对象，画完之后直接留在你的 Origin 窗口里，你可以随时在 Origin GUI 里手动拖拽、双击修改样式、缩放坐标轴；AI 也可以继续读取图结构并帮你迭代微调。** 同时每次绘图/修改默认会返回一张 PNG 预览图给 AI，让 AI “看得见”当前图形效果，形成“AI 画初稿 → 你手动微调 / AI 改 → 共同精修 → 导出与保存 `.opju`”的闭环。

---

## ✨ 核心特性

- **57 种已验证的科研绘图配方**（外加本机全部 `.otp/.otpu` 模板直接绘制能力），覆盖：
  - 折线/散点/点线/样条/阶梯/面积/棒棒糖/垂线图
  - 柱状/水平条形/分组/堆积/百分比堆积/堆积面积/浮动区间条
  - 箱线（含分组索引箱线）/箱线散点/小提琴（含半小提琴、四分位、带箱/带数据点）/直方图（含多系列与概率直方图）
  - Y、X、XY 双向误差棒、分组均值误差统计柱图、气泡图、彩色气泡图、色标映射散点图
  - 边际分布散点图（主图+边缘直方图）、六边形分箱密度图（hexbin）、二维密度热图
  - 饼图、环形图、极坐标折线/散点、雷达图、风玫瑰图
  - 矩阵热图、填充等高线、带标注等高线、XYZ 三角剖分等高线、3D 色图曲面、3D 网格曲面、3D 线框、3D 散点、3D 柱状、3D 瀑布、3D 带状图
  - 三元相图（Ternary）、二维偏移堆叠叠谱图（Offset Stack，适合 XRD / Raman / IR 光谱）
- **多面板与图层布局**：多图合并为 N×M 多面板（默认保留原图不销毁）、双 Y 图、顶部 X 轴、内嵌插图（inset）、图层坐标轴联动（`link_axes`）、按网格重排图层（`arrange`）。
- **标注**：文字标签（支持希腊字母、上下标、粗体、旋转）、线段、箭头、水平/垂直参考线、按名称删除标签。
- **出版级样式预设与精细控制**：内置 `origin_default`、`clean`、`nature`、`acs` 四套样式预设，外加坐标轴（线性/对数/概率等、范围、步长、刻度方向、网格、边框、字体字号、页边距）、曲线（颜色、线宽、线型、连接方式、符号形状/大小/填充、透明度、色标）、图例（边框、字号、位置）细调。
- **拟合与平滑（写回活数据）**：
  - 线性拟合（可固定斜率/截距）、多项式拟合（返回精确升幂系数）、Origin 内置全部 FDF 非线性模型拟合（`Gauss`、`Lorentz`、`Voigt`、`ExpDec1`、`Boltzmann` 等，`model='list'` 检索模型名）。
  - 平滑滤波：Savitzky-Golay、相邻平均、百分位滤波、FFT 低通、Lowess、Loess、二项式平滑；**默认不覆盖原始列**（`in_place=False`），平滑结果作为新列写入工作表。
  - 拟合/平滑曲线写进专门的工作表，图中引用的是**活数据链接**，用户在 Origin 里改数据曲线会跟着变。
- **四种数据来源全部支持**：
  1. 本地文件：`.csv`、`.tsv`、`.txt`、`.dat`、`.asc`、`.xlsx`、`.xlsm`、`.xls`（自动走 Origin 原生数据连接器）、`.npy`、`.npz`。
  2. 对话中直接给出的列数组（`columns`）或粘贴的 CSV/TSV 文本（`table_text`）。
  3. Origin 中已打开的工程、工作表、图窗口（默认 `attach` 模式直接附加到正在运行的 Origin）。
  4. 脚本导出的中间数据文件（任何写到磁盘的数据文件路径）。
- **导出与工程管理**：导出 `PNG`、`JPG`、`TIF`、`BMP`、`GIF`、`PDF`、`EPS`、`SVG`、`EMF`、`PSD`（支持像素宽度或 DPI，自动避免覆盖可改名/跳过）；保存/打开/另存 `.opju` 工程，且对**未保存修改有强制保护**（不会悄悄覆盖你的工程）。
- **万能 LabTalk 兜底**：遇到尚未封装成专用工具的 Origin 功能，可通过 `origin_labtalk` 直接执行 LabTalk 脚本或 X-Function 命令，并取回变量值。
- **两种 MCP 传输方式（通用标准接口，任何兼容 MCP 的客户端都能接）**：
  - `stdio`（默认）：每个客户端启动自己的 MCP 进程，默认 `attach` 模式下可附加到已打开的 Origin。
  - `streamable-http`（可选，默认 `http://127.0.0.1:8765/mcp`）：常驻一个服务进程，多个客户端连同一个地址即可**共享同一个 Origin 会话**。

---

## 🏗️ 架构设计与安全性

```
MCP 客户端 (Claude Code / ZCode / Cursor / VS Code / Cherry Studio / 自定义脚本)
      │  标准 MCP (stdio 或 streamable-http)
      ▼
origin-mcp 父进程 (MCP Server + 18 工具 + 2 资源)
      │  长度前缀 JSON 帧 (stdin/stdout 管道)
      ▼
隔离 COM 宿主进程 (python -m origin_mcp.host_worker，单线程串行调用 originpro/OriginExt)
      │  COM / LabTalk
      ▼
OriginPro GUI 进程 (原生工作簿、矩阵簿、图窗口、拟合曲线全部在这里实时生成、可交互编辑)
```

为什么要把 COM 调用放进独立子进程？
- OriginPro 的 COM/SWIG 接口在调用期间会持有 GIL，如果遇到弹窗阻塞，进程内看门狗也会跟着卡死。
- 把 COM 放进独立子进程后，**父进程里的 `DialogWatchdog` 始终保持响应**：只在有请求正在执行（`inflight > 0`）时，对当前精确匹配的 `Origin64.exe` 进程模态对话框（`#32770`）做安全解除阻塞。看门狗的安全策略非常保守：
  - **只点击一次一个安全按钮**（优先级：`取消` / `IDCANCEL` → `否` / `不保存` → `稍后提醒我` → `关闭`）；
  - **绝不发回车键触发默认按钮**，**绝不对多个按钮轮流点击**，**绝不点击复选框/单选框**；
  - 只有纯单按钮提示框（如只有一个 `确定` 按钮的信息框）才点击该 `确定`；
  - 多按钮弹窗若找不到上述安全选项，只发送 `WM_CLOSE`（等效取消关闭），**绝不自动点“创建/保存/是”**。
  - 每次看门狗处理过的弹窗文本和具体采取的安全动作都会通过结果里的 `origin_dialogs` 字段如实告知调用方。
- **精确 PID 定位**：服务通过 Origin 官方内嵌 Python 机制（在目标 Origin 进程内部执行 `os.getpid()`）获取当前 COM 连接所对应 Origin 进程的精确 PID，因此即使电脑上同时开着多个 Origin 进程，状态报告和弹窗看门狗监控的 PID 也 100% 准确，不会张冠李戴。（首次连接时会在 Origin 的 User Files 目录写入一个仅含 `get_origin_pid()` 只读小函数的 `origin_mcp_pid_helper.py`，可随时删除，删除后下次连接会自动重建。）
- 会话生命周期严格遵循**不破坏用户数据**原则：
  - 默认 `attach` 模式：优先附加到已打开的 Origin；没有打开的 Origin 时才新启动一个。
  - `origin_session(action='detach')` 或 MCP 服务正常退出时：默认只做 `po.Exit(True)`（释放 COM 连接，**绝不关闭你已有的 Origin**）。你在 Origin 里的图和工程保持原样！
  - 静默/隐藏模式（`--hidden` / `ORIGIN_MCP_VISIBLE=0`）下，由本服务以 `mode='new'` 创建且**仍保持隐藏**的自有实例会在 `detach` 或服务退出时自动关闭，避免留下不可见的孤儿进程（关闭前若需保留工程请先 `origin_project(action='save', ...)`）；用户已有的 Origin 绝不受影响。
  - 除上述隐藏自有实例外，任何 Origin 只有在是由本服务以 `mode='new'` 创建（`owned=True`）且内部管理接口显式传 `confirm=True` 时才会被关闭；普通 MCP 工具接口**不暴露关闭用户 Origin 的能力**。
  - `origin_project` 执行 `new` / `open` 前会检查 `IsModified`：若有未保存修改默认报错拦截，除非你提供了 `save_path`（先自动保存当前修改）或显式传 `discard_unsaved=True`。

---

## 🚀 快速开始

### 1. 环境要求

- **Windows 10/11（64 位）**，已安装 **OriginPro**（本机验证版本为 **OriginPro 2027**，一般 OriginPro 2021 及以上 64 位版本均支持 COM 自动化与内嵌 Python）。
- **`uv`**（从 <https://astral.sh/uv> 安装，并确保 `uv` 在系统 `PATH` 中）。
- Python **3.12（64 位）**，由 `uv` 自动管理项目虚拟环境（`.venv`）。64 位 Origin 需要 64 位 Python 才能通过 COM 自动化通信。

### 2. 安装与同步依赖

在仓库目录（下文以 `C:\path\to\origin-mcp` 为例，请替换为你自己的克隆路径）下执行：

```bash
cd /c/path/to/origin-mcp
uv sync
# 确保项目本身以可编辑模式装入 .venv（生成 .venv/Scripts/origin-mcp.exe）：
uv pip install -e .
```

也可以完全通过 `uv run` 启动（无需直接引用 `.exe`）：
`uv run --directory C:\path\to\origin-mcp --no-sync origin-mcp --transport stdio`

### 3. 手动运行（测试用）

```bash
# 默认 stdio 模式（给 MCP 客户端用）
.venv/Scripts/origin-mcp.exe

# 作为长驻 HTTP 服务（多个客户端共享同一个 Origin）
.venv/Scripts/origin-mcp.exe --transport streamable-http --host 127.0.0.1 --port 8765

# 静默/后台绘图：首次需要 Origin 时自动新建隐藏的独立实例，不弹出窗口
.venv/Scripts/origin-mcp.exe --hidden
```

服务启动本身**不会立即启动 Origin**；只有当你真正调用需要 Origin 的工具时才会按需自动连接/启动 Origin（惰性连接）。像 `origin_plot(plot_type='list')`、`origin_search_templates` 这类纯本地查询完全不会启动 Origin。

---

## 🔌 客户端配置（各客户端通用）

`examples/` 下提供了多种客户端的现成配置片段；把其中的 `C:\path\to\origin-mcp` 替换为你的实际克隆路径后，直接复制或合并到你的配置文件即可。项目根目录的 `.mcp.json` 属于本机私有配置，已加入 `.gitignore`，可按需自行创建。

> **静默/后台绘图模式**：在启动参数中加 `--hidden`，或在客户端环境变量中设置 `ORIGIN_MCP_VISIBLE=0`。此时首次自动连接会新建一个**隐藏的独立 Origin 实例**（强制 `mode=new`，即使配置了 `--mode attach` / `ORIGIN_MCP_MODE=attach` 也不会附加或隐藏你已打开的 Origin），所有绘图/拟合/导出工具照常工作并返回 PNG 预览；需要查看图形时调用 `origin_session(action="show")` 即可显示，调用 `origin_session(action="connect", visible=True)` 可显式覆盖为可见窗口。服务退出时（或仍处于隐藏状态时调用 `origin_session(action="detach")`）会自动关闭这个由服务自己新建的隐藏实例，不会留下不可见的孤儿进程；如果已用 `show` 显示过窗口，则退出时只断开连接、保留窗口；如需保留工程请先 `origin_project(action="save", ...)`。例如：
> ```json
> {
>   "mcpServers": {
>     "origin-mcp": {
>       "command": "C:\\path\\to\\origin-mcp\\.venv\\Scripts\\origin-mcp.exe",
>       "args": ["--transport", "stdio", "--hidden"],
>       "env": { "ORIGIN_MCP_MODE": "new", "ORIGIN_MCP_VISIBLE": "0" }
>     }
>   }
> }
> ```

### 方式 A：stdio 模式（推荐个人单客户端使用）

#### 1) Claude Code / ZCode / 支持标准 `.mcp.json` 的工具

```json
{
  "mcpServers": {
    "origin-mcp": {
      "type": "stdio",
      "command": "C:\\path\\to\\origin-mcp\\.venv\\Scripts\\origin-mcp.exe",
      "args": ["--transport", "stdio", "--mode", "attach"]
    }
  }
}
```

如果用 Claude Code CLI 注册到用户级（对所有项目生效）：

```bash
claude mcp add --scope user origin-mcp -- "C:\\path\\to\\origin-mcp\\.venv\\Scripts\\origin-mcp.exe" --transport stdio --mode attach
```

#### 2) Claude Desktop

编辑 `%APPDATA%\Claude\claude_desktop_config.json`（完整示例见 `examples/claude_desktop_config.json`）：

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

保存后重启 Claude Desktop。

#### 3) Cursor

编辑 `~/.cursor/mcp.json` 或项目 `.cursor/mcp.json`（示例见 `examples/cursor_mcp_uv.json`）：

```json
{
  "mcpServers": {
    "origin-mcp": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\path\\to\\origin-mcp", "--no-sync", "origin-mcp", "--transport", "stdio"],
      "env": { "ORIGIN_MCP_MODE": "attach" }
    }
  }
}
```

#### 4) VS Code（GitHub Copilot MCP）

编辑 `.vscode/mcp.json`（注意 VS Code 顶层键名是 **`servers`**，示例见 `examples/vscode_mcp.json`）：

```json
{
  "servers": {
    "origin-mcp": {
      "type": "stdio",
      "command": "C:\\path\\to\\origin-mcp\\.venv\\Scripts\\origin-mcp.exe",
      "args": ["--transport", "stdio"]
    }
  }
}
```

#### 5) Cherry Studio / Cline / Continue 等任意 MCP 客户端

只要客户端支持 `mcpServers` 格式的 stdio 配置，填写：
- `command`: `C:\path\to\origin-mcp\.venv\Scripts\origin-mcp.exe`
- `args`: `["--transport", "stdio", "--mode", "attach"]`
- 环境变量（可选）：`ORIGIN_MCP_MODE=attach`

### 方式 B：streamable-http 模式（推荐多客户端共享同一个 Origin）

先在终端启动常驻服务（保持窗口开着）：

```bash
C:\path\to\origin-mcp\.venv\Scripts\origin-mcp.exe --transport streamable-http --host 127.0.0.1 --port 8765
```

然后在客户端配置 URL（示例见 `examples/streamable_http_client.json`）：

```json
{
  "mcpServers": {
    "origin-mcp": {
      "type": "streamable-http",
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

部分客户端要求 `"type": "http"` 或不写 `"type"` 直接写 `"url"`，按该客户端的 HTTP MCP 配置规则写 `http://127.0.0.1:8765/mcp` 即可。

> **安全提醒**：`origin_labtalk` 能执行任意 LabTalk 脚本，因此 HTTP 模式默认只绑定本机回环地址 `127.0.0.1`。如果尝试绑定非回环 IP（如 `0.0.0.0`），服务会拒绝启动，除非你显式加 `--allow-remote`（仅限可信隔离网络使用，切勿暴露到公网）。

---

## 🛠️ 18 个 MCP 工具一览

所有工具都返回 JSON 文本 + `structuredContent` 结构化结果；有预览或导出 PNG 时还会附带 `image` 类型的图片内容块，模型可直接“看图”。

| 分组 | 工具名 | 只读提示 | 作用与关键参数 |
|---|---|---|---|
| 会话与检查 | `origin_session` | 否 | 连接/状态/显示/隐藏/断开。`action`: `status`（默认）/`connect`/`show`/`hide`/`detach`；`mode`: `attach` 或 `new`（`None` 使用服务启动配置，`--hidden` 时默认 `new`）；`visible`。**不会关闭用户 Origin。** |
| 会话与检查 | `origin_project` | 否（destructive） | `action`: `status`/`new`/`open`/`save`/`save_as`；`file`（或 `path`）；`save_path`；`discard_unsaved=False`（未保存保护开关）。 |
| 会话与检查 | `origin_list_windows` | ✅ 是 | 列出 `kind`（`all`/`graph`/`workbook`/`matrix`）窗口名、长名、图层/工作表数，支持 `limit`/`offset` 分页。 |
| 会话与检查 | `origin_inspect` | ✅ 是 | 查看 `target`（`graph`/`worksheet`/`matrix`）详情；`name`（默认激活对象）；对图传 `preview=True` 返回预览 PNG；对表传 `sample_rows` 返回样例行。 |
| 会话与检查 | `origin_search_templates` | ✅ 是 | 纯本地搜索本机 `.otp/.otpu` 模板名（`query`、`category`、`limit`、`offset`、`include_internal`）。**绝不启动 Origin。** |
| 数据 | `origin_import_file` | 否 | 导入本地文件（`file_path`），支持 `sheet`（Excel 表名或序号）、`delimiter`、`skip_rows`、`header_row`、`encoding`、`designations`、`long_names`、`units`、`book_name`、`native`（原生连接器导入，`.xls` 自动走此项）。 |
| 数据 | `origin_write_data` | 否（destructive） | 写对话内数据：`columns`（列表或字典）或 `table_text` 二选一；`mode`: `new`（默认）/`new_sheet`/`replace_sheet`/`append_columns`/`append_rows`；可指定 `book`、`sheet`/`sheet_ref`、`designations`、`long_names`、`units`。 |
| 数据 | `origin_write_matrix` | 否 | 写二维数组 `data` 到矩阵簿，设置 `x_range=[xmin,xmax]`、`y_range=[ymin,ymax]`、`name`。返回 `matrix_ref`。 |
| 数据 | `origin_sheet_ops` | 否（destructive） | 工作表操作：`action` 为 `read`（读数据，支持分页）、`configure_columns`、`set_formula`、`set_designation`、`set_labels`、`delete_columns`、`add_sheet`、`sort`、`clear`、`activate`。 |
| 绘图 | `origin_plot` | 否 | 主绘图入口。`plot_type='list'` 本地列出全部 57 种图型（不启动 Origin）；其它见下方配方表。只传 `template` 或 `plot_type='custom'` 可用任意 Origin 模板；`target_graph` 叠加到已有图；`style_preset` 可选预设；`extra_options` 传图型专属选项。返回 `graph_name` 与预览 PNG。 |
| 绘图 | `origin_add_plot` | 否 | 往已有 `graph_name` 的指定 `layer` 加曲线（`x`、`y`、`curve_type`）；或传 `new_layer_type='right_y'`/`'inset'` 自动新建双 Y / 内嵌图层并把曲线画进去。 |
| 绘图 | `origin_graph_layout` | 否 | `action`：`merge`（`graphs`、`rows`、`cols`、`keep_source=True`、`panel_labels`）、`arrange`、`double_y`、`inset`、`add_layer`、`link_axes`。 |
| 绘图 | `origin_annotate` | 否 | 添加标注：`type` 为 `text`/`line`/`arrow`/`hline`/`vline`/`remove_label`，或批量传 `annotations=[...]`。坐标默认数据坐标（`attach=0`），`attach=2` 为页面百分比坐标。 |
| 样式 | `origin_format` | 否（幂等） | 应用样式：`preset`（`origin_default`/`clean`/`nature`/`acs`），`axes` / `plots` / `legend` 字典，或直接顶层便捷参数（如 `x_title`、`y_scale='log10'`、`x_limits=[0,10]`、`line_width=1.5`）。`layer` 默认 `'all'`。 |
| 分析 | `origin_fit` | 否 | `method`：`linear` / `polynomial`（`order`）/ `nonlinear`（`model='Gauss'` 等，`initial_params`、`fix`、`bounds`）。传 `model='list'` + `query` 检索内置 FDF 模型。`y` 可传多列批量拟合。`keep_curve=True` 保留活曲线工作表，`target_graph`/`graph_name` 可叠加到已有图。 |
| 分析 | `origin_smooth` | 否（destructive） | 平滑：`method`（`sg`/`aav`/`pf`/`fft`/`lw`/`le`/`bm` 及别名），`npts`、`polyorder`、`cutoff`、`span`。**默认 `in_place=False` 不改动原列**（在原表右侧新增结果列）；`plot=True` 画对比图。 |
| 输出与兜底 | `origin_export` | 否（幂等） | 导出图：`format`（`png`/`jpg`/`tif`/`bmp`/`gif`/`pdf`/`eps`/`svg`/`emf`/`psd`），`graph_name` 或 `graph_names`（列表或 `'all'`），`file`（精确单文件路径）或 `output_dir`/`path`（目录），`width`（px）或 `dpi`，`overwrite`（`replace`/`rename`/`skip`）。PNG 导出后自动附带图片预览。 |
| 输出与兜底 | `origin_labtalk` | 否（destructive） | 万能兜底：执行任意 LabTalk / X-Function 脚本（`script`），通过 `return_vars`（如 `['layer.x.from', 'page.name$']`）取回变量值。 |

### MCP 资源（Resources）

| URI | MIME | 内容 |
|---|---|---|
| `origin://cheatsheet` | `text/markdown` | 标准工作流、列引用规则、各图型角色参数速查、Origin 富文本转义表与调用示例 |
| `origin://recipes` | `application/json` | 57 种内置配方的结构化目录（key、中文名、别名、类别、数据角色要求、`supports_multi_y`、备注） |

---

## 📊 57 种内置绘图配方目录

> 使用方法：`origin_plot(plot_type="<key>", sheet_ref="[Book1]1", ...)`。
> `requires` 列标明该图型需要提供的列角色参数（如 `y`、`yerr`、`size`、`group`、`low`/`high` 等）。标注“可选/默认”的角色通常有自动推断默认值。

| 图型 key (`plot_type`) | 中文名称 | 类别 (`category`) | 必需角色 (`requires`) | 多 Y 支持 | 备注 |
|---|---|---|---|---|---|
| `line` | 折线图 | `basic` | `y` | 是 | — |
| `scatter` | 散点图 | `basic` | `y` | 是 | — |
| `line_symbol` | 点线图（线+符号） | `basic` | `y` | 是 | — |
| `spline` | 样条平滑曲线 | `basic` | `y` | 是 | — |
| `step_horz` | 水平阶梯图 | `basic` | `y` | 是 | 先水平后垂直阶梯；垂直优先用 step_vert |
| `step_vert` | 垂直阶梯图 | `basic` | `y` | 是 | — |
| `area` | 面积图 | `basic` | `y` | 是 | — |
| `drop_line` | 垂线散点图（点到X轴垂线） | `basic` | `y` | 是 | — |
| `lollipop` | 棒棒糖图 | `basic` | `y` | 是 | — |
| `column` | 柱状图 | `bar_column` | `y` | 是 | — |
| `grouped_column` | 分组并排柱状图 | `bar_column` | `y` | 是 | — |
| `bar` | 水平条形图 | `bar_column` | `y` | 是 | — |
| `stacked_column` | 堆积柱状图 | `bar_column` | `y` | 是 | — |
| `stacked_bar` | 堆积条形图 | `bar_column` | `y` | 是 | — |
| `percent_stacked_column` | 百分比堆积柱状图 | `bar_column` | `y` | 是 | — |
| `percent_stacked_bar` | 百分比堆积条形图 | `bar_column` | `y` | 是 | — |
| `stacked_area` | 堆积面积图 | `bar_column` | `y` | 是 | — |
| `floating_bar` | 浮动区间条形图 | `bar_column` | `x`, `low`, `high` | 否（单列） | 需要 low/high 两列上下界（或 y 给两列） |
| `box` | 箱线图 | `statistical` | `y` | 是 | 不给 group 时每个 Y 列一个箱体；给 group 分组列时画索引箱线图 |
| `box_scatter` | 箱线+散点叠加图 | `statistical` | `y` | 是 | — |
| `violin` | 小提琴图 | `statistical` | `y` | 是 | — |
| `violin_box` | 小提琴+箱线图 | `statistical` | `y` | 是 | — |
| `violin_data` | 小提琴+数据点图 | `statistical` | `y` | 是 | — |
| `half_violin` | 半小提琴+抖动散点图 | `statistical` | `y` | 是 | — |
| `violin_quartile` | 四分位小提琴图 | `statistical` | `y` | 是 | — |
| `histogram` | 直方图 | `statistical` | `y` | 是 | — |
| `histogram_multi` | 多系列对比直方图 | `statistical` | `y` | 是 | — |
| `histogram_prob` | 概率百分比直方图 | `statistical` | `y` | 是 | — |
| `errorbar_y` | Y 误差棒图 | `statistical` | `y`, `yerr` | 是 | 默认散点+Y误差棒；base 参数可指定 line/linesymb |
| `errorbar_x` | X 误差棒图 | `statistical` | `x`, `y`, `xerr` | 否（单列） | — |
| `errorbar_xy` | XY 双向误差棒图 | `statistical` | `x`, `y`, `xerr`, `yerr` | 否（单列） | — |
| `grouped_summary_bar` | 分组均值/统计柱状图（带误差） | `statistical` | `y`, `group` | 是 | 按 group 分组统计 mean/SE/SD 等并画带误差棒的柱/条图 |
| `bubble` | 气泡图（第三列控制大小） | `statistical` | `x`, `y`, `size` | 否（单列） | — |
| `color_mapped_scatter` | 色标映射散点图 | `statistical` | `x`, `y`, `color` | 否（单列） | — |
| `bubble_color` | 彩色气泡图（同列控大小与颜色） | `statistical` | `x`, `y`, `size` | 否（单列） | — |
| `marginal` | 边际分布散点图（主图+边缘直方图） | `statistical` | `x`, `y` | 否（单列） | — |
| `hexbin` | 六边形分箱密度图 | `density` | `x`, `y` | 否（单列） | 可选参数 shape='hex'，stats='count' |
| `density_heatmap` | 二维密度热图 | `density` | `x`, `y` | 否（单列） | XY 点密度统计热图（非矩阵热图） |
| `pie` | 饼图 | `polar_special` | `x`, `y` | 否（单列） | — |
| `doughnut` | 环形图（甜甜圈图） | `polar_special` | `x`, `y` | 否（单列） | — |
| `polar_line` | 极坐标折线图 | `polar_special` | `theta`, `r` | 否（单列） | theta 为角度列（度），r 为半径列 |
| `polar_scatter` | 极坐标散点图 | `polar_special` | `theta`, `r` | 否（单列） | — |
| `radar` | 雷达图 | `polar_special` | `x`, `y` | 是 | x 给分类标签列，y 给一到多个数值系列列 |
| `windrose` | 风玫瑰图（风向风速分箱） | `polar_special` | `direction`, `speed` | 否（单列） | — |
| `heatmap` | 矩阵热图 | `contour_heatmap` | —（矩阵/默认列） | 否（单列） | — |
| `contour` | 填充等高线图 | `contour_heatmap` | —（矩阵/默认列） | 否（单列） | — |
| `contour_lines` | 等高线线图（带数值标注） | `contour_heatmap` | —（矩阵/默认列） | 否（单列） | — |
| `tricontour` | XYZ 等高线图（散点/三角剖分） | `contour_heatmap` | `z` | 否（单列） | — |
| `surface_3d` | 3D 色图曲面图 | `three_d` | —（矩阵/默认列） | 否（单列） | — |
| `mesh_3d` | 3D 网格曲面图 | `three_d` | —（矩阵/默认列） | 否（单列） | — |
| `wireframe_3d` | 3D 线框曲面图 | `three_d` | —（矩阵/默认列） | 否（单列） | — |
| `scatter_3d` | 3D 散点图 | `three_d` | `z` | 否（单列） | — |
| `bar_3d` | 3D 柱状图 | `three_d` | `z` | 否（单列） | — |
| `waterfall_3d` | 3D 瀑布图 | `three_d` | `y` | 是 | — |
| `ribbon_3d` | 3D 带状图 | `three_d` | `y` | 是 | — |
| `ternary` | 三元相图（三元散点） | `ternary` | `x`, `y`, `z` | 否（单列） | — |
| `offset_stack` | 二维偏移堆叠谱线（叠谱图） | `basic` | `y` | 是 | XRD/Raman/IR 等多条光谱共用一套坐标轴纵向错开 |

---

## 🧭 使用指南与参数约定

### 列引用规则（简单且不易出错）

- 整数 `1` 表示第 1 列（A 列），`2` 表示 B 列，**从 1 开始计数**。
- 字符串 `"A"`、`"B"` 表示列短名（列字母）；也可以传列的 Long Name（长名，例如 `"Voltage"`）。
- 特殊值 `"#"` 仅用于 `x`：表示**直接用行号作为 X**（适合只有一列 Y 数值的情况）。
- `y` 支持单列（`"B"` 或 `2`）或多列列表（`["B", "C", "D"]` 或 `[2, 3, 4]`）。
- 省略 `x` 时自动选表中 designation 为 `X` 的列（若没有则使用行号 `#`）；省略 `y` 时自动选所有 designation 为 `Y` 的列。
- **工作表引用**：最推荐直接传工具返回的 `sheet_ref`（形如 `"[Book1]1"`，无歧义）。也可以传 `sheet="Book1"`（取该工作簿当前表），或 `book="Book1", sheet=2`。都不传时默认当前活动工作表。
- **列角色 designation**：`X`、`Y`、`Z`、`YErr`（Y 误差棒）、`XErr`（X 误差棒）、`Label`、`Group`（分组列）、`None`。可用 `origin_sheet_ops(action="configure_columns", columns=[...])` 或 `origin_import_file(..., designations=[...])` 设置。

### 颜色参数说明

- 色标映射列引用（用于 `color_mapped_scatter`）：传 `color_col`（或 `color`），指向一列数值。
- 线条/符号颜色设置（用于美化）：在 `origin_format` 中传 `color="#D62728"`（支持 `#RRGGBB`、`#RGB` 十六进制、常见英文颜色名如 `"red"`、或颜色列表），在 `origin_plot` 里对应顶层参数 `line_color`。

### Origin 富文本转义（让轴标题和标注更专业）

| 效果 | 语法 | 示例 |
|---|---|---|
| 希腊字母 | `\g(字母)` | `\g(a)` = α，`\g(b)` = β，`\g(D)` = Δ，`\g(m)` = μ，`\g(w)` = ω |
| 上标 | `\+(内容)` | `cm\+(-1)` = cm⁻¹，`x\+(2)` = x² |
| 下标 | `\-(内容)` | `E\-(f)` = E_f，`C\-(60)` = C₆₀ |
| 粗体 | `\b(内容)` | `\b(Spectrum)` |
| 斜体 | `\i(内容)` | `\i(n)` |
| 指定字体 | `\f:Arial(内容)` | `\f:Times New Roman(123)` |
| 组合 | 可叠加嵌套 | `\g(a)\+(2)`、`\b(Wavenumber (cm\+(-1)))` |

---

## 💡 典型工作流示例

下面是你可以直接对 AI 说的自然语言指令（以及 AI 背后会调用的关键工具）：

### 场景 1：本地 CSV → 误差棒图 → 高斯拟合 → 出版导出

> “帮我把 `D:/data/peak.csv` 导进 Origin，第 1 列是波数 X，第 2 列是强度 Y，第 3 列是标准差，画带误差棒的散点图，横轴标题用 Wavenumber (cm-1)，然后对这个峰做 Gauss 拟合把拟合曲线叠上去，最后导出 600 dpi 的 PNG 和矢量 PDF 到 `D:/output/`，并保存工程为 `peak_analysis.opju`。”

AI 的典型调用链：
1. `origin_import_file(file_path="D:/data/peak.csv")` → 得到 `sheet_ref` 和列信息。
2. `origin_plot(plot_type="errorbar_y", sheet_ref=..., x="A", y="B", y_err="C", x_title="Wavenumber (cm\\+(-1))")`。
3. `origin_fit(method="nonlinear", model="Gauss", sheet_ref=..., x="A", y="B", graph_name="Graph1")`（把拟合曲线叠加到 `Graph1`；也可让 `origin_fit` 自动新建对比图）。
4. `origin_format(graph_name="Graph1", preset="nature")`。
5. `origin_export(graph_name="Graph1", format="png", dpi=600, output_dir="D:/output")` 和 `format="pdf"`。
6. `origin_project(action="save_as", file="D:/output/peak_analysis.opju")`。

### 场景 2：对话给数据 → 多面板组合图（2×2）

> “我这有 4 组实验数据（X 和 4 个 Y），先画 4 个单独的折线图，然后拼成 2 行 2 列的多面板图，标上 a b c d 子图标签，统一用 clean 风格，保留原来 4 张单图。”

- `origin_write_data(columns={...})` 写入数据。
- 4 次 `origin_plot(plot_type="line", x=..., y=...)` 生成 4 个独立图窗口。
- `origin_graph_layout(action="merge", graphs=[...], rows=2, cols=2, panel_labels="a", keep_source=True)`。
- `origin_format(graph_name=<合并图名>, preset="clean")`。

### 场景 3：多波长光谱纵向偏移堆叠 + 标注

> “画一个 offset_stack 叠谱图，把 3 条光谱叠在一起，在主峰位置加一条红色竖直虚线和文字 Peak。”

- `origin_plot(plot_type="offset_stack", sheet_ref=..., x="A", y=["B","C","D"])`。
- `origin_inspect(target="graph", name=..., preview=True)` 看坐标范围。
- `origin_annotate(graph_name=..., type="vline", value=主峰X)` + `type="text"`。

### 场景 4：你先在 Origin 手动打开了旧工程

- 直接告诉 AI：“用我现在 Origin 里打开的 `Book2` 画个小提琴图”。
- AI 调用 `origin_list_windows(kind="workbook")` → `origin_inspect(target="worksheet", name="Book2")` 确认列 → `origin_plot(plot_type="violin", sheet_ref="[Book2]1", ...)`。
- 因为默认是 `attach` 模式，图会直接出现在**你当前打开的 Origin 界面**里，你马上就能拖动图例、缩放坐标轴。

---

## ⚙️ 命令行参数与环境变量

### CLI 参数（`origin-mcp --help`）

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--transport` | `stdio` | `stdio` 或 `streamable-http` |
| `--host` | `127.0.0.1` | HTTP 监听地址（非回环需加 `--allow-remote`） |
| `--port` | `8765` | HTTP 监听端口 |
| `--path` | `/mcp` | HTTP MCP 端点路径（完整 URL 为 `http://127.0.0.1:8765/mcp`） |
| `--mode` | `attach`（`--hidden` 时 `new`） | 默认连接模式：`attach`（优先附加已有 Origin）或 `new`（新建独立实例） |
| `--hidden` | 关闭 | 静默/后台绘图模式：强制 `visible=False` 且 `mode=new`（新建隐藏的独立 Origin 实例，覆盖 `--mode`/`ORIGIN_MCP_MODE`）。等价于环境变量 `ORIGIN_MCP_VISIBLE=0` |
| `--log-level` | `INFO` | 日志级别（日志全部输出到 stderr，绝不污染 stdio 协议通道） |

### 环境变量

| 变量名 | 作用 |
|---|---|
| `ORIGIN_MCP_MODE` | 等价于 `--mode`（`attach` 或 `new`），在子进程创建会话时生效 |
| `ORIGIN_MCP_VISIBLE` | 设为 `0`/`false`/`no`/`off` 时开启静默模式（强制 `visible=False` 且 `mode=new`）；默认 `1` |
| `ORIGIN_MCP_PREVIEW_DIR` | 自定义临时预览 PNG 的保存目录（默认系统临时目录下 `origin_mcp_previews/`，超过 24 小时的预览会自动清理） |
| `ORIGIN_MCP_RUN_INTEGRATION` | 设为 `1` 时允许运行真实 Origin 集成测试（默认跳过，保护日常开发环境） |

---

## ✅ 测试与验证

### 1. 单元测试与协议测试（不启动 Origin，随时可跑）

```bash
cd /c/path/to/origin-mcp
uv run pytest -q
```

包含：
- 解析器、桥接协议、模板扫描、配方注册表、样式合并、拟合结果解析等纯单元测试。
- `FakeBridge` 验证全部 18 个工具的 schema、参数映射、`ToolAnnotations`、图片内容块、异常转 `ToolError`。
- 看门狗安全按钮选择策略单元测试（确保永不误点“创建/是/确定”多按钮项）。
- **真实 stdio 子进程** 与 **streamable-http 子进程** 协议测试（`Client` 连接测试），验证线上工具列表、`readOnlyHint`/`destructiveHint`、中文错误消息 UTF-8 编码、`is_error=True` 语义、MCP 资源读取，并断言 `Origin64.exe` 进程数不发生变化。

### 2. 真实 Origin 集成测试（会启动专用 Origin，结束后自动清理并校验零孤儿进程）

```bash
ORIGIN_MCP_RUN_INTEGRATION=1 uv run pytest tests/test_integration_origin.py tests/test_integration_flow_e.py -m integration -o addopts="" -v
```

覆盖内容：
- 57 个内置配方逐个生成原生图并保存预览图到 `build/integration_report/pngs/`（供逐张人工目检），外加 XYZ 曲面、自定义模板、分组箱线额外用例。
- 双 Y、inset、多图 merge（`keep_source=True`）、轴联动、批量标注、4 套样式预设。
- 线性/多项式/Gauss 非线性拟合参数精度验证、平滑非破坏性验证、拟合曲线工作表存活验证。
- PNG/PDF/EPS/SVG/TIF/JPG/EMF 导出文件头与 PNG 像素宽度验证、工程未保存拦截与 `.opju` 保存/打开/另存回环。
- 会话结束时验证：本测试创建的 Origin 被完全关闭、测试前已存在的 Origin 进程一个没少（零误杀、零泄漏）。
- **Flow E 非破坏性验证**：由外部测试脚本独立启动一个 Origin（模拟“用户自己的 Origin”），真实 MCP stdio 服务器附加进去画图，随后 MCP 服务器完整退出——断言外部 Origin 进程仍然存活、内部工作簿和图一个都没丢，最后才由外部测试脚本自己关闭它自己的 Origin。

### 3. 评估（Evals）与工作流场景演示

详见 `evals/` 目录：
- `evals/evaluation.xml`：10 道只读、无破坏性的评测题（含精确可比对答案）。
- `evals/prepare_eval_fixture.py`：生成确定性评测数据集工程（`.opju`）与答案清单。
- `evals/run_evals.py`：支持 `--verify`（本地确定性只读自检，无需任何 LLM API Key）和配置 LLM API Key 后驱动真实模型跑评测。
- `evals/workflow_scenarios.py`：运行若干完整端到端场景，生成真实的 `.opju` 工程文件供你在 Origin 中打开检查交互效果。

---

## 🩺 常见问题与排错

1. **第一次调用工具时等得比较久（10~60 秒）**
   - 正常。首次调用需要启动隔离 Python 子进程并拉起 `Origin64.exe`（或附加到已有实例）并等待 COM 就绪。后续调用就在毫秒到秒级完成。单次绘图工具默认超时为 120~180 秒。

2. **Origin 弹出了对话框，会不会卡死？**
   - 内置工具全部走非交互参数，正常不会触发弹窗；即使使用 `origin_labtalk` 意外触发了模态对话框，父进程的 `DialogWatchdog` 也会以**保守的非破坏方式**尝试关闭弹窗解除阻塞（只点取消/否/稍后或发 `WM_CLOSE`，绝不点创建/保存/是），并在结果 `origin_dialogs` 字段告诉你弹窗内容和具体处理动作。看到 `origin_dialogs` 时建议检查该步骤是否需要调整参数。

3. **我手动关掉 MCP 客户端窗口后，Origin 里的图还在吗？**
   - **在！** 这正是本工具的设计初衷：图是原生 Origin 对象，存在 Origin 进程内存里。MCP 服务退出只会断开 COM 连接（`detach`），绝不关闭你的 Origin。（例外：静默模式下由服务自建的隐藏实例会在服务退出时自动关闭，以避免不可见进程残留；你原有的 Origin 不受影响。）

4. **我希望 AI 不要碰我当前打开的 Origin，另开一个干净 Origin 画图**
   - 调用 `origin_session(action="connect", mode="new", visible=True)`，或在 MCP 配置里把 `--mode` 设为 `new`（或环境变量 `ORIGIN_MCP_MODE=new`）。注意：多个 Origin 并存时 `attach` 由 Origin 的 COM 单实例机制（`ApplicationSI`）决定具体附加到哪一个实例，但工具报告的 `origin_pid` 始终精确对应它实际连上的那个进程。
   - 如果希望全程不弹出 Origin 窗口：启动时加 `--hidden` 或设置 `ORIGIN_MCP_VISIBLE=0`，首次自动连接会创建隐藏的独立 Origin 实例（始终 `mode=new`，不碰你已有的 Origin）；之后可用 `origin_session(action="show")` 显示窗口，`origin_session(action="hide")` 再隐藏。服务退出时会自动关闭该隐藏实例。

5. **列引用找不到，报错提示找不到工作表或列**
   - 先调用 `origin_list_windows(kind="workbook")` 和 `origin_inspect(target="worksheet", name="<工作簿名>")` 确认 `sheet_ref`（形如 `"[Book1]1"`）以及列的字母/长名/序号（列号从 1 开始）。注意不要把 Excel 工作表序号和 Origin 列号混淆。

6. **中文乱码吗？**
   - 服务内部全部按 UTF-8 处理 JSON 和文本，MCP 线上 stdio 协议也是 UTF-8；Origin 列长名/工作表名/图标题支持中文。如果在 Windows 终端手动 `print` 看到乱码，通常是终端代码页（GBK）显示问题，不是数据或协议损坏。

7. **适用平台限制**
   - 仅支持 Windows 上的桌面版 OriginPro（依赖官方 `originpro` / `OriginExt` COM 组件）。不支持 macOS/Linux，不支持 Origin Viewer。
