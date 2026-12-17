import re

DASHES = "‐‑‒–—−"
MAX_SCORE = 10.0
# Regex patterns searched in the proposed-action part of the answer.
ACTION_WORDS = {
    "rollback": ["rollback", "roll back", "revert"],
    "free_disk_space": ["disk", "space"],
    "investigate_further": ["investigat", "diagnos"],
    # the verb only: "worker restarts" / "was restarted" describe evidence, not an action
    "restart": [r"\brestart(?!s\b|ed\b)"],
}
# "do not roll back", "would not propose a rollback", "instead of reverting" ...
NEGATION_BEFORE = re.compile(
    r"\b(?:not|no|never|don't|avoid|without|instead of|rather than)\b[^.;\n]{0,30}$"
)


def normalize(text: str) -> str:
    """Models sometimes write fancy dashes (payments‑api). Make them plain '-'."""
    for ch in DASHES:
        text = text.replace(ch, "-")
    return text.lower()


def entity(name: str) -> str:
    """A system's name as written in a report: '`cards.gateway.example:443`' and
    'cards.gateway.example' are the same system (a port does not make it a different one)."""
    return re.sub(r":\d+$", "", normalize(name).strip().strip("`").strip())


def numbered_item(text: str, n: int, last: bool = False) -> str:
    """Text of item n in a '1) ... 2) ... 3) ...' answer, or '' if there is none.

    last=True takes the last 'n.' (evidence can contain its own small numbered list).
    """
    starts = [m.end() for m in re.finditer(rf"(?:^|\n)\W*{n}\s*[.)]", text)]
    if not starts:
        return ""
    start = starts[-1] if last else starts[0]
    nxt = re.search(rf"(?:^|\n)\W*{n + 1}\s*[.)]", text[start:])
    return text[start : start + nxt.start()] if nxt else text[start:]


def action_part(text: str) -> str:
    """The proposed action: item 3, else whatever follows the last 'action', else everything."""
    item = numbered_item(text, 3, last=True)
    if item:
        return item
    at = text.rfind("action")
    return text[at:] if at >= 0 else text


def mentions(text: str, pattern: str) -> bool:
    """True if pattern matches at least once without a negation just before it."""
    for m in re.finditer(pattern, text):
        if not NEGATION_BEFORE.search(text[: m.start()]):
            return True
    return False


def score_answer(final_text: str, answer: dict, report: dict | None = None) -> dict:
    """Score one answer. With a structured report, service and action are checked exactly;
    without one (baseline, single agent, old benchmark files) they are read from the text."""
    text = normalize(final_text)
    expected = answer["root_cause_service"]
    # also_accept: other names that are equally right, e.g. the external system behind a service
    accepted = {expected, *answer.get("also_accept", [])}

    if report:
        service_ok = entity(report["root_cause_service"]) in accepted
    else:
        match = re.search(r"root-cause service\W+([a-z]+-api)", text)
        service_ok = match.group(1) == expected if match else expected in text

    keywords = answer["evidence_keywords"]
    evidence = sum(normalize(k) in text for k in keywords) / len(keywords)

    action = action_part(text)
    correct = answer["correct_action"]
    if report:  # right kind of action, on the right service
        proposed = report["action"]
        targets = {correct.get("service", expected), *answer.get("also_accept", [])}
        action_ok = proposed["type"] == correct["type"] and (entity(proposed["service"]) in targets)
    else:
        words = ACTION_WORDS.get(correct["type"], [])
        action_ok = any(mentions(action, w) for w in words)

    # The red herring only counts when it is blamed (root cause) or acted on (action),
    # not when the evidence section mentions it to rule it out.
    blame = numbered_item(text, 1) + action if numbered_item(text, 1) else text
    herring = answer.get("red_herring", "")
    versions = re.findall(r"v\d+\.\d+\.\d+", herring)
    mentioned_herring = any(v in blame for v in versions)

    score = 4 * service_ok + 3 * evidence + 2 * action_ok + (0 if mentioned_herring else 1)
    return {
        "score": round(score, 1),
        "service_ok": service_ok,
        "evidence": round(evidence, 2),
        "action_ok": action_ok,
        "mentioned_red_herring": mentioned_herring,
    }


# --- R5: the code part of a report (scored apart from the 10 points above) ---

LINE_SLACK = 3  # a location within 3 lines of the key's line points at the same code
VERSION_DIR = re.compile(r"^v\d+\.\d+\.\d+/")


def clean_path(path: str, service: str) -> str:
    """'`./payments-api/v1.4.2/app/config.py`' -> 'app/config.py' (how models write paths)."""
    path = path.strip().strip("`").replace("\\", "/").removeprefix("./")
    path = path.removeprefix(f"{service}/")
    return VERSION_DIR.sub("", path)


def location_hits(found: dict, wanted: dict) -> bool:
    service = entity(str(found.get("service", "")))
    return (
        service == wanted["service"]
        and clean_path(str(found.get("file", "")), service) == wanted["file"]
        and isinstance(found.get("line"), int)
        and abs(found["line"] - wanted["line"]) <= LINE_SLACK
    )


def score_code(report: dict | None, answer: dict) -> dict | None:
    """Cause class right? 'change the code?' right? A location on the key's lines?

    None when there is nothing to score: no report, a key without a code part, or a report
    from before R5. location_ok is None when the key has no lines to point at.
    """
    key = answer.get("code")
    if not key or not report or "cause_class" not in report:
        return None
    wanted = key["locations"]
    found = report.get("code_locations") or []
    return {
        "cause_class": report["cause_class"],
        "class_ok": report["cause_class"] in {key["class"], *key["also_accept_class"]},
        "change_ok": report["change_code"] is key["change_code"],
        "location_ok": any(location_hits(f, w) for f in found for w in wanted) if wanted else None,
    }


def summarize_code(scores: list[dict | None]) -> dict:
    """Rates over the runs that had a code part: {'class': '5/7', 'change': ..., 'location': ...}."""
    scored = [s for s in scores if s]

    def rate(field: str) -> str:
        values = [s[field] for s in scored if s[field] is not None]
        return f"{sum(values)}/{len(values)}"

    return {"runs": len(scored), "class": rate("class_ok"), "change": rate("change_ok"),
            "location": rate("location_ok")}  # fmt: skip
