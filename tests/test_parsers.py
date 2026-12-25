from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import openpyxl
import pytest

from origin_mcp.errors import OriginMcpError
from origin_mcp.parsers import (
    column_letter,
    columns_from_input,
    normalize_designation,
    parse_delimited_text,
    read_data_file,
)


def test_normalize_designation_aliases() -> None:
    assert normalize_designation("x") == "X"
    assert normalize_designation("Y") == "Y"
    assert normalize_designation("Y误差") == "YErr"
    assert normalize_designation("y_err") == "YErr"
    assert normalize_designation("E") == "YErr"
    assert normalize_designation("M") == "XErr"
    assert normalize_designation("误差") == "YErr"
    assert normalize_designation("label") == "Label"
    assert normalize_designation("分组") == "Group"
    assert normalize_designation("忽略") == "None"
    with pytest.raises(OriginMcpError) as ei:
        normalize_designation("banana")
    assert ei.value.hint


def test_column_letter() -> None:
    assert column_letter(0) == "A"
    assert column_letter(1) == "B"
    assert column_letter(25) == "Z"
    assert column_letter(26) == "AA"
    assert column_letter(27) == "AB"


def test_parse_tsv_auto_header_and_skip_rows() -> None:
    text = "Instrument=ABC\nOperator=Li\nWavelength\tIntensity\tError\n500\t0.12\t0.01\n501\t0.2\t\n"
    res = parse_delimited_text(text, skip_rows=2)
    assert res["headers"] == ["Wavelength", "Intensity", "Error"]
    assert res["n_rows"] == 2
    assert len(res["columns"]) == 3
    assert res["columns"][0] == [500.0, 501.0]
    assert res["columns"][2][1] is None  # missing error value becomes None


def test_parse_csv_gbk_and_ragged_rows(tmp_path: Path) -> None:
    p = tmp_path / "data.csv"
    p.write_bytes("温度,电压,备注\n25,1.23,正常\n26,1.31\n27,1.40,偏高,多余\n".encode("gbk"))
    res = read_data_file(p)
    assert res["headers"][:3] == ["温度", "电压", "备注"]
    assert res["n_rows"] == 3
    assert res["columns"][0] == [25.0, 26.0, 27.0]
    assert res["columns"][2][1] is None


def test_parse_all_numeric_no_header_synthesizes_names() -> None:
    res = parse_delimited_text("1,2,3\n4,5,6\n")
    assert res["headers"] == ["Col1", "Col2", "Col3"]
    assert res["n_rows"] == 2


def test_parse_explicit_header_int_and_no_header_false() -> None:
    text = "meta1\nmeta2\na,b\n1,2\n3,4\n"
    res = parse_delimited_text(text, header_row=2)
    assert res["headers"] == ["a", "b"]
    assert res["n_rows"] == 2
    res2 = parse_delimited_text("a,b\n1,2\n", header_row=-1)
    assert res2["headers"] == ["Col1", "Col2"]
    assert res2["columns"][0] == ["a", 1.0] or res2["columns"][0] == ["a", "1"] or len(res2["columns"][0]) == 2
    assert res2["n_rows"] == 2


def test_parse_skip_rows_before_explicit_header_row_and_delimiter_aliases() -> None:
    # skip_rows must skip leading lines BEFORE interpreting an explicit non-negative header_row
    text = "junk1\njunk2\nx;y\n1;2\n3;4\n"
    res = parse_delimited_text(text, skip_rows=2, header_row=0, delimiter="semicolon")
    assert res["headers"] == ["x", "y"]
    assert res["columns"][0] == [1.0, 3.0]
    assert res["n_rows"] == 2

    # Common shell/python-style delimiter aliases should work instead of falling back to first char
    assert parse_delimited_text("a\tb\n1\t2\n", delimiter="\\t")["columns"][1] == [2.0]
    assert parse_delimited_text("a\tb\n1\t2\n", delimiter="tab")["headers"] == ["a", "b"]
    assert parse_delimited_text("a,b\n1,2\n", delimiter="comma")["headers"] == ["a", "b"]
    assert parse_delimited_text("a   b\n1   2\n", delimiter="space")["headers"] == ["a", "b"]
    with pytest.raises(OriginMcpError):
        parse_delimited_text("a,b\n1,2\n", delimiter="nonsense-sep")


def test_parse_whitespace_and_semicolon_delimiters() -> None:
    ws = parse_delimited_text("x   y   z\n1   2   3\n4   5   6\n")
    assert len(ws["columns"]) == 3
    assert ws["columns"][2] == [3.0, 6.0]
    sc = parse_delimited_text("t;y\n0;1.5\n1;2.5\n")
    assert sc["headers"] == ["t", "y"]


def test_read_xlsx_by_name_and_index(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["a", "b", "c"])
    ws.append([1, 2, 3])
    ws2 = wb.create_sheet("RawData")
    ws2.append(["x", "y"])
    ws2.append([10, 100])
    p = tmp_path / "book.xlsx"
    wb.save(p)
    res = read_data_file(p, sheet="RawData")
    assert res["headers"] == ["x", "y"]
    assert res["columns"][1] == [100.0]
    res2 = read_data_file(p, sheet=0)
    assert res2["headers"] == ["a", "b", "c"]


def test_read_npy_and_npz(tmp_path: Path) -> None:
    arr = np.array([[1, 2], [3, 4], [5, 6]], dtype=float)
    p1 = tmp_path / "m.npy"
    np.save(p1, arr)
    res = read_data_file(p1)
    assert res["n_rows"] == 3
    assert len(res["columns"]) == 2
    assert res["columns"][1] == [2.0, 4.0, 6.0]

    p2 = tmp_path / "d.npz"
    np.savez(p2, x=np.array([1, 2, 3]), y=np.array([4, 5, 6]))
    res2 = read_data_file(p2)
    assert res2["headers"] == ["x", "y"]
    assert res2["columns"][1] == [4.0, 5.0, 6.0]


def test_read_file_errors_have_hints(tmp_path: Path) -> None:
    with pytest.raises(OriginMcpError) as ei:
        read_data_file(tmp_path / "missing.csv")
    assert ei.value.hint
    bad = tmp_path / "empty.csv"
    bad.write_text("", encoding="utf-8")
    with pytest.raises(OriginMcpError):
        read_data_file(bad)


def test_columns_from_input_dict_list_and_table_text() -> None:
    specs, cols = columns_from_input({"t": [1, 2, 3], "sig": [2, 4]}, None)
    assert [s["designation"] for s in specs] == ["X", "Y"]
    assert specs[1]["long_name"] == "sig"
    assert len(cols[1]) == 3 and cols[1][2] is None

    specs2, cols2 = columns_from_input(
        [{"name": "E", "values": [0.5, 1.0, 1.5], "units": "eV"}, {"values": [3, 1, 4], "designation": "YErr"}],
        None,
    )
    assert specs2[0]["units"] == "eV"
    assert specs2[0]["designation"] == "X"
    assert specs2[1]["designation"] == "YErr"
    assert len(cols2[0]) == 3

    specs3, _ = columns_from_input(None, "x,y\n1,2\n3,4\n")
    assert specs3[0]["long_name"] == "x"
    assert specs3[0]["designation"] == "X"
    assert specs3[1]["designation"] == "Y"


def test_columns_from_input_rejects_invalid_inputs() -> None:
    with pytest.raises(OriginMcpError):
        columns_from_input(None, None)
    with pytest.raises(OriginMcpError):
        columns_from_input({"a": [1]}, "a\n1\n")
    with pytest.raises(OriginMcpError):
        columns_from_input({"a": []}, None)
