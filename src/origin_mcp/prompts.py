"""MCP Prompts for common OriginPro scientific plotting workflows.

Prompt functions are pure local string builders: they never import originpro,
touch the bridge, or launch Origin. Arguments are optional strings (default "")
so MCP clients expose them as optional prompt fields.
"""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

_COMMON_RULES = (
    "\n通用规则：\n"
    "- 所有图、曲线、拟合结果都必须是原生可编辑的 Origin 对象，严禁贴静态图片冒充。\n"
    "- 列引用可用列字母（'A'、'B'）、1 基整数（1=A）或列长名；工作表优先写 sheet_ref='[Book1]1'。\n"
    "- 工具参数名必须严格按 inputSchema 拼写，未知顶层参数会被拒绝；origin_plot 特殊图型额外参数放 extra_options。\n"
    "- 默认在隐藏 Origin 实例中静默运行。需要查看或手动微调窗口时调用 origin_session(action='show') 显示，origin_session(action='hide') 再次隐藏。\n"
    "- 绝不关闭或覆盖用户已有的 Origin 与未保存工程：origin_project(action='open'/'new') 在工程有未保存修改时会被拦截，"
    "除非先提供 save_path 自动保存或用户明确要求 discard_unsaved=True；origin_project(action='save') 前确认 file 路径。\n"
    "- 批量连续修改的中间步骤传 preview=False 减少图片开销，关键节点再传 preview=True 检查 PNG 预览。\n"
)


def _section(label: str, value: str) -> str:
    v = (value or "").strip()
    return f"- {label}：{v}\n" if v else ""


