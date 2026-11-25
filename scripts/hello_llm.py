from langchain_groq import ChatGroq

from app.core.config import get_settings

settings = get_settings()

model = ChatGroq(
    model=settings.groq_model,
    api_key=settings.groq_api_key,
    temperature=0,
)

reply = model.invoke(
    [
        ("system", "You are an on-call engineer. Answer in one short sentence."),
        ("human", "Why might a database connection pool run out?"),
    ]
)
print(reply.content)
print(type(reply))
print(reply.usage_metadata)
