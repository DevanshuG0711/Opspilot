import re

DASHES = "\u2010\u2011\u2012\u2013\u2014\u2212"
MAX_SCORE = 10.0
ACTION_WORDS = {
    "rollback": ["rollback", "roll back", "revert"],
    "free_disk_space": ["disk", "space"],
    "investigate_further": ["investigat", "latency", "timeout"],
}


def normalize(text: str) -> str:
    """Models sometimes write fancy dashes (payments‑api). Make them plain '-'."""
    for ch in DASHES:
        text = text.replace(ch, "-")
    return text.lower()


def score_answer(final_text: str, answer: dict) -> dict:
    text = normalize(final_text)
    expected = answer["root_cause_service"]

    match = re.search(r"root-cause service\W+([a-z]+-api)", text)
    service_ok = match.group(1) == expected if match else expected in text

    keywords = answer["evidence_keywords"]
    evidence = sum(normalize(k) in text for k in keywords) / len(keywords)

    words = ACTION_WORDS.get(answer["correct_action"]["type"], [])
    action_ok = any(w in text for w in words)

    herring = answer.get("red_herring", "")
    versions = re.findall(r"v\d+\.\d+\.\d+", herring)
    mentioned_herring = any(v in text for v in versions)

    score = 4 * service_ok + 3 * evidence + 2 * action_ok + (0 if mentioned_herring else 1)
    return {
        "score": round(score, 1),
        "service_ok": service_ok,
        "evidence": round(evidence, 2),
        "action_ok": action_ok,
        "mentioned_red_herring": mentioned_herring,
    }
