"""A stand-in for `wlxgo run` (wl-xgameover's CLI), for the behaviour job's tests.

It parses `wlxgo run`'s options and does what `<xtasks>/stand_in_mode` says:
ok, no_declaration, refused, exit5_bare, exit1, hang, fork_and_hang, fork_and_exit, oversize, bad_png,
link_identifier, link_task. The
file's subject, identifier and tasks come from `<xtasks>/stand_in_identity.json`
(the real `wlxgo` reads them from the NWB file). It records its argv in
`<reports>/argv.json` and writes the report tree as wl-xgameover lays it out
(`wl_xgameover/report.py` at wl-xgameover `566a455`):

    <reports>/<subject>/<identifier>/manifest.json
    <reports>/<subject>/<identifier>/<task>/report.json
    <reports>/<subject>/<identifier>/<task>/behavior_summary/numbers.json
    <reports>/<subject>/<identifier>/<task>/behavior_summary/rate.png
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command")
    for name in ("--nwb", "--xtasks", "--reports", "--library", "--commit", "--xtasks-commit", "--task", "--runs",
                 "--past-from"):
        parser.add_argument(name)
    args = parser.parse_args()
    xtasks, reports = Path(args.xtasks), Path(args.reports)
    mode = (xtasks / "stand_in_mode").read_text().strip()
    identity = json.loads((xtasks / "stand_in_identity.json").read_text())
    reports.mkdir(parents=True, exist_ok=True)
    (reports / "argv.json").write_text(json.dumps(sys.argv[1:]))
    (reports / "where.json").write_text(json.dumps({"cwd": os.getcwd(), "home": os.environ.get("HOME")}))

    if mode == "refused":
        # wl-xgameover's XE-018: a ReadRefused from our reader, one line, exit 5.
        print("loading the file", file=sys.stderr)
        print("wlxgo run: the reader refused /x/y.nwb: LayoutUnknown: /x/y.nwb carries layout 99", file=sys.stderr)
        return 5
    if mode == "exit5_bare":
        print("something else went wrong", file=sys.stderr)
        return 5
    if mode == "exit1":
        sys.stderr.write("x" * 100_000 + "THE-LAST-LINE\n")
        return 1
    if mode == "hang":
        time.sleep(600)
        return 0
    if mode == "fork_and_hang":
        child = subprocess.Popen(["sleep", "600"])
        (reports / "child.pid").write_text(str(child.pid))
        time.sleep(600)
        return 0

    if mode == "fork_and_exit":
        # A child left behind, holding none of wlxgo's pipes.
        child = subprocess.Popen(["sleep", "600"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (reports / "child.pid").write_text(str(child.pid))

    if args.task and args.task not in identity["tasks"]:
        # wl-xgameover's `runner.run`, as its CLI reports it: exit 1.
        print(f"the file records no task {args.task!r}; it records {', '.join(identity['tasks']) or 'none'}",
              file=sys.stderr)
        return 1
    folder = reports / identity["subject"] / identity["identifier"]
    if mode == "link_identifier" and not folder.exists():
        # The identifier's folder is a link to one outside the tree.
        elsewhere = reports.parent / "elsewhere" / identity["identifier"]
        elsewhere.mkdir(parents=True, exist_ok=True)
        folder.parent.mkdir(parents=True, exist_ok=True)
        folder.symlink_to(elsewhere)
    folder.mkdir(parents=True, exist_ok=True)
    tasks = [args.task] if args.task else identity["tasks"]
    # wl-xgameover stamps every row it writes with the manifest's `created_at`.
    created = datetime.datetime.now(datetime.timezone.utc).isoformat()
    rows = []
    for task in tasks:
        if mode == "no_declaration":
            rows.append({"task": task, "status": "no_declaration", "reason": f"wl-xtasks declares no analysis for {task}",
                         "lines": ["no analysis.toml"], "run_at": created})
            continue
        if mode == "link_task" and not (folder / task).exists():
            # The task's folder is a link to one outside the tree.
            elsewhere = reports.parent / "elsewhere" / task
            elsewhere.mkdir(parents=True, exist_ok=True)
            (folder / task).symlink_to(elsewhere)
        block = folder / task / "behavior_summary"
        block.mkdir(parents=True, exist_ok=True)
        (folder / task / "report.json").write_text(json.dumps({"task": task, "at": time.time_ns()}))
        numbers = b"x" * 2000 if mode == "oversize" else json.dumps({"n": time.time_ns()}).encode()
        (block / "numbers.json").write_bytes(numbers)
        (block / "rate.png").write_bytes(b"not a png" if mode == "bad_png" else PNG)
        rows.append({"task": task, "status": "analyzed", "report": f"{task}/report.json", "reason": "",
                     "run_at": created})
    # wl-xgameover's `merge_manifest`: the rows of tasks not run this time are kept.
    manifest = folder / "manifest.json"
    if manifest.exists():
        rows += [row for row in json.loads(manifest.read_text()).get("tasks", []) if row.get("task") not in tasks]
    manifest.write_text(json.dumps({"identifier": identity["identifier"], "created_at": created,
                                                      "subject": identity["subject"], "tasks": rows,
                                                      "side": bool(args.past_from), "pid": os.getpid()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
