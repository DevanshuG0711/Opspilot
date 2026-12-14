"""One place that assembles the investigation graph (used by run_scenario.py and watch.py).

It receives ready-made parts (model, telemetry, runbooks): the scripts decide which real
adapters to plug in, so this layer never imports an adapter.
"""

from app.agents.critic import make_critic
from app.agents.reporter import make_reporter
from app.agents.safety_gate import make_gate
from app.agents.specialists import make_specialist_runner
from app.agents.supervisor import build_supervisor
from app.agents.synthesizer import make_synthesizer
from app.tools.interfaces import RunbookSearch, TelemetryReader
from app.tools.runbook_tools import make_runbook_tools
from app.tools.telemetry_tools import make_telemetry_tools


def build_investigation(
    model,
    telemetry: TelemetryReader,
    runbooks: RunbookSearch,
    known_services: set[str],
    *,
    critic: bool,
    checkpointer,
    execute=None,
):
    """Specialists -> synthesize -> (critic) -> report -> gate -> human approval -> (execute)."""
    return build_supervisor(
        make_specialist_runner(model, make_telemetry_tools(telemetry), sorted(known_services)),
        make_synthesizer(model, make_runbook_tools(runbooks)),
        critique=make_critic(model) if critic else None,
        checkpointer=checkpointer,
        finalize=make_reporter(model),
        gate=make_gate(known_services, telemetry),
        human_approval=True,
        execute=execute,
    )
