import pytest
from pydantic import ValidationError

from app.agents.reporter import make_reporter
from app.domain.actions import ActionType, IncidentReport, ProposedAction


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


ROLLBACK = IncidentReport(
    root_cause_service="payments-api",
    evidence=["db_pool_exhausted", "v1.4.2"],
    action=ProposedAction(
        type=ActionType.ROLLBACK,
        service="payments-api",
        to_version="v1.4.1",
        reason="pool exhausted errors started with v1.4.2, which shrank the pool",
    ),
)


def test_reporter_turns_the_answer_into_a_plain_dict():
    model = FakeStructuredModel(ROLLBACK)
    finalize = make_reporter(model)

    report = finalize("1) payments-api 2) db_pool_exhausted 3) roll back to v1.4.1")

    assert model.schema is IncidentReport
    assert "roll back to v1.4.1" in model.messages[1][1]
    assert report["action"] == {
        "type": "rollback",  # a plain string: easy to checkpoint, compare and send as JSON
        "service": "payments-api",
        "to_version": "v1.4.1",
        "reason": "pool exhausted errors started with v1.4.2, which shrank the pool",
    }


def test_unknown_action_types_are_rejected_by_the_schema():
    # The safety gate can trust `type`: anything outside the 4 known actions never gets through.
    with pytest.raises(ValidationError):
        ProposedAction(type="delete_database", service="payments-api", to_version=None, reason="x")
