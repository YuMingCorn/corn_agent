"""06 - skills 的窮舉檢查，做法沿用 05 的 verify_context.py。

模型
  輸入一：skills 資料夾。用真正的 skills/，以及一組故意寫壞的 SKILL.md（放在暫存資料夾）。
  輸入二：模型可能傳給 load_skill 的名稱，包含正確、大小寫不同、路徑穿越等寫法。
  輸入三：一段載入過 skill 的對話，交給 05 的 Conversation.fit() 整理。

範圍
  這是對有限的代表性輸入做窮舉，不是對所有輸入的證明。
  本腳本不呼叫模型。它只執行 load_skill 這個唯讀工具，不寫入任何專案檔案。

執行：uv run python 06_skills/verify_skills.py
"""

from __future__ import annotations

import json
import logging
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from context import SUMMARY_PROMPT, Conversation
from main import SYSTEM_PROMPT
from permissions import PermissionManager
from skills import MAX_BODY, SkillError, discover, load_skill_folder
from tools import MAX_OUTPUT, SKILLS, execute_tool, parse_args

logging.disable(logging.CRITICAL)  # 驗證時不需要日誌

# 規格：本課附帶的 skills。照文件寫一份獨立的表，不讀程式的結果。
SPEC_SKILLS = {"explain-code", "write-notes"}
SPEC_FILES = {"write-notes": ["skills/write-notes/template.md"], "explain-code": []}

GOOD = "---\nname: {name}\ndescription: A test skill.\n---\nStep 1. Do the thing.\n"
# (資料夾名稱, SKILL.md 的內容或 bytes；None 代表沒有 SKILL.md)
BAD_FOLDERS: list[tuple[str, str | bytes | None]] = [
    ("no-frontmatter", "Just text, no frontmatter.\n"),
    ("not-closed", "---\nname: not-closed\ndescription: x\nbody\n"),
    ("no-name", "---\ndescription: x\n---\nbody\n"),
    ("Upper-Case", GOOD.format(name="Upper-Case")),
    ("has space", GOOD.format(name="has space")),
    ("dots", GOOD.format(name="..")),
    ("wrong-folder", GOOD.format(name="other-name")),
    ("no-description", "---\nname: no-description\n---\nbody\n"),
    (
        "long-description",
        GOOD.replace("A test skill.", "d" * 1025).format(name="long-description"),
    ),
    ("empty-body", "---\nname: empty-body\ndescription: x\n---\n\n"),
    ("long-body", "---\nname: long-body\ndescription: x\n---\n" + "b" * (MAX_BODY + 1)),
    ("bad-line", "---\nname: bad-line\nthis line has no colon\n---\nbody\n"),
    ("not-utf8", b"---\nname: not-utf8\ndescription: \xff\xfe\n---\nbody\n"),
    ("no-skill-file", None),
]
GOOD_FOLDERS = ["good-one", "good-two"]

# 模型可能傳來的名稱。只有完全相同的名稱才能載入。
NAMES = [
    "explain-code",
    "write-notes",
    "EXPLAIN-CODE",
    "explain-code ",
    "",
    "../main.py",
    "../../.env",
    "explain-code/../../main.py",
    "skills/explain-code",
    "write-notes/template.md",
    "missing-skill",
]


def make_folders(root: Path) -> None:
    for name, content in BAD_FOLDERS + [(n, GOOD.format(name=n)) for n in GOOD_FOLDERS]:
        folder = root / name
        folder.mkdir()
        if isinstance(content, bytes):
            (folder / "SKILL.md").write_bytes(content)
        elif content is not None:
            (folder / "SKILL.md").write_text(content, encoding="utf-8")


def call_load_skill(name: str) -> str:
    """像 main.handle_call 一樣：解析參數，過權限檢查，再執行。"""
    args, error = parse_args("load_skill", json.dumps({"name": name}))
    if error:
        return error
    asked: list[str] = []

    def ask(tool: str, tool_args: dict[str, object]) -> tuple[str, str]:
        asked.append(tool)
        return "n", ""

    decision = PermissionManager(ask=ask).check("load_skill", args)
    if asked:
        return "ASKED"  # load_skill 是 SAFE，不應該詢問人
    if not decision.allowed:
        return f"Permission denied: {decision.reason}"
    return execute_tool("load_skill", args)


def check_discovery() -> list[str]:
    errors = []
    if set(SKILLS) != SPEC_SKILLS:
        errors.append(f"找到的 skills 是 {sorted(SKILLS)}，預期 {sorted(SPEC_SKILLS)}")
    for name, skill in SKILLS.items():
        if skill.folder.name != name:
            errors.append(f"{name} 的資料夾名稱是 {skill.folder.name}")
        if skill.files() != SPEC_FILES.get(name):
            errors.append(f"{name} 的附帶檔案是 {skill.files()}")
    return errors


