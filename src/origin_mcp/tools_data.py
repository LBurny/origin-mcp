"""Data import, inline write, matrix write, and worksheet operation tools."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from mcp_types import ToolAnnotations
from pydantic import Field

from .errors import OriginMcpError, as_tool_error
from .parsers import columns_from_input, read_data_file
from .tools_common import (
    WRITE_DATA,
    WRITE_DESTRUCTIVE,
    BookArg,
    BridgeGetter,
    SheetArg,
    SheetRefArg,
    bridge_result,
    clean_params,
    register_tool,
)

WriteMode = Literal["new", "new_sheet", "replace_sheet", "append_columns", "append_rows"]


def compose_sheet_ref(sheet_ref: Any = None, book: Any = None, sheet: Any = None) -> str | None:
    """Combine sheet_ref / book / sheet arguments into one unambiguous Origin sheet reference."""
    ref = str(sheet_ref).strip() if sheet_ref not in (None, "") else None
    b = str(book).strip().strip("[]") if book not in (None, "") else None

    if ref:
        if b and "!" not in ref and not ref.startswith("["):
            if ref.isdigit() or ref.lower().startswith("sheet"):
                return f"{b}!{ref}"
        return ref
    if b and sheet not in (None, ""):
        return f"{b}!{sheet}"
    if b:
        return b
    if sheet not in (None, ""):
        return str(sheet).strip()
    return None


def _target_kwargs_for_write(mode: str, ref: str | None, book: str | None, sheet: Any, book_long_name: str | None) -> dict[str, Any]:
    if mode == "new":
        out: dict[str, Any] = {"mode": "replace", "book_long_name": book_long_name or "Data"}
        return out
    if mode == "new_sheet":
        if book:
            out = {"mode": "replace", "book": book, "new_sheet": True}
            if sheet not in (None, "") and not (isinstance(sheet, str) and sheet.isdigit()):
                out["sheet"] = str(sheet)
            elif ref and not book:
                out["sheet"] = ref
            return out
        # No book specified -> create a fresh workbook (which has a fresh sheet 1)
        return {"mode": "replace", "book_long_name": book_long_name or "Data"}
    # replace_sheet / append_columns / append_rows on an existing sheet
    child_mode = {"replace_sheet": "replace", "append_columns": "append_cols", "append_rows": "append_rows"}[mode]
    out = {"mode": child_mode}
    if ref:
        out["target_sheet"] = ref
    else:
        out["into_active"] = True
    return out


def register_data_tools(mcp: Any, get_bridge: BridgeGetter) -> None:
    @register_tool(
        mcp,
        name="origin_import_file",
        title="从本地文件导入数据到 Origin",
        description=(
            "把本地数据文件导入 Origin 工作表，返回 sheet_ref（如 '[Book1]1'）与列信息，随后可直接传给 origin_plot。\n"
            "支持格式：CSV/TSV/TXT/DAT（自动识别分隔符、表头、编码，默认纯 Python 解析保证列角色准确）、Excel .xlsx/.xlsm（指定 sheet 名称或序号）、"
            ".npy/.npz（numpy 数组）；.xls 或传 native=True 时自动使用 Origin 原生数据连接器导入。"
        ),
        annotations=WRITE_DATA,
    )
    async def origin_import_file(
        file_path: Annotated[str, Field(description="本地数据文件完整路径（csv/tsv/txt/dat/asc/prn/xlsx/xlsm/xls/npy/npz）。")] = "",
        file: Annotated[str | None, Field(description="file_path 的别名（与 file_path 等价）。")] = None,
        sheet: Annotated[int | str, Field(description="Excel 工作表名或 0 基序号（默认 0=首个工作表）。")] = 0,
        delimiter: Annotated[str, Field(description="文本分隔符：'auto'（自动识别）、','、'\\t'、'tab'、'comma'、';'、'|'、'space'。")] = "auto",
        skip_rows: Annotated[int, Field(description="解析前跳过的文件开头行数（非空非注释行；默认 0）。", ge=0)] = 0,
        header_row: Annotated[int | str, Field(description="表头所在行：'auto' 自动识别、-1 无表头、0/1/... 相对跳过 skip_rows 后的行号。")] = "auto",
        encoding: Annotated[str, Field(description="文本编码（'auto' 自动尝试 utf-8/gb18030/cp1252/latin1）。")] = "auto",
        designations: Annotated[list[str] | None, Field(description="各列绘图角色列表（X/Y/Z/YErr/XErr/Label/Group/None；默认首列 X 其余 Y）。")] = None,
        long_names: Annotated[list[str] | None, Field(description="各列长名（Long Name）列表。")] = None,
        units: Annotated[list[str] | None, Field(description="各列单位列表。")] = None,
        book_name: Annotated[str | None, Field(description="新建工作簿的长名（默认取文件名 stem，最多 60 字符）。")] = None,
        native: Annotated[bool, Field(description="是否强制使用 Origin 原生数据连接器导入（.xls 自动启用；默认 False 用纯 Python 解析）。")] = False,
        mode: Annotated[WriteMode, Field(description="写入模式：new 新建工作簿；new_sheet/replace_sheet/append_columns/append_rows 作用于目标表。")] = "new",
        target_sheet: Annotated[str | None, Field(description="目标工作表引用（非 new 模式使用，如 '[Book1]1'）。")] = None,
        target_book: Annotated[str | None, Field(description="目标工作簿名（非 new 模式使用）。")] = None,
    ):
        try:
            fp_str = file_path or file or ""
            if not fp_str:
                raise OriginMcpError("origin_import_file 需要提供 file_path（本地文件完整路径）")
            fp = Path(fp_str).expanduser()
            ext = fp.suffix.lower()
            lname = book_name or fp.stem[:60]

            use_native = bool(native)
            if not use_native and ext == ".xls":
                use_native = True
            # Header/format overrides that parser doesn't support natively with native connector:
            if not native and (delimiter != "auto" or skip_rows > 0 or header_row != "auto" or encoding != "auto") and ext in (".csv", ".tsv", ".txt", ".dat", ".asc", ".prn"):
                # If user explicitly customized text parsing, prefer our parser (unless native=True explicitly)
                use_native = False

            b = get_bridge()
            if use_native:
                params = clean_params({
                    "mode": "native",
                    "file": str(fp),
                    "sheet": sheet if isinstance(sheet, int) else (int(sheet) if str(sheet).isdigit() else None),
                    "book_long_name": lname,
                    "designations": designations,
                    "headers": long_names,
                })
                if mode != "new" and (target_sheet or target_book):
                    # Native importer creates its own book by design; report info if custom target requested
                    pass
                return await bridge_result(b, "data.import_file", params, timeout=180.0)

            parsed = read_data_file(
                fp,
                sheet=sheet,
                delimiter=delimiter,
                skip_rows=max(0, int(skip_rows)),
                header_row=header_row,
                encoding=encoding,
            )
            headers = list(parsed.get("headers") or [])
            ncols = len(parsed["columns"])
            if long_names is not None:
                headers = [long_names[i] if i < len(long_names) and long_names[i] is not None else (headers[i] if i < len(headers) else "") for i in range(ncols)]
            desig = designations if designations is not None else (["X"] + ["Y"] * (ncols - 1))

            t_ref = compose_sheet_ref(target_sheet, target_book, None) if (target_sheet or target_book) else None
            wmode = mode if mode != "new_sheet" or (target_book or target_sheet) else "new"
            t_kwargs = _target_kwargs_for_write(wmode, t_ref, target_book, None, lname)

            params = {
                **t_kwargs,
                "columns_data": parsed["columns"],
                "names": headers,
                "designations": desig,
                "units": units or [],
                "default_xy_designations": True,
            }
            res = await bridge_result(b, "data.import_file", params, timeout=180.0)
            return res
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_write_data",
        title="写入对话中的数据到 Origin",
        description=(
            "把对话里直接给出的数据写入 Origin 工作表。提供 columns（列数组，推荐）或 table_text（CSV/TSV 文本）之一。\n"
            "columns 支持两种写法：1) [{\"name\":\"Time\",\"values\":[1,2,3],\"designation\":\"X\"},{\"name\":\"Signal\",\"values\":[2,4,6],\"designation\":\"Y\",\"units\":\"V\"}]；"
            "2) 字典 {\"x\":[1,2,3],\"y\":[4,5,6]}（第一列默认 X，其余默认 Y）。\n"
            "mode: new（新建工作簿，默认）、new_sheet（在 book 指定的工作簿中新建工作表）、replace_sheet（覆盖目标表）、append_columns（右侧加列）、append_rows（向下追加行）。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    )
    async def origin_write_data(
        columns: Annotated[
            dict[str, Any] | list[dict[str, Any]] | None,
            Field(
                description=(
                    "列数据（与 table_text 二选一）：支持列表 [{'name':'Time','values':[1,2,3],'designation':'X','units':'s'}, ...] "
                    "或字典 {'x':[1,2,3],'y':[4,5,6]}（首列默认 X，其余默认 Y）。"
                )
            ),
        ] = None,
        table_text: Annotated[str | None, Field(description="CSV/TSV 表格文本（与 columns 二选一）。")] = None,
        has_header: Annotated[bool | str, Field(description="table_text 是否含表头：True/False/'auto'（自动识别）。")] = "auto",
        delimiter: Annotated[str, Field(description="table_text 分隔符：'auto'、','、'\\t'、'tab'、'comma'、';'、'|'、'space'。")] = "auto",
        mode: Annotated[
            WriteMode,
            Field(description="new 新建工作簿（默认）；new_sheet 在 book 中新建表；replace_sheet 覆盖目标表；append_columns 右侧加列；append_rows 向下追加行。"),
        ] = "new",
        book: Annotated[str | None, Field(description="目标工作簿名（非 new 模式使用；不存在时新建）。")] = None,
        book_long_name: Annotated[str | None, Field(description="新建工作簿的长名。")] = None,
        sheet: SheetArg = None,
        sheet_ref: SheetRefArg = None,
        designations: Annotated[list[str] | None, Field(description="各列绘图角色列表（X/Y/Z/YErr/XErr/Label/Group/None）。")] = None,
        long_names: Annotated[list[str] | None, Field(description="各列长名列表（覆盖 columns 中的 name/long_name）。")] = None,
        units: Annotated[list[str] | None, Field(description="各列单位列表。")] = None,
    ):
        try:
            specs, cols_data = columns_from_input(columns, table_text, has_header=has_header, delimiter=delimiter)
            ncols = len(cols_data)
            names = [(s.get("long_name") or s.get("name") or "") for s in specs]
            short_names = [(s.get("name") or "") for s in specs]
            units_l = [(s.get("units") or "") for s in specs]
            comments_l = [(s.get("comments") or "") for s in specs]
            desig_l = [(s.get("designation") or ("X" if i == 0 else "Y")) for i, s in enumerate(specs)]

            if long_names:
                names = [long_names[i] if i < len(long_names) else names[i] for i in range(ncols)]
            if units:
                units_l = [units[i] if i < len(units) else units_l[i] for i in range(ncols)]
            if designations:
                desig_l = [designations[i] if i < len(designations) and designations[i] else desig_l[i] for i in range(ncols)]

            ref = compose_sheet_ref(sheet_ref, book, sheet)
            if mode == "new":
                # Never pass book when mode='new' so child creates a brand-new workbook cleanly
                t_kwargs = _target_kwargs_for_write("new", None, None, None, book_long_name or "Data")
            else:
                t_kwargs = _target_kwargs_for_write(mode, ref, book, sheet, book_long_name)

            params = {
                **t_kwargs,
                "columns_data": cols_data,
                "names": names,
                "short_names": short_names,
                "units": units_l,
                "comments": comments_l,
                "designations": desig_l,
            }
            return await bridge_result(get_bridge(), "data.write_columns", params, timeout=120.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_write_matrix",
        title="写入二维矩阵数据到 Origin",
        description=(
            "把二维数组写入 Origin 矩阵工作表（MatrixSheet），并设置 X/Y 坐标映射范围，用于画热力图（heatmap）和 3D 曲面/等高线（surface_3d、contour 等）。\n"
            "data 为二维列表（行是 Y 方向，列是 X 方向）。返回 matrix_ref 后传给 origin_plot(plot_type='heatmap', matrix=matrix_ref) 等。"
        ),
        annotations=WRITE_DATA,
    )
    async def origin_write_matrix(
        data: Annotated[list[list[Any]] | Any, Field(description="非空二维数组（行是 Y 方向，列是 X 方向）；支持嵌套列表或 numpy 数组。")],
        name: Annotated[str | None, Field(description="矩阵长名/标签（同时作为默认工作簿长名）。")] = None,
        book_long_name: Annotated[str | None, Field(description="新建矩阵簿的长名（默认取 name 或 'MatrixData'）。")] = None,
        x_range: Annotated[list[float] | None, Field(description="X 轴坐标映射 [x_min, x_max]（默认 [1, 列数]）。")] = None,
        y_range: Annotated[list[float] | None, Field(description="Y 轴坐标映射 [y_min, y_max]（默认 [1, 行数]）。")] = None,
    ):
        try:
            arr_data = data.tolist() if hasattr(data, "tolist") else data
            if not isinstance(arr_data, list) or not arr_data or not isinstance(arr_data[0], list):
                raise OriginMcpError("data 必须是非空二维列表（每行是一个 list）", hint="例如 [[1,2,3],[4,5,6]]")
            params = clean_params({
                "data": arr_data,
                "long_name": name,
                "book_long_name": book_long_name or name or "MatrixData",
                "x_range": x_range,
                "y_range": y_range,
            })
            return await bridge_result(get_bridge(), "data.write_matrix", params, timeout=120.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_sheet_ops",
        title="工作表列操作与读取",
        description=(
            "对已存在的 Origin 工作表做结构/列操作或读取数据。先用 sheet_ref（如 '[Book1]1'）或 sheet='Book1' 指定工作表。\n"
            "action 可选：\n"
            "- read：读取前 max_rows 行数据（可用 start_row、cols 控制分页/选列）\n"
            "- configure_columns：批量设置列属性，传 columns=[{'col':'B','designation':'Y','long_name':'Voltage','units':'V'}, ...]\n"
            "- set_formula：设置列公式，传 col 和 formula（如 'col(A)*2+1'）\n"
            "- set_designation：设置列绘图角色 designation（X/Y/Z/YErr/XErr/Label/Group/None），传 col 或 cols\n"
            "- set_labels：设置列长名/单位/注释，传 col + long_name/units/comments 或 items 列表\n"
            "- delete_columns：删除列，传 col 或 cols\n"
            "- add_sheet：在指定 book（或 sheet_ref 所属工作簿）中添加新工作表，可传 name\n"
            "- sort：按列排序（保持整行对应），传 by/col + order('asc'/'desc')\n"
            "- clear：清空工作表数据；activate：激活工作表窗口"
        ),
        annotations=WRITE_DESTRUCTIVE,
    )
    async def origin_sheet_ops(
        action: Annotated[
            str,
            Field(
                description=(
                    "操作名：read（读数据）、configure_columns（批量列属性）、set_formula（列公式）、set_designation（列角色）、"
                    "set_labels（长名/单位/注释）、delete_columns（删列）、add_sheet（加表）、sort（整行排序）、clear（清空数据）、activate（激活表）。"
                )
            ),
        ],
        sheet_ref: SheetRefArg = None,
        sheet: SheetArg = None,
        book: BookArg = None,
        name: Annotated[str | None, Field(description="add_sheet 时新工作表名称；rename 操作的新名称。")] = None,
        col: Annotated[str | int | None, Field(description="单个列引用（1 基列号、列字母或长名）。")] = None,
        cols: Annotated[list[Any] | None, Field(description="多个列引用列表。")] = None,
        by: Annotated[Any, Field(description="sort 的排序键列（单个列引用或列引用列表）。")] = None,
        formula: Annotated[str | None, Field(description="set_formula 的列公式（如 'col(B)*2+1' 或 'A*sin(B)'）。")] = None,
        designation: Annotated[str | None, Field(description="列角色：X/Y/Z/YErr/XErr/Label/Group/None。")] = None,
        long_name: Annotated[str | None, Field(description="set_labels 的列长名（Long Name）。")] = None,
        units: Annotated[str | None, Field(description="set_labels 的列单位。")] = None,
        comments: Annotated[str | None, Field(description="set_labels 的列注释。")] = None,
        columns: Annotated[
            list[dict[str, Any]] | None,
            Field(description="configure_columns 批量配置：[{'col':'B','designation':'Y','long_name':'Voltage','units':'V'}, ...]。"),
        ] = None,
        items: Annotated[
            list[dict[str, Any]] | None,
            Field(description="set_labels 批量列表：[{'col':'B','long_name':'...','units':'...','comments':'...'}, ...]。"),
        ] = None,
        order: Annotated[str | None, Field(description="sort 的排序方向：'asc'（默认）/ 'desc'。")] = None,
        start_row: Annotated[int, Field(description="read 的起始行（0 基，默认 0）。", ge=0)] = 0,
        max_rows: Annotated[int, Field(description="read 最多读取的行数（1-1000，默认 50）。", ge=1, le=1000)] = 50,
    ):
        try:
            act = str(action or "").strip().casefold()
            if not act:
                raise OriginMcpError("origin_sheet_ops 需要 action 参数", hint="如 'read'、'configure_columns'、'set_formula'、'set_designation' 等")
            ref = compose_sheet_ref(sheet_ref, book, sheet)
            params = clean_params({
                "action": act,
                "sheet_ref": ref,
                "book": str(book).strip().strip("[]") if book not in (None, "") else None,
                "name": name,
                "col": col,
                "cols": cols,
                "by": by,
                "formula": formula,
                "designation": designation,
                "long_name": long_name,
                "units": units,
                "comments": comments,
                "columns": columns,
                "items": items,
                "order": order,
                "start_row": max(0, int(start_row)) if act in ("read", "read_data") else None,
                "max_rows": max(1, min(int(max_rows), 1000)) if act in ("read", "read_data") else None,
            })
            if act in ("read", "read_data", "configure_columns", "set_formula", "formula", "set_designation", "designations", "set_labels", "rename", "delete_columns", "del_cols", "sort") and not ref:
                raise OriginMcpError(f"action='{act}' 需要指定目标工作表（传 sheet_ref='[Book1]1' 或 sheet='Book1'）")
            return await bridge_result(get_bridge(), "data.sheet_ops", params, timeout=90.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc
