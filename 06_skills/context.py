"""Context management: keep the conversation under a token budget before each request.

`Conversation` owns the message list. main.py adds messages to it and asks it for the
messages to send. Before each request, `fit()` applies two steps, cheapest first:

1. Clear old tool results: long tool outputs and long tool arguments in older turns are
   replaced with a one-line placeholder. No model call. Messages are never removed, so a
   tool call and its result always stay together.
2. Summarize old turns: if still over budget, every turn except the current one is folded
   into a summary, and the summary is put into the system message. This costs one model call.

A turn is one user message and every assistant and tool message after it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any

from utils import get_logger

logger = get_logger("CONTEXT")

Message = dict[str, Any]
Turn = list[Message]

# Token budget for one request. Kept small by default, so learners can see it work.
CONTEXT_BUDGET = int(os.getenv("CONTEXT_BUDGET", "6000"))
# Tool outputs and arguments longer than this are cleared in older turns.
CLEAR_MIN_CHARS = 200
# Tool results that start with this are never cleared (see main.handle_call).
DENIAL_PREFIX = "Permission denied:"
# Per-message cost for the role and formatting, a rough guess.
MESSAGE_OVERHEAD = 4

# summarize(previous_summary, messages_to_fold) -> new summary
SummarizeFunc = Callable[[str, list[Message]], str]


# ---------------------------------------------------------------------------
# Measuring
# ---------------------------------------------------------------------------


def _text_tokens(text: str) -> int:
    """Rough token count without a tokenizer: about 1 token per CJK character and
    about 4 other characters per token. Real counts depend on the model."""
    cjk = sum(1 for ch in text if ord(ch) >= 0x2E80)
    return cjk + (len(text) - cjk + 3) // 4


def _message_text(message: Message) -> str:
    text = str(message.get("content") or "")
    for call in message.get("tool_calls") or []:
        text += call["function"]["name"] + call["function"]["arguments"]
    return text


def estimate_tokens(messages: list[Message]) -> int:
    return sum(MESSAGE_OVERHEAD + _text_tokens(_message_text(m)) for m in messages)


def breakdown(messages: list[Message]) -> dict[str, int]:
    """Estimated tokens per kind of message, for the /context command."""
    parts: dict[str, int] = {}
    for m in messages:
        kind = "assistant (tool calls)" if m.get("tool_calls") else m["role"]
        parts[kind] = (
            parts.get(kind, 0) + MESSAGE_OVERHEAD + _text_tokens(_message_text(m))
        )
    return parts


# ---------------------------------------------------------------------------
# Step 1: clear old tool results (no model call)
# ---------------------------------------------------------------------------


def _clear_arguments(arguments: str) -> str:
    """Replace long string values in a tool call's JSON arguments, such as write_file content."""
    try:
        args = json.loads(arguments)
    except json.JSONDecodeError:
        return arguments
    if not isinstance(args, dict):
        return arguments
    changed = {
        k: f"[cleared to save context, {len(v)} characters]"
        if isinstance(v, str) and len(v) > CLEAR_MIN_CHARS
        else v
        for k, v in args.items()
    }
    return json.dumps(changed, ensure_ascii=False)


def clear_turn(turn: Turn) -> Turn:
    """Return a copy of the turn with long tool outputs and arguments replaced."""
    names = {
        call["id"]: call["function"]["name"]
        for m in turn
        for call in m.get("tool_calls") or []
    }
    result: Turn = []
    for m in turn:
        content = str(m.get("content") or "")
        # Denials stay, so the model does not retry an action that was refused.
        if (
            m["role"] == "tool"
            and len(content) > CLEAR_MIN_CHARS
            and not content.startswith(DENIAL_PREFIX)
        ):
            name = names.get(m["tool_call_id"], "a tool")
            size = len(content)
            m = {
                **m,
                "content": f"[Cleared to save context: result of {name}, {size} characters. "
                "Call the tool again if you need it.]",
            }
        elif m.get("tool_calls"):
            calls = [
                {
                    **c,
                    "function": {
                        **c["function"],
                        "arguments": _clear_arguments(c["function"]["arguments"]),
                    },
                }
                for c in m["tool_calls"]
            ]
            m = {**m, "tool_calls": calls}
        result.append(m)
    return result


