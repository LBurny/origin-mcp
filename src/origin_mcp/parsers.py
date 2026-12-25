from __future__ import annotations

import csv
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from .errors import OriginMcpError

DESIGNATIONS = ("X", "Y", "Z", "YErr", "XErr", "Label", "Group", "None")

_DESIGNATION_ALIASES = {
    "x": "X",
    "y": "Y",
    "z": "Z",
    "yerr": "YErr",
    "y_err": "YErr",
    "y-error": "YErr",
    "y error": "YErr",
    "y误差": "YErr",
    "y误差棒": "YErr",
    "误差": "YErr",
    "误差棒": "YErr",
    "error": "YErr",
    "err": "YErr",
    "ed": "YErr",
    "e": "YErr",
    "xerr": "XErr",
    "x_err": "XErr",
    "x-error": "XErr",
    "x误差": "XErr",
    "m": "XErr",
    "label": "Label",
    "labels": "Label",
    "l": "Label",
    "标签": "Label",
    "group": "Group",
    "g": "Group",
    "分组": "Group",
    "none": "None",
    "n": "None",
    "ignore": "None",
    "disregard": "None",
    "": "None",
    "无": "None",
    "忽略": "None",
}

_MISSING_TOKENS = {"", "--", "nan", "na", "n/a", "null", "none", "missing"}

_DELIMITER_ALIASES = {
    "auto": "auto",
    "\\t": "\t",
    "tab": "\t",
    "tabs": "\t",
    ",": ",",
    "comma": ",",
    ";": ";",
    "semicolon": ";",
    "|": "|",
    "pipe": "|",
    "space": " ",
    "spaces": " ",
    "whitespace": " ",
}


def normalize_delimiter(delimiter: Any) -> str:
    """Normalize user-facing delimiter aliases ('tab', '\\\\t', 'comma', ...) to real chars."""
    if delimiter is None:
        return "auto"
    raw = str(delimiter)
    low = raw.strip().casefold()
    if low in _DELIMITER_ALIASES:
        return _DELIMITER_ALIASES[low]
    if raw and all(ch == " " for ch in raw):
        return " "
    if len(raw) == 1:
        return raw
    raise OriginMcpError(
        f"无法识别的分隔符 delimiter='{delimiter}'",
        hint="支持 auto、逗号(, / comma)、制表符(\\t / tab)、分号(;)、竖线(|)、空格(space) 或单个字符",
    )


def normalize_designation(value: str) -> str:
    if not isinstance(value, str):
        raise OriginMcpError(
            f"列类型 designation 必须是字符串，收到 {type(value).__name__}",
            hint=f"可选值: {', '.join(DESIGNATIONS)}",
        )
    key = value.strip().casefold()
    if key in _DESIGNATION_ALIASES:
        return _DESIGNATION_ALIASES[key]
    for d in DESIGNATIONS:
        if d.casefold() == key:
            return d
    raise OriginMcpError(
        f"无法识别的列类型 designation: '{value}'",
        hint=f"支持: {', '.join(DESIGNATIONS)}（也接受 Y误差/E、XErr/M、Label/L、Group 等别名）",
    )


def column_letter(index0: int) -> str:
    if index0 < 0:
        raise ValueError("index0 must be >= 0")
    n = index0 + 1
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _parse_cell(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, (int, float)):
        f = float(raw)
        return None if (math.isnan(f) or math.isinf(f)) else f
    s = str(raw).strip()
    if s.casefold() in _MISSING_TOKENS:
        return None
    try:
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except ValueError:
        return s


def _is_numeric_cell(raw: Any) -> bool:
    v = _parse_cell(raw)
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _split_line(line: str, delimiter: str) -> list[str]:
    if delimiter == " ":
        return line.strip().split()
    if delimiter in (",", "\t", ";", "|"):
        return next(csv.reader([line], delimiter=delimiter))
    return next(csv.reader([line], delimiter=delimiter[0]))


def _detect_delimiter(lines: list[str]) -> str:
    candidates = ["\t", ",", ";", "|", " "]
    best = ","
    best_score = (-1.0, -1)
    sample = lines[: min(len(lines), 30)]
    for delim in candidates:
        counts = [len(_split_line(l, delim)) for l in sample]
        if not counts:
            continue
        max_c = max(counts)
        if max_c < 2:
            continue
        # Mode count and fraction of rows matching mode
        mode_count = max(set(counts), key=lambda c: counts.count(c))
        if mode_count < 2:
            continue
        frac = sum(1 for c in counts if c == mode_count) / len(counts)
        # Prefer exact consistency, then tab/comma natural priority, then wider columns
        priority = {",": 4, "\t": 5, ";": 3, "|": 2, " ": 1}[delim]
        score = (frac, mode_count * 10 + priority)
        if score > best_score:
            best_score = score
            best = delim
    return best


