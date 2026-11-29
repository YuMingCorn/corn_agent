# 06 - Skills（按需載入的工作說明）

本章節延續 `05_context_management`。到 05 為止，所有「該怎麼做事」的說明都寫在 `SYSTEM_PROMPT` 裡。說明越多，系統提示越長。而系統提示每次請求都要送出，05 的 `fit()` 也不能縮小它。

06 加入 **skill**。一個 skill 是一個資料夾，裡面的 `SKILL.md` 寫著一種工作的步驟，例如「怎麼解釋一個程式檔」或「怎麼用固定範本寫筆記」。Agent 平常只知道每個 skill 的名稱和一句說明。只有任務需要時，它才載入 skill 的全文。這個做法和 Claude Code 的 Agent Skills 相同。

本課仍然使用 OpenAI SDK 呼叫模型。找出 skills、解析 `SKILL.md` 和載入全文，都由我們自己實作，不使用框架，也不加新的套件。

## 從 05 的問題開始

假設我們想讓 Agent 學會 20 種工作，每種工作的步驟約 700 字元。如果全部寫進系統提示：

1. **每次請求都要付全部的成本。** 即使使用者只問「2 + 3 是多少」，20 種工作的步驟也會跟著送出。
2. **05 的整理幫不上忙。** `fit()` 只清理和摘要舊的輪次，系統提示不在它的處理範圍內。
3. **說明之間會互相干擾。** 一個很長的系統提示裡，模型比較難找到和目前任務有關的那一段。

所以 06 把說明分成三層，只有第 1 層會一直留在系統提示裡。

## 學習目標

- [x] 用 `SKILL.md` 的 frontmatter（`name`、`description`）描述一個 skill，不加入 YAML 套件
- [x] 三層按需載入：目錄放進系統提示，全文用 `load_skill` 載入，附帶檔案用 `read_file` 讀取
- [x] 兩種使用方式：模型自己判斷並呼叫 `load_skill`，或使用者輸入 `/<skill 名稱>` 直接指定
- [x] 壞掉的 skill 只會被略過，不會讓 Agent 無法啟動
- [x] 權限：skill 是說明，不是權限。`skills/` 資料夾對 Agent 是唯讀的
- [x] 和 05 的上下文整理一起運作：舊的 skill 全文可以被清掉，模型需要時再載入一次
- [x] 用重播實驗比較「按需載入」與「全部預先放入」，並用窮舉檢查驗證 skills 的性質

## 使用環境與套件

- 套件：`openai`、`python-dotenv`（和 05 相同，沒有新增）
- 共用模組：[utils/llm.py](../utils/llm.py)（`get_openai_client`）、[utils/logger.py](../utils/logger.py)（`get_logger`）
- 本地端模型：見根目錄 `.env`（`LLM_MODEL`）
- 預算：沿用 05 的環境變數 `CONTEXT_BUDGET`，預設 `6000`

## 執行方式

互動模式：

```powershell
uv run python 06_skills/main.py
```

互動模式中可以使用的指令：

| 輸入 | 作用 |
| :--- | :--- |
| `/skills` | 列出所有 skill，以及目錄和全文各約多少 tokens |
| `/explain-code main.py` | 由你指定使用 `explain-code`，後面的文字是任務 |
| `/context` | 和 05 相同，查看上下文用量 |
| `exit` 或 `quit` | 結束 |

不連線的重播實驗與驗證：

```powershell
uv run python 06_skills/replay.py
uv run python 06_skills/replay.py 20
uv run python 06_skills/verify_skills.py
uv run python 06_skills/verify_permissions.py
uv run python 06_skills/verify_context.py
```

> 互動模式會呼叫 `.env` 設定的模型。重播實驗與三個驗證腳本都不連線。

## 檔案分工

| 檔案 | 負責的事 | 和 05 的差別 |
| :--- | :--- | :--- |
| `main.py` | Agent 迴圈。系統提示加上 skills 目錄，新增 `/skills` 和 `/<skill 名稱>` | 系統提示改成 `BASE_PROMPT` 加上目錄 |
| `skills.py` | 找出 skills、解析與檢查 `SKILL.md`、產生目錄文字和全文 | 新檔案 |
| `skills/` | 本課附帶的兩個 skill | 新資料夾，Agent 只能讀不能寫 |
| `tools.py` | 工具定義與執行 | 新增 `load_skill` 工具 |
| `permissions.py` | 三道閘門 | `load_skill` 是 SAFE；`skills/` 與 `skills.py` 受保護 |
| `context.py` | 上下文整理 | 摘要的 prompt 要求保留「載入過哪些 skills」 |
| `replay.py` | 用假模型比較兩種放 skills 的方式 | 改寫成 06 的實驗 |
| `verify_skills.py` | skills 的窮舉檢查，見「形式化驗證」一節 | 新檔案，不連線 |
| `verify_permissions.py` | 權限驗證 | 新增 skills 相關的案例 |
| `verify_context.py` | 上下文整理驗證 | 只改了說明文字中的課程編號與路徑 |

