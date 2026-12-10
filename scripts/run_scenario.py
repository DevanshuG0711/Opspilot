"""Run one investigation on a scenario.

Usage:
    python scripts/run_scenario.py <scenario>            -> single agent
    python scripts/run_scenario.py <scenario> --multi    -> supervisor + 3 parallel specialists
    python scripts/run_scenario.py <scenario> --critic   -> multi + critic review loop
    add --no-db to skip Postgres checkpointing (e.g. on the office network)
    add --later (needs Postgres) to leave a write action paused; approve it with
        python scripts/approve.py <thread_id> approve|reject --by NAME [--execute]
    add --execute to carry out an approved action on the local platform (multi/critic only):
        first: python scripts/local_platform.py up <scenario>
    add --live to investigate from App Insights instead of the recorded files (browser sign-in once):
        first: local_platform.py up <scenario>, send traffic, wait ~3 min for ingestion
"""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.adapters.executor.local import LocalExecutor, LocalPlatform
from app.adapters.llm.factory import build_chat_model
from app.adapters.runbooks.factory import build_runbook_search
from app.adapters.telemetry.appinsights import build_appinsights_telemetry
from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.agents.critic import make_critic
from app.agents.execution import make_execute
from app.agents.prompts import INVESTIGATOR_PROMPT
from app.agents.reporter import make_reporter
from app.agents.safety_gate import make_gate
from app.agents.specialists import make_specialist_runner
from app.agents.supervisor import build_supervisor
from app.agents.synthesizer import make_synthesizer
from app.agents.tool_agent import build_agent
from app.core.config import get_settings
from app.evals.scoring import score_answer
from app.persistence.checkpointer import open_checkpointer
from app.tools.runbook_tools import make_runbook_tools
from app.tools.telemetry_tools import make_telemetry_tools

args = [a for a in sys.argv[1:] if not a.startswith("--")]
critic = "--critic" in sys.argv
multi = "--multi" in sys.argv or critic  # the critic only exists in the multi-agent graph
mode = "critic" if critic else "multi" if multi else "single"
name = args[0] if args else "bad_deploy"
folder = Path("data/scenarios") / name
alert = (folder / "alert.json").read_text(encoding="utf-8")

settings = get_settings()
live = "--live" in sys.argv
platform = LocalPlatform.from_settings(settings)
platform_state = platform.load()
if (live or "--execute" in sys.argv) and platform_state.get("scenario") != name:
    # acting on, or reading from, services that show a different incident would be wrong
    running = platform_state.get("scenario")
    sys.exit(f"local platform runs {running!r}: first python scripts/local_platform.py up {name}")
execute = make_execute(LocalExecutor(platform)) if "--execute" in sys.argv else None

model = build_chat_model(settings)
runbooks = build_runbook_search(settings)
print("runbooks:", type(runbooks).__name__, "| mode:", mode)
if live:  # only this platform run's time window, so older runs do not mix in
    start = datetime.fromisoformat(platform_state["started_at"])
    telemetry = build_appinsights_telemetry(
        settings, folder / "deploys.jsonl", start, datetime.now(UTC)
    )
    print("telemetry: App Insights |", telemetry.window)
else:
    telemetry = LocalTelemetry(folder)
telemetry_tools = make_telemetry_tools(telemetry)
runbook_tools = make_runbook_tools(runbooks)

# One thread per investigation: every saved step is stored under this id.
thread_id = f"{name}-{mode}{'-live' if live else ''}-{datetime.now(UTC):%Y%m%d-%H%M%S}"
config = {"configurable": {"thread_id": thread_id}}
use_db = settings.database_url and "--no-db" not in sys.argv  # office network blocks 5432
db_url = settings.database_url.get_secret_value() if use_db else None


def print_investigation(result: dict) -> None:
    for f in result["findings"]:
        asked = f" (follow-up: {f['question']})" if f.get("question") else ""
        print(f"\n== {f['specialist']}{asked} ==\n{f['summary']}")
    if "verdict" in result:
        v = result["verdict"]
        print(f"\nCRITIC rounds={result['rounds']} approved={v['approved']}")
        if v["feedback"]:
            print("last feedback:", v["feedback"])
    print("\nFINAL", result["answer"])
    print("\nREPORT", json.dumps(result["report"], indent=2))
    print("GATE  ", result["decision"]["status"], "; ".join(result["decision"]["reasons"]))


def ask_human(request: dict) -> dict:
    """The approver's side: read the proposed action, answer yes/no with a name."""
    action = request["action"]
    target = f" to {action['to_version']}" if action["to_version"] else ""
    print(f"\nAPPROVAL NEEDED: {action['type']} {action['service']}{target}")
    print("reason:", action["reason"], "| critic approved:", request["critic_approved"])
    approved = input("Approve? [y/N] ").strip().lower() == "y"  # anything else = no
    by = input("Your name: ").strip()
    comment = input("Comment (optional): ").strip()
    return {"approved": approved, "by": by, "comment": comment}


with open_checkpointer(db_url) as checkpointer:
    if multi and checkpointer is None:  # interrupt() needs somewhere to keep the paused graph
        checkpointer = InMemorySaver()
        print("no database: approve now; a paused run would be lost when this script exits")
    print("checkpointer:", type(checkpointer).__name__, "| thread:", thread_id)
    if multi:
        graph = build_supervisor(
            make_specialist_runner(model, telemetry_tools, sorted(KNOWN_SERVICES)),
            make_synthesizer(model, runbook_tools),
            critique=make_critic(model) if critic else None,
            checkpointer=checkpointer,
            finalize=make_reporter(model),
            gate=make_gate(KNOWN_SERVICES, telemetry),
            human_approval=True,
            execute=execute,
        )
        result = graph.invoke({"alert": alert, "findings": []}, config=config)
        print_investigation(result)
        if "__interrupt__" in result:  # paused at human_approval, state already saved
            if "--later" in sys.argv and use_db:
                flag = " --execute" if execute else ""
                print(
                    f"\nPAUSED. Resume: python scripts/approve.py {thread_id} approve --by NAME{flag}"
                )
            else:
                answer = ask_human(result["__interrupt__"][0].value)
                result = graph.invoke(Command(resume=answer), config=config)
        if "approval" in result:
            print("APPROVAL", json.dumps(result["approval"]))
        if "execution" in result:
            print("EXECUTION", json.dumps(result["execution"]))
    else:
        agent = build_agent(
            model, telemetry_tools + runbook_tools, max_steps=10, checkpointer=checkpointer
        )
        result = agent.invoke(
            {
                "messages": [("system", INVESTIGATOR_PROMPT), ("human", f"Alert:\n{alert}")],
                "steps": 0,
            },
            config=config,
        )
    main_graph = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    saved = len(list(checkpointer.list(main_graph))) if checkpointer else 0

if multi:
    print("checkpoints saved:", saved)
    key = json.loads((folder / "answer.json").read_text(encoding="utf-8"))
    print("SCORE", json.dumps(score_answer(result["answer"], key, result["report"])))
else:
    for m in result["messages"][2:]:
        calls = getattr(m, "tool_calls", None)
        if calls:
            print("ASK  ", [(c["name"], c["args"]) for c in calls])
        elif type(m).__name__ == "ToolMessage":
            print("GOT  ", m.content[:150], "...")
        else:
            print("FINAL", m.text)  # .text drops Luna's encrypted reasoning blocks
    print("steps:", result["steps"], "| checkpoints saved:", saved)
