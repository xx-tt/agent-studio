from __future__ import annotations

from dataclasses import dataclass

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI


@dataclass
class ChatTarget:
    base_url: str
    api_key: str
    model: str


def build_chat_model(target: ChatTarget, *, temperature: float = 0.4) -> ChatOpenAI:
    return ChatOpenAI(
        model=target.model,
        base_url=target.base_url or None,
        api_key=target.api_key or "not-needed",
        temperature=temperature,
        streaming=True,
        stream_usage=True,
        timeout=60,
        max_retries=1,
    )


def to_lc_messages(rows: list[tuple[str, str]]) -> list[BaseMessage]:
    out: list[BaseMessage] = []
    for role, content in rows:
        if role == "user":
            out.append(HumanMessage(content=content))
        elif role == "assistant":
            out.append(AIMessage(content=content))
        elif role == "system":
            out.append(SystemMessage(content=content))
    return out