匯入方向仍然是 `main -> permissions -> tools`。`tools.py` 會匯入 `skills.py`，`skills.py` 不匯入本課的任何其他檔案。

## 核心概念與實作筆記

### 一個 skill 長什麼樣子

```text
06_skills/skills/
├── explain-code/
│   └── SKILL.md
└── write-notes/
    ├── SKILL.md
    └── template.md      # 附帶檔案，第 3 層
```

`SKILL.md` 的開頭是兩條 `---` 之間的 frontmatter，後面是全文：

```markdown
---
name: write-notes
description: Write study notes to a Markdown file with a fixed template. Use when the user asks to take notes, write notes, or save a summary to a file.
---
# Write study notes

1. Read the template with read_file, path skills/write-notes/template.md.
...
```

`description` 要同時寫「做什麼」和「什麼時候用」。模型只看得到這一句，它要靠這一句判斷要不要載入。

`skills.py` 只支援 `key: value` 這種最簡單的 YAML 寫法，所以不需要 PyYAML。下列情況會被當成壞掉的 skill：

| 檢查 | 原因 |
| :--- | :--- |
| 沒有 frontmatter，或沒有結尾的 `---` | 無法分出 frontmatter 和全文 |
| frontmatter 中有一行不是 `key: value` | 無法確定這一行的意思，所以不猜 |
| `name` 不是小寫英文、數字和連字號，或超過 64 字元 | 使用者要能輸入 `/<name>` |
| `name` 和資料夾名稱不同 | 避免兩個地方的名稱不一致 |
| 沒有 `description`，或超過 1024 字元 | 模型無法判斷何時使用；說明太長也會讓目錄變大 |
| 全文是空的，或超過 6000 字元 | 04 的 `MAX_OUTPUT` 是 8000 字元，太長的全文會被截斷而沒有任何提示 |
| 檔案不是 UTF-8 | 無法讀取 |

壞掉的 skill 只會被略過，並記一筆 `SKILLS | Skipped skill folder ...` 警告。其他 skill 照常使用。

### 三層按需載入

| 層 | 內容 | 什麼時候進入上下文 | 怎麼進入 |
| :---: | :--- | :--- | :--- |
| 1 | 每個 skill 的名稱和說明（目錄） | 每次請求 | `main.py` 把 `catalog(SKILLS)` 接在系統提示後面 |
| 2 | `SKILL.md` 的全文 | 任務需要時 | 模型呼叫 `load_skill(name)`，全文成為工具結果 |
| 3 | 附帶檔案，例如 `template.md` | 全文的步驟要求時 | 模型用 `read_file` 讀取。`load_skill` 的結果會列出這些檔案的路徑 |

本課兩個 skill 的目錄約 112 tokens。兩份全文約 145 和 197 tokens，只在載入時才出現。

### 兩種使用方式

- **模型自己判斷**：模型看到目錄，判斷任務符合某個 skill，就呼叫 `load_skill`。這需要模型讀懂 `description`，所以模型不一定會用到它。
- **使用者指定**：輸入 `/explain-code main.py`。`main.py` 直接把全文放進使用者訊息，模型不需要再呼叫 `load_skill`。這種方式一定會用到 skill，也少一次請求。

### `load_skill` 為什麼用查表，不用路徑

`load_skill` 用名稱在 `SKILLS` 字典裡查，不會把名稱接成檔案路徑。所以 `../main.py`、`explain-code/../../main.py` 或大小寫不同的 `EXPLAIN-CODE` 都只會得到 `unknown skill` 錯誤。Windows 的檔名不分大小寫，如果用路徑讀檔，`EXPLAIN-CODE` 也讀得到，這會讓「名稱必須完全相同」的規則失效。

### skill 是說明，不是權限

skill 的全文會被模型當成指示來執行。寫進 skill 的內容，就等於寫進給模型的指示，所以要管好誰能修改它。06 用兩條規則處理：

