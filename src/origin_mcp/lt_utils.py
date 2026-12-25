"""Shared LabTalk helpers for child-process domain operations (no import-time COM calls)."""
from __future__ import annotations

import math
import re
from typing import Any

DEFAULT_LATIN_FONT = "Times New Roman"
DEFAULT_CJK_FONT_CANDIDATES = ("宋体", "SimSun")

# CJK ideographs, CJK punctuation, and fullwidth forms: rendered with the Chinese default font.
_CJK_RUN_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\u3000-\u303f\uff01-\uff60"
    r"\U00020000-\U0002ebef]+"
)


def font_index(po: Any, names: str | tuple[str, ...] | list[str]) -> float | None:
    """Resolve an Origin font index via LabTalk font("Name"); returns None if absent."""
    candidates = (names,) if isinstance(names, str) else tuple(names)
    for name in candidates:
        safe = str(name).replace(chr(34), "")
        if not safe:
            continue
        try:
            val = float(po.LT_evaluate(f'font("{safe}")'))
        except Exception:
            continue
        if math.isfinite(val) and val > 0:
            return val
    return None


def resolve_cjk_font_name(po: Any) -> str | None:
    """Return the installed Chinese font name (宋体 on zh-CN, SimSun on en-US)."""
    for name in DEFAULT_CJK_FONT_CANDIDATES:
        if font_index(po, name) is not None:
            return name
    return None


def wrap_cjk_font(text: str, cjk_font: str | None = None) -> str:
    """Wrap CJK runs in an Origin font escape so Chinese uses 宋体 while Latin keeps the label font."""
    s = str(text)
    if not s or not cjk_font or "\\f:" in s:
        return s
    safe = str(cjk_font).replace(chr(34), "")
    if not safe:
        return s
    return _CJK_RUN_RE.sub(lambda m: f"\\f:{safe}({m.group(0)})", s)


_NAMED_COLORS = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "green": (0, 160, 0),
    "blue": (0, 0, 255),
    "orange": (255, 128, 0),
    "purple": (128, 0, 128),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "brown": (139, 69, 19),
    "cyan": (0, 200, 200),
    "magenta": (255, 0, 255),
}


def parse_rgb(color: Any) -> tuple[int, int, int] | None:
    if color is None:
        return None
    if isinstance(color, int):
        return (color & 0xFF, (color >> 8) & 0xFF, (color >> 16) & 0xFF)
    if isinstance(color, (list, tuple)) and len(color) == 3:
        return tuple(max(0, min(255, int(round(float(v))))) for v in color)  # type: ignore[return-value]
    s = str(color).strip().lower()
    if s in _NAMED_COLORS:
        return _NAMED_COLORS[s]
    if s.startswith("#"):
        s = s[1:]
    if len(s) == 3 and all(ch in "0123456789abcdef" for ch in s):
        return tuple(int(ch * 2, 16) for ch in s)  # type: ignore[return-value]
    if len(s) == 6 and all(ch in "0123456789abcdef" for ch in s):
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return None


def color_lt_expr(color: Any) -> str | None:
    """Return LabTalk color(r,g,b) expression for set/option strings."""
    if color is None:
        return None
    if isinstance(color, str) and color.strip().lower().startswith("color("):
        return color.strip()
    rgb = parse_rgb(color)
    if rgb is None:
        return None
    return f"color({rgb[0]},{rgb[1]},{rgb[2]})"


def color_int(po: Any, color: Any) -> int | None:
    expr = color_lt_expr(color)
    if expr is None:
        return None
    try:
        return int(round(float(po.LT_evaluate(expr))))
    except Exception:
        return None


def all_graph_names(op: Any) -> list[str]:
    """Return graph page short names via direct-index GetGraphPages (no IEnumVARIANT)."""
    from originpro.config import po  # noqa: PLC0415

    names: list[str] = []
    try:
        col = po.GetGraphPages()
        n = int(col.GetCount())
        for i in range(n):
            try:
                item = col[i]
                if item is not None:
                    nm = item.GetName()
                    if nm not in names:
                        names.append(nm)
            except Exception:
                continue
    except Exception:
        pass
    return names


def find_new_graphs(op: Any, before_names: set[str]) -> list[Any]:
    out = []
    for n in all_graph_names(op):
        if n not in before_names:
            gp = op.find_graph(n)
            if gp is not None:
                out.append(gp)
    return out


def col_display_title(wks: Any, col0: int | str) -> str:
    if col0 == "#":
        return "Row"
    try:
        ln = wks.get_label(int(col0), "L") or ""
        un = wks.get_label(int(col0), "U") or ""
    except Exception:
        return ""
    if ln and un:
        return f"{ln} ({un})"
    return ln or un or ""


