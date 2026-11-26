from app.adapters.llm.factory import build_chat_model
from app.agents.tool_agent import build_agent
from app.core.config import get_settings
from app.tools.toy_tools import get_current_version, get_service_owner

settings = get_settings()
model = build_chat_model(settings)
agent = build_agent(model, [get_service_owner, get_current_version])

result = agent.invoke(
    {
        "messages": [
            ("system", "You are an on-call assistant. Use tools to get facts. Do not guess."),
            ("human", "Which team owns payments-api and what version is running?"),
        ],
        "steps": 0,
    }
)

for message in result["messages"]:
    print(type(message).__name__, "|", message.content, getattr(message, "tool_calls", ""))
print("steps:", result["steps"])