def _dedup_headers(names: list[str], width: int) -> list[str]:
    out: list[str] = []
    seen: dict[str, int] = {}
    for i in range(width):
        raw = names[i] if i < len(names) else ""
        base = str(raw).strip() if raw is not None and str(raw).strip() else f"Col{i + 1}"
        key = base.casefold()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            base = f"{base}_{seen[key]}"
        out.append(base)
    return out


def parse_delimited_text(
    text: str,
    *,
    delimiter: str = "auto",
    skip_rows: int = 0,
    header_row: int | str = "auto",
    comment_prefixes: tuple[str, ...] = ("#",),
) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise OriginMcpError("表格文本为空", hint="提供至少一行表头或数据，或用 columns 传数组")
    if skip_rows < 0:
        raise OriginMcpError("skip_rows 必须 >= 0")
    delimiter = normalize_delimiter(delimiter)

    clean_lines: list[str] = []
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.lstrip("\ufeff")
        stripped = line.strip()
        if not stripped:
            continue
        if any(stripped.startswith(p) for p in comment_prefixes if p):
            continue
        clean_lines.append(line)

    header_names: list[str] | None = None
    if isinstance(header_row, int) and not isinstance(header_row, bool):
        h = header_row
        if h == -1:
            body_lines = clean_lines[skip_rows:]
        elif h >= 0:
            # skip_rows skips leading non-empty/non-comment lines BEFORE interpreting header_row
            remaining = clean_lines[skip_rows:]
            if h >= len(remaining):
                raise OriginMcpError(
                    f"header_row={h} 超出可用行数（共 {len(remaining)} 个非空非注释行"
                    + (f"，已跳过 skip_rows={skip_rows}" if skip_rows else "")
                    + "）",
                    hint="检查 header_row 或 skip_rows 设置",
                )
            if delimiter == "auto":
                delimiter = _detect_delimiter(remaining[h:])
            header_names = _split_line(remaining[h], delimiter)
            body_lines = remaining[h + 1 :]
        else:
            raise OriginMcpError("header_row 只能为 'auto'、-1 或非负整数")
    elif header_row == "auto":
        body_lines = clean_lines[skip_rows:]
    else:
        raise OriginMcpError(
            "header_row 只能为 'auto'、-1 或非负整数",
            hint="auto=自动识别表头；-1=强制无表头；0=首行为表头；1=第2个非注释行为表头",
        )

    if not body_lines:
        raise OriginMcpError("跳过开头行后没有剩余数据行", hint="减小 skip_rows 或检查文件内容")
    if delimiter == "auto":
        delim_source = ([clean_lines[header_row]] if header_names is not None else []) + body_lines
        delimiter = _detect_delimiter(delim_source)

    parsed_body = [_split_line(l, delimiter) for l in body_lines]
    parsed_body = [r for r in parsed_body if any(str(c).strip() for c in r)]
    if not parsed_body:
        raise OriginMcpError("解析后没有有效数据行", hint="检查文件分隔符、skip_rows 或表头设置")

    if header_names is None and header_row == "auto":
        first = [_parse_cell(c) for c in parsed_body[0]]
        first_non_num = sum(1 for v in first if v is not None and not isinstance(v, (int, float)))
        next_non_num = 0
        if len(parsed_body) > 1:
            nxt = [_parse_cell(c) for c in parsed_body[1]]
            next_non_num = sum(1 for v in nxt if v is not None and not isinstance(v, (int, float)))
        if first_non_num > 0 and first_non_num > next_non_num:
            header_names = [str(c).strip() for c in parsed_body[0]]
            parsed_body = parsed_body[1:]

    if not parsed_body:
        raise OriginMcpError("解析表头后没有剩余数据行", hint="检查是否误将数据行识别成了表头，可显式传 has_header=False 或 header_row=-1")
    width = max([len(header_names) if header_names else 0] + [len(r) for r in parsed_body])
    if width == 0:
        raise OriginMcpError("解析后没有有效列", hint="检查文件分隔符、skip_rows 或表头设置")
    headers = _dedup_headers(header_names or [], width)
    columns: list[list[Any]] = []
    for c in range(width):
        col = [_parse_cell(r[c]) if c < len(r) else None for r in parsed_body]
        columns.append(col)
    return {
        "headers": headers,
        "columns": columns,
        "n_rows": len(parsed_body),
        "delimiter": "\\t" if delimiter == "\t" else delimiter,
    }