# ---------------------------------------------------------------------------
# Step 2: summarize old turns (one model call)
# ---------------------------------------------------------------------------

SUMMARY_PROMPT = (
    "You compress the earlier part of a conversation between a user and a tool-using agent. "
    "Write a plain-text summary of at most 150 words. Keep: what the user asked for, which "
    "files were read or written, which skills were loaded, important facts that were found, "
    "and every action that was denied or blocked, with its reason, so the agent does not "
    "retry it. "
    "Leave out file contents and details that are no longer needed."
)


def render(messages: list[Message], limit: int = 300) -> str:
    """Turn messages into short plain text for the summarizer."""
    lines = []
    for m in messages:
        if m.get("tool_calls"):
            for c in m["tool_calls"]:
                args = c["function"]["arguments"][:limit]
                lines.append(f"assistant called {c['function']['name']}({args})")
        if m.get("content"):
            lines.append(f"{m['role']}: {str(m['content'])[:limit]}")
    return "\n".join(lines)


def make_model_summarizer(client: Any, model: str) -> SummarizeFunc:
    """A summarizer that asks the same model through the OpenAI API, without tools."""

    def summarize(previous: str, messages: list[Message]) -> str:
        text = render(messages)
        if previous:
            text = f"Earlier summary:\n{previous}\n\nNew messages:\n{text}"
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SUMMARY_PROMPT},
                {"role": "user", "content": text},
            ],
        )
        return (resp.choices[0].message.content or "").strip()

    return summarize


# ---------------------------------------------------------------------------
# The conversation
# ---------------------------------------------------------------------------


class Conversation:
    """The only owner of the message list."""

    def __init__(
        self,
        system_prompt: str,
        summarize: SummarizeFunc | None = None,
        budget: int = CONTEXT_BUDGET,
    ) -> None:
        self.system_prompt = system_prompt
        self.summarize = summarize
        self.budget = budget
        self.summary = ""
        self.turns: list[Turn] = []
        # After a failed summary, do not retry until the next user task.
        self.summary_failed = False

    def add_user(self, text: str) -> None:
        """Start a new turn."""
        self.turns.append([{"role": "user", "content": text}])
        self.summary_failed = False

    def add(self, message: Message) -> None:
        """Add an assistant or tool message to the current turn."""
        self.turns[-1].append(message)

    def system_message(self) -> Message:
        content = self.system_prompt
        if self.summary:
            content += f"\n\nSummary of the earlier conversation:\n{self.summary}"
        return {"role": "system", "content": content}

    def messages(self) -> list[Message]:
        return [self.system_message()] + [m for turn in self.turns for m in turn]

    def tokens(self) -> int:
        return estimate_tokens(self.messages())

    def fit(self) -> None:
        """Bring the conversation under the budget. The current turn is never changed."""
        before = self.tokens()
        if before <= self.budget:
            return

        # Step 1: clear old tool results.
        self.turns = [clear_turn(t) for t in self.turns[:-1]] + self.turns[-1:]
        after = self.tokens()
        if after < before:
            logger.info(f"Cleared old tool results: {before} -> {after} tokens")
        if after <= self.budget:
            return

        # Step 2: summarize every turn except the current one.
        old = [m for turn in self.turns[:-1] for m in turn]
        if old and self.summarize and not self.summary_failed:
            try:
                summary = self.summarize(self.summary, old).strip()
                if not summary:
                    raise ValueError("the summary is empty")
            except Exception as e:  # noqa: BLE001 - keep the messages if the summary fails
                self.summary_failed = True
                logger.warning(
                    f"Summary failed, messages kept: {type(e).__name__}: {e}"
                )
            else:
                self.summary = summary
                folded = len(self.turns) - 1
                self.turns = self.turns[-1:]
                logger.info(
                    f"Summarized {folded} old turn(s): {after} -> {self.tokens()} tokens"
                )

        if self.tokens() > self.budget:
            logger.warning(
                f"Still over budget ({self.tokens()} > {self.budget} tokens). "
                "The current task alone is too large, so it is sent as it is."
            )
