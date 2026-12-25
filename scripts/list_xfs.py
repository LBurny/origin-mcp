"""List plot IDs and local X-Function names relevant to scientific recipes."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

d = json.load(open("build/plot_type_ids.json", encoding="utf-8"))
for row in d[1:]:
    r = list(row) + [""] * (4 - len(row))
    try:
        int(str(r[0]).strip())
    except ValueError:
        print("NOTE:", str(r[0])[:200])
        continue
    print(f"{r[0]:>4} | {r[1]:30s} | {r[2]:30s} | {r[3]}")

base = Path(r"C:\Program Files\OriginLab\Origin2027\X-Functions")
all_names = sorted({p.stem for p in base.rglob("*") if p.suffix.lower() == ".oxf"})
print("Total OXFs:", len(all_names))
for kw in ["kde", "box", "violin", "ridge", "sunburst", "treemap", "parallel", "chord",
           "sankey", "alluvial", "density", "quiver", "ternary", "scattermat", "bygroup", "marginal"]:
    m = [n for n in all_names if kw in n.lower()]
    if m:
        print(f"[{kw}] {', '.join(m)}")

hdrs = list(Path(r"C:\Program Files\OriginLab\Origin2027").rglob("oPlotIDs.h"))
print("headers:", hdrs)
if hdrs:
    txt = hdrs[0].read_text(encoding="utf-8", errors="ignore")
    defines = {}
    for m in re.finditer(r"#define\s+(IDM_\w+)\s+(\d+)\b", txt):
        defines[m.group(1)] = int(m.group(2))
    inv: dict[int, list[str]] = {}
    for k, v in defines.items():
        inv.setdefault(v, []).append(k)
    for pid in sorted(inv):
        if 100 <= pid <= 300:
            print(pid, inv[pid][:3])
