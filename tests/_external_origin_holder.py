"""External Origin holder process used by Flow E non-destructiveness integration test.

Owns a dedicated Origin instance via COM Application() and answers simple JSON
line commands on stdin, so tests can verify its windows BEFORE and AFTER an MCP
server session attaches, creates graphs, and shuts down.
"""
from __future__ import annotations

import json
import sys
import time


def main() -> None:
    import OriginExt
    from originpro.config import po

    pre = set(int(x) for x in sys.argv[1:] if str(x).lstrip("-").isdigit())

    app = OriginExt.Application()
    po._app = app
    for _ in range(120):
        try:
            app.LT_execute("1=1;")
            break
        except Exception:
            time.sleep(0.5)

    from origin_mcp.watchdog import origin_pids

    cand = sorted(origin_pids() - pre)
    pid = cand[0] if cand else None

    def send(obj: dict) -> None:
        sys.stdout.write(json.dumps(obj, ensure_ascii=True) + "\n")
        sys.stdout.flush()

    # Seed a marker workbook so holder Origin is guaranteed to contain our own window
    try:
        import originpro as op

        op.set_show(True)
        wb = op.new_book("w", lname="HolderSeedBook")
        wks = op.find_sheet("w", f"[{wb.name}]1")
        wks.from_list(0, [1.0, 2.0, 3.0], lname="SeedX")
        wks.from_list(1, [2.0, 4.0, 6.0], lname="SeedY")
        marker_book = wb.name
    except Exception:
        marker_book = None

    send({"type": "ready", "pid": pid, "marker_book": marker_book})

    exited = False
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception as exc:
                send({"type": "resp", "ok": False, "error": str(exc)})
                continue
            op_name = msg.get("op")
            if op_name == "exit":
                exited = True
                try:
                    try:
                        app.PutIsModified(False)
                    except Exception:
                        pass
                    app.Exit(False)
                except Exception:
                    pass
                send({"type": "resp", "ok": True, "exiting": True})
                break
            elif op_name == "windows":
                try:
                    gcol = po.GetGraphPages()
                    bcol = po.GetWorksheetPages()
                    graphs = [gcol[i].GetName() for i in range(int(gcol.GetCount()))]
                    books = [bcol[i].GetName() for i in range(int(bcol.GetCount()))]
                    send({"type": "resp", "ok": True, "graphs": graphs, "books": books, "pid": pid})
                except Exception as exc:
                    send({"type": "resp", "ok": False, "error": str(exc)})
            else:
                send({"type": "resp", "ok": False, "error": f"unknown op {op_name}"})
    finally:
        if not exited:
            try:
                app.PutIsModified(False)
            except Exception:
                pass
            try:
                app.Exit(False)
            except Exception:
                pass


if __name__ == "__main__":
    main()