def read_data_file(
    path: str | Path,
    *,
    sheet: int | str = 0,
    delimiter: str = "auto",
    skip_rows: int = 0,
    header_row: int | str = "auto",
    encoding: str = "auto",
) -> dict[str, Any]:
    p = Path(path).expanduser()
    if not p.exists() or not p.is_file():
        raise OriginMcpError(
            f"数据文件不存在: {p}",
            hint="检查路径是否正确（建议使用完整绝对路径），或先用 ls/文件管理器确认文件位置",
        )
    ext = p.suffix.lower()
    delimiter = normalize_delimiter(delimiter)
    try:
        if ext in (".csv", ".tsv", ".txt", ".dat", ".asc", ".prn"):
            if delimiter == "auto" and ext == ".csv":
                delim_arg = ","
            elif delimiter == "auto" and ext == ".tsv":
                delim_arg = "\t"
            else:
                delim_arg = delimiter
            text = _read_text_auto(p, encoding)
            return parse_delimited_text(
                text, delimiter=delim_arg, skip_rows=skip_rows, header_row=header_row
            )
        if ext in (".xlsx", ".xlsm"):
            import openpyxl

            wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
            try:
                names = wb.sheetnames
                if isinstance(sheet, str) and not sheet.lstrip("-").isdigit():
                    if sheet not in names:
                        raise OriginMcpError(
                            f"Excel 中不存在工作表 '{sheet}'",
                            hint=f"该文件包含的工作表: {', '.join(names)}",
                        )
                    ws = wb[sheet]
                    used_sheet: str | int = sheet
                else:
                    idx = int(sheet)
                    if idx < 0 or idx >= len(names):
                        raise OriginMcpError(
                            f"Excel 工作表序号 {idx} 超出范围（共 {len(names)} 个工作表）",
                            hint=f"可用工作表: {', '.join(f'{i}:{n}' for i, n in enumerate(names))}",
                        )
                    ws = wb[names[idx]]
                    used_sheet = names[idx]
                rows_raw = []
                for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if r_idx < skip_rows:
                        continue
                    if all(v is None for v in row):
                        continue
                    rows_raw.append(["" if v is None else v for v in row])
            finally:
                wb.close()
            if not rows_raw:
                raise OriginMcpError(f"Excel 工作表 '{used_sheet}' 没有数据行")
            lines = [",".join('"' + str(v).replace('"', '""') + '"' if ("," in str(v) or '"' in str(v)) else str(v) for v in r) for r in rows_raw]
            parsed = parse_delimited_text("\n".join(lines), delimiter=",", header_row=header_row)
            parsed["excel_sheet"] = used_sheet
            return parsed
        if ext == ".xls":
            raise OriginMcpError(
                "旧版 .xls 文件建议由 Origin 原生数据连接器导入",
                hint="调用 origin_import_file 时传 native=True 即可直接导入 .xls，或将文件另存为 .xlsx",
            )
        if ext == ".npy":
            arr = np.load(p, allow_pickle=False)
            return _from_array(arr)
        if ext == ".npz":
            with np.load(p, allow_pickle=False) as npz:
                keys = sorted(npz.files)
                if not keys:
                    raise OriginMcpError(f"NPZ 文件为空: {p}")
                cols = []
                headers = []
                max_n = 0
                for k in keys:
                    a = np.asarray(npz[k]).reshape(-1)
                    max_n = max(max_n, len(a))
                    headers.append(k)
                    cols.append(a.tolist())
                out_cols = []
                for c in cols:
                    padded = list(c) + [None] * (max_n - len(c))
                    out_cols.append([_parse_cell(v) for v in padded])
                return {"headers": headers, "columns": out_cols, "n_rows": max_n}
    except OriginMcpError:
        raise
    except Exception as exc:
        raise OriginMcpError(
            f"读取数据文件失败 ({p.name}): {exc}",
            hint="可尝试指定 encoding（如 gbk / utf-8）、delimiter（如 , 或 \\t）、skip_rows/header_row；复杂仪器文件可尝试 native=True 让 Origin 导入",
        ) from exc
    raise OriginMcpError(
        f"不支持的文件扩展名 '{ext}'",
        hint="支持 .csv/.tsv/.txt/.dat/.asc/.xlsx/.xlsm/.npy/.npz；.xls 请用 native=True",
    )


