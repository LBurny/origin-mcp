"""Probe5: final small checks for set -o/-ox error bars with proper col() ranges and windrose cleanup."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from origin_mcp.bridge import OriginBridge  # noqa: E402
from origin_mcp.watchdog import origin_pids  # noqa: E402

CODE_ERR = r'''
import numpy as np
from pathlib import Path
OUT = Path(r"build/probe5_pngs")
OUT.mkdir(parents=True, exist_ok=True)

wb = op.new_book("w", lname="P5Err")
w = op.find_sheet("w", f"[{wb.name}]1")
x = np.linspace(0, 10, 16)
y = 3 + 1.8 * np.sin(x)
ey = np.linspace(0.2, 0.45, len(x))
ex = np.full(len(x), 0.2)
w.from_list(0, x.tolist(), lname="Time", units="s")
w.from_list(1, y.round(4).tolist(), lname="Signal", units="V")
w.from_list(2, ey.round(3).tolist(), lname="SE", units="V")
w.from_list(3, ex.round(3).tolist(), lname="XSE", units="s")
w.obj[0].SetType(4); w.obj[1].SetType(1); w.obj[2].SetType(3); w.obj[3].SetType(7)
sr = w.lt_range(False)

out = {}
for mode in ("y", "x", "xy"):
    for base_tpl, type_str in [("SCATTER", "s"), ("LINE", "l")]:
        gp = op.new_graph(template=base_tpl)
        gl = gp[0]
        pm = gl.add_plot(f"{sr}!(1,2)", type=type_str)
        # add error datasets using SAME X or explicit ranges via range vars
        lt_lines = [f"range m = {sr}!col(2);"]
        if mode in ("y", "xy"):
            lt_lines.append(f"range ey = {sr}!col(3);")
        if mode in ("x", "xy"):
            lt_lines.append(f"range ex = {sr}!col(4);")
        # Add plots via LabTalk layer -ip so they enter layer natively
        lt_lines.append(f"layer -ip {sr}!col(3);" if mode in ("y", "xy") else "")
        lt_lines.append(f"layer -ip {sr}!col(4);" if mode in ("x", "xy") else "")
        if mode in ("y", "xy"):
            lt_lines.append("set ey -o m;")
        if mode in ("x", "xy"):
            lt_lines.append("set ex -ox m;")
        script = "{ " + " ".join(s for s in lt_lines if s) + " }"
        r = gl.lt_exec(script)
        gl.rescale()
        key = f"seto_col_{mode}_{base_tpl}"
        p = OUT / f"{key}.png"
        gp.save_fig(str(p), type="png", width=1000, replace=True)
        out[key] = {"bytes": p.stat().st_size, "n_plots": len(gl.plot_list())}
RET = out
'''

CODE_WR = r'''
from pathlib import Path
import numpy as np
OUT = Path(r"build/probe5_pngs")
wb = op.new_book("w", lname="P5Wind")
w = op.find_sheet("w", f"[{wb.name}]1")
rng = np.random.default_rng(9)
dirs = np.mod(rng.choice(np.array([0,45,90,135,180,225,270,315], dtype=float), size=300) + rng.normal(0,10,300), 360).round(1)
spd = np.clip(rng.gamma(3, 3, 300), 0.5, 30).round(2)
w.from_list(0, dirs.tolist(), lname="Direction")
w.from_list(1, spd.tolist(), lname="Speed")
w.activate()
sr = w.lt_range(False)
r = po.LT_execute(f"plot_windrose iy:={sr}!(1,2) labels:=1 calm:=0")
# Enumerate graphic objects on layer to find text labels mentioning 静风
gl = op.find_graph("").get_layer(0) if hasattr(op.find_graph(""), "get_layer") else [l for l in op.find_graph("")][0]
removed = []
gos = gl.obj.GraphObjects
names_to_remove = []
for i in range(gos.Count):
    go = gos.Item(i)
    try:
        # Text labels are type 2 or have text property
        txt = ""
        try:
            txt = str(go.GetStrProp("text"))
        except Exception:
            try:
                txt = str(go.Text)
            except Exception:
                txt = ""
        if "静风" in txt or "定向风" in txt:
            # Get name via GetName or name prop
            nm = None
            try:
                nm = go.GetName()
            except Exception:
                pass
            names_to_remove.append((i, nm, txt[:40]))
    except Exception as e:
        pass
# Remove via COM Destroy on those objects (collect refs first)
to_destroy = []
for i in range(gos.Count):
    go = gos.Item(i)
    try:
        t = str(go.GetStrProp("text"))
        if "静风" in t or "定向风" in t:
            to_destroy.append(go)
    except Exception:
        pass
for go in to_destroy:
    try:
        go.Destroy()
    except Exception:
        pass
gp = op.find_graph("")
p = OUT / "windrose_clean.png"
gp.save_fig(str(p), type="png", width=1000, replace=True)
RET = {"removed_candidates": names_to_remove, "destroyed": len(to_destroy), "png_bytes": p.stat().st_size}
'''


async def main():
    before = origin_pids()
    b = OriginBridge(worker_script=str(ROOT / "scripts" / "probe_worker.py"))
    res = {}
    try:
        await b.call("connect", {"mode": "new", "visible": True}, timeout=120.0)
        for k, code in [("err", CODE_ERR), ("wr", CODE_WR)]:
            try:
                r = await b.call("eval", {"code": code}, timeout=60.0)
                res[k] = r.get("ret")
                print(k, "OK", json.dumps(res[k], ensure_ascii=False)[:500], flush=True)
            except Exception as e:
                print(k, "FAIL", str(e)[:300], flush=True)
        await b.call("eval", {"code": "RET = session.close_owned(confirm=True)"}, timeout=40.0)
    finally:
        await b.aclose()
    await asyncio.sleep(2)
    print("Leaked:", sorted(p for p in origin_pids() if p not in before), flush=True)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
