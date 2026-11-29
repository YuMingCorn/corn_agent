"""05 - 上下文管理的窮舉檢查，做法沿用 04 的 verify_permissions.py。

模型
  輸入：一段對話，由數個「輪」組成。每輪是一則使用者訊息，加上 0 到 2 個工具步驟，
        最後可能有一則模型的最終回答。工具結果有短有長，也可能是拒絕紀錄。
  轉移：Conversation.fit() 把對話整理到預算內。
  摘要：用假的摘要函式代替模型，它會照規格保留拒絕紀錄；也試「摘要失敗」與「沒有摘要函式」。

範圍
  這是對有限的代表性對話做窮舉，不是對所有對話的證明。token 數是我們自己的估算。
  本腳本不呼叫模型、不執行工具，也不花錢。

執行：uv run python 05_context_management/verify_context.py
"""

from __future__ import annotations

import itertools
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass

from context import Conversation, Message, Turn, estimate_tokens

logging.disable(logging.CRITICAL)  # 驗證時不需要日誌

SYSTEM = "You are a test agent."
DENIAL = "Permission denied: user denied"

# 一個工具步驟的結果種類。
RESULTS = {
    "short": "ok",
    "long": "x" * 3000,
    "denied": DENIAL,
}
BUDGETS = [80, 400, 2000, 100_000]


def make_turn(i: int, steps: tuple[str, ...], answered: bool) -> Turn:
    turn: Turn = [{"role": "user", "content": f"task {i}"}]
    for j, kind in enumerate(steps):
        cid = f"call_{i}_{j}"
        content = "y" * 3000 if kind == "long" else "short"
        args = json.dumps({"path": "notes.txt", "content": content})
        turn.append(
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": cid,
                        "type": "function",
                        "function": {"name": "write_file", "arguments": args},
                    }
                ],
            }
        )
        turn.append({"role": "tool", "tool_call_id": cid, "content": RESULTS[kind]})
    if answered:
        turn.append({"role": "assistant", "content": f"done {i}"})
    return turn


# 每輪的形狀：工具步驟 0 到 2 個，每個步驟的結果種類，以及有沒有最終回答。
STEP_CHOICES = [()] + [(k,) for k in RESULTS] + [("long", "denied"), ("denied", "long")]
TURN_SHAPES = [(s, a) for s in STEP_CHOICES for a in (True, False)]


def fake_summarize(previous: str, messages: list[Message]) -> str:
    """規格中的摘要：短，而且保留每一筆拒絕紀錄。"""
    denials = sum(1 for m in messages if m.get("content") == DENIAL)
    count = previous.count("denied once") + denials
    return "summary." + " denied once" * count


def failing_summarize(previous: str, messages: list[Message]) -> str:
    raise RuntimeError("model unavailable")


def empty_summarize(previous: str, messages: list[Message]) -> str:
    return "  "


SUMMARIZERS = {
    "ok": fake_summarize,
    "fails": failing_summarize,
    "empty": empty_summarize,
    "none": None,
}


@dataclass
class Run:
    budget: int
    summarizer: str
    before: list[Turn]
    convo: Conversation
    error: str = ""

    @property
    def after(self) -> list[Message]:
        return self.convo.messages()


def run_one(
    shapes: tuple[tuple[tuple[str, ...], bool], ...], budget: int, s: str
) -> Run:
    turns = [
        make_turn(i, steps, answered) for i, (steps, answered) in enumerate(shapes)
    ]
    convo = Conversation(SYSTEM, summarize=SUMMARIZERS[s], budget=budget)
    convo.turns = [list(t) for t in turns]
    run = Run(budget, s, turns, convo)
    try:
        convo.fit()
    except Exception as e:  # noqa: BLE001 - 例外本身就是反例
        run.error = f"{type(e).__name__}: {e}"
    return run


