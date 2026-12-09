from app.agents.prompts import ACTION_RULES, CRITIC_PROMPT, SYNTHESIZER_PROMPT
from app.domain.actions import ActionType


def test_action_rules_cover_every_action_the_system_can_carry_out():
    # If someone adds an ActionType, the agents must be told when to use it.
    for action in ActionType:
        assert f"- {action.value}:" in ACTION_RULES


def test_the_lead_and_the_reviewer_follow_the_same_action_rules():
    assert ACTION_RULES in SYNTHESIZER_PROMPT
    assert ACTION_RULES in CRITIC_PROMPT
