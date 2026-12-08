from langchain_core.language_models.chat_models import BaseChatModel
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from app.core.config import Settings


def build_chat_model(settings: Settings) -> BaseChatModel:
    if settings.llm_provider == "groq":
        return ChatGroq(
            model=settings.groq_model,
            api_key=settings.groq_api_key,
            temperature=0,
            max_retries=settings.llm_max_retries,
        )

    if settings.llm_provider == "azure":
        if not (
            settings.azure_openai_base_url
            and settings.azure_openai_api_key
            and settings.azure_openai_deployment
        ):
            raise ValueError("Azure provider selected but Azure settings are missing")
        return ChatOpenAI(
            model=settings.azure_openai_deployment,
            base_url=settings.azure_openai_base_url,
            api_key=settings.azure_openai_api_key,
            max_retries=settings.llm_max_retries,  # waits and retries on 429 (honours Retry-After)
        )

    raise ValueError(f"Unknown LLM provider: {settings.llm_provider}")


def build_embeddings(settings):
    if not (settings.azure_openai_base_url and settings.azure_openai_api_key):
        raise ValueError("Azure base URL and key are required for embeddings")
    if not settings.azure_openai_embedding_deployment:
        raise ValueError("AZURE_OPENAI_EMBEDDING_DEPLOYMENT is not set")
    return OpenAIEmbeddings(
        model=settings.azure_openai_embedding_deployment,
        base_url=settings.azure_openai_base_url,
        api_key=settings.azure_openai_api_key,
        check_embedding_ctx_length=False,
    )
