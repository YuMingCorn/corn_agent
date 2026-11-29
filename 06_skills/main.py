"""06 - The agent from 05, plus skills: instructions that are loaded only when needed."""

from __future__ import annotations

import sys
from typing import Any

from context import Conversation, breakdown, estimate_tokens, make_model_summarizer
from permissions import PermissionManager
from skills import catalog, render_skill
from tools import SKILLS, TOOLS, execute_tool, get_schemas, parse_args

from utils import get_logger, get_openai_client

human_logger = get_logger("HUMAN")
harness_logger = get_logger("HARNESS")
model_logger = get_logger("MODEL")

MAX_STEPS = 10
BASE_PROMPT = (
    "You are a helpful assistant with access to local tools. "
    "Use the tools when you need to list, read, or write files, or run shell commands. "
    "All file paths are relative to the workspace folder. "
    "If a tool result says an action was blocked or denied, do not retry the same action. "
    "A skill is instructions, not a permission: every tool call is still checked. "
    "When the task is complete, reply with a clear final answer."
)
# Level 1 of the skills: only the catalog goes into the system prompt, never the bodies.
SYSTEM_PROMPT = "\n\n".join(p for p in (BASE_PROMPT, catalog(SKILLS)) if p)


def _preview(text: str | None, limit: int = 120) -> str:
    """Compress multi-line text into a single-line preview for readable logs."""
    single_line = " ".join((text or "").splitlines()).strip()
    if len(single_line) <= limit:
        return single_line
    return f"{single_line[:limit]}..."


def handle_call(step: int, call: Any, perms: PermissionManager) -> str:
    """Check one tool call, then run it. The result is always text for the model.
    Order: call type -> known tool and valid arguments -> permission check -> run."""
    if call.type != "function":
        harness_logger.warning(
            f"[Step {step}] Skipping unsupported tool call type: {call.type}"
        )
        return f"Tool execution error: unsupported tool call type {call.type!r}"

    name = call.function.name
    raw_args = call.function.arguments or "{}"
    model_logger.info(f"[Step {step}] Tool call -> {name}({_preview(raw_args)})")

    args, error = parse_args(name, raw_args)
    if error:
        return error

    decision = perms.check(name, args)
    if not decision.allowed:
        # Send the denial back, so the model can choose another way.
        return f"Permission denied: {decision.reason}"

    harness_logger.info(f"[Step {step}] Executing local tool: {name}")
    return execute_tool(name, args)


def run_task(
    client: Any,
    model: str,
    task: str,
    convo: Conversation,
    perms: PermissionManager,
) -> str:
    """Run the agent loop for one user task.

    `convo` holds the whole conversation, so later turns can refer to earlier ones.
    Before each request, convo.fit() keeps it under the token budget.
    """
    human_logger.info(f"Submitted task: {task}")
    convo.add_user(task)
    tool_schemas = get_schemas()

    for step in range(1, MAX_STEPS + 1):
        convo.fit()
        messages = convo.messages()
        estimate = convo.tokens()
        harness_logger.info(
            f"[Step {step}/{MAX_STEPS}] Sending {len(messages)} message(s), "
            f"about {estimate}/{convo.budget} tokens (our estimate)"
        )
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=tool_schemas,
        )
        choice = resp.choices[0]
        msg = choice.message
        convo.add(msg.model_dump(exclude_none=True))

        model_logger.info(f"[Step {step}] finish_reason={choice.finish_reason}")
        if resp.usage is not None:
            model_logger.info(
                f"[Step {step}] Tokens: prompt={resp.usage.prompt_tokens} "
                f"(our estimate {estimate}), completion={resp.usage.completion_tokens}"
            )
        if msg.content:
            model_logger.info(f"[Step {step}] Response: {_preview(msg.content)}")

        # No tool calls means the model considers the task complete
        if not msg.tool_calls:
            model_logger.info(f"[Step {step}] No tool calls -> returning final answer")
            harness_logger.info(f"Task finished in {step} step(s)")
            return msg.content or ""

        model_logger.info(f"[Step {step}] Requested {len(msg.tool_calls)} tool call(s)")

        # Every tool call needs a matching "tool" message, or the API rejects the next request
        for call in msg.tool_calls:
            result = handle_call(step, call, perms)
            harness_logger.info(
                f"[Step {step}] Adding tool output ({len(result)} chars): "
                f"{_preview(result)}"
            )
            convo.add({"role": "tool", "tool_call_id": call.id, "content": result})

    harness_logger.warning(f"Stopped after reaching the {MAX_STEPS}-step limit")
    return f"(Stopped after reaching the {MAX_STEPS}-step limit.)"


