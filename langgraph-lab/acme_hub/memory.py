"""Controle seguro de janela de memória conversacional."""

from __future__ import annotations

from langchain_core.messages import AnyMessage, ToolMessage


def trim_messages_safely(
    messages: list[AnyMessage], max_messages: int = 6
) -> list[AnyMessage]:
    """Corta o histórico sem NUNCA deixar um ToolMessage órfão sem o AIMessage(tool_calls) anterior.

    Corrige o bug clássico de `messages[-20:]` que gera ValidationException no Bedrock/OpenAI.
    """
    if len(messages) <= max_messages:
        return list(messages)

    window = list(messages[-max_messages:])
    while window and isinstance(window[0], ToolMessage):
        window.pop(0)
    return window
