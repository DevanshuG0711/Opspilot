"""One place that assembles the investigation graph (used by run_scenario.py and watch.py).

It receives ready-made parts (model, telemetry, runbooks): the scripts decide which real
adapters to plug in, so this layer never imports an adapter.
"""

from app.agents.code_specialist import make_code_investigator
from app.agents.critic import make_critic
from app.agents.reporter import make_reporter
from app.agents.safety_gate import make_gate
from app.agents.specialists import make_specialist_runner
from app.agents.supervisor import build_supervisor
from app.agents.synthesizer import make_synthesizer
from app.tools.interfaces import CodeReader, IncidentMemory, RunbookSearch, TelemetryReader
from app.tools.memory_tools import make_memory_tools
from app.tools.runbook_tools import make_runbook_tools
from app.tools.telemetry_tools import make_telemetry_tools


def _not_on_resume(*_args):
    raise RuntimeError("on resume only human_approval and execute_action may run")


def build_resume_graph(checkpointer, execute=None):
    """What a resume needs: the paused human_approval node and execute_action. The investigation
    is not redone, so every other step gets a placeholder that must never be called."""
    return build_supervisor(
        _not_on_resume,
        _not_on_resume,
        critique=_not_on_resume,
        checkpointer=checkpointer,
        finalize=_not_on_resume,
        gate=_not_on_resume,
        human_approval=True,
        execute=execute,
    )


def build_investigation(
    model,
    telemetry: TelemetryReader,
    runbooks: RunbookSearch,
    known_services: set[str],
    *,
    critic: bool,
    checkpointer,
    execute=None,
    code: CodeReader | None = None,
    memory: IncidentMemory | None = None,
    problem_keys: list[str] = (),
    incident_id: str | None = None,
):
    """Specialists -> (code) -> synthesize -> (critic) -> report -> gate -> approval -> (execute).

    code: the customer's source (R5). Without it there is no code specialist.
    memory: past resolved incidents (R7c), read-only hints for the synthesizer.
    """
    services = sorted(known_services)
    synth_tools = make_runbook_tools(runbooks)
    if memory is not None:
        synth_tools += make_memory_tools(memory, problem_keys=problem_keys, exclude_id=incident_id)
    return build_supervisor(
        make_specialist_runner(model, make_telemetry_tools(telemetry), services),
        make_synthesizer(model, synth_tools),
        critique=make_critic(model) if critic else None,
        checkpointer=checkpointer,
        finalize=make_reporter(model),
        gate=make_gate(known_services, telemetry),
        human_approval=True,
        execute=execute,
        investigate_code=make_code_investigator(model, code, telemetry, services) if code else None,
    )
