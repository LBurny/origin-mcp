"""Build deterministic fixture Origin project (.opju) and evaluation.xml.

Run once (uses a dedicated mode='new' Origin instance that it closes cleanly at the end;
never touches pre-existing user Origin instances):
    uv run python evals/prepare_eval_fixture.py

Outputs:
  - evals/fixtures/origin_mcp_eval_fixture.opju  (deterministic data, sheets, matrix, graphs)
  - evals/evaluation.xml                        (10 read-only, independent QA pairs)
  - evals/fixture_manifest.json                 (sheet refs, graph/matrix names for harness)
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from origin_mcp.bridge import OriginBridge
from origin_mcp.recipes import recipe_catalog
from origin_mcp.server import create_server
from origin_mcp.templates import search_templates
from origin_mcp.tools_session import _get_template_index
from origin_mcp.watchdog import origin_pids

HERE = Path(__file__).resolve().parent
FIX_DIR = HERE / "fixtures"
OPJU_PATH = FIX_DIR / "origin_mcp_eval_fixture.opju"


async def call_json(server, name: str, args: dict) -> dict:
    res = await server.call_tool(name, args)
    if res.structured_content is None:
        raise RuntimeError(f"{name} returned no structured content")
    return res.structured_content


async def main() -> None:
    pre_pids = set(origin_pids())
    os.environ["ORIGIN_MCP_MODE"] = "new"
    bridge = OriginBridge()
    server = create_server(bridge=bridge)
    FIX_DIR.mkdir(parents=True, exist_ok=True)

    try:
        st = await bridge.call("session.action", {"action": "connect", "mode": "new", "visible": True}, timeout=180.0)
        assert st["owned"] and st["origin_pid"] not in pre_pids

        # 1. Workbook ThermoBook: sheet '1' (intentionally left empty), 'Jan_Data', 'Feb_Data'
        th_jan = await call_json(server, "origin_write_data", {
            "columns": {
                "Day": list(range(1, 11)),
                "Temp": [15, 18, 22, 19, 25, 30, 28, 24, 20, 16],
            },
            "book_long_name": "ThermoBook",
        })
        tb_ref = th_jan["sheet_ref"]
        th_name = th_jan["book_name"]
        # Rename book short name to ThermoBook via LabTalk window rename
        await bridge.call("labtalk.exec", {"script": f'win -r {th_name} ThermoBook;'}, timeout=30)
        tb_name = th_name
        wl = await call_json(server, "origin_list_windows", {"kind": "workbook", "limit": 50})
        names = {w["name"] for w in wl["items"]}
        assert "ThermoBook" in names, f"Book rename to ThermoBook failed, books: {names}"
        tb_ref = "ThermoBook!1"

        s_jan = await call_json(server, "origin_write_data", {
            "columns": {"Day": list(range(1, 11)), "Temp": [15, 18, 22, 19, 25, 30, 28, 24, 20, 16]},
            "mode": "new_sheet", "book": "ThermoBook", "sheet": "Jan_Data",
        })
        jan_ref = s_jan["sheet_ref"]
        s_feb = await call_json(server, "origin_write_data", {
            "columns": {"Day": list(range(1, 11)), "Temp": [12, 14, 17, 21, 19, 23, 27, 26, 22, 18]},
            "mode": "new_sheet", "book": "ThermoBook", "sheet": "Feb_Data",
        })
        feb_ref = s_feb["sheet_ref"]

        # 2. Workbook SpecBook with deterministic numeric columns
        spec = await call_json(server, "origin_write_data", {
            "columns": [
                {"name": "Wavenumber", "values": [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000], "designation": "X", "units": "cm-1"},
                {"name": "PeakA", "values": [10, 20, 50, 90, 120, 85, 40, 22, 15, 8], "designation": "Y"},
                {"name": "PeakB", "values": [5, 12, 30, 45, 60, 75, 110, 98, 50, 20], "designation": "Y"},
                {"name": "SD", "values": [2, 2, 2, 2, 2, 2, 2, 2, 2, 2], "designation": "YErr"},
            ],
            "book_long_name": "SpecBook",
        })
        sb_name = spec["book_name"]
        await bridge.call("labtalk.exec", {"script": f'win -r {sb_name} SpecBook;'}, timeout=30)
        sb_ref = "SpecBook!1"

        # 3. Matrix book with exact min -4.5 and max 12.25
        mres = await call_json(server, "origin_write_matrix", {
            "data": [[1.5, -4.5, 3.25, 0.0], [7.75, 2.0, 12.25, 4.0], [-1.0, 8.5, 6.25, 9.75]],
            "name": "EvalGrid",
            "x_range": [0, 3],
            "y_range": [0, 2],
        })
        mref = mres["matrix_ref"]

        # 4. Two graph windows: SpecMultiLayer (2 layers) and SimpleScatter (1 layer)
        g1 = await call_json(server, "origin_plot", {
            "plot_type": "line", "sheet_ref": sb_ref, "x": "A", "y": "B", "x_title": "Raman Shift", "y_title": "Intensity A", "preview": True,
        })
        g1_name = g1["graph_name"]
        await call_json(server, "origin_graph_layout", {
            "action": "double_y", "graph_name": g1_name, "sheet_ref": sb_ref, "x": "A", "y": "C", "curve_type": "l", "preview": False,
        })
        await bridge.call("labtalk.exec", {"script": f'win -r {g1_name} SpecMultiLayer;'}, timeout=30)
        # Set explicit x_title after rename to keep clean state
        await call_json(server, "origin_format", {
            "graph_name": "SpecMultiLayer", "layer": 1, "axes": {"x_title": "Wavenumber (cm-1)", "y_title": "Intensity A"}, "preview": False,
        })

        g2 = await call_json(server, "origin_plot", {
            "plot_type": "scatter", "sheet_ref": sb_ref, "x": "A", "y": "B", "x_title": "Voltage", "y_title": "Current", "preview": True,
        })
        g2_name = g2["graph_name"]
        await bridge.call("labtalk.exec", {"script": f'win -r {g2_name} SimpleScatter;'}, timeout=30)

        # Inspect fixture objects read-only to verify structure & collect exact readbacks
        ins_g1 = await call_json(server, "origin_inspect", {"target": "graph", "name": "SpecMultiLayer"})
        assert ins_g1["n_layers"] == 2, f"SpecMultiLayer expected 2 layers, got {ins_g1['n_layers']}"
        l1_nplots = next(l for l in ins_g1["layers"] if l["layer"] == 1)["n_plots"]
        ans_graph_sum = str(int(ins_g1["n_layers"]) + int(l1_nplots))

        ins_m = await call_json(server, "origin_inspect", {"target": "matrix", "name": mref})
        ans_mat_sum = str(round(float(ins_m["z_min"]) + float(ins_m["z_max"]), 6)).rstrip("0").rstrip(".") if isinstance(ins_m["z_min"], float) else str(ins_m["z_min"] + ins_m["z_max"])
        # Format 7.75 cleanly:
        val_sum = float(ins_m["z_min"]) + float(ins_m["z_max"])
        ans_mat_sum = str(int(val_sum)) if val_sum.is_integer() else str(round(val_sum, 6))

        # Verify sheet names of non-empty sheets in ThermoBook via read-only inspect/list
        ins_tb = await call_json(server, "origin_inspect", {"target": "worksheet", "name": "ThermoBook"})
        non_empty_temps: list[tuple[str, float]] = []
        for sref in ("ThermoBook!Jan_Data", "ThermoBook!Feb_Data"):
            ins_s = await call_json(server, "origin_inspect", {"target": "worksheet", "name": sref, "sample_rows": 50})
            col_b = [r["B"] for r in ins_s.get("preview", []) if r.get("B") is not None]
            sname = ins_s["sheet_name"]
            assert col_b, f"No data read back from {sref}"
            non_empty_temps.append((str(sname), max(col_b)))
        ans_hotter_sheet = max(non_empty_temps, key=lambda t: t[1])[0]

        # Local catalog/template ground truths computed via read-only functions
        bar_multi = sum(1 for r in recipe_catalog("bar_column") if r["supports_multi_y"])
        yerr_cnt = sum(1 for r in recipe_catalog() if "yerr" in r["requires"])
        polar_nonmulti = sum(1 for r in recipe_catalog("polar_special") if not r["supports_multi_y"])
        stat_color_keys = [r["key"] for r in recipe_catalog("statistical") if "color" in r["requires"] and not r["supports_multi_y"]]
        assert len(stat_color_keys) == 1
        items, _ = _get_template_index()
        s_tern = search_templates(items, query="ternary", limit=20)
        s_wind = search_templates(items, query="windrose", limit=20)

        qa = [
            (
                "在 MCP 资源 origin://recipes（或工具 origin_plot(plot_type='list')）的内置绘图配方目录中，属于类别 bar_column 且 supports_multi_y 为 True 的配方一共有多少个？只回答整数。",
                str(bar_multi),
            ),
            (
                "在 MCP 资源 origin://recipes 的内置绘图配方目录中，requires 列表里包含 yerr（Y 误差列）的配方有几个？只回答整数。",
                str(yerr_cnt),
            ),
            (
                "在 MCP 资源 origin://recipes 的内置绘图配方目录中，category 为 polar_special 且 supports_multi_y 为 False 的配方数量是多少？只回答整数。",
                str(polar_nonmulti),
            ),
            (
                "在 MCP 资源 origin://recipes 的内置绘图配方目录中，category 为 statistical、requires 里包含 color（颜色映射列）且 supports_multi_y 为 False 的配方，其精确的 key 字符串是什么？只回答该 key。",
                stat_color_keys[0],
            ),
            (
                "使用只读工具 origin_search_templates 搜索 query='ternary'（默认 include_internal=False，limit=20 以便一页取全），返回结果 items 里排在第一位的模板 name（注意大小写）是什么？只回答该模板名。",
                str(s_tern["items"][0]["name"]),
            ),
            (
                "使用只读工具 origin_search_templates 搜索 query='windrose'（默认 include_internal=False），满足条件的模板总数 total 是多少？只回答整数。",
                str(s_wind["total"]),
            ),
            (
                "阅读 MCP 资源 origin://cheatsheet 中的 Origin 富文本转义规则：若要在图的轴标题或文字标签中显示希腊字母小写 λ（lambda），应写入哪个转义字符串？只回答该转义字符串本身（含反斜杠）。",
                "\\g(l)",
            ),
            (
                "当前 Origin 工程中有一个工作簿名为 ThermoBook。请用只读方式（origin_list_windows、origin_inspect 或 origin_sheet_ops(action='read')）检查它的所有工作表，跳过没有数据行的空白表，比较两个有数据工作表中 B 列数值的最大值；峰值温度更高的那个工作表的 sheet_name 是什么？只回答该工作表名。",
                ans_hotter_sheet,
            ),
            (
                "当前 Origin 工程中有一个图窗口名为 SpecMultiLayer。用只读工具 origin_inspect 查看它的总图层数 n_layers 以及第 1 图层（layer 字段为 1）的曲线数量 n_plots，把这两个整数相加，只回答求和后的整数。",
                ans_graph_sum,
            ),
            (
                "当前 Origin 工程中有一个矩阵对象（可通过 origin_list_windows(kind='matrix') 找到它，再用 origin_inspect(target='matrix', name=...) 查看详情）。它的 z_min 与 z_max 相加的结果是多少？只回答数值（例如 7.5）。",
                ans_mat_sum,
            ),
        ]
        assert len(qa) == 10

        # Save fixture project
        await call_json(server, "origin_project", {"action": "save_as", "file": str(OPJU_PATH)})
        assert OPJU_PATH.exists() and OPJU_PATH.stat().st_size > 10_000

        # Write evaluation.xml
        root = ET.Element("evaluation")
        for q, a in qa:
            qp = ET.SubElement(root, "qa_pair")
            ET.SubElement(qp, "question").text = q
            ET.SubElement(qp, "answer").text = a
        ET.indent(root, space="  ")
        xml_path = HERE / "evaluation.xml"
        ET.ElementTree(root).write(xml_path, encoding="utf-8", xml_declaration=True)

        manifest = {
            "fixture_file": OPJU_PATH.relative_to(HERE.parent).as_posix(),
            "books": {"thermo": "ThermoBook", "spec": "SpecBook"},
            "sheets": {"thermo_default": tb_ref, "jan": jan_ref, "feb": feb_ref, "spec": sb_ref},
            "matrix_ref": mref,
            "matrix_book": ins_m["book_name"],
            "graphs": {"multi": "SpecMultiLayer", "scatter": "SimpleScatter"},
            "expected_answers": {str(i + 1): a for i, (_, a) in enumerate(qa)},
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
