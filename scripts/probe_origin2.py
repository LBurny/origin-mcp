"""Run dialog-proof probe2 on a dedicated owned Origin instance via out-of-process bridge.

Uses OriginBridge (subprocess COM host + parent-process DialogWatchdog) so modal
Origin message boxes are auto-dismissed and recorded, never hanging the probe.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from origin_mcp.bridge import OriginBridge  # noqa: E402
from origin_mcp.watchdog import origin_pids  # noqa: E402

from probe2_steps_a import steps_a  # noqa: E402
from probe2_steps_b import steps_b  # noqa: E402
from probe2_steps_c import steps_c  # noqa: E402

RESULTS_PATH = ROOT / "build" / "probe2_results.json"


def brief(ret):
    if not isinstance(ret, dict):
        return f"{type(ret).__name__}: {str(ret)[:80]}"
    parts = []
    for k, v in list(ret.items())[:4]:
        if isinstance(v, dict):
            nl = v.get("n_layers")
            np_ = v.get("n_plots")
            px = v.get("px")
            err = v.get("save_err") or v.get("err")
            s = f"{k}(L={nl},P={np_},px={px}"
            if err:
                s += f",err={str(err)[:30]}"
            s += ")"
            parts.append(s)
        elif isinstance(v, list):
            parts.append(f"{k}[len={len(v)}]")
        else:
            parts.append(f"{k}={str(v)[:30]}")
    return ", ".join(parts)[:220]


async def main() -> int:
    before_pids = origin_pids()
    print("Pre-existing Origin PIDs:", sorted(before_pids), flush=True)
    bridge = OriginBridge(worker_script=str(ROOT / "scripts" / "probe_worker.py"))
    results: dict = {}

    try:
        t0 = time.time()
        st = await bridge.call("connect", {"mode": "new", "visible": True}, timeout=150.0)
        owned_pid = st.get("origin_pid") or bridge.origin_pid
        print(f"Connected owned Origin pid={owned_pid} visible={st.get('visible')} in {time.time()-t0:.1f}s", flush=True)

        steps = steps_a() + steps_b() + steps_c()
        n = len(steps)
        for i, (key, code, timeout) in enumerate(steps, 1):
            t = time.time()
            try:
                resp = await bridge.call("eval", {"code": code}, timeout=float(timeout))
                entry: dict = {"ok": True, "elapsed": round(time.time() - t, 2), "ret": resp.get("ret")}
                if isinstance(resp, dict) and resp.get("origin_dialogs"):
                    entry["origin_dialogs"] = resp["origin_dialogs"]
                results[key] = entry
                dlg = f" DIALOGS={len(entry['origin_dialogs'])}" if "origin_dialogs" in entry else ""
                print(f"[{i}/{n}] {key}: OK {entry['elapsed']}s{dlg} -> {brief(resp.get('ret'))}", flush=True)
            except Exception as exc:  # noqa: BLE001
                elapsed = round(time.time() - t, 2)
                err = getattr(exc, "message", str(exc))
                hint = getattr(exc, "hint", "")
                results[key] = {"ok": False, "elapsed": elapsed, "error": err, "hint": hint}
                print(f"[{i}/{n}] {key}: FAIL {elapsed}s -> {str(err)[:200]}", flush=True)
            RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

        # Close our owned Origin cleanly (only owned instance)
        try:
            cl = await bridge.call("eval", {"code": "RET = session.close_owned(confirm=True)"}, timeout=40.0)
            print("close_owned ->", cl.get("ret"), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("close_owned error:", str(exc)[:200], flush=True)
    finally:
        await bridge.aclose()

    # Verify no Origin processes leaked beyond those that existed before we started
    await asyncio.sleep(3.0)
    leaked = sorted(p for p in origin_pids() if p not in before_pids)
    print("Leaked new Origin PIDs after close:", leaked, flush=True)
    if leaked:
        # Force-kill ONLY pids created during this run (never touch pre-existing)
        import os
        import signal

        for pid in leaked:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception as e:  # noqa: BLE001
                print("kill leaked failed:", pid, e, flush=True)
        await asyncio.sleep(2.0)
        leaked_after = sorted(p for p in origin_pids() if p not in before_pids)
        print("Leaked after SIGTERM:", leaked_after, flush=True)
    still_alive_pre = sorted(p for p in before_pids if p in origin_pids())
    print("Pre-existing Origin still alive:", still_alive_pre, flush=True)
    fails = [k for k, v in results.items() if not v.get("ok")]
    print(f"Probe2 done: {len(results)} steps, {len(fails)} failed: {fails}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