def _lt_write_prop_str(po: Any, token_prop: str, value: str) -> bool:
    """Assign a LabTalk string property via LT_set_str bridge so spaces/parens/CJK need no escaping."""
    try:
        text = str(value)
        cjk_font = resolve_cjk_font_name(po)
        if cjk_font:
            text = wrap_cjk_font(text, cjk_font)
        po.LT_set_str("omc_title_val", text)
        return bool(po.LT_execute(f"{token_prop} = omc_title_val$;"))
    except Exception:
        return False


def clean_axis_titles(
    session: Any,
    gl: Any,
    *,
    x_title: str | None = None,
    y_title: str | None = None,
    z_title: str | None = None,
    x_fallback: str = "",
    y_fallback: str = "",
    z_fallback: str = "",
    three_d: bool = False,
) -> None:
    """Set explicit axis/colorbar titles or replace template placeholders (e.g. 'Z坐标轴标题').

    Safety rule: NEVER call LT_get_str on LabTalk object property expressions (like 'zb.text$').
    On nonexistent objects LabTalk can leave a pending Python exception on the SWIG thread state,
    causing the NEXT unrelated COM call to raise SystemError ('returned a result with an exception set').
    Use only gl.label(name) (COM GraphObjects lookup returning None) for reads and
    LT_set_str + LT_execute (clean bool return) for writes.
    """
    try:
        po = session._po()
    except Exception:
        return

    # Activate target window and layer so LabTalk axis-title tokens resolve on THIS layer
    try:
        lr = str(gl.lt_range())
        gp_name = lr[1:lr.index("]")] if lr.startswith("[") and "]" in lr else ""
        if gp_name:
            po.LT_execute(f"win -a {gp_name};")
        try:
            lnum = max(1, int(gl.index()) + 1)
        except Exception:
            lnum = 1
        po.LT_execute(f"page.active = {lnum};")
    except Exception:
        pass

    for lbl_key, tok, explicit, fallback, default_lbl, ph_token in [
        ("xb", "xb", x_title, x_fallback, "X", "%(?X)"),
        ("yl", "yl", y_title, y_fallback, "Y", "%(?Y)"),
    ]:
        desired: str | None = None
        if explicit is not None:
            desired = str(explicit)
        else:
            cur = ""
            try:
                lb = gl.label(lbl_key)
                if lb is not None:
                    cur = str(lb.text or "")
            except Exception:
                lb = None
            if lb is not None:
                if "轴标题" in cur or "刻度标题" in cur or (cur.strip() == ph_token and fallback):
                    desired = fallback or default_lbl
            elif three_d:
                # OpenGL 3D axis titles are layer tokens (not GraphObjects labels)
                desired = fallback or default_lbl
        if desired is not None:
            _lt_write_prop_str(po, f"{tok}.text$", desired)

    # Z titles on 3D only (write both zb and zf; missing tokens cleanly return False from LT_execute)
    if three_d:
        z_desired = str(z_title) if z_title is not None else (z_fallback or "Z")
        for tok in ("zb", "zf"):
            _lt_write_prop_str(po, f"{tok}.text$", z_desired)

    # Colorbar titles (SPECTRUM1 / SPECTRUM objects) - direct name lookup, never enumerate GraphObjects
    cb_targets: dict[str, Any] = {}
    for nm in ("SPECTRUM1", "SPECTRUM"):
        try:
            go = gl.obj.GraphObjects(nm)
            if go is not None:
                cb_targets[nm] = go
        except Exception:
            continue

    for cb_name, go in cb_targets.items():
        cb_target: str | None = None
        if z_title is not None:
            cb_target = str(z_title)
        elif z_fallback:
            cb_target = z_fallback
        if cb_target is not None:
            ok_set = False
            try:
                go.SetStrProp("title", cb_target)
                ok_set = True
            except Exception:
                ok_set = False
            if not ok_set:
                _lt_write_prop_str(po, f"{cb_name}.title$", cb_target)


def apply_set_cmds(plot_obj: Any, opts: list[str]) -> None:
    clean = [str(o).strip() for o in opts if o and str(o).strip()]
    if not clean or plot_obj is None:
        return
    plot_obj.set_cmd(*clean)


def set_legend_for_first_n(gl: Any, n_main: int) -> None:
    """Rebuild legend text referencing only first n_main plots so stray attached error datasets don't clutter it."""
    if n_main <= 0:
        return
    try:
        leg = gl.label("legend")
        if leg is not None:
            leg.text = "\r\n".join(f"\\l({i + 1}) %({i + 1})" for i in range(n_main))
    except Exception:
        pass
