"""Inspect local originpro worksheet/book classes and saved fit result dicts."""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import originpro as op

pkg_dir = Path(op.__file__).resolve().parent
print("originpro files:", sorted(p.name for p in pkg_dir.glob("*.py")))

import importlib

ws_cls = None
wb_cls = None
for mod_name in [p.stem for p in pkg_dir.glob("*.py")]:
    try:
        m = importlib.import_module(f"originpro.{mod_name}")
    except Exception:
        continue
    for attr in vars(m).values():
        if isinstance(attr, type):
            if attr.__name__ == "WSheet" and ws_cls is None:
                ws_cls = attr
            if attr.__name__ == "WBook" and wb_cls is None:
                wb_cls = attr

print("WSheet module:", ws_cls.__module__ if ws_cls else None)
if ws_cls:
    print("WSheet methods:", [m for m in dir(ws_cls) if not m.startswith("_")])
    for name in ("del_col", "add_col", "from_list", "to_col_range", "cols"):
        obj = getattr(ws_cls, name, None)
        if obj is None:
            continue
        if isinstance(obj, property):
            print(f"  {name}: property setter={obj.fset is not None}")
            if obj.fset is not None:
                print(inspect.getsource(obj.fset))
        else:
            print(f"  {name} sig={inspect.signature(obj)}")

if wb_cls:
    print("WBook methods:", [m for m in dir(wb_cls) if not m.startswith("_")])

for fn in ["save", "open", "new_graph", "new_book", "find_sheet", "find_book", "graph_list", "pages"]:
    f = getattr(op, fn, None)
    print(f"op.{fn}:", inspect.signature(f) if callable(f) else None)

nlf = json.loads(Path("build/nlfit_result_full.json").read_text(encoding="utf-8"))
n_keys = [k for k in nlf if k.startswith("n_")]
print("NLFit n_ keys:", n_keys)
non_param = {}
for k, v in nlf.items():
    if any(k.startswith(p) for p in ("f_", "s_", "e_", "u_", "l_", "ub", "lb", "d_", "n_")):
        continue
    if k in nlf and not any(k == nk[2:] for nk in n_keys):
        non_param[k] = v if not isinstance(v, dict) else list(v.keys())[:8]
print("NLFit non-param keys:", json.dumps(non_param, ensure_ascii=False)[:1500])
lf = json.loads(Path("build/lf_result_full.json").read_text(encoding="utf-8"))
print("LF Summary:", json.dumps(lf.get("Summary"), ensure_ascii=False)[:600])
print("LF RegStats:", json.dumps(lf.get("RegStats"), ensure_ascii=False)[:600])
print("po LT vector getters:", [m for m in dir(op) if "vector" in m.lower() or "lt_" in m.lower()])
