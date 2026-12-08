import sys
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.llm.factory import build_chat_model
from app.adapters.runbooks.factory import build_runbook_search
from app.adapters.telemetry.local import LocalTelemetry
from app.agents.prompts import INVESTIGATOR_PROMPT
from app.agents.tool_agent import build_agent
from app.core.config import get_settings
from app.persistence.checkpointer import open_checkpointer
from app.tools.runbook_tools import make_runbook_tools
from app.tools.telemetry_tools import make_telemetry_tools

name = sys.argv[1] if len(sys.argv) > 1 else "bad_deploy"
folder = Path("data/scenarios") / name
alert = (folder / "alert.json").read_text(encoding="utf-8")

settings = get_settings()
model = build_chat_model(settings)
runbooks = build_runbook_search(settings)
print("runbooks:", type(runbooks).__name__)
tools = make_telemetry_tools(LocalTelemetry(folder)) + make_runbook_tools(runbooks)

# One thread per investigation: every saved step is stored under this id.
thread_id = f"{name}-{datetime.now(UTC):%Y%m%d-%H%M%S}"
config = {"configurable": {"thread_id": thread_id}}
db_url = settings.database_url.get_secret_value() if settings.database_url else None

with open_checkpointer(db_url) as checkpointer:
    print("checkpointer:", type(checkpointer).__name__, "| thread:", thread_id)
    agent = build_agent(model, tools, max_steps=10, checkpointer=checkpointer)
    result = agent.invoke(
        {
            "messages": [("system", INVESTIGATOR_PROMPT), ("human", f"Alert:\n{alert}")],
            "steps": 0,
        },
        config=config,
    )
    saved = len(list(checkpointer.list(config))) if checkpointer else 0

for m in result["messages"][2:]:
    calls = getattr(m, "tool_calls", None)
    if calls:
        print("ASK  ", [(c["name"], c["args"]) for c in calls])
    elif type(m).__name__ == "ToolMessage":
        print("GOT  ", m.content[:150], "...")
    else:
        print("FINAL", m.text)  # .text drops Luna's encrypted reasoning blocks
print("steps:", result["steps"], "| checkpoints saved:", saved)
