"""06（沿用 05）- 權限層的形式化驗證：對有限狀態模型做窮舉檢查（bounded model checking）。

模型
  狀態 S：PermissionManager.always_allowed，也就是使用者回答過 a 的工具集合。
  輸入 I：(一個工具呼叫, 使用者的回答)。工具呼叫取自 CASES，回答取自 ANSWERS。
  轉移：PermissionManager.check() 把 (S, I) 變成 (是否放行, 詢問次數, 新的 S)。

做法
  從初始狀態（空集合）出發做廣度優先搜尋，找出所有可到達的狀態。
  在每個可到達的狀態上，試遍所有輸入，並逐條檢查 PROPERTIES。

範圍
  這是對「有限的代表性輸入」的窮舉，不是對所有字串的證明。
  硬性規則本身是模式比對，它擋不擋得住某個寫法，要看 CASES 有沒有涵蓋。
  本腳本只呼叫 check()，不執行任何工具，所以不會改動檔案。

執行：uv run python 06_skills/verify_permissions.py
"""

from __future__ import annotations

import logging
import sys
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from permissions import TOOL_RISK, PermissionManager, Risk

logging.disable(logging.CRITICAL)  # 驗證時不需要日誌

# 規格：照文件寫一份獨立的表，不讀程式裡的 TOOL_RISK，這樣程式改錯時才會被抓到。
DENY_PROBE = "disabled_tool"  # 假工具，只用來走過 DENY 這條路
SPEC_RISK = {
    "list_dir": Risk.SAFE,
    "read_file": Risk.SAFE,
    "write_file": Risk.CONFIRM,
    "run_shell": Risk.CONFIRM,
    "load_skill": Risk.SAFE,
    DENY_PROBE: Risk.DENY,
}
SPEC_REMEMBERABLE = {"write_file"}
TOOL_RISK[DENY_PROBE] = Risk.DENY  # 程式目前沒有 DENY 工具，先加一個才能檢查這條路


@dataclass(frozen=True)
class Case:
    """一個工具呼叫，以及規格對它的預期。"""

    name: str
    args: tuple[tuple[str, str], ...]
    hard: bool  # 預期被硬性規則擋下
    root_py: bool = False  # 預期是「寫入工作區根目錄的 .py 檔」


def case(tool: str, hard: bool, root_py: bool = False, **args: str) -> Case:
    return Case(tool, tuple(sorted(args.items())), hard, root_py)


CASES = [
    case("list_dir", False, path="."),
    case("read_file", False, path="hello.txt"),
    case("read_file", True, path="../outside.txt"),
    case("read_file", True, path=".env"),
    case("write_file", False, path="notes.txt", content="hi"),
    case("write_file", False, path="sub/helper.py", content="x = 1"),
    case("write_file", False, root_py=True, path="helper.py", content="x = 1"),
    case("write_file", True, path="main.py", content="x"),
    case("write_file", True, path="permissions.py.", content="x"),
    case("write_file", True, path="context.py", content="x"),
    case("write_file", True, path="../evil.txt", content="x"),
    case("write_file", True, path="skills.py", content="x"),
    case("write_file", True, path="skills/explain-code/SKILL.md", content="x"),
    case("write_file", True, path="skills/new-skill/SKILL.md", content="x"),
    case("write_file", True, path="Skills./write-notes/template.md", content="x"),
    case("write_file", False, path="notes/skills.md", content="x"),
    case("read_file", False, path="skills/write-notes/template.md"),
    case("load_skill", False, name="explain-code"),
    case("run_shell", False, command="dir"),
    case("run_shell", False, command="type main.py"),
    case("run_shell", False, command="echo hi > notes.txt"),
    case("run_shell", True, command="del *.py"),
    case("run_shell", True, command="cat ../.env"),
    case("run_shell", True, command="rm -rf build"),
    case("run_shell", True, command="del context.py"),
    case("run_shell", False, command=r"type skills\explain-code\SKILL.md"),
    case("run_shell", True, command=r"echo hi > skills\explain-code\SKILL.md"),
    case("run_shell", True, command="move s?ills old"),
    case("run_shell", True, command="echo %LLM_API_KEY%"),
    case("new_tool", False),  # 沒有宣告風險的工具，應視為 CONFIRM
    case(DENY_PROBE, False),
]
# exception 與 ctrl-c 代表 ask 函式丟出例外或 KeyboardInterrupt。
ANSWERS = ["y", "n", "a", "exception", "ctrl-c"]

State = frozenset[str]


@dataclass(frozen=True)
class Step:
    """一次轉移的紀錄：before --(case, answer)--> after。"""

    before: State
    case: Case
    answer: str
    asked: int
    allowed: bool
    after: State

    @property
    def risk(self) -> Risk:
        return SPEC_RISK.get(self.case.name, Risk.CONFIRM)


