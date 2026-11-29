"""06 - 用假的模型重播固定的對話，比較兩種放 skills 的方式。

  按需載入（本課的做法）：系統提示只放 skills 的名稱和說明，模型需要時呼叫 load_skill。
  全部預先放入：把每個 skill 的全文都放進系統提示，模型不必呼叫 load_skill。

假模型照劇本呼叫工具。工具是真的執行（讀取本資料夾的檔案），write_file 的確認一律
自動回答 n，所以不會寫檔。整個過程不連線、不花錢。

執行：
  uv run python 06_skills/replay.py        # 只有本課的 2 個 skill
  uv run python 06_skills/replay.py 20     # 再加 20 個沒用到的假 skill，模擬較大的 skill 庫
"""

from __future__ import annotations

import json
import logging
import sys
from types import SimpleNamespace
from typing import Any

from context import Conversation
from main import BASE_PROMPT, run_task
from permissions import PermissionManager
from skills import SKILLS_ROOT, Skill, catalog
from tools import SKILLS

logging.disable(logging.CRITICAL)  # 只看最後的表格

# (使用者任務, [(工具, 參數), ...])。load_skill 那一步只在「按需載入」時執行。
SCRIPT = [
    (
        "Explain main.py.",
        [("load_skill", {"name": "explain-code"}), ("read_file", {"path": "main.py"})],
    ),
    (
        "Take notes about the permission rules.",
        [
            ("load_skill", {"name": "write-notes"}),
            ("read_file", {"path": "skills/write-notes/template.md"}),
            (
                "write_file",
                {"path": "notes-permissions.md", "content": "# notes\n" * 50},
            ),
        ],
    ),
    ("List the folder.", [("list_dir", {"path": "."})]),
    ("What is 2 + 3?", []),
]
ANSWER = "Done. " + "Explanation. " * 20
# 預算設得很大，讓 05 的整理不介入，只比較 skills 的放法。
BUDGET = 100_000


class FakeMessage:
    """模仿 OpenAI SDK 回傳的 message 物件，只實作 main.py 用到的部分。"""

    def __init__(self, content: str | None = None, call: Any = None) -> None:
        self.content = content
        self.tool_calls = [call] if call else None

    def model_dump(self, exclude_none: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {"role": "assistant"}
        if self.content:
            data["content"] = self.content
        if self.tool_calls:
            data["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {
                        "name": c.function.name,
                        "arguments": c.function.arguments,
                    },
                }
                for c in self.tool_calls
            ]
        return data


class FakeClient:
    """照劇本回應的假模型，並記錄每次請求送出多少字元。"""

    def __init__(self) -> None:
        self.replies: list[FakeMessage] = []
        self.sent_chars: list[int] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, model: str, messages: list[dict[str, Any]], **_: Any) -> Any:
        self.sent_chars.append(len(json.dumps(messages, ensure_ascii=False)))
        message = self.replies.pop(0)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=None,  # 有些端點不回傳 usage，這裡模擬這種情況
        )


def replay(system_prompt: str, on_demand: bool) -> dict[str, int]:
    client = FakeClient()
    convo = Conversation(system_prompt, budget=BUDGET)
    perms = PermissionManager(ask=lambda name, args: ("n", "replay denies writes"))
    calls = 0
    for i, (task, steps) in enumerate(SCRIPT, 1):
        replies = []
        for j, (tool, args) in enumerate(steps):
            if tool == "load_skill" and not on_demand:
                continue  # 全文已經在系統提示裡，不需要載入
            call = SimpleNamespace(
                id=f"call_{i}_{j}",
                type="function",
                function=SimpleNamespace(name=tool, arguments=json.dumps(args)),
            )
            replies.append(FakeMessage(call=call))
        client.replies = replies + [FakeMessage(content=ANSWER)]
        calls += len(replies)
        run_task(client, "fake", task, convo, perms)
    first = client.sent_chars[0]
    return {
        "system": len(system_prompt),
        "requests": len(client.sent_chars),
        "tool_calls": calls,
        "first": first,
        "total": sum(client.sent_chars),
    }


def unused_skills(count: int) -> dict[str, Skill]:
    """假的 skills，模擬一個比較大的 skill 庫。劇本不會用到它們。
    全文長度取本課兩個 skill 的平均。"""
    size = sum(len(s.body) for s in SKILLS.values()) // max(len(SKILLS), 1)
    return {
        f"unused-{k}": Skill(
            f"unused-{k}",
            "A skill that this replay never uses. Use when the user asks for task "
            f"number {k}.",
            "Step. " * (size // 6),
            SKILLS_ROOT / f"unused-{k}",
        )
        for k in range(1, count + 1)
    }


def main() -> None:
    extra = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    library = {**SKILLS, **unused_skills(extra)}
    # 按需載入：系統提示只有目錄。假 skill 也會出現在目錄裡。
    on_demand_prompt = "\n\n".join([BASE_PROMPT, catalog(library)])
    # 全部預先放入：每個 skill 的全文都在系統提示裡。
    bodies = "\n\n".join(
        f'<skill name="{s.name}">\n{s.body}\n</skill>' for s in library.values()
    )
    eager_prompt = f"{BASE_PROMPT}\n\nSkills (full text):\n{bodies}"
    rows = [
        ("按需載入（06）", replay(on_demand_prompt, on_demand=True)),
        ("全部預先放入", replay(eager_prompt, on_demand=False)),
    ]
    print(
        f"skills：{len(SKILLS)} 個真的 + {extra} 個沒用到的，"
        f"{len(SCRIPT)} 個任務，預算 {BUDGET}（不整理）"
    )
    print("方式 | 系統提示字元 | 請求數 | 工具呼叫 | 第一次請求字元 | 累計送出字元")
    for label, r in rows:
        print(
            f"{label} | {r['system']:,} | {r['requests']} | {r['tool_calls']} | "
            f"{r['first']:,} | {r['total']:,}"
        )


if __name__ == "__main__":
    main()
