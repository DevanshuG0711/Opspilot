from app.agents.critic import CriticVerdict, FollowUpRequest, make_critic


class FakeStructuredModel:
    """Pretends to be model.with_structured_output(schema): returns a ready-made object."""

    def __init__(self, reply):
        self.reply = reply
        self.schema = None
        self.messages = None

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    def invoke(self, messages):
        self.messages = messages
        return self.reply


FINDINGS = [{"specialist": "deploys", "summary": "payments-api v1.4.2: DB pool 20 -> 5"}]


def test_critic_reviews_draft_against_findings_and_returns_plain_dict():
    reply = CriticVerdict(
        approved=False,
        feedback="Rollback is not supported; investigate instead.",
        follow_ups=[FollowUpRequest(specialist="metrics", question="Was latency normal before?")],
    )
    model = FakeStructuredModel(reply)
    critique = make_critic(model)

    verdict = critique("orders-api 504", FINDINGS, "3) roll back payments-api")

    assert model.schema is CriticVerdict
    task = model.messages[1][1]
    assert "orders-api 504" in task
    assert "DB pool 20 -> 5" in task
    assert "roll back payments-api" in task
    assert verdict == {
        "approved": False,
        "feedback": "Rollback is not supported; investigate instead.",
        "follow_ups": [{"specialist": "metrics", "question": "Was latency normal before?"}],
    }
