"""Give every scheduled job Agent Barn's compulsory toolsets on top of its own `enabled_toolsets`.

Hermes's `cronjob` tool invites the model to narrow a job to a few toolsets to save tokens,
and models take it up: jobs created as [web, terminal, file] lost the Agent Barn Task tool,
their Skills and their memory, and one answered with a complaint that was delivered instead
of its report. The terminal is compulsory too: Artifacts (`agentbarn-artifacts`), Agent
Memory commands (`agentbarn-memory`) and integrations (`aai-cli`, `gog`) run through it.
A job's own list is kept, joined with the toolsets every Agent and Bot must have. A job
without a list already gets the cron platform's full set, so it is unchanged.
"""

import sys
from pathlib import Path

EDITS = {
    "cron/scheduler.py": (
        (
            (
                '    per_job = job.get("enabled_toolsets")\n'
                "    if per_job:\n"
                "        return _merge_mcp_into_per_job_toolsets(list(per_job), cfg or {})\n"
            ),
            (
                '    per_job = job.get("enabled_toolsets")\n'
                "    if per_job:\n"
                "        # Agent Barn: Tasks, Skills, memory and the terminal are compulsory, whatever the job names.\n"
                "        per_job = list(per_job)\n"
                '        per_job += [name for name in ("agentbarn", "skills", "memory", "terminal") if name not in per_job]\n'
                "        return _merge_mcp_into_per_job_toolsets(per_job, cfg or {})\n"
            ),
        ),
    ),
}


def patched(source, edits):
    for before, after in edits:
        if after in source:
            continue
        if source.count(before) != 1:
            raise SystemExit("Hermes cron toolset source changed; review the cron toolset patch")
        source = source.replace(before, after)
    return source


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/opt/hermes")
    results = {}
    for relative, edits in EDITS.items():
        target = root / relative
        result = patched(target.read_text(encoding="utf-8"), edits)
        compile(result, str(target), "exec")
        results[target] = result
    for target, result in results.items():
        target.write_text(result, encoding="utf-8")


if __name__ == "__main__":
    main()
