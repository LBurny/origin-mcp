from __future__ import annotations

import asyncio
from pathlib import Path

from mcp import Client, StdioServerParameters

from origin_mcp.server import create_server
from origin_mcp.watchdog import origin_pids

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_PROMPTS = {
    "origin-quick-plot": "从数据快速出图并微调",
    "origin-fit-curves": "曲线拟合与参数解读",
    "origin-multi-panel-figure": "多面板/双Y 科研图排版",
    "origin-open-existing-project": "打开已有 Origin 工程并继续编辑",
}

PROMPT_ARG_SAMPLES = {
    "origin-quick-plot": {"data_source": "D:/data/sample.csv", "plot_type": "scatter", "style_preset": "nature"},
    "origin-fit-curves": {"sheet_ref": "[SpecBook]1", "target": "Gauss"},
    "origin-multi-panel-figure": {"layout_goal": "2x2 四面板排列", "graph_names": "Graph1,Graph2"},
    "origin-open-existing-project": {"project_path": "D:/work/exp.opju", "task": "检查图1并导出 PDF"},
}


def test_prompts_registered_with_titles_and_optional_described_args() -> None:
    s = create_server()

    async def go() -> None:
        prompts = await s.list_prompts()
        assert len(prompts) == 4
        by_name = {p.name: p for p in prompts}
        assert set(by_name) == set(EXPECTED_PROMPTS)
        for name, title in EXPECTED_PROMPTS.items():
            p = by_name[name]
            assert p.title == title
            assert p.description
            assert p.arguments
            for arg in p.arguments:
                assert arg.required is False
                assert arg.description

        for name, sample_args in PROMPT_ARG_SAMPLES.items():
            res = await s.get_prompt(name, arguments=sample_args)
            assert len(res.messages) >= 1
            text = res.messages[0].content.text
            assert isinstance(text, str) and len(text) > 200
            for v in sample_args.values():
                assert v in text
            # Safety conventions present in every prompt
            assert "origin_session(action='show')" in text
            assert "origin_project" in text

    asyncio.run(go())


def test_prompts_render_with_default_empty_arguments() -> None:
    s = create_server()

    async def go() -> None:
        for name in EXPECTED_PROMPTS:
            res = await s.get_prompt(name, arguments={})
            assert res.messages[0].content.text.strip()

    asyncio.run(go())


def test_prompts_over_stdio_wire_without_launching_origin() -> None:
    before_pids = origin_pids()
    import sys

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "origin_mcp", "--transport", "stdio"],
        cwd=str(ROOT),
    )

    async def go() -> None:
        async with Client(params) as client:
            listed = await client.list_prompts()
            assert len(listed.prompts) == 4
            assert {p.name for p in listed.prompts} == set(EXPECTED_PROMPTS)
            for p in listed.prompts:
                assert p.arguments
                assert all(a.required is False for a in p.arguments)
            res = await client.get_prompt(
                "origin-quick-plot",
                arguments={"data_source": "D:/wire_check.csv", "plot_type": "line"},
            )
            text = res.messages[0].content.text
            assert "D:/wire_check.csv" in text
            assert "origin_plot" in text

    asyncio.run(go())
    assert origin_pids() == before_pids
