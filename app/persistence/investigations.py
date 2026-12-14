"""Read an investigation's saved state (R3c) straight from the checkpointer: no graph is built
and nothing runs. Used by the API to show reports, decisions and results."""

MAIN_GRAPH = ""  # checkpoint namespace of the main graph (inner agents use their own)


def read_investigation(saver, thread_id: str) -> dict | None:
    saved = saver.get_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": MAIN_GRAPH}})
    if saved is None:
        return None
    values = saved.checkpoint["channel_values"]
    request = None
    for _task, channel, value in saved.pending_writes or []:
        if channel == "__interrupt__":  # the graph is paused at human_approval
            first = value[0] if isinstance(value, list | tuple) else value
            request = getattr(first, "value", first)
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
