"""Graph export and image/project output operations (runs in Origin host child process)."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from .errors import OriginMcpError
from .session import OriginSession


FORMAT_ALIASES = {
    "jpeg": "jpg", "jpg": "jpg", "png": "png", "tif": "tif", "tiff": "tif", "bmp": "bmp",
    "pdf": "pdf", "eps": "eps", "svg": "svg", "emf": "emf", "gif": "gif", "psd": "psd",
}
RASTER_FORMATS = {"png", "jpg", "tif", "bmp", "gif"}


def _page_width_inches(gp: Any) -> float:
    try:
        w = float(gp.obj.GetNumProp("width"))
        dpi = float(gp.obj.GetNumProp("resx"))
        if w > 0 and dpi > 0:
            return w / dpi
    except Exception:
        pass
    return 8.0  # typical Origin graph page width in inches


def _unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    stem, suffix, parent = p.stem, p.suffix, p.parent
    k = 1
    while True:
        cand = parent / f"{stem}_{k}{suffix}"
        if not cand.exists():
            return cand
        k += 1


def default_export_dir(session: OriginSession) -> Path:
    """Default export directory when no file/path/output_dir argument is given.

    Precedence (explicit tool arguments handled by caller above this):
      1. ORIGIN_MCP_EXPORT_DIR environment variable (if non-empty)
      2. <project_dir>/origin_exports for a saved project
      3. ~/Documents/origin_exports (fallback: temp dir) for an unsaved project
    Never defaults to Path.cwd(), which is often an unwritable system folder under desktop clients.
    """
    custom = (os.environ.get("ORIGIN_MCP_EXPORT_DIR") or "").strip()
    if custom:
        return Path(custom).expanduser()
    proj_dir = ""
    try:
        proj_dir = str(session.status().get("project_dir") or "").strip()
    except Exception:
        proj_dir = ""
    if proj_dir:
        return Path(proj_dir) / "origin_exports"
    docs = Path.home() / "Documents" / "origin_exports"
    try:
        docs.mkdir(parents=True, exist_ok=True)
        return docs
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "origin_exports"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def export_graphs(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    fmt_raw = str(params.get("format") or params.get("fmt") or "png").strip().casefold()
    fmt = FORMAT_ALIASES.get(fmt_raw)
    if fmt is None:
        raise OriginMcpError(f"不支持的导出格式 '{fmt_raw}'", hint=f"支持: png, jpg, tif, bmp, gif, pdf, eps, svg, emf, psd")

    names_arg = params.get("graph_names") if params.get("graph_names") is not None else params.get("graph_name")
    op = session._op()
    names: list[str | None]
    if names_arg is None or str(names_arg).casefold() == "active":
        names = ["active"]
    elif isinstance(names_arg, str) and names_arg.strip().casefold() == "all":
        from .lt_utils import all_graph_names

        names = all_graph_names(op)
    elif isinstance(names_arg, (list, tuple)):
        names = [str(n) for n in names_arg if n is not None and str(n).strip()]
    else:
        names = [str(names_arg)]
    if not names:
        raise OriginMcpError("没有可导出的图窗口", hint="确认 Origin 中已有图窗口或指定 graph_name")

    # Resolve output directory / exact file target
    file_arg = params.get("file")
    path_arg = params.get("path")
    out_dir_arg = params.get("output_dir") or params.get("out_dir")

    ext_candidates = {f".{e}" for e in FORMAT_ALIASES}
    explicit_single_file: Path | None = None
    base_dir: Path

    if file_arg:
        fp = Path(str(file_arg)).expanduser().resolve()
        if fp.suffix.lower() in ext_candidates:
            explicit_single_file = fp
            # Trust the explicit filename extension so reported format matches the written file
            fmt = FORMAT_ALIASES.get(fp.suffix.lower().lstrip("."), fmt)
        else:
            explicit_single_file = fp.with_suffix(f".{fmt}")
        base_dir = explicit_single_file.parent
    elif path_arg and Path(str(path_arg)).suffix.lower() in ext_candidates:
        explicit_single_file = Path(str(path_arg)).expanduser().resolve()
        fmt = FORMAT_ALIASES.get(explicit_single_file.suffix.lower().lstrip("."), fmt)
        base_dir = explicit_single_file.parent
    elif out_dir_arg or path_arg:
        base_dir = Path(str(out_dir_arg or path_arg)).expanduser().resolve()
    else:
        base_dir = default_export_dir(session)

    base_dir.mkdir(parents=True, exist_ok=True)
    if explicit_single_file is not None:
        base_dir = explicit_single_file.parent
        base_dir.mkdir(parents=True, exist_ok=True)

    overwrite = str(params.get("overwrite") or "replace").casefold()
    if overwrite in ("ask",):
        overwrite = "replace"  # Never use interactive 'ask' to prevent modal dialogs

    width_px = params.get("width")
    dpi = params.get("dpi")
    preview_flag = bool(params.get("preview", True))

    exported: list[dict[str, Any]] = []
    for name in names:
        gp = session.resolve_graph(name or "active")
        gname = gp.name
        ext = fmt
        target = explicit_single_file if (explicit_single_file is not None and len(names) == 1) else base_dir / f"{gname}.{ext}"

        if target.exists() and overwrite == "skip":
            exported.append({"graph_name": gname, "path": str(target), "format": ext, "skipped": True, "reason": "file_exists_and_overwrite=skip"})
            continue
        if target.exists() and overwrite == "rename":
            target = _unique_path(target)

        calc_width = None
        if fmt in RASTER_FORMATS or ext in RASTER_FORMATS:
            if width_px:
                calc_width = int(width_px)
            elif dpi:
                calc_width = max(100, int(round(_page_width_inches(gp) * float(dpi))))

        err = None
        try:
            if calc_width is not None:
                gp.save_fig(str(target), type=ext, width=calc_width, ratio=float(params.get("ratio", 0) or 0), replace=True)
            else:
                gp.save_fig(str(target), type=ext, replace=True)
        except Exception as e:
            err = str(e)

        if not target.exists() or target.stat().st_size == 0:
            # Fallback via expGraph silent X-Function
            odir = str(target.parent).replace("/", "\\")
            script = f'expGraph -sw type:={ext} path:="{odir}" filename:="{target.stem}" overwrite:=replace'
            gp.lt_exec(script)
            # expGraph sometimes appends extension twice if filename has extension -> handled since filename=stem
            if not target.exists() and ext in ("jpg", "tif"):
                alt = base_dir / f"{target.stem}.{ext}"
                if alt.exists():
                    target = alt

        exists = target.exists()
        nbytes = target.stat().st_size if exists else 0
        entry = {
            "graph_name": gname,
            "path": str(target) if exists else str(target),
            "format": ext,
            "bytes": nbytes,
            "ok": bool(exists and nbytes > 0),
            "skipped": False,
        }
        if calc_width is not None:
            entry["width_px"] = calc_width
        if err and not entry["ok"]:
            entry["error"] = err
        if entry["ok"] and ext == "png" and preview_flag and nbytes > 1_500_000:
            # Never inline multi-megabyte publication PNGs into model context; render an 800px thumbnail.
            try:
                from .session_ops import render_graph_preview

                tp = render_graph_preview(gp, width=800)
                if tp:
                    entry["preview_png"] = str(tp)
            except Exception:
                pass
        exported.append(entry)

    ok_count = sum(1 for e in exported if e.get("ok"))
    skipped_count = sum(1 for e in exported if e.get("skipped"))
    failed_items = [e for e in exported if not e.get("ok") and not e.get("skipped")]
    if failed_items and ok_count == 0:
        first_err = str(failed_items[0].get("error") or "expGraph 未生成文件")[:200]
        raise OriginMcpError(
            f"导出失败：{len(failed_items)} 个图均未生成有效文件（目标目录: {base_dir}）",
            hint=f"确认图窗口存在、格式受支持且输出目录可写。首个错误: {first_err}",
        )
    return {
        "format": fmt,
        "output_dir": str(base_dir),
        "requested_count": len(names),
        "exported_count": ok_count,
        "skipped_count": skipped_count,
        "failed_count": len(failed_items),
        "partial": bool(ok_count > 0 and failed_items),
        "exported": exported,
    }
