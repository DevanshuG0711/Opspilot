import pytest
from pydantic import ValidationError

from app.agents.reporter import make_reporter
from app.domain.actions import (
    ActionType,
    CauseClass,
    CodeLocation,
    IncidentReport,
    ProposedAction,
)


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
    cause_class=CauseClass.CONFIG,
    change_code=True,
    code_locations=[
        CodeLocation(
            service="payments-api",
            file="app/config.py",
            line=6,
            reason='v1.4.2 set DB_POOL_SIZE default to "5"',
        )
    ],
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
    assert report["cause_class"] == "config" and report["change_code"] is True
    assert report["code_locations"][0]["file"] == "app/config.py"


def test_every_report_field_is_required_for_strict_structured_output():
    # strict structured output needs every field listed as required, none with a default
    schema = IncidentReport.model_json_schema()
    assert set(schema["required"]) == set(schema["properties"])
    location = schema["$defs"]["CodeLocation"]
    assert set(location["required"]) == set(location["properties"])


def test_unknown_cause_classes_are_rejected():
    with pytest.raises(ValidationError):
        IncidentReport.model_validate(
            {**ROLLBACK.model_dump(), "cause_class": "aliens"}  # not in the 6 classes
        )


def test_unknown_action_types_are_rejected_by_the_schema():
    # The safety gate can trust `type`: anything outside the 4 known actions never gets through.
    with pytest.raises(ValidationError):
        ProposedAction(type="delete_database", service="payments-api", to_version=None, reason="x")