1. **skill 不能增加權限。** 全文說「執行某個指令」，那個指令一樣要經過 04 的三道閘門。系統提示也明說：`A skill is instructions, not a permission`。
2. **Agent 不能修改 skills。** 如果 Agent 能寫入 `skills/`，一個被誘導的任務就能留下指示，讓之後每一次任務都照著做。所以 `permissions.py` 新增了硬性規則：
   - `write_file` 的路徑在 `skills/` 底下就拒絕。比對前先經過 `_real_name`，所以 `Skills/` 和 `skills./` 也算。
   - `run_shell` 的指令看起來會寫入，而且提到 `skill`，就拒絕。
   - 萬用字元檢查改成檢查路徑的每一段，所以 `move s?ills old` 也會被擋下。
   - `skills.py` 加入受保護的原始碼檔案。

讀取不受限制。`read_file skills/write-notes/template.md` 是 SAFE，`load_skill` 也是 SAFE。

### 和 05 上下文整理的關係

`load_skill` 的結果是一般的工具結果，長度超過 200 字元。所以：

- **目前這一輪**：05 從不改動目前這一輪，模型做完這個任務前都看得到全文。
- **舊的輪次**：超過預算時，全文會被換成 `[Cleared to save context: result of load_skill, ... Call the tool again if you need it.]`。模型之後如果還需要，可以再載入一次。
- **摘要**：`SUMMARY_PROMPT` 新增要求，保留「載入過哪些 skills」。
- **使用者指定的 skill**：全文在使用者訊息裡。05 只清理工具結果，所以它會一直留著，直到那一輪被摘要。

我們沒有讓 skill 的全文像拒絕紀錄一樣永遠保留。原因是全文可以隨時重新載入，而拒絕紀錄不能重新取得。

### 時序圖

```mermaid
sequenceDiagram
    actor Human as HUMAN (人類)
    participant Harness as HARNESS (main.py)
    participant Model as MODEL (LLM)
    participant Tools as TOOLS (tools.py)

    Note over Harness: 啟動時 discover() 找出 skills<br/>系統提示 = BASE_PROMPT + 目錄
    Human->>Harness: Take notes about permissions.
    Harness->>Model: 系統提示（含目錄）+ 任務
    Model-->>Harness: tool_call load_skill("write-notes")
    Harness->>Tools: 權限檢查（SAFE），執行
    Tools-->>Harness: 全文 + 附帶檔案清單
    Harness->>Model: 工具結果
    Model-->>Harness: tool_call read_file("skills/write-notes/template.md")
    Harness->>Model: 範本內容
    Model-->>Harness: tool_call write_file("notes-permissions.md", ...)
    Harness->>Human: [Confirm] 需要確認（04 的第 3 道閘門）
    Human-->>Harness: y / n
    Harness->>Model: 結果或拒絕原因
    Model-->>Harness: 最終回答
```

使用者輸入 `/write-notes ...` 時，全文已經在第一則訊息裡，時序圖中 `load_skill` 那兩步會省略。

### 重播實驗：按需載入與全部預先放入

`replay.py` 用 4 個任務的劇本，比較兩種方式。劇本用到兩個 skill，第 3、4 個任務不用 skill。預算設成 100000，讓 05 的整理不介入。參數是額外加入幾個「劇本不會用到」的假 skill，用來模擬比較大的 skill 庫。

| 沒用到的 skill 數 | 方式 | 系統提示字元 | 請求數 | 累計送出字元 |
| :---: | :--- | :---: | :---: | :---: |
| 0 | 按需載入 | 845 | 10 | 約 10.2 萬 |
| 0 | 全部預先放入 | 1,665 | 8 | 約 8.5 萬 |
| 5 | 按需載入 | 1,300 | 10 | 約 10.7 萬 |
| 5 | 全部預先放入 | 4,720 | 8 | 約 11.0 萬 |
| 20 | 按需載入 | 2,687 | 10 | 約 12.1 萬 |
| 20 | 全部預先放入 | 13,896 | 8 | 約 18.4 萬 |
| 50 | 按需載入 | 5,477 | 10 | 約 14.9 萬 |
| 50 | 全部預先放入 | 32,256 | 8 | 約 33.2 萬 |

數字會隨檔案內容小幅變動，因為劇本會讀本資料夾的 `main.py`。請看大小關係。

結果說明按需載入不是一定比較省：

- **skill 少、而且都會用到時，預先放入比較省。** 每次 `load_skill` 都要多一次請求，而每次請求都要重送整段對話。
- **skill 多、只用到少數時，按需載入比較省。** 本劇本大約在 5 個沒用到的 skill 時交叉。到 50 個時，預先放入的累計送出量是按需載入的 2 倍多，第一次請求也大了約 6 倍。
- 按需載入的目錄每多一個 skill 只增加一行，預先放入則增加一整份全文。

## 形式化驗證

