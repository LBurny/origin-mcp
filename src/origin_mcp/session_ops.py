"""Session / project / window / inspect operations executed in the Origin host process."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import OriginMcpError
from .formatting import clamp_preview_width, preview_path
from .session import OriginSession


def render_graph_preview(gp: Any, width: int = 1000) -> str | None:
    """Export graph to a temp PNG for inline AI preview. Returns path or None.

    IMPORTANT (verified on Origin 2027): Origin's `expgraph` rebuilds plot automation objects
    during offscreen rendering. If any `_OriginExt` `DataPlot`/`Plot` COM wrapper is still alive
    when export runs, Origin's internal DataPlot entry for that curve is corrupted (subsequent
    `DataPlots` access throws or AVs and cascades into Origin process crashes). Callers MUST drop
    local Plot references before calling this; here we also re-resolve a fresh page wrapper by
    short name so we never reuse a GraphPage wrapper from an earlier plotting context.
    """
    try:
        name = str(gp.name)
    except Exception:
        return None
    try:
        p = preview_path(name)
    except Exception:
        return None
    try:
        import originpro as op

        fresh = op.find_graph(name)
        if fresh is not None:
            gp = fresh
    except Exception:
        pass
    try:
        gp.save_fig(str(p), type="png", width=int(width), replace=True)
    except Exception:
        try:
            gp.lt_exec(
                f'expGraph -sw type:=png path:="{p.parent}" filename:="{p.stem}" '
                f'overwrite:=replace tr1.Unit:=2 tr1.Width:={int(width)}'
            )
        except Exception:
            return None
    try:
        if p.exists() and p.stat().st_size > 100:
            return str(p)
    except OSError:
        pass
    return None


def _is_modified(session: OriginSession) -> bool:
    try:
        if session._app is not None:
            return bool(session._app.GetIsModified())
    except Exception:
        pass
    return bool(session.status().get("is_modified"))


def _project_info(session: OriginSession) -> dict[str, Any]:
    st = session.status()
    return {
        "project_name": st.get("project_name", ""),
        "project_dir": st.get("project_dir", ""),
        "is_modified": st.get("is_modified"),
        "window_counts": st.get("window_counts", {}),
        "origin_pid": st.get("origin_pid"),
    }


def project_op(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    action = str(params.get("action") or "").strip().casefold()
    session.ensure_connected()
    op = session._op()

    if action in ("status", "info"):
        return _project_info(session)

    if action in ("new", "new_project"):
        save_path = params.get("save_path")
        if _is_modified(session) and not params.get("discard_unsaved", False):
            if save_path:
                saved = project_op(session, {"action": "save", "file": str(save_path)})
            else:
                raise OriginMcpError(
                    "当前 Origin 工程有未保存的修改，已阻止新建工程以免丢失数据",
                    hint="请先调用 origin_project(action='save', file='...') 保存，或确认放弃未保存内容后传 discard_unsaved=True",
                )
        else:
            saved = None
        op.new()
        info = _project_info(session)
        info["action"] = "new"
        if saved:
            info["saved_previous_to"] = saved.get("file")
        return info

    if action in ("open", "open_project", "load"):
        file = params.get("file") or params.get("path")
        if not file:
            raise OriginMcpError("open 操作需要 file 参数（.opju / .opj 文件路径）")
        p = Path(str(file)).expanduser().resolve()
        if not p.exists() or not p.is_file():
            raise OriginMcpError(f"工程文件不存在: {p}", hint="确认 .opju/.opj 文件路径正确")
        if p.suffix.lower() not in (".opju", ".opj"):
            raise OriginMcpError(f"不是 Origin 工程文件（.opju/.opj）: {p.name}")
        save_path = params.get("save_path")
        saved = None
        if _is_modified(session) and not params.get("discard_unsaved", False):
            if save_path:
                saved = project_op(session, {"action": "save", "file": str(save_path)})
            else:
                raise OriginMcpError(
                    "当前 Origin 工程有未保存的修改，已阻止打开其他工程以免覆盖",
                    hint="先用 origin_project(action='save', file='...') 保存当前修改，或传 discard_unsaved=True 明确放弃",
                )
        op.open(str(p), readonly=False, asksave=False)
        info = _project_info(session)
        info["action"] = "open"
        info["file"] = str(p)
        if saved:
            info["saved_previous_to"] = saved.get("file")
        return info

    if action in ("save", "save_as"):
        file = params.get("file") or params.get("path")
        if file:
            p = Path(str(file)).expanduser().resolve()
            if p.suffix.lower() not in (".opju", ".opj"):
                p = p.with_suffix(".opju")
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists() and params.get("overwrite") is False:
                raise OriginMcpError(f"目标文件已存在且 overwrite=False: {p}")
            op.save(str(p))
            out_path = str(p)
            exists = p.exists()
            nbytes = p.stat().st_size if exists else 0
            if not exists or nbytes == 0:
                raise OriginMcpError(f"工程保存失败或未生成文件: {p}")
        else:
            cur_name = session.status().get("project_name") or ""
            cur_dir = session.status().get("project_dir") or ""
            if not cur_name:
                raise OriginMcpError(
                    "当前工程尚未保存过（无文件名），save 必须指定 file 路径",
                    hint="调用 origin_project(action='save_as', file='D:/path/proj.opju')",
                )
            op.save()
            out_path = str(Path(cur_dir) / cur_name) if cur_dir and not cur_name.lower().endswith((".opju", ".opj")) else cur_name
        info = _project_info(session)
        info.update({"action": "save", "file": out_path})
        return info

    raise OriginMcpError(
        f"未知工程操作 action='{params.get('action')}'",
        hint="可选 action: status, new, open, save, save_as",
    )


def list_windows(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    kind_map = {
        "graphs": "graph", "graph": "graph", "g": "graph",
        "workbook": "workbook", "workbooks": "workbook", "worksheet": "workbook", "worksheets": "workbook", "book": "workbook", "books": "workbook", "w": "workbook",
        "matrix": "matrix", "matrices": "matrix", "m": "matrix",
        "all": "all",
    }
    raw_kind = str(params.get("kind") or "all").casefold()
    kind = kind_map.get(raw_kind, "all")
    limit = int(params.get("limit", 50) or 50)
    offset = int(params.get("offset", 0) or 0)
    return session.list_windows(kind=kind, limit=max(1, min(limit, 200)), offset=max(0, offset))


def inspect_target(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    target = str(params.get("target") or "graph").casefold()
    name = params.get("name") or params.get("sheet") or ""
    layer = params.get("layer")
    sample_rows = int(params.get("sample_rows", 5) if params.get("sample_rows") is not None else 5)
    max_items = int(params.get("max_items", 200) if params.get("max_items") is not None else 200)
    out = session.inspect_target(
        target=target, name=str(name), layer=int(layer) if layer is not None else None,
        sample_rows=sample_rows, max_items=max_items,
    )
    if target == "graph" and params.get("preview", params.get("include_image", False)):
        gp = session.resolve_graph(str(name) if name else "active")
        w = clamp_preview_width(params.get("preview_width"))
        png = render_graph_preview(gp, width=w)
        if png:
            out["preview_png"] = png
    return out
