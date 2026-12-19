"""Read an investigation's saved state (R3c) straight from the checkpointer: no graph is built
and nothing runs. Used by the API to show reports, decisions and results."""

MAIN_GRAPH = ""  # checkpoint namespace of the main graph (inner agents use their own)


def _saved(saver, thread_id: str):
    """(channel values, pending human request or None), or None if the thread never ran."""
    saved = saver.get_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": MAIN_GRAPH}})
    if saved is None:
        return None
    request = None
    for _task, channel, value in saved.pending_writes or []:
        if channel == "__interrupt__":  # the graph is paused at human_approval
            first = value[0] if isinstance(value, list | tuple) else value
            request = getattr(first, "value", first)
    return saved.checkpoint["channel_values"], request


def read_fix(saver, thread_id: str) -> dict | None:
    """R6e: the code-fix thread (<incident>-fix): reproduction, fix, decision, pull request."""
    found = _saved(saver, thread_id)
    if found is None:
        return None
    values, request = found
    return {
        "waiting_for_approval": request is not None,
        "request": request,
        "repro": values.get("repro"),
        "fix": values.get("fix"),
        "approval": values.get("approval"),
        "pull_request": values.get("pull_request"),
    }


def read_investigation(saver, thread_id: str) -> dict | None:
    found = _saved(saver, thread_id)
    if found is None:
        return None
    values, request = found
    if request:
        request = {k: v for k, v in request.items() if k != "answer"}  # the answer is below
    return {
        "waiting_for_approval": request is not None,
        "request": request,
        "answer": values.get("answer"),
        "report": values.get("report"),
        "decision": values.get("decision"),
        "approval": values.get("approval"),
        "execution": values.get("execution"),
    }