def show_context(convo: Conversation) -> None:
    """Print how the context is used, like /context in coding agents."""
    total = convo.tokens()
    print(f"\nContext: about {total} of {convo.budget} tokens (our estimate)")
    for kind, tokens in sorted(breakdown(convo.messages()).items()):
        print(f"  {kind:<24} {tokens:>6}  {tokens * 100 // max(total, 1):>3}%")
    print(
        f"  turns kept: {len(convo.turns)}, summary: {'yes' if convo.summary else 'no'}"
    )


def show_skills() -> None:
    """Print the skills and what each level costs, like /skills in coding agents."""
    if not SKILLS:
        print("\nNo skills found in the skills folder.")
        return
    listed = estimate_tokens([{"role": "system", "content": catalog(SKILLS)}])
    print(f"\nSkills (the catalog costs about {listed} tokens in every request):")
    for skill in SKILLS.values():
        body = estimate_tokens([{"role": "tool", "content": render_skill(skill)}])
        print(f"  /{skill.name:<16} body about {body:>4} tokens, only when loaded")
        print(f"   {skill.description}")


def invoke_skill(text: str) -> str | None:
    """Turn "/explain-code main.py" into a task that already holds the skill body.
    The user chose the skill, so the model does not need to call load_skill.
    Return None if the name after "/" is not a skill."""
    name, _, rest = text[1:].partition(" ")
    skill = SKILLS.get(name)
    if skill is None:
        return None
    human_logger.info(f"Invoked skill {name}")
    task = rest.strip() or "(no extra details)"
    return (
        f"Use this skill for the task below.\n\n{render_skill(skill)}\n\nTask: {task}"
    )


def main() -> None:
    client, model = get_openai_client()
    harness_logger.info(
        f"Agent ready (model={model}, max_steps={MAX_STEPS}, tools={list(TOOLS)})"
    )
    convo = Conversation(SYSTEM_PROMPT, summarize=make_model_summarizer(client, model))
    harness_logger.info(f"Context budget: {convo.budget} tokens")
    harness_logger.info(f"Skills: {list(SKILLS) or 'none'}")
    perms = PermissionManager()

    # One-shot mode: pass a task on the command line, then exit
    if len(sys.argv) >= 2:
        task = sys.argv[1]
        if task.startswith("/"):
            task = invoke_skill(task) or task
        print(run_task(client, model, task, convo, perms))
        return

    # Interactive mode: keep the conversation until the user types exit or quit.
    # /context shows the budget, /skills lists the skills, /<skill> <task> uses one.
    while True:
        try:
            question = input("\nUser input: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if question.lower() in ("exit", "quit"):
            break
        if not question:
            continue
        if question == "/context":
            show_context(convo)
            continue
        if question == "/skills":
            show_skills()
            continue
        if question.startswith("/"):
            task = invoke_skill(question)
            if task is None:
                print(
                    "Unknown command. Try /context, /skills, or /<skill name> <task>."
                )
                continue
            question = task
        answer = run_task(client, model, question, convo, perms)
        print(f"\nAssistant: {answer}")

    harness_logger.info("Session ended")


if __name__ == "__main__":
    main()