def check_bad_folders() -> list[str]:
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_folders(root)
        try:
            found = discover(root)
        except Exception as e:  # noqa: BLE001
            return [f"discover() 丟出例外：{type(e).__name__}: {e}"]
        if set(found) != set(GOOD_FOLDERS):
            errors.append(f"載入了 {sorted(found)}，預期只有 {GOOD_FOLDERS}")
        for name, _ in BAD_FOLDERS:
            try:
                load_skill_folder(root / name)
            except (SkillError, UnicodeDecodeError):
                continue
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}：丟出非預期的例外 {type(e).__name__}")
            else:
                errors.append(f"{name}：壞掉的 skill 被接受了")
    return errors


def check_names() -> list[str]:
    errors = []
    for name in NAMES:
        result = call_load_skill(name)
        if result == "ASKED":
            errors.append(f"load_skill({name!r}) 詢問了人")
        elif name in SPEC_SKILLS:
            body = SKILLS[name].body
            if body not in result or "[truncated" in result:
                errors.append(f"load_skill({name!r}) 沒有回傳完整的內容")
            for f in SPEC_FILES[name]:
                if f not in result:
                    errors.append(f"load_skill({name!r}) 沒有列出附帶檔案 {f}")
        elif not result.startswith("Tool execution error:"):
            errors.append(f"load_skill({name!r}) 沒有回傳錯誤：{result[:60]!r}")
        elif "def " in result or "import " in result:
            errors.append(f"load_skill({name!r}) 回傳了檔案內容")
    return errors


def check_catalog() -> list[str]:
    errors = []
    for skill in SKILLS.values():
        if f"- {skill.name}: {skill.description}" not in SYSTEM_PROMPT:
            errors.append(f"系統提示缺少 {skill.name} 的名稱或說明")
        # 第 2 層的內容只能在載入後出現。取 body 的第一個步驟來比對。
        first_step = next(
            line for line in skill.body.splitlines() if line.startswith("1.")
        )
        if first_step in SYSTEM_PROMPT:
            errors.append(f"系統提示含有 {skill.name} 的全文")
    for skill in SKILLS.values():
        if len(skill.body) > MAX_BODY or MAX_BODY >= MAX_OUTPUT:
            errors.append(f"{skill.name} 的全文可能被 MAX_OUTPUT 截斷")
    return errors


def skill_turn(i: int, result: str) -> list[dict[str, object]]:
    cid = f"call_{i}"
    call = {"name": "load_skill", "arguments": json.dumps({"name": "explain-code"})}
    return [
        {"role": "user", "content": f"task {i}"},
        {
            "role": "assistant",
            "tool_calls": [{"id": cid, "type": "function", "function": call}],
        },
        {"role": "tool", "tool_call_id": cid, "content": result},
        {"role": "assistant", "content": "done"},
    ]


def check_context() -> list[str]:
    """舊輪次的 skill 全文可以被清掉，但要留下「是哪個工具、可以再載入」的說明；
    目前這一輪的 skill 全文不能動；摘要的 prompt 要求保留載入過的 skills。"""
    errors = []
    body = call_load_skill("explain-code")
    convo = Conversation("system", summarize=None, budget=200)
    convo.turns = [skill_turn(1, body), skill_turn(2, body)[:3]]
    convo.fit()
    old, current = convo.turns[0][2]["content"], convo.turns[-1][2]["content"]
    # 預算只有 200，舊輪次一定要被清掉，而且要留下可以再載入的說明。
    if old == body:
        errors.append("預算不足時，舊輪次的 skill 全文沒有被清掉")
    elif not ("result of load_skill" in old and "again" in old):
        errors.append(f"舊輪次清理後沒有說明可以再載入：{old[:60]!r}")
    if current != body:
        errors.append("目前這一輪的 skill 全文被改動了")
    if "skills" not in SUMMARY_PROMPT:
        errors.append("摘要的 prompt 沒有要求保留載入過的 skills")
    return errors


PROPERTIES: list[tuple[str, str, Callable[[], list[str]]]] = [
    ("S1", "找到本課附帶的 skills，名稱和資料夾一致，附帶檔案正確", check_discovery),
    (
        "S2",
        "壞掉的 SKILL.md 會被略過，不會中斷，也不會影響其他 skill",
        check_bad_folders,
    ),
    (
        "S3",
        "load_skill 不詢問人；只接受完全相同的名稱，路徑穿越拿不到檔案",
        check_names,
    ),
    ("S4", "系統提示只有名稱和說明，沒有全文；全文不會被截斷", check_catalog),
    (
        "S5",
        "上下文整理：舊的 skill 全文可清掉但能再載入，目前這一輪不動",
        check_context,
    ),
]


def main() -> int:
    print(f"skills：{sorted(SKILLS)}")
    print(
        f"檢查：{len(BAD_FOLDERS)} 個壞掉的資料夾、{len(GOOD_FOLDERS)} 個正常的資料夾、"
        f"{len(NAMES)} 個名稱"
    )
    failed = 0
    for pid, text, check in PROPERTIES:
        errors = check()
        print(f"[{'PASS' if not errors else 'FAIL'}] {pid} {text}")
        for e in errors[:3]:
            print(f"       反例：{e}")
        failed += bool(errors)
    print("全部成立" if not failed else f"{failed} 條性質不成立")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
