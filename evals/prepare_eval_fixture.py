"""Build deterministic fixture Origin project (.opju) and evaluation.xml.

Run once (uses a dedicated hidden mode='new' Origin instance that it closes cleanly at the end;
never touches pre-existing user Origin instances):
    .venv/Scripts/python.exe evals/prepare_eval_fixture.py

Outputs:
  - evals/fixtures/origin_mcp_eval_fixture.opju  (deterministic data, sheets, matrix, graphs)
  - evals/evaluation.xml                        (10 multi-hop read-only, independent QA pairs)
  - evals/fixture_manifest.json                 (sheet refs, graph/matrix names, dynamic query params)

Ground-truth answers are NOT hand-typed: they are computed by the exact canonical
read-only solver `solve_qa` in run_evals.py executing real read-only MCP tools,
then cross-checked with fixture uniqueness/non-trivial invariants before writing XML.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import os
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from origin_mcp.bridge import OriginBridge
from origin_mcp.server import create_server
from origin_mcp.watchdog import origin_pids

HERE = Path(__file__).resolve().parent
FIX_DIR = HERE / "fixtures"
OPJU_PATH = FIX_DIR / "origin_mcp_eval_fixture.opju"


def _load_run_evals_module() -> Any:
    spec = importlib.util.spec_from_file_location("origin_mcp_run_evals_for_fixture", HERE / "run_evals.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


reval = _load_run_evals_module()
solve_qa = reval.solve_qa
ReadOnlyMCPExecutor = reval.ReadOnlyMCPExecutor


async def call_json(server: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    res = await server.call_tool(name, args)
    if getattr(res, "is_error", False):
        txt = "\n".join(c.text for c in res.content if getattr(c, "type", None) == "text")
        raise RuntimeError(f"{name} failed: {txt}")
    if res.structured_content is None:
        raise RuntimeError(f"{name} returned no structured content")
    return res.structured_content


MONTH_DATA = {
    "Jan_Data": (
        [15, 18, 22, 19, 25, 30, 28, 24, 20, 16],
        [45, 43, 40, 42, 38, 35, 36, 39, 44, 46],
    ),
    "Feb_Data": (
        [12, 14, 17, 21, 19, 23, 27, 26, 22, 18],
        [50, 48, 47, 45, 46, 44, 42, 43, 49, 51],
    ),
    "Mar_Data": (
        [20, 23, 26, 29, 31, 30, 28, 25, 24, 22],
        [40, 42, 45, 50, 55, 53, 48, 44, 41, 39],
    ),
    "Apr_Data": (
        [24, 26, 27, 28, 32, 34, 33, 30, 29, 27],
        [55, 56, 58, 60, 62, 61, 59, 57, 54, 52],
    ),
}

TEMPLATE_QUERY_CANDIDATES = ("line", "scatter", "plot", "")
FIT_PARAM_CANDIDATES = [
    ("ExpDec", ["y0", "A1", "A2"]),
    ("ExpDec", ["y0", "A1", "A2", "A3"]),
    ("ExpDec", ["y0", "A1", "t1"]),
    ("Gauss", ["y0", "xc", "w", "A"]),
    ("Lorentz", ["y0", "xc", "w", "A"]),
    ("ExpGrow", ["y0"]),
    ("Logistic", ["A1", "A2", "x0", "dx"]),
]


async def main() -> None:
    pre_pids = set(origin_pids())
    os.environ["ORIGIN_MCP_MODE"] = "new"
    bridge = OriginBridge()
    server = create_server(bridge=bridge)
    FIX_DIR.mkdir(parents=True, exist_ok=True)

    try:
        st = await bridge.call("session.action", {"action": "connect", "mode": "new", "visible": False}, timeout=180.0)
        assert st["owned"] and st["origin_pid"] not in pre_pids, f"Expected new owned Origin, got {st}"

        # 1. Workbook ThermoBook: default sheet '1' cleared to blank, plus 4 monthly sheets
        th0 = await call_json(server, "origin_write_data", {
            "columns": [{"name": "Temp", "values": [99, 98, 97], "designation": "Y"}],
            "book_long_name": "ThermoBook",
        })
        th_short = th0["book_name"]
        await bridge.call("labtalk.exec", {"script": f"win -r {th_short} ThermoBook;"}, timeout=30)
        tb_default = await call_json(server, "origin_sheet_ops", {
            "action": "clear", "sheet_ref": "ThermoBook!1",
        })
        assert int(tb_default["n_rows"]) == 0, f"Default sheet should be cleared to 0 rows, got {tb_default}"

        sheet_refs: dict[str, str] = {"thermo_default": "ThermoBook!1"}
        for sname, (temps, rhs) in MONTH_DATA.items():
            w = await call_json(server, "origin_write_data", {
                "columns": [
                    {"name": "Day", "values": list(range(1, 11)), "designation": "X", "units": "day"},
                    {"name": "Temp", "values": temps, "designation": "Y", "units": "degC"},
                    {"name": "Rh", "values": rhs, "designation": "Y", "units": "%"},
                ],
                "mode": "new_sheet", "book": "ThermoBook", "sheet": sname,
            })
            assert w["sheet_name"] == sname, f"Expected sheet name {sname}, got {w['sheet_name']}"
            key = {"Jan_Data": "jan", "Feb_Data": "feb", "Mar_Data": "mar", "Apr_Data": "apr"}[sname]
            sheet_refs[key] = w["sheet_ref"]

        wl_books = await call_json(server, "origin_list_windows", {"kind": "workbook", "limit": 50})
        th_item = next(w for w in wl_books["items"] if w["name"] == "ThermoBook")
        th_sheets = list(th_item.get("sheet_names") or [])
        assert all(s in th_sheets for s in MONTH_DATA), f"list_windows sheet_names missing monthly sheets: {th_sheets}"

        # 2. Workbook SpecBook (60 rows, 5 columns) renamed to short name SpecBook
        wn = [100 + 15 * i for i in range(60)]
        peak_a = [round(120.0 * math.exp(-((100 + 15 * i - 400) / 90.0) ** 2) + 5.0 + ((i * 7) % 5), 3) for i in range(60)]
        peak_b = [round(95.0 * math.exp(-((100 + 15 * i - 700) / 110.0) ** 2) + 5.0 + ((i * 3) % 4), 3) for i in range(60)]
        sd = [2 + (i % 4) for i in range(60)]
        bg = [round(5.0 + 0.02 * (100 + 15 * i), 3) for i in range(60)]
        spec = await call_json(server, "origin_write_data", {
            "columns": [
                {"name": "Wavenumber", "values": wn, "designation": "X", "units": "cm-1"},
                {"name": "PeakA", "values": peak_a, "designation": "Y", "units": "counts"},
                {"name": "PeakB", "values": peak_b, "designation": "Y", "units": "mV"},
                {"name": "SD", "values": sd, "designation": "YErr", "units": "counts"},
                {"name": "Background", "values": bg, "designation": "Y", "units": "a.u."},
            ],
            "book_long_name": "SpecBook",
        })
        sb_name = spec["book_name"]
        await bridge.call("labtalk.exec", {"script": f"win -r {sb_name} SpecBook;"}, timeout=30)
        sb_ref = "SpecBook!1"
        sheet_refs["spec"] = sb_ref
        ins_spec = await call_json(server, "origin_inspect", {"target": "worksheet", "name": sb_ref})
        assert int(ins_spec["n_rows"]) == 60, f"SpecBook expected 60 rows, got {ins_spec['n_rows']}"
        pa_col = next(c for c in ins_spec["columns"] if c["long_name"] == "PeakA")
        assert pa_col["units"] == "counts", f"PeakA units expected 'counts', got {pa_col}"

        # 3. Matrix EvalGrid with exact xymap and dx*dy = 15
        mres = await call_json(server, "origin_write_matrix", {
            "data": [[1.5, -4.5, 3.25, 0.0], [7.75, 2.0, 12.25, 4.0], [-1.0, 8.5, 6.25, 9.75]],
            "name": "EvalGrid",
            "x_range": [10, 25],
            "y_range": [20, 26],
        })
        mref = mres["matrix_ref"]
        ins_m = await call_json(server, "origin_inspect", {"target": "matrix", "name": mref})
        assert list(ins_m["shape"]) == [3, 4], f"Matrix shape expected [3,4], got {ins_m['shape']}"
        assert all(abs(a - b) < 1e-9 for a, b in zip(ins_m["xymap"], [10, 25, 20, 26])), f"Unexpected xymap: {ins_m['xymap']}"

        # 4. Three graph windows: SpecMultiLayer (line + log10 double_y), SimpleScatter (1 layer, 1 plot), CompareLines (1 layer, 2 plots)
        g1 = await call_json(server, "origin_plot", {
            "plot_type": "line", "sheet_ref": sb_ref, "x": "A", "y": "B", "x_title": "Wavenumber (cm-1)", "y_title": "Intensity A", "preview": False,
        })
        g1_name = g1["graph_name"]
        await call_json(server, "origin_graph_layout", {
            "action": "double_y", "graph_name": g1_name, "sheet_ref": sb_ref, "x": "A", "y": "C", "curve_type": "l", "preview": False,
        })
        await bridge.call("labtalk.exec", {"script": f"win -r {g1_name} SpecMultiLayer;"}, timeout=30)
        await call_json(server, "origin_format", {
            "graph_name": "SpecMultiLayer", "layer": 1,
            "axes": {"x_title": "Wavenumber (cm-1)", "y_title": "Intensity A", "y_scale": "linear", "y_from": 0, "y_to": 150},
            "preview": False,
        })
        await call_json(server, "origin_format", {
            "graph_name": "SpecMultiLayer", "layer": 2,
            "axes": {"y_title": "Intensity B", "y_scale": "log10", "y_from": 1, "y_to": 1000},
            "preview": False,
        })
        ins_l2 = await call_json(server, "origin_inspect", {"target": "graph", "name": "SpecMultiLayer", "layer": 2})
        l2_obj = next(l for l in ins_l2["layers"] if l["layer"] == 2)
        assert l2_obj.get("y_scale") == "log10", f"Expected layer 2 y_scale='log10', got {l2_obj.get('y_scale')}"

        g2 = await call_json(server, "origin_plot", {
            "plot_type": "scatter", "sheet_ref": sb_ref, "x": "A", "y": "B", "x_title": "Voltage", "y_title": "Current", "preview": False,
        })
        await bridge.call("labtalk.exec", {"script": f"win -r {g2['graph_name']} SimpleScatter;"}, timeout=30)

        g3 = await call_json(server, "origin_plot", {
            "plot_type": "line", "sheet_ref": sb_ref, "x": "A", "y": ["B", "C"], "x_title": "Raman (cm-1)", "y_title": "Signal", "preview": False,
        })
        await bridge.call("labtalk.exec", {"script": f"win -r {g3['graph_name']} CompareLines;"}, timeout=30)
        ins_g3 = await call_json(server, "origin_inspect", {"target": "graph", "name": "CompareLines"})
        assert ins_g3["n_layers"] == 1 and ins_g3["layers"][0]["n_plots"] == 2

        # Dynamic query selection for Q3 (template paging) and Q4 (unique fit model lookup)
        template_query = None
        for cand in TEMPLATE_QUERY_CANDIDATES:
            p1 = await call_json(server, "origin_search_templates", {
                "query": cand, "limit": 20, "offset": 0, "include_internal": False,
            })
            p2 = await call_json(server, "origin_search_templates", {
                "query": cand, "limit": 20, "offset": 20, "include_internal": False,
            })
            if int(p1["total"]) > 25 and len(p2.get("items") or []) >= 1 and p1["items"] and p1["items"][0]["name"] != p2["items"][0]["name"]:
                template_query = cand
                break
        assert template_query is not None, "Could not find template query with total > 25 and non-empty page 2"

        fit_query = None
        fit_params: list[str] = []
        for qsub, params_req in FIT_PARAM_CANDIDATES:
            d = await call_json(server, "origin_fit", {"model": "list", "query": qsub})
            if d.get("has_more") is not False:
                continue
            matched = [
                m for m in (d.get("models") or [])
                if qsub.casefold() in str(m["name"]).casefold()
                and all(p in (m.get("params") or []) for p in params_req)
            ]
            if len(matched) == 1:
                fit_query, fit_params = qsub, list(params_req)
                break
        assert fit_query is not None, "Could not find a unique fit model query/param combination"

        # Save fixture project BEFORE read-only answer computation so active state is clean
        await call_json(server, "origin_project", {"action": "save_as", "file": str(OPJU_PATH)})
        assert OPJU_PATH.exists() and OPJU_PATH.stat().st_size > 10_000

        params_list_zh = "、".join(f"'{p}'" for p in fit_params)
        questions = [
            "工作簿 ThermoBook 中包含若干个工作表（其中有空白表）。请只用只读方式（如 origin_list_windows、origin_inspect、origin_sheet_ops(action='read')）发现它的所有工作表，跳过读取不到数值行的空白表，分别读取每个非空表中长名为 Temp 和 Rh 的列（先用列信息确认它们对应的列字母）。找出 Temp 平均值最低的那个工作表，计算该表中 Rh 列的最大值减去最小值（极差）。只回答极差这个整数。",
            "用只读方式查看工作簿 SpecBook 首个数据工作表的各列信息（origin_inspect 返回的 columns）。找到 designation 为 'YErr' 的列，将它代表的误差角色对应到内置绘图配方 requires 列表里使用的小写角色名（即 'yerr'）。统计内置绘图配方目录（origin_plot(plot_type='list') 或 origin://recipes）中，requires 同时包含角色 'y' 和 'yerr'，且 supports_multi_y 为 True 的配方共有多少个。只回答整数。",
            f"使用只读工具 origin_search_templates，以默认 include_internal=False、每页 limit=20、query='{template_query}' 分页搜索模板。分别读取第 1 页（offset=0）和第 2 页（offset=20）。第 2 页 items 中排在第一位的模板（即全部匹配结果里 1 基第 21 个）的精确 name（区分大小写）是什么？只回答该模板 name。",
            f"在 Origin 内置非线性拟合函数目录中（用 origin_fit 传 model='list' 检索，可用 query='{fit_query}' 筛选），找出函数名包含 '{fit_query}' 且 params 参数名列表同时包含 {params_list_zh} 的模型（满足条件的模型唯一）。只回答该函数的精确 name 字符串。",
            "在 Origin 当前工程中找出“总图层数大于 1、且至少有一个图层的 y_scale 为 'log10'”的那个图窗口（先用 origin_list_windows(kind='graph') 列出所有图，再用 origin_inspect 查看各图详情）。读取该图窗口该 log10 纵轴图层的 plots 列表，返回其中第一个元素（第 1 条曲线）的 data_range 字段原样字符串（即该曲线引用的源数据范围）。只回答该 data_range 字符串本身。",
            "在 SpecBook 工作簿的数据工作表中，先用列信息确认长名为 PeakA 和 Wavenumber 的列各对应哪个列字母。用 origin_sheet_ops(action='read') 按行分页读取（例如每次 max_rows=20 并用返回的 next_start_row 继续），取出 1 基行号第 11 行到第 20 行（含两端）共 10 个数据点；找出这 10 个点里 PeakA 数值最大的那一行，该行的 Wavenumber 值是多少？只回答该 Wavenumber 整数值（不带小数点）。",
            "当前工程里有一个矩阵对象。请通过 origin_list_windows(kind='matrix') 找到它，再用 origin_inspect(target='matrix', name=...) 读取其 shape 和 xymap（xymap 格式为 [x1, x2, y1, y2]）。假设 X、Y 方向均按格点均匀分布，X 方向步长 dx = (x2 - x1) / (列数 - 1)，Y 方向步长 dy = (y2 - y1) / (行数 - 1)，其中 shape = [行数, 列数]。请计算 dx * dy，只回答该数值（若是整数则不带小数点）。",
            "用 origin_inspect 查看图窗口 SimpleScatter 第 1 图层 plots 列表中第 1 条曲线（plot_index 为 0）的 data_range 字段（该曲线引用的源数据范围字符串，例如 [工作簿]工作表!(X列,Y列) 或类似格式，以实际返回为准）。从 data_range 中解析出该曲线使用的 Y 数据列（不要取 X 列），再只读检查该源工作表的 columns 信息，返回这个 Y 列的 units 字符串。只回答该 units 字符串本身。",
            "在 ThermoBook 工作簿的所有非空月度工作表中（跳过空白表），只读读取每张表的 Day 与 Temp 列（先用列信息确认对应列字母）。对每张表只保留 Day 数值为奇数的行，计算这些行的 Temp 最大值；再比较所有非空表的“奇数日最高温”，找出其中最高的那个工作表，用 origin_inspect 确认并返回它的 sheet_name。只回答该 sheet_name。",
            "用 origin_inspect 查看图窗口 SpecMultiLayer 第 1 图层的 y_title 原文（以实际读到的字符串为准）。同时阅读 MCP 资源 origin://cheatsheet 中的希腊字母转义规则，查出小写希腊字母 α（alpha）对应的 Origin 转义写法。将该图层 y_title 原文末尾的大写字母 'A' 替换为这个 α 转义字符串（其余字符、空格均保持不变），只回答替换后的完整字符串本身。",
        ]
        assert len(questions) == 10

        ex = ReadOnlyMCPExecutor(server)
        answers: list[str] = []
        for idx in range(1, 11):
            ex.reset_counter()
            a = await solve_qa(idx, ex, {
                "template_query": template_query,
                "fit_query": fit_query,
                "fit_params": fit_params,
            })
            print(f"Computed Q{idx} answer = {a!r} (tool_calls={ex.tool_calls})")
            answers.append(a)

        # Non-trivial cross-checks on computed answers and fixture invariants
        assert answers[0] == "9" and answers[0].isdigit()
        assert answers[1].isdigit() and int(answers[1]) > 0
        assert answers[2] and answers[2] != ""
        assert answers[3] and fit_query in answers[3]
        assert "[" in answers[4] and "!" in answers[4], f"Q5 data_range format unexpected: {answers[4]!r}"
        assert answers[5].isdigit()
        assert answers[6] == "15", f"Expected dx*dy == 15, got {answers[6]!r}"
        assert answers[7] == "counts", f"Q8 Y column units expected 'counts', got {answers[7]!r}"
        assert answers[8] in MONTH_DATA and answers[8] == "Apr_Data"
        assert answers[9] == "Intensity \\g(a)", f"Unexpected Q10: {answers[9]!r}"

        # Also verify SimpleScatter data_range resolves to PeakA (ensures Y not X parsed in Q8)
        ins_sc = await call_json(server, "origin_inspect", {"target": "graph", "name": "SimpleScatter"})
        dr_sc = ins_sc["layers"][0]["plots"][0]["data_range"]
        print(f"SimpleScatter plot0 data_range = {dr_sc!r}, SpecMultiLayer log10 data_range = {answers[4]!r}")
        sc_sref = reval._parse_source_sheet_from_data_range(dr_sc)
        sc_ycol = reval._parse_y_col_from_data_range(dr_sc)
        sc_cols = (await call_json(server, "origin_inspect", {"target": "worksheet", "name": sc_sref}))["columns"]
        sc_y_info = next(c for c in sc_cols if c["col"] == sc_ycol)
        assert sc_y_info["long_name"] == "PeakA" and sc_y_info["units"] == "counts", f"Q8 parsed wrong column: {sc_y_info}"

        # Write evaluation.xml
        root = ET.Element("evaluation")
        for q, a in zip(questions, answers):
            qp = ET.SubElement(root, "qa_pair")
            ET.SubElement(qp, "question").text = q
            ET.SubElement(qp, "answer").text = a
        ET.indent(root, space="  ")
        xml_path = HERE / "evaluation.xml"
        ET.ElementTree(root).write(xml_path, encoding="utf-8", xml_declaration=True)

        manifest = {
            "fixture_file": OPJU_PATH.relative_to(HERE.parent).as_posix(),
            "books": {"thermo": "ThermoBook", "spec": "SpecBook"},
            "sheets": sheet_refs,
            "matrix_ref": mref,
            "matrix_book": ins_m["book_name"],
            "graphs": {"multi": "SpecMultiLayer", "scatter": "SimpleScatter", "compare": "CompareLines"},
            "template_query": template_query,
            "fit_query": fit_query,
            "fit_params": fit_params,
            "expected_answers": {str(i + 1): a for i, a in enumerate(answers)},
        }
        (HERE / "fixture_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Fixture saved: {OPJU_PATH} ({OPJU_PATH.stat().st_size} bytes)")
        print("10 QA answers:", manifest["expected_answers"])
    finally:
        # Close ONLY our dedicated owned Origin instance cleanly (zero save prompt)
        try:
            await bridge.call("session.close_owned", {"confirm": True}, timeout=60.0)
        except Exception as exc:
            print("close_owned note:", exc)
        await bridge.aclose()
        os.environ.pop("ORIGIN_MCP_MODE", None)
        time.sleep(1.0)
        assert set(origin_pids()) == pre_pids, f"Origin PID set changed: {origin_pids()} vs {pre_pids}"


if __name__ == "__main__":
    asyncio.run(main())
