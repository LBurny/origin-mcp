"""Probe6: set -o/-ox with add_plot + col() ranges; windrose GraphObjects iteration."""
from __future__ import annotations

import asyncio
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
wb = op.new_book("w", lname="P6Err")
w = op.find_sheet("w", f"[{wb.name}]1")
x = np.linspace(0, 10, 16)
y = 3 + 1.8 * np.sin(x)
ey = np.linspace(0.2, 0.45, len(x))
ex = np.full(len(x), 0.2)
w.from_list(0, x.tolist(), lname="Time", units="s")
w.from_list(1, y.round(4).tolist(), lname="Signal", units="V")
w.from_list(2, ey.round(3).tolist(), lname="SE", units="V")
w.from_list(3, ex.round(3).tolist(), lname="XSE", units="s")
sr = w.lt_range(False)
out = {}
for mode in ("y", "x", "xy"):
    for base_tpl, type_str in [("SCATTER", "s"), ("LINE", "l")]:
        gp = op.new_graph(template=base_tpl)
        gl = gp[0]
        pm = gl.add_plot(f"{sr}!(1,2)", type=type_str)
        if mode in ("y", "xy"):
            pe = gl.add_plot(f"{sr}!(1,3)", type="l")
            # Attach Y err dataset to main Y dataset via get -o? Use set with plotted dataset range strings directly
            lt = f"range e = {sr}!col(3); range m = {sr}!col(2); set e -o m;"
            gl.lt_exec(lt)
        if mode in ("x", "xy"):
            # For X error, plot XErr col against row numbers or its own X? Doc example: C vs its own X plotted, then set -ox
            pe2 = gl.add_plot(f"{sr}!(1,4)", type="l")
            gl.lt_exec(f"range ex = {sr}!col(4); range m = {sr}!col(2); set ex -ox m;")
        gl.rescale()
        # Re-update legend so attached error bars not listed separately
        key = f"seto_fix_{mode}_{base_tpl}"
        p = OUT / f"{key}.png"
        gp.save_fig(str(p), type="png", width=1000, replace=True)
        out[key] = {"bytes": p.stat().st_size, "n_plots": len(gl.plot_list())}
RET = out
'''

CODE_WR = r'''
import numpy as np
from pathlib import Path
OUT = Path(r"build/probe5_pngs")
wb = op.new_book("w", lname="P6Wind")
w = op.find_sheet("w", f"[{wb.name}]1")
rng = np.random.default_rng(9)
dirs = np.mod(rng.choice(np.array([0,45,90,135,180,225,270,315], dtype=float), size=300) + rng.normal(0,10,300), 360).round(1)
spd = np.clip(rng.gamma(3, 3, 300), 0.5, 30).round(2)
w.from_list(0, dirs.tolist(), lname="Direction")
w.from_list(1, spd.tolist(), lname="Speed")
w.activate()
sr = w.lt_range(False)
po.LT_execute(f"plot_windrose iy:={sr}!(1,2) labels:=1 calm:=0")
gp = op.find_graph("")
gl = [l for l in gp][0]
gos = gl.obj.GraphObjects
# Try iterating collection via GetEnumerator / python for loop
found = []
try:
    items = list(gos)
except Exception as e:
    items = []
    for idx in range(1, int(gos.Count) + 1):
        try:
            items.append(gos(idx))
        except Exception:
            pass
texts_seen = []
to_del = []
for go in items:
    for attr in ("Text",):
        try:
            t = str(getattr(go, attr))
            if t and len(t) < 80:
                texts_seen.append(t)
            if "静风" in t or "定向风" in t:
                to_del.append(go)
                break
        except Exception:
            pass
for go in to_del:
    try:
        go.Destroy()
    except Exception:
        pass
p = OUT / "windrose_clean.png"
gp.save_fig(str(p), type="png", width=1000, replace=True)
RET = {"n_gos": len(items), "texts": texts_seen[:20], "deleted": len(to_del), "bytes": p.stat().st_size}
'''


async def main():
    before = origin_pids()
    b = OriginBridge(worker_script=str(ROOT / "scripts" / "probe_worker.py"))
    try:
        await b.call("connect", {"mode": "new", "visible": True}, timeout=120.0)
        for k, code in [("err", CODE_ERR), ("wr", CODE_WR)]:
            try:
                r = await b.call("eval", {"code": code}, timeout=60.0)
                print(k, "OK", r.get("ret"), flush=True)
            except Exception as e:
                print(k, "FAIL", str(e)[:400], flush=True)
        await b.call("eval", {"code": "RET = session.close_owned(confirm=True)"}, timeout=40.0)
    finally:
        await b.aclose()
    await asyncio.sleep(2)
    print("Leaked:", sorted(p for p in origin_pids() if p not in before), flush=True)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
