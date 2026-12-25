"""Worksheet and matrix data operations executed in the Origin host process."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .errors import OriginMcpError
from .parsers import normalize_designation
from .session import OriginSession, clean_value, col_letter


def _col_ref_to_new_index0(col_ref: Any) -> int:
    """Convert a column letter ('D', 'AA') or 1-based column number (4, '4') to 0-based index for new column creation."""
    idx0: int
    if isinstance(col_ref, bool):
        raise OriginMcpError(f"无效的目标列引用: {col_ref!r}")
    if isinstance(col_ref, int):
        idx0 = int(col_ref) - 1
    elif isinstance(col_ref, str) and col_ref.strip():
        s = col_ref.strip()
        if s.isdigit():
            idx0 = int(s) - 1
        elif s.isalpha() and s.isascii() and len(s) <= 3:
            n = 0
            for ch in s.upper():
                n = n * 26 + (ord(ch) - ord("A") + 1)
            idx0 = n - 1
        else:
            raise OriginMcpError(f"列 '{col_ref}' 不存在，且不是可自动创建的新列字母或列号（如 'D'、'E'、4）")
    else:
        raise OriginMcpError(f"无效的目标列引用: {col_ref!r}")
    if idx0 < 0 or idx0 > 4095:
        raise OriginMcpError(f"自动创建列超出允许范围: {col_ref!r}（支持第 1~4096 列）")
    return idx0


def _col_values_clean(vals: list[Any]) -> list[Any]:
    has_str = any(isinstance(v, str) and v != "" for v in vals)
    out = []
    for v in vals:
        if v is None:
            out.append("" if has_str else float("nan"))
        elif isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            out.append("" if has_str else float("nan"))
        elif isinstance(v, (int, float, str)):
            out.append(v)
        else:
            try:
                out.append(float(v))
            except Exception:
                out.append(str(v))
    return out


def _find_book_by_name(op: Any, name: str):
    b = op.find_book("w", name)
    if b is not None:
        return b
    clean = name.strip("[]")
    return op.find_book("w", clean)


def _resolve_target_sheet(session: OriginSession, params: dict[str, Any], default_new_lname: str = "Data"):
    """Return (wks, wb, created_flag) for write operations."""
    op = session._op()
    book_ref = params.get("book") or params.get("book_name") or params.get("sheet_ref")
    sheet_spec = params.get("sheet")
    new_sheet_flag = bool(params.get("new_sheet", False))

    # Explicit full sheet reference like '[Book1]1' or 'Book1!Sheet1'
    if params.get("sheet_ref"):
        wks = session.resolve_sheet(str(params["sheet_ref"]))
        return wks, wks.get_book(), False

    if book_ref:
        book_key = str(book_ref).strip()
        wb = _find_book_by_name(op, book_key)
        if wb is None:
            # Maybe user gave sheet range as book
            if "]" in book_key or "!" in book_key:
                wks = session.resolve_sheet(book_key)
                return wks, wks.get_book(), False
            lname = params.get("book_long_name") or book_key
            wb = op.new_book("w", lname=str(lname))
        if new_sheet_flag:
            name_arg = sheet_spec if isinstance(sheet_spec, str) and not sheet_spec.isdigit() else ""
            wks = wb.add_sheet(name=str(name_arg or ""), active=True)
            return wks, wb, True
        if sheet_spec is not None:
            wks = session.resolve_sheet(f"{wb.name}!{sheet_spec}" if not str(sheet_spec).isdigit() else f"[{wb.name}]{int(sheet_spec)}")
            return wks, wb, False
        wks = session.resolve_sheet(f"[{wb.name}]1")
        return wks, wb, False

    # No book specified: default to creating a fresh workbook unless append/write-into-active explicitly requested
    if params.get("into_active", False):
        wks = session.resolve_sheet(None)
        return wks, wks.get_book(), False
    lname = params.get("book_long_name") or params.get("title") or default_new_lname
    wb = op.new_book("w", lname=str(lname))
    wks = session.resolve_sheet(f"[{wb.name}]1")
    return wks, wb, True


def _apply_column_metadata(session: OriginSession, wks: Any, col0: int, *, long_name: Any = None, units: Any = None, comments: Any = None, designation: Any = None, short_name: Any = None) -> None:
    if long_name is not None and str(long_name) != "":
        try:
            wks.set_label(col0, str(long_name), "L")
        except Exception:
            pass
    if units is not None and str(units) != "":
        try:
            wks.set_label(col0, str(units), "U")
        except Exception:
            pass
    if comments is not None and str(comments) != "":
        try:
            wks.set_label(col0, str(comments), "C")
        except Exception:
            pass
    if designation:
        session.set_col_designation(wks, col0, str(designation))
    if short_name:
        try:
            wks.obj[col0].SetName(str(short_name))
        except Exception:
            try:
                wks.lt_exec(f"wcol({col0 + 1}).name$ = '{short_name}';")
            except Exception:
                pass


def _select_native_sheet(session: OriginSession, wb: Any, current_wks: Any, sheet_arg: Any) -> Any:
    """Select requested sheet from a native-import workbook.

    `sheet_arg` int is a 0-based worksheet index (per tool schema: 0 = first worksheet);
    `sheet_arg` str is a worksheet short name (or numeric string index). Uses WBook 0-based
    indexing (wb[i]) and exact worksheet name comparison rather than ambiguous range strings.
    """
    if sheet_arg is None or sheet_arg == "":
        return current_wks
    n_sheets = 0
    try:
        n_sheets = int(wb.obj.Layers.GetCount())
    except Exception:
        n_sheets = 0
    if isinstance(sheet_arg, str) and not sheet_arg.strip().lstrip("-").isdigit():
        target_name = sheet_arg.strip()
        for i in range(n_sheets):
            try:
                w = wb[i]
                if w is not None and str(w.name) == target_name:
                    return w
            except Exception:
                continue
        try:
            resolved = session.resolve_sheet(f"{wb.name}!{target_name}")
            if resolved is not None:
                return resolved
        except Exception:
            pass
        raise OriginMcpError(
            f"导入结果的工作簿 '{wb.name}' 中找不到工作表 '{sheet_arg}'",
            hint=f"该工作簿本次导入后共有 {n_sheets} 个工作表，请检查 Excel 工作表名称后重试",
        )
    try:
        idx0 = int(sheet_arg)
    except (TypeError, ValueError) as exc:
        raise OriginMcpError(f"无效的 Excel sheet 参数: {sheet_arg!r}") from exc
    if idx0 < 0:
        raise OriginMcpError(f"Excel 工作表序号不能为负数: {idx0}", hint="工作表序号为 0 基索引（0=首个工作表）")
    if n_sheets <= 0:
        return current_wks
    if 0 <= idx0 < n_sheets:
        try:
            return wb[idx0]
        except Exception:
            return current_wks
    raise OriginMcpError(
        f"导入后的工作簿中没有 0 基序号 {idx0} 对应的工作表（本次导入后共 {n_sheets} 个工作表）",
        hint="工作表序号为 0 基索引（0=首个工作表）；或改用 Excel 工作表名称字符串",
    )


def import_file(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    """Import file into Origin. Mode 'native' uses Origin wks.from_file Data Connector; mode 'columns' writes pre-parsed arrays."""
    session.ensure_connected()
    mode = str(params.get("mode") or "native").casefold()

    if mode == "columns" or params.get("columns_data") is not None:
        p = dict(params)
        p.setdefault("mode", "replace")
        return write_columns(session, p)

    file = params.get("file") or params.get("path")
    if not file:
        raise OriginMcpError("import_file 需要 file 路径")
    fp = Path(str(file)).expanduser().resolve()
    if not fp.exists():
        raise OriginMcpError(f"文件不存在: {fp}")
    op = session._op()
    book_lname = params.get("book_long_name") or fp.stem[:60]
    wb = op.new_book("w", lname=book_lname)
    wks = session.resolve_sheet(f"[{wb.name}]1")

    keep_dc = bool(params.get("keep_dc", False))
    sel = str(params.get("sel") or "")
    dctype = str(params.get("dctype") or "")
    try:
        ret = wks.from_file(str(fp), keep_DC=keep_dc, dctype=dctype, sel=sel)
    except TypeError:
        ret = wks.from_file(str(fp))

    sheet_arg = params.get("sheet")
    if sheet_arg is not None and sheet_arg != "":
        wks = _select_native_sheet(session, wb, wks, sheet_arg)

    designations = params.get("designations")
    if designations:
        for i, d in enumerate(designations[: int(wks.cols)]):
            if d:
                session.set_col_designation(wks, i, str(d))
    headers = params.get("headers")
    if headers:
        for i, h in enumerate(headers[: int(wks.cols)]):
            if h:
                try:
                    wks.set_label(i, str(h), "L")
                except Exception:
                    pass

    out = {
        "book_name": wb.name,
        "sheet_name": wks.name,
        "sheet_ref": wks.lt_range(False),
        "n_cols": int(wks.cols),
        "n_rows": int(wks.rows),
        "native_import_ret": str(ret),
        "source_file": str(fp),
        "columns": session.col_summary(wks, max_cols=min(int(wks.cols), 60)),
    }
    return out


def write_columns(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    columns_data = params.get("columns_data")
    if columns_data is None:
        raise OriginMcpError("write_columns 需要 columns_data（二维列数据列表：每列是一个数组）")
    if not isinstance(columns_data, list) or not columns_data:
        raise OriginMcpError("columns_data 必须是非空列表")
    n_new_cols = len(columns_data)

    op = session._op()
    mode = str(params.get("mode") or "replace").casefold()
    target_ref = params.get("sheet_ref") or params.get("target_sheet") or params.get("into_sheet")
    book_param = params.get("book") or params.get("book_name")
    created = False

    if target_ref:
        wks = session.resolve_sheet(str(target_ref))
        wb = wks.get_book()
    elif book_param:
        wb = _find_book_by_name(op, str(book_param))
        if wb is None:
            wb = op.new_book("w", lname=str(params.get("book_long_name") or book_param))
            created = True
        if params.get("new_sheet"):
            wks = wb.add_sheet(name=str(params.get("sheet") or ""), active=True)
            created = True
        elif params.get("sheet") is not None and not created:
            sspec = params.get("sheet")
            ref = f"[{wb.name}]{int(sspec)}" if str(sspec).isdigit() else f"[{wb.name}]{sspec}"
            wks = session.resolve_sheet(ref)
        elif created:
            wks = session.resolve_sheet(f"[{wb.name}]1")
        else:
            wks = session.resolve_sheet(f"[{wb.name}]1")
    elif params.get("into_active"):
        wks, wb, created = _resolve_target_sheet(session, params)
    else:
        wb = op.new_book("w", lname=str(params.get("book_long_name") or params.get("title") or "Data"))
        wks = session.resolve_sheet(f"[{wb.name}]1")
        created = True

    names = params.get("names") or params.get("headers") or []
    short_names = params.get("short_names") or []
    units_list = params.get("units") or []
    comments_list = params.get("comments") or []
    designations = params.get("designations") or []
    default_designations = ["X"] + ["Y"] * (n_new_cols - 1) if params.get("default_xy_designations", True) else []

    def meta_kwargs(i: int) -> dict[str, Any]:
        return {
            "long_name": names[i] if i < len(names) else None,
            "units": units_list[i] if i < len(units_list) else None,
            "comments": comments_list[i] if i < len(comments_list) else None,
            "designation": designations[i] if i < len(designations) and designations[i] else (default_designations[i] if i < len(default_designations) else None),
            "short_name": short_names[i] if i < len(short_names) else None,
        }

    if mode == "replace":
        wks.clear()
        needed = n_new_cols
        try:
            wks.cols = needed
        except Exception:
            pass
        nrows = 0
        for i, col_vals in enumerate(columns_data):
            vals = _col_values_clean(list(col_vals or []))
            nrows = max(nrows, len(vals))
            wks.from_list(i, vals, lname=str(names[i]) if i < len(names) and names[i] is not None else "")
        for i in range(n_new_cols):
            _apply_column_metadata(session, wks, i, **meta_kwargs(i))
        out_sheet = wks
    elif mode == "append_cols":
        start_col0 = int(wks.cols)
        for j, col_vals in enumerate(columns_data):
            i = start_col0 + j
            vals = _col_values_clean(list(col_vals or []))
            wks.from_list(i, vals, lname=str(names[j]) if j < len(names) and names[j] is not None else "")
            kw = meta_kwargs(j)
            # For appended Y columns default designation Y unless specified
            if kw["designation"] is None and designations == [] and params.get("auto_designation", True):
                kw["designation"] = "Y"
            _apply_column_metadata(session, wks, i, **kw)
        out_sheet = wks
        nrows = int(wks.rows)
    elif mode in ("append_rows", "append"):
        n_existing_cols = int(wks.cols)
        row0 = int(wks.rows)
        for i, col_vals in enumerate(columns_data):
            vals = _col_values_clean(list(col_vals or []))
            if i >= n_existing_cols:
                wks.from_list(i, vals, start=0)
                _apply_column_metadata(session, wks, i, **meta_kwargs(i))
            else:
                wks.from_list(i, vals, start=row0)
        out_sheet = wks
        nrows = int(wks.rows)
    else:
        raise OriginMcpError(f"未知写入模式 mode='{mode}'", hint="mode 可选 'replace'（覆盖目标表）、'append_cols'（右侧加列）、'append_rows'（向下追加行）")

    ncols = int(out_sheet.cols)
    out_cols = session.col_summary(out_sheet, max_cols=min(ncols, 60))
    return {
        "book_name": wb.name,
        "book_long_name": wb.lname or "",
        "sheet_name": out_sheet.name,
        "sheet_ref": out_sheet.lt_range(False),
        "n_cols": ncols,
        "n_rows": nrows,
        "mode": mode,
        "created_sheet": created,
        "columns": out_cols,
    }


def write_matrix(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    import numpy as np

    data = params.get("data")
    if data is None or not isinstance(data, (list, tuple)) or not data:
        raise OriginMcpError("write_matrix 需要非空二维数组 data（行列表）")
    arr = np.asarray(data, dtype=float)
    if arr.ndim != 2:
        raise OriginMcpError(f"矩阵 data 必须是二维数组，收到维度 {arr.ndim}", hint="示例: data=[[1,2,3],[4,5,6]]")

    op = session._op()
    matrix_ref = params.get("matrix_ref") or params.get("matrix")
    title = str(params.get("book_long_name") or params.get("title") or "MatrixData")
    if matrix_ref:
        ms = session.resolve_matrix(str(matrix_ref))
        mbook = ms.get_book()
    else:
        mbook = op.new_book("m", lname=title)
        ms = session.resolve_matrix(f"[{mbook.name}]1")

    # NaN <-> missing values: ms.from_np handles float NaN natively (verified)
    ms.from_np(arr.astype(np.float64))

    xmap = params.get("x_range") or params.get("xmap")
    ymap = params.get("y_range") or params.get("ymap")
    xmin, xmax = 1.0, float(arr.shape[1])
    ymin, ymax = 1.0, float(arr.shape[0])
    if isinstance(xmap, (list, tuple)) and len(xmap) == 2:
        xmin, xmax = float(xmap[0]), float(xmap[1])
    elif params.get("xmin") is not None and params.get("xmax") is not None:
        xmin, xmax = float(params["xmin"]), float(params["xmax"])
    if isinstance(ymap, (list, tuple)) and len(ymap) == 2:
        ymin, ymax = float(ymap[0]), float(ymap[1])
    elif params.get("ymin") is not None and params.get("ymax") is not None:
        ymin, ymax = float(params["ymin"]), float(params["ymax"])
    ms.xymap = (xmin, xmax, ymin, ymax)

    label = params.get("long_name") or params.get("z_title")
    if label:
        try:
            ms.lname = str(label)
        except Exception:
            pass

    sref = ms.lt_range(False)
    zvals = arr[np.isfinite(arr)]
    return {
        "book_name": mbook.name,
        "matrix_ref": sref,
        "im_range": f"{sref}!1",
        "sheet_name": ms.name,
        "shape": [int(arr.shape[0]), int(arr.shape[1])],
        "xymap": [xmin, xmax, ymin, ymax],
        "z_min": float(zvals.min()) if zvals.size else None,
        "z_max": float(zvals.max()) if zvals.size else None,
    }


def sheet_ops(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    action = str(params.get("action") or "").strip().casefold()
    op = session._op()

    if action in ("add_sheet",):
        book = params.get("book")
        if book:
            wb = op.find_book("w", str(book).strip("[]"))
            if wb is None:
                raise OriginMcpError(f"找不到工作簿 '{book}'")
        else:
            wks0 = session.resolve_sheet(params.get("sheet_ref")) if params.get("sheet_ref") else session.resolve_sheet(None)
            wb = wks0.get_book()
        wks = wb.add_sheet(name=str(params.get("name") or ""), active=True)
        return {"action": action, "book_name": wb.name, "sheet_name": wks.name, "sheet_ref": wks.lt_range(False), "n_cols": int(wks.cols)}

    wks = session.resolve_sheet(params.get("sheet_ref") or params.get("sheet") or params.get("book"))
    book = wks.get_book()
    out: dict[str, Any] = {"action": action, "sheet_ref": wks.lt_range(False)}

    if action in ("read", "read_data"):
        start_row = max(0, int(params.get("start_row", 0) or 0))
        max_rows = max(1, min(int(params.get("max_rows", 50) or 50), 1000))
        cols_arg = params.get("cols") if params.get("cols") is not None else params.get("col")
        ncols_total = int(wks.cols)
        if cols_arg is not None:
            if not isinstance(cols_arg, list):
                cols_arg = [cols_arg]
            c0s = [int(session.resolve_col(wks, r)) for r in cols_arg]
        else:
            c0s = list(range(min(ncols_total, 30)))
        cols_truncated = bool(cols_arg is None and ncols_total > len(c0s))
        next_cols: list[str] | None = None
        if cols_truncated:
            next_cols = [col_letter(i) for i in range(len(c0s), min(ncols_total, len(c0s) + 30))]
        nrows_total = int(wks.rows)
        k = min(max_rows, max(0, nrows_total - start_row))
        data_cols = {i: wks.to_list(i) for i in c0s}
        rows_out = []
        for r in range(start_row, start_row + k):
            rd: dict[str, Any] = {}
            for i in c0s:
                vals = data_cols[i]
                rd[col_letter(i)] = clean_value(vals[r]) if r < len(vals) else None
            rows_out.append(rd)
        next_row = start_row + len(rows_out)
        out.update({
            "start_row": start_row,
            "count": len(rows_out),
            "total_rows": nrows_total,
            "has_more": next_row < nrows_total,
            "next_start_row": next_row if next_row < nrows_total else None,
            "total_cols": ncols_total,
            "returned_cols": len(c0s),
            "cols_truncated": cols_truncated,
            "next_cols": next_cols,
            "columns": session.col_summary(wks, max_cols=max(1, len(c0s)), cols0=c0s),
            "rows": rows_out,
        })
        if cols_truncated:
            out["note"] = f"未传 cols，仅返回前 {len(c0s)}/{ncols_total} 列；后续列可传 cols 参数（参考 next_cols）分批读取"
        return out

    if action in ("configure_columns", "config_columns"):
        items = params.get("columns") or params.get("items") or []
        if not isinstance(items, list):
            raise OriginMcpError("configure_columns 需要 columns=[{'col':'B','designation':'Y','long_name':'Signal','units':'V'}, ...]")
        for it in items:
            if not isinstance(it, dict) or "col" not in it:
                raise OriginMcpError("configure_columns 每个元素需为含 'col' 键的字典")
            c0 = int(session.resolve_col(wks, it["col"]))
            if it.get("designation"):
                session.set_col_designation(wks, c0, str(it["designation"]))
            if it.get("long_name") is not None:
                wks.set_label(c0, str(it["long_name"]), "L")
            if it.get("units") is not None:
                wks.set_label(c0, str(it["units"]), "U")
            if it.get("comments") is not None:
                wks.set_label(c0, str(it["comments"]), "C")
        out["action"] = "configure_columns"
        out["columns"] = session.col_summary(wks, max_cols=min(int(wks.cols), 60))
        out["n_cols"] = int(wks.cols)
        out["n_rows"] = int(wks.rows)
        return out

    if action in ("set_formula", "formula"):
        col_ref = params.get("col")
        formula = params.get("formula")
        if col_ref is None or not formula:
            raise OriginMcpError("set_formula 需要 col（列引用）和 formula（如 'A*2+1' 或 'col(A)*sin(col(B))'）")
        c0: int
        try:
            resolved = session.resolve_col(wks, col_ref)
            if resolved == "#":
                raise OriginMcpError("不能对行号 '#' 设置列公式")
            c0 = int(resolved)
        except OriginMcpError:
            # Column not yet present: auto-create by column letter ('D', 'AA') or 1-based index (4, '4')
            c0 = _col_ref_to_new_index0(col_ref)
            needed_cols = c0 + 1
            if int(wks.cols) < needed_cols:
                wks.cols = needed_cols
        letter = col_letter(c0)
        try:
            wks.set_formula(letter, str(formula))
        except Exception:
            wks.obj[c0].SetStrProp("formula", str(formula))
        session.set_col_designation(wks, c0, "Y")
        vals = wks.to_list(c0)
        out["col"] = letter
        out["formula"] = str(formula)
        out["preview"] = [clean_value(v) for v in vals[:8]]
    elif action in ("set_designation", "designations"):
        designation = params.get("designation")
        cols_ref = params.get("cols") if params.get("cols") is not None else params.get("col")
        if designation is None or cols_ref is None:
            raise OriginMcpError("set_designation 需要 designation（X/Y/Z/YErr/XErr/Label/Group/None）和 col 或 cols")
        if not isinstance(cols_ref, list):
            cols_ref = [cols_ref]
        changed = []
        for r in cols_ref:
            c0 = int(session.resolve_col(wks, r))
            session.set_col_designation(wks, c0, str(designation))
            changed.append({"col": col_letter(c0), "designation": normalize_designation(str(designation))})
        out["changed"] = changed
    elif action in ("set_labels", "rename", "set_label"):
        if params.get("col") is not None:
            items = [{"col": params["col"], "long_name": params.get("long_name"), "units": params.get("units"), "comments": params.get("comments")}]
        else:
            items = params.get("items") or []
        if not items:
            raise OriginMcpError("set_labels 需要 col（配合 long_name/units/comments）或非空 items 列表")
        for it in items:
            c0 = int(session.resolve_col(wks, it["col"]))
            if it.get("long_name") is not None:
                wks.set_label(c0, str(it["long_name"]), "L")
            if it.get("units") is not None:
                wks.set_label(c0, str(it["units"]), "U")
            if it.get("comments") is not None:
                wks.set_label(c0, str(it["comments"]), "C")
        out["columns"] = session.col_summary(wks, max_cols=min(int(wks.cols), 60))
    elif action in ("delete_columns", "del_cols"):
        cols_ref = params.get("cols") if isinstance(params.get("cols"), list) else [params.get("col") or params.get("cols")]
        c0s = sorted({int(session.resolve_col(wks, r)) for r in cols_ref if r is not None}, reverse=True)
        if not c0s:
            raise OriginMcpError("delete_columns 需要 col 或 cols 指定要删除的列")
        for c0 in c0s:
            wks.del_col(c0, 1)
        out["deleted_count"] = len(c0s)
        out["n_cols_now"] = int(wks.cols)
        out["columns"] = session.col_summary(wks, max_cols=min(int(wks.cols), 60))
    elif action in ("clear", "clear_data"):
        wks.clear()
        out["n_rows"] = int(wks.rows)
    elif action in ("activate",):
        wks.activate()
        out["activated"] = True
    elif action in ("sort",):
        keys = params.get("by") or params.get("cols") or params.get("col")
        if not isinstance(keys, list):
            keys = [keys]
        c0s = [int(session.resolve_col(wks, k)) for k in keys if k is not None]
        if not c0s:
            raise OriginMcpError("sort 需要 by/col 指定排序列")
        desc = 1 if str(params.get("order") or "asc").casefold().startswith("desc") else 0
        before_first = [clean_value(v) for v in wks.to_list(c0s[0])[:5]]
        ncols = int(wks.cols)
        nrows = int(wks.rows)
        cols_data = [list(wks.to_list(c)) for c in range(ncols)]
        idx = list(range(nrows))

        def _row_key(r: int) -> tuple:
            key: list[Any] = []
            for c0 in c0s:
                v = cols_data[c0][r] if r < len(cols_data[c0]) else None
                try:
                    fv = float(v)
                    key.append((0, fv))
                except (TypeError, ValueError):
                    key.append((1, str(v) if v is not None else ""))
            return tuple(key)

        idx.sort(key=_row_key, reverse=bool(desc))
        for c in range(ncols):
            col_vals = cols_data[c]
            reordered = [col_vals[r] if r < len(col_vals) else None for r in idx]
            wks.from_list(c, reordered)
        after_vals = [clean_value(v) for v in wks.to_list(c0s[0])[:10]]
        out["executed"] = True
        out["sort_method"] = "stable_row_permutation"
        out["by_cols"] = [col_letter(c) for c in c0s]
        out["order"] = "descend" if desc else "ascend"
        out["before_first"] = before_first
        out["after_first"] = after_vals
    else:
        raise OriginMcpError(
            f"未知工作表操作 action='{action}'",
            hint="可选: read, configure_columns, set_formula, set_designation, set_labels, delete_columns, add_sheet, clear, activate, sort",
        )

    out["n_cols"] = int(wks.cols)
    out["n_rows"] = int(wks.rows)
    return out