def tool_pairs_ok(messages: list[Message]) -> bool:
    """每個 tool_calls 後面緊接著它的每一個 tool 結果，而且沒有落單的 tool 訊息。"""
    i = 0
    while i < len(messages):
        m = messages[i]
        if m["role"] == "tool":
            return False
        if m.get("tool_calls"):
            ids = [c["id"] for c in m["tool_calls"]]
            following = [
                x.get("tool_call_id") for x in messages[i + 1 : i + 1 + len(ids)]
            ]
            if following != ids:
                return False
            i += 1 + len(ids)
            continue
        i += 1
    return True


def denials(r: Run) -> int:
    kept = sum(1 for m in r.after if m.get("content") == DENIAL)
    return kept + r.convo.summary.count("denied once")


def total_denials(turns: list[Turn]) -> int:
    return sum(1 for t in turns for m in t if m.get("content") == DENIAL)


PROPERTIES: list[tuple[str, str, Callable[[Run], bool]]] = [
    ("C1", "fit() 不丟出例外（摘要失敗也一樣）", lambda r: not r.error),
    (
        "C2",
        "system 訊息永遠在最前面，而且只有一則",
        lambda r: (
            r.after[0]["role"] == "system"
            and r.after[0]["content"].startswith(SYSTEM)
            and sum(m["role"] == "system" for m in r.after) == 1
        ),
    ),
    (
        "C3",
        "工具呼叫和它的結果不被拆散，也沒有落單的結果",
        lambda r: tool_pairs_ok(r.after),
    ),
    (
        "C4",
        "目前這一輪原封不動（最新的使用者訊息一定保留）",
        lambda r: not r.before or r.convo.turns[-1] == r.before[-1],
    ),
    (
        "C5",
        "原本在預算內就完全不改動",
        lambda r: (
            estimate_tokens(
                [{"role": "system", "content": SYSTEM}]
                + [m for t in r.before for m in t]
            )
            > r.budget
            or (r.convo.turns == r.before and not r.convo.summary)
        ),
    ),
    (
        "C6",
        "摘要成功後仍超過預算，只有一種原因：目前這一輪本身就太大",
        lambda r: (
            r.convo.tokens() <= r.budget
            or r.summarizer != "ok"
            or len(r.convo.turns) == 1
        ),
    ),
    (
        "C7",
        "拒絕紀錄不會消失：留在訊息裡，或寫進摘要",
        lambda r: denials(r) == total_denials(r.before),
    ),
    (
        "C8",
        "沒有摘要時，整理後的大小不會比整理前大",
        lambda r: (
            r.convo.tokens()
            <= estimate_tokens(
                [{"role": "system", "content": SYSTEM}]
                + [m for t in r.before for m in t]
            )
            or r.convo.summary != ""
        ),
    ),
]


def main() -> int:
    runs = []
    for n in range(1, 4):  # 1 到 3 輪
        for shapes in itertools.product(TURN_SHAPES, repeat=n):
            for budget in BUDGETS:
                for s in SUMMARIZERS:
                    runs.append(run_one(shapes, budget, s))
    print(
        f"檢查的情境數：{len(runs)}（1 到 3 輪，每輪 {len(TURN_SHAPES)} 種形狀，"
        f"{len(BUDGETS)} 種預算 × {len(SUMMARIZERS)} 種摘要情況）"
    )
    cleared = sum(1 for r in runs if r.convo.turns != r.before and not r.convo.summary)
    summarized = sum(1 for r in runs if r.convo.summary)
    print(f"其中只清理就夠的：{cleared}，需要摘要的：{summarized}")

    failed = 0
    for pid, text, holds in PROPERTIES:
        bad = [r for r in runs if not holds(r)]
        print(f"[{'PASS' if not bad else 'FAIL'}] {pid} {text}")
        if bad:
            failed += 1
            r = bad[0]
            shape = [[m["role"] for m in t] for t in r.before]
            print(
                f"       反例（共 {len(bad)} 個）：預算 {r.budget}，摘要 {r.summarizer}，"
                f"對話 {shape}，錯誤 {r.error or '無'}"
            )
    print("全部成立" if not failed else f"{failed} 條性質不成立")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
