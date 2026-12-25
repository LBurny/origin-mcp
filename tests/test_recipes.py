from __future__ import annotations

import pytest

from origin_mcp.errors import OriginMcpError
from origin_mcp.recipes import RECIPES, Recipe, find_recipe, recipe_catalog


def test_registry_has_broad_verified_coverage() -> None:
    assert len(RECIPES) >= 50
    for key, r in RECIPES.items():
        assert r.key == key
        assert isinstance(r, Recipe)
        assert r.label_zh
        assert r.category
        assert r.source
        assert r.template
        assert isinstance(r.aliases, tuple)


def test_chinese_and_english_aliases_resolve() -> None:
    assert find_recipe("折线图").key == "line"
    assert find_recipe("Line").key == "line"
    assert find_recipe("LINE").key == "line"
    assert find_recipe("散点图").key == "scatter"
    assert find_recipe("linesymb").key == "line_symbol"
    assert find_recipe("violin_box").key == "violin_box"
    assert find_recipe("环形图").key == "doughnut"
    assert find_recipe("donut").key == "doughnut"
    assert find_recipe("热图").key == "heatmap"
    assert find_recipe("三元图").key == "ternary"
    assert find_recipe("风玫瑰").key == "windrose"


def test_canonical_keys_are_unique_across_aliases() -> None:
    seen: dict[str, str] = {}
    for key, r in RECIPES.items():
        for token in [key, *r.aliases]:
            cf = token.casefold()
            assert cf not in seen or seen[cf] == key, f"Alias collision '{token}' between {seen[cf]} and {key}"
            seen[cf] = key


def test_unknown_recipe_raises_with_suggestions() -> None:
    with pytest.raises(OriginMcpError) as ei:
        find_recipe("definitely_not_a_recipe_xyz")
    assert "origin_plot" in str(ei.value) or "plot_type" in str(ei.value)
    with pytest.raises(OriginMcpError):
        find_recipe("")


def test_recipe_catalog_filter_and_pagination_fields() -> None:
    all_items = recipe_catalog()
    assert len(all_items) == len(RECIPES)
    basic = recipe_catalog(category="basic")
    assert basic and all(x["category"] == "basic" for x in basic)
    q = recipe_catalog(query="violin")
    assert q and all("violin" in (x["key"] + " " + " ".join(x["aliases"])).lower() for x in q)
    item = recipe_catalog(query="box")[0]
    for field in ("key", "label_zh", "category", "source", "requires", "supports_multi_y", "notes"):
        assert field in item


def test_key_strategies_match_verified_plot_ids() -> None:
    assert RECIPES["stacked_column"].plot_code == 213
    assert RECIPES["stacked_bar"].plot_code == 216
    assert RECIPES["stacked_area"].plot_code == 214
    assert RECIPES["spline"].connect_code == 9
    assert RECIPES["contour"].plot_code == 226
    assert RECIPES["surface_3d"].plot_code == 103
    assert RECIPES["pie"].plot_code == 225
