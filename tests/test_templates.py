from __future__ import annotations

from pathlib import Path

import pytest

from origin_mcp.templates import (
    CHEATSHEET_MD,
    categorize_template,
    is_internal_template,
    scan_template_files,
    search_templates,
)


def test_categorize_template_and_internal_filter() -> None:
    assert categorize_template("SCATTER") == "basic"
    assert categorize_template("StackColumn") == "bar_column"
    assert categorize_template("ViolinBox") == "stats_distribution"
    assert categorize_template("Heat_Map") == "heatmap_contour"
    assert categorize_template("TRICONTOUR") == "heatmap_contour"
    assert categorize_template("gl3DScatterMat") == "3d_surface"
    assert categorize_template("PolarRThetaLine") == "polar_ternary"
    assert categorize_template("TERNARYLine") == "polar_ternary"
    assert categorize_template("DoubleY") == "multi_axis_panel"
    assert categorize_template("Sankey") == "specialized"

    assert is_internal_template("NLSFwizResiduals") is True
    assert is_internal_template("PFMFitPreview") is True
    assert is_internal_template("ReportHistogram") is True
    assert is_internal_template("GetNGraph") is True
    assert is_internal_template("Violin") is False
    assert is_internal_template("TERNARY") is False


def test_scan_and_dedup_templates(tmp_path: Path) -> None:
    d1 = tmp_path / "sys"
    d2 = tmp_path / "user"
    d1.mkdir()
    d2.mkdir()
    (d1 / "SCATTER.otpu").write_bytes(b"template")
    (d1 / "LINE.otp").write_bytes(b"template")
    (d2 / "scatter.OTPU").write_bytes(b"user override")
    (d2 / "notes.txt").write_text("ignore me")
    found = scan_template_files([d1, d2, tmp_path / "nonexistent"])
    names = sorted(f["name"] for f in found)
    assert names == ["LINE", "SCATTER"]
    assert all("category" in f and "roles_hint" in f for f in found)


def test_search_templates_ranking_filter_and_pagination() -> None:
    items = [
        {"name": "Violin", "category": "stats_distribution", "roles_hint": "Y", "description": "小提琴图"},
        {"name": "ViolinBox", "category": "stats_distribution", "roles_hint": "Y", "description": "小提琴箱线"},
        {"name": "HalfViolin", "category": "stats_distribution", "roles_hint": "Y", "description": "半小提琴"},
        {"name": "LINE", "category": "basic", "roles_hint": "X Y", "description": "折线图"},
        {"name": "ReportViolin", "category": "stats_distribution", "roles_hint": "", "description": "内部报告"},
    ]
    r = search_templates(items, query="violin", limit=10, offset=0)
    assert r["items"][0]["name"] == "Violin"
    assert r["total"] == 3  # internal ReportViolin excluded by default
    r_inc = search_templates(items, query="violin", include_internal=True, limit=10)
    assert r_inc["total"] == 4

    r_page = search_templates(items, query="", category="basic", limit=1, offset=0)
    assert r_page["total"] == 1 and r_page["count"] == 1 and r_page["has_more"] is False

    r_sub = search_templates(items, query="小提琴", limit=10)
    assert r_sub["total"] >= 2

    r_pg = search_templates(items, query="", limit=1, offset=2)
    assert r_pg["count"] == 1 and r_pg["offset"] == 2 and r_pg["has_more"] is True and r_pg["next_offset"] == 3
    r_end = search_templates(items, query="", limit=2, offset=2)
    assert r_end["count"] == 2 and r_end["has_more"] is False and r_end["next_offset"] is None


def test_cheatsheet_has_origin_escapes_and_examples() -> None:
    assert r"\g(a)" in CHEATSHEET_MD
    assert r"\+(" in CHEATSHEET_MD
    assert r"\-(" in CHEATSHEET_MD
    assert "origin_plot" in CHEATSHEET_MD