def _read_text_auto(p: Path, encoding: str) -> str:
    raw = p.read_bytes()
    if encoding and encoding != "auto":
        return raw.decode(encoding)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252", "latin1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _from_array(arr: np.ndarray) -> dict[str, Any]:
    a = np.asarray(arr)
    if a.ndim == 1:
        a = a.reshape(-1, 1)
    elif a.ndim != 2:
        raise OriginMcpError(f"数组维度 {a.ndim} 不支持", hint=".npy 请使用 1D 或 2D 数组")
    cols: list[list[Any]] = []
    for c in range(a.shape[1]):
        col = [_parse_cell(x) for x in a[:, c].tolist()]
        cols.append(col)
    return {
        "headers": [f"Col{i + 1}" for i in range(a.shape[1])],
        "columns": cols,
        "n_rows": int(a.shape[0]),
    }


def columns_from_input(
    columns: list[dict[str, Any]] | dict[str, Any] | None,
    table_text: str | None,
    *,
    has_header: bool | str = "auto",
    delimiter: str = "auto",
) -> tuple[list[dict[str, Any]], list[list[Any]]]:
    if (columns is None) == (table_text is None):
        raise OriginMcpError(
            "必须且只能提供 columns 或 table_text 其中一个",
            hint='示例: columns=[{"name":"Time","values":[1,2,3],"designation":"X"},{"name":"Signal","values":[2,4,6]}]，或 table_text="Time,Signal\\n1,2\\n2,4"',
        )

    if table_text is not None:
        if isinstance(has_header, bool):
            hr: int | str = 0 if has_header else -1
        else:
            hr = "auto"
        parsed = parse_delimited_text(table_text, delimiter=delimiter, header_row=hr)
        headers = parsed["headers"]
        specs = []
        for i, h in enumerate(headers):
            specs.append(
                {
                    "name": h if _is_valid_short_hint(h) else "",
                    "long_name": h,
                    "units": "",
                    "designation": "X" if i == 0 else "Y",
                }
            )
        return specs, parsed["columns"]

    raw_specs: list[dict[str, Any]] = []
    if isinstance(columns, dict):
        for k, v in columns.items():
            if isinstance(v, dict):
                item = dict(v)
                item.setdefault("name", k)
            else:
                item = {"name": k, "values": v}
            raw_specs.append(item)
    elif isinstance(columns, list):
        for item in columns:
            if not isinstance(item, dict):
                raise OriginMcpError("columns 列表中的每一项必须是对象", hint='每项格式: {"values": [...], "name": "...", "designation": "Y"}')
            raw_specs.append(dict(item))
    else:
        raise OriginMcpError("columns 必须是列表或字典", hint='如 [{"values":[1,2,3],"designation":"X"}] 或 {"x":[1,2,3],"y":[2,4,6]}')

    if not raw_specs:
        raise OriginMcpError("columns 为空", hint="至少提供一列非空数据")

    specs_out: list[dict[str, Any]] = []
    cols_out: list[list[Any]] = []
    for i, item in enumerate(raw_specs):
        vals = item.get("values", item.get("data"))
        if vals is None or not isinstance(vals, (list, tuple)) or len(vals) == 0:
            raise OriginMcpError(f"第 {i + 1} 列缺少非空的 values 数组", hint="为每列提供非空 values 列表")
        name = str(item.get("name") or "")
        long_name = item.get("long_name")
        if long_name is None:
            long_name = name
        desig_raw = item.get("designation")
        designation = normalize_designation(desig_raw) if desig_raw is not None else ("X" if i == 0 else "Y")
        specs_out.append(
            {
                "name": name if _is_valid_short_hint(name) else "",
                "long_name": str(long_name or ""),
                "units": str(item.get("units") or ""),
                "comments": str(item.get("comments") or ""),
                "designation": designation,
            }
        )
        cols_out.append([_parse_cell(v) for v in vals])

    max_len = max(len(c) for c in cols_out)
    for c in cols_out:
        if len(c) < max_len:
            c.extend([None] * (max_len - len(c)))
    return specs_out, cols_out


def _is_valid_short_hint(s: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_]\w{0,20}", s or "")) and "_" not in s
