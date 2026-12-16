"""Stands in for agentbarn-task: records each call, answers like the real command.

Calls are appended to $FAKE_TASK_LOG as JSON lines. `list` answers with $FAKE_TASK_LIST
(a JSON list of Tasks, filtered by --status), fails when $FAKE_TASK_LIST_FAIL is set, and
waits $FAKE_TASK_LIST_SLEEP seconds first; a value of "fail" makes any call fail.
`schedule-intent` answers with $FAKE_SCHEDULE_INTENT ("setup" or "runs"), or no intent when unset.
`turn-end` holds every closing Task in $FAKE_TURN_END ("in_progress" or "open"), or none when unset.
$FAKE_TASK_STATUS is the status every other answer carries, "open" when unset.
"""

import json
import os
import sys
import time

argv = sys.argv[1:]
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
with open(os.environ["FAKE_TASK_LOG"], "a") as log:
    identity = {
        name: os.environ.get(name)
        for name in ("AGENT_ID", "INGEST_URL", "INGEST_API_KEY", "ARTIFACT_URL", "ARTIFACT_API_KEY")
    }
    log.write(json.dumps({"argv": argv, "stdin": stdin, "cwd": os.getcwd(), "env": identity}) + "\n")

options = dict(arg[2:].split("=", 1) for arg in argv if arg.startswith("--") and "=" in arg)
if "fail" in argv or "fail" in options.values():
    print("The request was refused: the title is not allowed", file=sys.stderr)
    raise SystemExit(1)
if argv[0] == "list":
    time.sleep(float(os.environ.get("FAKE_TASK_LIST_SLEEP", "0")))
    if os.environ.get("FAKE_TASK_LIST_FAIL"):
        print("Agent Barn Tasks are unavailable right now.", file=sys.stderr)
        raise SystemExit(1)
    tasks = json.loads(os.environ.get("FAKE_TASK_LIST", "[]"))
    status = options.get("status")
    items = [task for task in tasks if status is None or task["status"] == status]
    print(json.dumps({"items": items, "total": len(items), "page": 1, "page_size": 25}))
elif argv[0] == "schedule-intent":
    print(json.dumps({"intent": os.environ.get("FAKE_SCHEDULE_INTENT") or None}))
elif argv[0] == "turn-end":
    held = os.environ.get("FAKE_TURN_END")
    print(json.dumps({"holds": {task_id: held for task_id in json.loads(stdin)["closing"]} if held else {}}))
else:
    print(
        json.dumps({"id": "0199f1d2-0000-7000-8000-0000000000aa", "status": os.environ.get("FAKE_TASK_STATUS", "open")})
    )