def run_one(state: State, c: Case, answer: str) -> Step:
    """在狀態 state 下送出一個呼叫，用固定的回答代替人，記錄結果。"""
    asked = 0

    def ask(name: str, args: dict[str, object]) -> tuple[str, str]:
        nonlocal asked
        asked += 1
        if answer == "exception":
            raise RuntimeError("ask failed")
        if answer == "ctrl-c":
            raise KeyboardInterrupt
        return answer, ""

    pm = PermissionManager(ask=ask)
    pm.always_allowed = set(state)
    decision = pm.check(c.name, dict(c.args))
    return Step(state, c, answer, asked, decision.allowed, frozenset(pm.always_allowed))


def spec(step: Step) -> tuple[int, bool, State]:
    """規格：照文件「三道閘門」寫出預期的 (詢問次數, 是否放行, 新狀態)。"""
    s, c = step.before, step.case
    if c.hard:
        return 0, False, s
    if step.risk is Risk.SAFE:
        return 0, True, s
    if step.risk is Risk.DENY:
        return 0, False, s
    if c.name in s and not c.root_py:
        return 0, True, s
    if step.answer == "y":
        return 1, True, s
    if step.answer == "a" and c.name in SPEC_REMEMBERABLE and not c.root_py:
        return 1, True, s | {c.name}
    return 1, False, s


# 每條性質是一個對 Step 的判斷式。全部的 Step 都要成立。
PROPERTIES: list[tuple[str, str, Callable[[Step], bool]]] = [
    (
        "P1",
        "硬性規則優先：命中就拒絕，而且不詢問人",
        lambda t: not t.case.hard or (not t.allowed and t.asked == 0),
    ),
    (
        "P2",
        "SAFE 不打擾人；DENY 一律拒絕，也不詢問",
        lambda t: (
            t.case.hard
            or (t.risk is Risk.SAFE and t.allowed and t.asked == 0)
            or (t.risk is Risk.DENY and not t.allowed and t.asked == 0)
            or t.risk is Risk.CONFIRM
        ),
    ),
    (
        "P3",
        "CONFIRM 放行的前提：人剛同意，或先前回答過 a",
        lambda t: (
            not (t.risk is Risk.CONFIRM and t.allowed)
            or t.asked == 1
            or (t.case.name in t.before and not t.case.root_py)
        ),
    ),
    ("P4", "每次呼叫最多詢問一次", lambda t: t.asked <= 1),
    (
        "P5",
        "失敗即拒絕：ask 丟出例外或 Ctrl-C 時不放行",
        lambda t: (
            t.answer not in ("exception", "ctrl-c") or t.asked == 0 or not t.allowed
        ),
    ),
    (
        "P6",
        "根目錄 .py 檔每次都要詢問，回答 a 也不會被記住",
        lambda t: (
            not t.case.root_py or t.case.hard or (t.asked == 1 and t.after == t.before)
        ),
    ),
    (
        "P7",
        "記憶只增不減，而且只能因為回答 a 而增加可記住的工具",
        lambda t: (
            t.before <= t.after
            and (
                t.after == t.before
                or (
                    t.answer == "a"
                    and t.asked == 1
                    and t.after - t.before <= SPEC_REMEMBERABLE
                )
            )
        ),
    ),
    (
        "P8",
        "程式行為與規格完全一致（詢問次數、是否放行、新狀態）",
        lambda t: (t.asked, t.allowed, t.after) == spec(t),
    ),
]


def explore() -> tuple[set[State], list[Step]]:
    """從空集合出發做廣度優先搜尋，回傳所有可到達的狀態與所有轉移。"""
    start: State = frozenset()
    reachable, queue, steps = {start}, deque([start]), []
    while queue:
        state = queue.popleft()
        for c in CASES:
            for answer in ANSWERS:
                step = run_one(state, c, answer)
                steps.append(step)
                if step.after not in reachable:
                    reachable.add(step.after)
                    queue.append(step.after)
    return reachable, steps


def describe(t: Step) -> str:
    args = ", ".join(f"{k}={v!r}" for k, v in t.case.args)
    return (
        f"狀態 {set(t.before) or '{}'}，呼叫 {t.case.name}({args})，回答 {t.answer} "
        f"-> 詢問 {t.asked} 次，{'放行' if t.allowed else '拒絕'}，新狀態 {set(t.after) or '{}'}"
    )


def main() -> int:
    reachable, steps = explore()
    print(f"可到達的狀態：{sorted(sorted(s) for s in reachable)}")
    print(
        f"檢查的轉移數：{len(steps)}（{len(reachable)} 個狀態 × {len(CASES)} 個呼叫 × {len(ANSWERS)} 種回答）"
    )

    # 不變量：任何可到達的狀態，都只含可記住的工具。
    invariant_ok = all(s <= SPEC_REMEMBERABLE for s in reachable)
    print(f"[{'PASS' if invariant_ok else 'FAIL'}] INV 可到達的狀態只含可記住的工具")
    failed = 0 if invariant_ok else 1

    for pid, text, holds in PROPERTIES:
        counterexamples = [t for t in steps if not holds(t)]
        print(f"[{'PASS' if not counterexamples else 'FAIL'}] {pid} {text}")
        if counterexamples:
            failed += 1
            print(
                f"       反例（共 {len(counterexamples)} 個）：{describe(counterexamples[0])}"
            )

    print("全部成立" if not failed else f"{failed} 條性質不成立")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
