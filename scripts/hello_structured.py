from langchain_groq import ChatGroq

from app.core.config import get_settings
from app.domain.alerts import AlertClassification

settings = get_settings()

model = ChatGroq(model=settings.groq_model, api_key=settings.groq_api_key, temperature=0)

classifier = model.with_structured_output(AlertClassification)

result = classifier.invoke(
    [
        ("system", "Classify the production alert into one category."),
        ("human", "orders-api: connection pool exhausted, 500 errors rising"),
    ]
)
print(type(result))
print(result)