def register_prompts(mcp: Any) -> None:
    """Register the four built-in workflow prompts on the MCPServer."""

    @mcp.prompt(
        name="origin-quick-plot",
        title="从数据快速出图并微调",
        description="从本地文件、对话数据或已有工作表快速创建原生 Origin 图并按预览微调样式。",
    )
    def origin_quick_plot(
        data_source: Annotated[str, Field(description="数据来源：文件路径、工作表引用（如 [Book1]1）或数据说明。")] = "",
        plot_type: Annotated[str, Field(description="想要的图型（如 line、scatter、errorbar_y、heatmap），不确定可留空。")] = "",
        style_preset: Annotated[str, Field(description="样式预设或风格要求（如 nature、aps、期刊配色说明）。")] = "",
    ) -> str:
        args_txt = (
            _section("数据来源", data_source)
            or "- 数据来源：未指定，请先询问用户或用 origin_list_windows 查看当前工程已有工作表。\n"
        )
        args_txt += _section("期望图型", plot_type) + _section("样式要求", style_preset)
        return (
            "请帮我在 OriginPro 中完成一次快速出图与微调，生成原生可编辑图形。\n\n"
            "已提供信息：\n" + args_txt + "\n"
            "执行步骤：\n"
            "1. 准备数据：若数据是本地 csv/tsv/txt/dat/xlsx/npy 文件，用 origin_import_file(file_path=...) 导入；"
            "若是对话中给出的数据，用 origin_write_data(columns=[...]) 写入新工作簿；若已在 Origin 工程中，"
            "先用 origin_list_windows(kind='workbook')（查看返回的 sheet_names 发现多工作表）与 origin_inspect(target='worksheet', name=...) 确认 sheet_ref 和列名。\n"
            "2. 选图型：若不确定 plot_type 或需要确认列角色（x、y、y_err、group 等），先调用 origin_plot(plot_type='list', query=关键词) "
            "查看精简配方目录（requires 与 supports_multi_y），需要别名/备注时加 verbose=True；纯本地查询不启动 Origin。"
            "若要使用 Origin 自带模板，用 origin_search_templates 搜名称后传 origin_plot(template=...)。\n"
            "3. 绘图：调用 origin_plot(plot_type=..., sheet_ref=..., x=..., y=..., x_title=..., y_title=...)，查看返回的 PNG 预览。\n"
            "4. 微调：根据预览用 origin_format(graph_name=..., preset=..., axes=..., plots=..., legend=...) 调整样式与坐标轴"
            "（如 y_scale='log10'、y_from/y_to、x_title/y_title）；需要叠加曲线或双 Y/内嵌图层用 origin_add_plot；"
            "多面板合并或轴联动用 origin_graph_layout（含 action='add_layer' 配 layer_type='normal'|'righty'|'topx'|'lefty'|'inset' 新建图层）；"
            "加标注/参考线用 origin_annotate。每步用 origin_inspect(target='graph', name=..., preview=True) 或预览确认。\n"
            "5. 收尾：向用户报告 graph_name 与所用 sheet_ref；若用户需要导出，用 origin_export(format='png'|'pdf'|'tif', graph_name=...)，"
            "需要留存工程时先询问保存路径再 origin_project(action='save', file=...)。"
            + _COMMON_RULES
        )

    @mcp.prompt(
        name="origin-fit-curves",
        title="曲线拟合与参数解读",
        description="对工作表中的曲线执行线性、多项式或内置非线性拟合，并把拟合曲线写回工作表作图与解读参数。",
    )
    def origin_fit_curves(
        sheet_ref: Annotated[str, Field(description="目标工作表引用，如 [Book1]1 或 Book1!Sheet1。")] = "",
        target: Annotated[str, Field(description="拟合目标：模型名（如 Gauss、ExpDec1）或分析目的描述。")] = "",
    ) -> str:
        args_txt = _section("目标工作表", sheet_ref) + _section("拟合模型/目标", target)
        if not args_txt:
            args_txt = "- 目标工作表/模型：未指定，请先通过 origin_list_windows 和 origin_inspect 确认。\n"
        return (
            "请在 OriginPro 中对指定曲线做拟合并解释结果，拟合曲线必须以新工作表列（活数据）形式保存并绘成原生曲线。\n\n"
            "已提供信息：\n" + args_txt + "\n"
            "执行步骤：\n"
            "1. 定位数据：用 origin_inspect(target='worksheet', name=...) 确认列字母、长名与 designation"
            "（注意工作表信息里的 sheet_names、has_more_cols；列多时读 origin_sheet_ops(action='read', cols=..., start_row=..., max_rows=...) "
            "并按 next_start_row / next_cols 分页）。不要破坏源数据列。\n"
            "2. 选模型：若 target 不是确定的内置模型名或想比较候选模型，调用 origin_fit(model='list', query=关键词) 检索内置函数目录"
            "（注意返回的 total_matched 与 has_more，默认最多列出 80 条；需要更多时请缩小 query 关键词）。"
            "该列表查询需要已连接 Origin；若只想本地了解图型用 origin_plot(plot_type='list')。\n"
            "3. 执行拟合：调用 origin_fit(sheet_ref=..., method='linear'|'polynomial'|'nonlinear', model=..., x=..., y=..., order=..., "
            "initial_params=..., plot=True, preview=True)。拟合产生的曲线列会写入工作表并作为原生曲线添加/绘图，不要改用图片代替。\n"
            "4. 解读与微调：读取返回的拟合参数（如斜率/截距、峰位 xc、半高宽 w、面积 A、R² 等），用中文向用户解释物理/化学意义与不确定度（如有）。"
            "用 origin_inspect(target='graph', name=..., preview=True) 检查拟合曲线与原曲线是否匹配；"
            "必要时用 origin_format 调整坐标轴范围、线型和图例（图例或轴标题中的希腊字母用 \\g(a)、上下标用 \\+(...)/\\-(...)）。\n"
            "5. 平滑需求（如需要）：用 origin_smooth(method=..., ...)（默认不改原列；只有用户明确要求才设 in_place=True）。"
            + _COMMON_RULES
        )

    @mcp.prompt(
        name="origin-multi-panel-figure",
        title="多面板/双Y 科研图排版",
        description="把多张 Origin 图合并为多面板（a/b/c/d 标注）、双 Y 或内嵌图排版，并统一期刊样式。",
    )
    def origin_multi_panel_figure(
        layout_goal: Annotated[str, Field(description="排版目标描述，如 2x2 合并、a/b 标注、双 Y、内嵌放大图等。")] = "",
        graph_names: Annotated[str, Field(description="参与排版的图窗口名列表（逗号分隔，如 Graph1,Graph2）。")] = "",
    ) -> str:
        args_txt = _section("排版目标", layout_goal) + _section("参与图窗口", graph_names)
        if not args_txt:
            args_txt = "- 排版目标/图窗口：未指定，先用 origin_list_windows(kind='graph') 列出候选图。\n"
        return (
            "请在 OriginPro 中完成多面板 / 双 Y 科研图排版，输出可直接导出投稿的原生图页。\n\n"
            "已提供信息：\n" + args_txt + "\n"
            "执行步骤：\n"
            "1. 盘点现有图：调用 origin_list_windows(kind='graph') 获取图名与图层数，对候选图用 origin_inspect(target='graph', name=..., preview=True) "
            "确认各图层曲线数量（plots_shown / has_more_plots）、坐标轴标题与范围。\n"
            "2. 逐图先调样式再合并：合并前先用 origin_format 把每张源图的字体、刻度、线宽、轴标题调好（刻度默认朝内、英文 Times New Roman、中文宋体），"
            "这样合并后最省事。注意：不要在合并后的多图层图页上盲目套用带 axes.margins 的预设（多图层时页边距预设只在明确需要时用），"
            "否则各图层可能塌缩到同一矩形。\n"
            "3. 多面板合并或重排：用 origin_graph_layout(action='merge', graphs=..., rows=..., cols=..., panel_labels='a', keep_source=True) 合并多张图为多面板图（panel_labels 可选 'none'/'a'/'A'）；"
            "已有多图层图页需要网格重排用 action='arrange'（传 graph_name、rows、cols）。\n"
            "4. 双 Y 与内嵌图：给已有图加右 Y 轴曲线优先用 origin_add_plot(..., new_layer_type='right_y') 或 origin_graph_layout(action='double_y', graph_name=..., sheet_ref=..., x=..., y=...)；"
            "内嵌放大图用 origin_graph_layout(action='inset', graph_name=..., width=..., height=..., ...) 或 origin_add_plot(new_layer_type='inset')；"
            "需要多图层共享 X/Y 轴时用 origin_graph_layout(action='link_axes', graph_name=..., source_layer=1, target_layers='2:3', x_axis=True, y_axis=False)。\n"
            "5. 面板标注与参考线：用 origin_annotate(graph_name=..., ...) 添加 (a)/(b) 或 a/b 标签、箭头与参考线；"
            "每次结构调整后用 origin_inspect(target='graph', name=..., preview=True) 看 PNG 预览，检查图层是否重叠、标签是否被裁切、坐标轴标题是否清晰。\n"
            "6. 导出：确认排版无误后用 origin_export(format='png'|'pdf'|'tif', graph_name=..., dpi=600)（width 像素与 dpi 二选一，同时给时 width 优先）。"
            + _COMMON_RULES
        )

    @mcp.prompt(
        name="origin-open-existing-project",
        title="打开已有 Origin 工程并继续编辑",
        description="安全打开已有 .opju/.opj 工程，在保留已有修改的前提下检查对象、继续绘图或分析并另存/保存。",
    )
    def origin_open_existing_project(
        project_path: Annotated[str, Field(description=".opju 或 .opj 工程文件的完整路径。")] = "",
        task: Annotated[str, Field(description="打开后要完成的任务描述。")] = "",
    ) -> str:
        args_txt = _section("工程路径", project_path) + _section("后续任务", task)
        if not args_txt:
            args_txt = "- 工程路径/任务：未指定，请向用户确认 .opju 文件路径与目标。\n"
        return (
            "请安全地打开一个已有 Origin 工程并继续完成用户任务，绝不能丢失用户任何未保存工作。\n\n"
            "已提供信息：\n" + args_txt + "\n"
            "执行步骤：\n"
            "1. 检查当前会话与未保存状态：先调用 origin_session(action='status') 与 origin_project(action='status') 查看当前连接与工程 IsModified 状态。\n"
            "2. 安全打开：调用 origin_project(action='open', file=工程路径)。如果工具返回因当前工程有未保存修改而拦截的错误，"
            "不要擅自设 discard_unsaved=True——先询问用户，按用户选择传 save_path（先自动保存当前工程）或明确得到同意后 discard_unsaved=True。\n"
            "3. 摸清楚工程结构：用 origin_list_windows(kind='all') 列出 graph/workbook/matrix；"
            "工作簿条目里的 sheet_names 给出所有工作表名（不要只看默认的表 1）；用 origin_inspect(target='worksheet'|'graph'|'matrix', name=...) 查看细节。"
            "图中曲线来源看 plots 的 data_range（源数据范围字符串）而不是 range（图内图层索引）。\n"
            "4. 继续编辑：在原工程内完成用户交代的数据补充（origin_write_data / origin_import_file，指定 sheet 名可导入到指定工作表）、"
            "绘图（origin_plot / origin_add_plot）、样式（origin_format / origin_graph_layout / origin_annotate）或分析（origin_fit / origin_smooth）。\n"
            "5. 保存与展示：修改完成后先告知用户改动摘要；保存前确认目标文件路径与 overwrite（默认 True 会覆盖已有文件，重要工程建议先 origin_project(action='save_as', file=新路径) 备份）。"
            "如果窗口当前是隐藏的且用户想亲自查看，调用 origin_session(action='show') 显示窗口。"
            + _COMMON_RULES
        )