`verify_skills.py` 沿用 05 的做法：準備一組有限的代表性輸入，全部試過，逐條檢查性質。

### 輸入

- **skills 資料夾**：本課真正的 `skills/`，以及暫存資料夾中的 14 個壞掉的 skill 和 2 個正常的 skill。壞掉的種類見上方「一個 skill 長什麼樣子」的表格，另外還有沒有 `SKILL.md` 的資料夾。
- **名稱**：11 個可能傳給 `load_skill` 的名稱，包含正確名稱、大小寫不同、多一個空白、空字串、`../main.py`、`../../.env`、`explain-code/../../main.py` 等。
- **對話**：兩輪都載入過 skill 的對話，以很小的預算交給 `Conversation.fit()`。

### 檢查的性質

| 編號 | 性質 |
| :---: | :--- |
| S1 | 找到本課附帶的 skills，名稱和資料夾一致，附帶檔案正確 |
| S2 | 壞掉的 `SKILL.md` 會被略過，不會中斷，也不會影響其他 skill |
| S3 | `load_skill` 不詢問人；只接受完全相同的名稱，路徑穿越拿不到檔案 |
| S4 | 系統提示只有名稱和說明，沒有全文；全文不會被截斷 |
| S5 | 上下文整理：舊的 skill 全文可以清掉但能再載入，目前這一輪不動；摘要的 prompt 要求保留載入過的 skills |

`verify_permissions.py` 另外新增了 10 個案例，例如寫入 `skills/new-skill/SKILL.md`、`Skills./write-notes/template.md`、`echo hi > skills\explain-code\SKILL.md`、`move s?ills old` 都要被硬性規則擋下，而讀取 `skills/` 和寫入 `notes/skills.md` 不受影響。目前共檢查 310 個轉移。

### 驗證器本身也要測

我們在記憶體中故意把程式改壞（不改檔案），確認驗證器抓得到：

| 改壞的方式 | 不成立的性質 |
| :--- | :--- |
| `load_skill` 把名稱接成檔案路徑 | S3 |
| `discover()` 遇到壞掉的 skill 就丟出例外 | S2 |
| 把全文放進系統提示 | S4 |
| 忘記把 `load_skill` 設成 SAFE | S3 |
| 連目前這一輪的 skill 全文也清掉 | S5 |
| 摘要的 prompt 沒有提到 skills | S5 |

### 限制

- 窮舉檢查證明不了模型「會不會在對的時候載入對的 skill」。這取決於 `description` 的寫法與模型能力，要靠真實模型實測。
- 硬性規則仍然是模式比對，不是沙箱。04 已經說明過它的限制。
- 新的 shell 規則只看指令中有沒有 `skill` 這幾個字母，所以會多擋一些無害的指令。例如 `python verify_skills.py` 和 `echo x > notes-skills.md` 都會被擋下，而 `write_file` 寫入 `notes-skills.md` 可以通過。我們寧可多擋，也不要漏掉。
- 反過來，它也擋不住所有寫法。例如把路徑拆開來寫的 `python -c "open('sk'+'ills/a','w')"`，或 `git checkout skills`（`checkout` 不在寫入動詞清單中）。這些指令仍然要經過人工確認，所以「skills 對 shell 唯讀」只是盡力而為。這和 04 對 `main.py` 的限制相同。
- skills 只在啟動時找一次。執行中修改 `skills/` 的內容，要重新啟動才會生效。

## 日誌閱讀方式

06 新增 `SKILLS` 日誌，並沿用 `TOOLS`、`HUMAN` 日誌：

```text
HARNESS | Skills: ['explain-code', 'write-notes']
SKILLS  | Skipped skill folder broken-one: description is missing
MODEL   | [Step 1] Tool call -> load_skill({"name": "write-notes"})
TOOLS   | loaded skill write-notes
HUMAN   | Invoked skill explain-code
PERMS   | denied write_file: writing into the skills folder is not allowed (read-only). ...
```

上面是格式範例，不是實測結果。

## 觀察與心得

- 本課的數字都來自 `replay.py` 的假模型重播，還沒有接上真實模型實測。
- 待補：用真實模型測試「模型自己判斷」這條路。觀察它會不會在該用 skill 時呼叫 `load_skill`，以及會不會在不需要時也去載入。
- 待補：觀察舊的 skill 全文被 05 清掉之後，模型在下一個任務會不會主動重新載入。
- 尚未實作：skill 附帶的程式腳本（Claude Code 的 skill 可以附帶腳本讓 Agent 執行）、從多個位置找 skills（例如使用者層級與專案層級）、執行中重新載入 skills。
