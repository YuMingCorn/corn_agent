"""05 - 用假的模型重播一段固定的對話，觀察上下文的大小。

假模型照劇本回應：每個任務先呼叫一個工具，再回一段文字。工具是真的執行
（讀取本資料夾的檔案），write_file 的確認一律自動回答 n，所以不會寫檔。
摘要也用假的函式代替。整個過程不連線、不花錢。

執行：
  uv run python 05_context_management/replay.py 100000   # 預算很大，等於 04 的行為
  uv run python 05_context_management/replay.py 6000     # 只需要清理
  uv run python 05_context_management/replay.py 2500     # 清理之後還要摘要
"""

from __future__ import annotations

import json
import logging
import sys
from types import SimpleNamespace
from typing import Any

from context import Conversation
from main import SYSTEM_PROMPT, run_task
from permissions import PermissionManager

logging.disable(logging.CRITICAL)  # 只看最後的表格

# (使用者任務, 模型要呼叫的工具, 參數)
SCRIPT = [
    ("Read main.py and explain it.", "read_file", {"path": "main.py"}),
    ("Now read tools.py.", "read_file", {"path": "tools.py"}),
    ("And permissions.py.", "read_file", {"path": "permissions.py"}),
    (
        "Write a summary to notes.txt.",
        "write_file",
        {"path": "notes.txt", "content": "x" * 3000},
    ),
    ("Read context.py.", "read_file", {"path": "context.py"}),
    ("List the folder.", "list_dir", {"path": "."}),
]
ANSWER = "Done. " + "Explanation. " * 40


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


def fake_summarize(previous: str, messages: list[dict[str, Any]]) -> str:
    return (
        "The user asked to read main.py, tools.py and permissions.py, and the agent "
        "explained them. Writing notes.txt was denied by the user; do not retry it."
    )


def main() -> None:
    budget = int(sys.argv[1]) if len(sys.argv) > 1 else 6000
    client = FakeClient()
    convo = Conversation(SYSTEM_PROMPT, summarize=fake_summarize, budget=budget)
    perms = PermissionManager(ask=lambda name, args: ("n", "replay denies writes"))

    print(f"預算 {budget} tokens")
    print("任務 | 保留的輪數 | 估計 tokens | 有摘要")
    for i, (task, tool, args) in enumerate(SCRIPT, 1):
        call = SimpleNamespace(
            id=f"call_{i}",
            type="function",
            function=SimpleNamespace(name=tool, arguments=json.dumps(args)),
        )
        client.replies = [FakeMessage(call=call), FakeMessage(content=ANSWER)]
        run_task(client, "fake", task, convo, perms)
        summary = "是" if convo.summary else "否"
        print(f"{i:4} | {len(convo.turns):10} | {convo.tokens():11} | {summary}")
    print(
        f"共 {len(client.sent_chars)} 次請求，累計送出 {sum(client.sent_chars):,} 字元，"
        f"最大一次 {max(client.sent_chars):,} 字元"
    )


if __name__ == "__main__":
    main()
