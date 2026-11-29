# 05 - 上下文管理（Context Management）

本章節延續 `04_permission`。04 的 Agent 在互動模式下會把每一則訊息都留在 `messages` 裡，從來不刪。每次呼叫模型都要重送全部內容，所以對話越長，每次請求越大、越貴，最後會超過模型能接受的長度。

05 保留 04 的工具與權限層，新增 `context.py`。每次呼叫模型前，程式先把對話整理到一個 token 預算內。整理分兩步，先做不花錢的：

1. **清理舊的工具結果**：把較早輪次中很長的工具輸出和工具參數，換成一行短說明。不呼叫模型。
2. **摘要舊的輪次**：清理後還是超過預算，才請模型把舊的輪次寫成一段摘要。要多花一次模型呼叫。

本課仍然使用 OpenAI SDK 呼叫模型。token 估算、清理與摘要的流程都由我們自己實作，不使用框架。

## 從 04 的實驗開始

我們先用假模型重播一段固定的對話，量上下文在不整理的情況下怎麼長大。劇本有 6 個任務，每個任務先呼叫一個工具，再回一段文字。工具是真的執行，`write_file` 的確認一律回答 `n`。執行 `uv run python 05_context_management/replay.py 100000` 就能重現：預算設得很大，`fit()` 從不整理，行為就和 04 一樣。

| 第幾個任務 | 訊息數 | 字元數 | 估計 tokens | 工具結果占比 |
| :---: | :---: | :---: | :---: | :---: |
| 1 | 5 | 約 7,900 | 約 1,800 | 87% |
| 3 | 13 | 約 25,800 | 約 6,000 | 91% |
| 6 | 25 | 約 40,000 | 約 9,300 | 81% |

數字會隨資料夾內檔案的內容小幅變動，因為劇本讀的是本資料夾的原始碼。

從結果可以看到 04 留下的五個問題：

1. **對話只增不減。** 每次請求都重送全部內容。12 次請求累計送出約 27.5 萬字元，大約是最後對話長度的 7 倍。
2. **大部分空間是工具結果。** 例如 `read_file` 讀回來的原始碼，占了 80% 以上。這是最該先處理的部分，而且處理它不需要模型。
3. **寫入的內容也留在對話裡。** `write_file` 的完整內容存在模型那則訊息的 `tool_calls` 參數裡。即使寫入被拒絕，內容仍然在。只清理工具結果，清不到這部分。
4. **刪減時不能拆散工具呼叫。** 模型的 `tool_calls` 訊息和對應的 `tool` 訊息必須一起留、一起刪，否則 API 會拒絕下一次請求。`system` 訊息必須在最前面。
5. **拒絕紀錄只存在對話裡。** 如果把它刪掉，模型可能再試一次被拒絕的動作。04 已經觀察到模型會換寫法重試。相對地，回答 `a` 的記憶存在 `PermissionManager.always_allowed`，整理對話不會影響它。

另外有兩個限制會影響設計：端點不一定是 OpenAI，所以不使用 OpenAI 專用的 token 計算套件 `tiktoken`；`resp.usage` 也可能沒有值。所以 05 用自己的粗略估算，API 有回報實際值時，再把兩個數字一起寫進日誌對照。

## 學習目標

- [x] 估算每次請求的 token 數，並用 `/context` 指令查看各部分占多少
- [x] 設定 token 預算（`CONTEXT_BUDGET`），超過時才整理
- [x] 不呼叫模型的整理：把舊的工具結果和長參數換成短說明，訊息本身不刪除
- [x] 呼叫模型的整理：把舊輪次摘要後放進 `system` 訊息，摘要必須保留拒絕紀錄
- [x] 整理時保持 API 的規則：`system` 在最前面，工具呼叫和結果不拆散，目前這一輪不改動
- [x] 摘要函式可以替換（注入 `summarize`），和 04 的 `ask` 一樣方便測試
- [x] 用窮舉檢查驗證整理後的對話仍然合法

## 使用環境與套件

- 套件：`openai`、`python-dotenv`
- 共用模組：[utils/llm.py](../utils/llm.py)（`get_openai_client`）、[utils/logger.py](../utils/logger.py)（`get_logger`）
- 本地端模型：見根目錄 `.env`（`LLM_MODEL`）
- 預算：環境變數 `CONTEXT_BUDGET`，預設 `6000`。預設值刻意設得小，讓你在練習時看得到整理被觸發。

## 執行方式

互動模式（輸入 `/context` 查看用量）：

```powershell
uv run python 05_context_management/main.py
```

把預算調小，更快看到摘要：

```powershell
$env:CONTEXT_BUDGET = "2500"; uv run python 05_context_management/main.py
```

不連線的重播實驗與驗證：

```powershell
uv run python 05_context_management/replay.py 100000
uv run python 05_context_management/replay.py 2500
uv run python 05_context_management/verify_context.py
uv run python 05_context_management/verify_permissions.py
```

> 互動模式會呼叫 `.env` 設定的模型。如果是雲端端點，摘要也會多花一次呼叫。

## 檔案分工

| 檔案 | 負責的事 | 和 04 的差別 |
| :--- | :--- | :--- |
| `main.py` | Agent 迴圈。每次呼叫模型前先執行 `convo.fit()`，並提供 `/context` 指令 | 不再自己保存 `messages` 串列，改用 `Conversation` |
| `context.py` | `Conversation`：保存對話、估算 token、清理與摘要 | 新檔案 |
| `permissions.py` | 三道閘門，和 04 相同 | `context.py` 加入受保護的檔案 |
| `tools.py` | 工具定義與執行，和 04 相同 | 沒有改動 |
| `replay.py` | 用假模型重播固定的對話，比較不同預算 | 新檔案，不連線 |
| `verify_context.py` | 窮舉檢查整理後的對話，見「形式化驗證」一節 | 新檔案，不連線 |
| `verify_permissions.py` | 04 的權限驗證，加上 `context.py` 的案例 | 新增兩個受保護檔案的案例 |

`Conversation` 是對話唯一的擁有者。`main.py` 只透過 `add_user()`、`add()` 加入訊息，透過 `messages()` 取得要送出的內容。這樣整理的邏輯只會在一個地方。

## 核心概念與實作筆記

### 輪（turn）

一輪是一則使用者訊息，加上它後面所有的模型訊息和工具訊息。`Conversation` 把對話存成「輪的串列」，而不是一長串訊息。這樣有兩個好處：

- 一組工具呼叫和它的結果一定在同一輪，整理時以輪為單位，就不會拆散它們。
- 「目前這一輪」很容易找到，就是最後一輪。模型正在處理它，所以整理時完全不動它。

`system` 訊息不存在輪裡。`messages()` 每次都重新產生它放在最前面，如果有摘要，就接在 system prompt 後面。

### token 估算

```text
估計 token 數 = 每則訊息 4 + 中日韓文字數 + 其他字元數 ÷ 4
```

這只是粗略估算，真正的數字由模型的分詞器決定。估算也沒有算進每次請求都會送出的工具 schema（`tools=`），所以 API 回報的 `prompt_tokens` 通常會固定比估算高一截。程式在日誌中同時印出估算值與 API 回報的 `prompt_tokens`（如果有），你可以看估算偏高或偏低，再調整預算。

### 第一步：清理舊的工具結果

`clear_turn()` 處理目前這一輪以外的每一輪：

- 超過 200 字元的工具結果，換成 `[Cleared to save context: result of read_file, 5810 characters. Call the tool again if you need it.]`。
- 工具參數中超過 200 字元的字串值（例如 `write_file` 的 `content`），換成 `[cleared to save context, 3000 characters]`。
- 以 `Permission denied:` 開頭的結果一律保留，不管多長。

訊息的數量和順序都不變，所以工具呼叫和結果的對應關係也不變。模型如果還需要舊檔案的內容，可以再呼叫一次工具。

### 第二步：摘要舊的輪次

清理後還是超過預算，`fit()` 把目前這一輪以前的所有訊息交給 `summarize(舊摘要, 訊息)`，得到新的摘要，然後只保留目前這一輪。摘要的 prompt 要求保留：使用者要做什麼、讀寫過哪些檔案、找到的重要事實，以及每一個被拒絕或擋下的動作和原因。

摘要失敗時（例如網路錯誤，或模型回傳空的摘要），程式記一筆警告，保留原本的訊息照樣送出，不讓整個任務失敗。同一個任務內不會再重試摘要，避免每一步都多花一次失敗的呼叫；下一個使用者任務開始時才會再試。如果只剩目前這一輪還是太大，程式也照樣送出並記警告。這時可能是單一工具結果太大，04 的 `MAX_OUTPUT` 截斷仍然有效。

### 時序圖

```mermaid
sequenceDiagram
    actor Human as HUMAN (人類)
    participant Harness as HARNESS (main.py)
    participant Convo as CONTEXT (Conversation)
    participant Model as MODEL (LLM)

    Human->>Harness: 新任務
    Harness->>Convo: add_user(task)
    Harness->>Convo: fit()
    Convo->>Convo: 估算 token，未超過預算就不動
    Convo->>Convo: 超過：清理舊輪次的長工具結果與長參數
    Convo->>Model: 仍超過：summarize(舊摘要, 舊輪次)
    Model-->>Convo: 摘要（保留拒絕紀錄）
    Convo->>Convo: 摘要放進 system 訊息，只留目前這一輪
    Harness->>Convo: messages()
    Convo-->>Harness: [system + 摘要] + 保留的輪次
    Harness->>Model: 傳送 messages + 工具 schema
    Model-->>Harness: tool_call 或最終回答
    Harness->>Convo: add(模型訊息)、add(工具結果)
```

工具呼叫的權限檢查和 04 完全相同，所以時序圖省略了 `PERMS` 與 `TOOLS`。

### 狀態圖

```mermaid
stateDiagram-v2
    state "估算 token" as Measure
    state "清理舊工具結果" as Clear
    state "摘要舊輪次" as Summarize
    state "照樣送出並警告" as Warn
    state "送出請求" as Send

    [*] --> Measure
    Measure --> Send: 未超過預算
    Measure --> Clear: 超過預算
    Clear --> Send: 已在預算內
    Clear --> Summarize: 仍超過，且有舊輪次與摘要函式
    Clear --> Warn: 仍超過，但沒有舊輪次可摘要
    Summarize --> Send: 已在預算內
    Summarize --> Warn: 摘要失敗，或目前這一輪本身太大
    Warn --> Send
    Send --> [*]
```

### 重播實驗：整理前後比較

`replay.py` 用同一段 6 個任務的劇本，比較三種預算。表中的估計 tokens 是每個任務結束時的大小。下一次送出前，`fit()` 才會整理。字元數會隨檔案內容小幅變動，請看大小關係，不必對精確數字。

| 預算 | 第 6 個任務結束時 | 累計送出字元 | 最大一次請求 | 發生了什麼 |
| :---: | :---: | :---: | :---: | :--- |
| 100000（等於 04） | 約 9,300 tokens | 約 27.5 萬 | 約 39,500 | 從不整理 |
| 6000 | 約 4,000 tokens | 約 14 萬 | 約 25,200 | 第 4 個任務開始清理，不需要摘要 |
| 2500 | 約 2,500 tokens | 約 9.2 萬 | 約 11,100 | 先清理，第 5 個任務時再摘要一次 |

只做第一步就讓累計送出的量減少一半，而且不用多呼叫模型。第二步讓每次請求的大小不再隨對話長度增加，但要多付一次摘要的呼叫，而且細節會遺失。

## 形式化驗證

`verify_context.py` 沿用 04 的做法：準備一組有限的代表性輸入，全部試過，逐條檢查性質。

### 模型

- **輸入**：1 到 3 輪的對話。每輪有 0 到 2 個工具步驟，每個步驟的結果是短的、長的或拒絕紀錄，最後可能有、也可能沒有最終回答。總共 12 種輪的形狀。
- **預算**：80、400、2000、100000 四種。
- **摘要**：假的摘要函式（會保留拒絕紀錄）、會丟出例外的摘要函式、回傳空字串的摘要函式、沒有摘要函式四種。
- **轉移**：`Conversation.fit()`。

總共檢查 30,144 個情境，不呼叫模型，也不執行工具。

### 檢查的性質

| 編號 | 性質 |
| :---: | :--- |
| C1 | `fit()` 不丟出例外，摘要失敗也一樣 |
| C2 | `system` 訊息永遠在最前面，而且只有一則 |
| C3 | 工具呼叫和它的結果不被拆散，也沒有落單的結果 |
| C4 | 目前這一輪原封不動，最新的使用者訊息一定保留 |
| C5 | 原本就在預算內時，完全不改動 |
| C6 | 摘要成功後仍超過預算，只有一種原因：目前這一輪本身就太大 |
| C7 | 拒絕紀錄不會消失：留在訊息裡，或寫進摘要 |
| C8 | 沒有摘要時，整理後的大小不會比整理前大 |

### 驗證器本身也要測

我們故意把程式改壞，確認驗證器抓得到：

| 改壞的方式 | 不成立的性質 |
| :--- | :--- |
| 連目前這一輪也一起清理 | C4 |
| 清理時直接刪掉工具訊息 | C3、C7 |
| 摘要沒有保留拒絕紀錄 | C7 |
| 摘要是空字串時仍丟掉舊輪次 | C7 |
| 沒超過預算也做摘要 | C1、C5、C7 |

### 限制

- token 數是我們自己的估算，不是模型的實際數字。
- C7 只驗證「拒絕紀錄有交給摘要函式」這條流程。真正的模型摘要會不會漏掉拒絕紀錄，要靠 prompt 與實測，窮舉檢查證明不了。
- 輸入是有限的代表性對話，不是所有可能的對話。
- 單次執行模式（在命令列直接給任務）只有一輪。目前這一輪不會被整理，所以 `fit()` 在這個模式下不會清理或摘要任何東西。

## 日誌閱讀方式

05 新增 `CONTEXT` 日誌，並在 `HARNESS` 日誌加上估算值：

```text
CONTEXT | Cleared old tool results: 6210 -> 1830 tokens
HARNESS | [Step 1/10] Sending 9 message(s), about 1830/6000 tokens (our estimate)
MODEL   | [Step 1] Tokens: prompt=1712 (our estimate 1830), completion=85
CONTEXT | Summarized 4 old turn(s): 2730 -> 640 tokens
CONTEXT | Summary failed, messages kept: APITimeoutError: ...
```

`CONTEXT` 的整理紀錄出現在送出之前。`HARNESS` 那一行的估算值是整理後、真正送出的大小。上面的數字只是格式範例，不是實測結果。

## 觀察與心得

- 本課的數字都來自 `replay.py` 的假模型重播，還沒有接上真實模型實測。
- 待補：用真實模型互動實測，對照估算值與 `prompt_tokens` 的差距，並觀察模型在工具結果被清理後，會不會主動再讀一次檔案。
- 待補：確認目前的端點在超過上下文長度時，是回傳錯誤，還是默默截斷。05 不依賴這個行為，因為預算是我們自己設定的。
- 尚未實作：依實際的 `prompt_tokens` 自動校正估算、只摘要一部分舊輪次、跨次執行保存對話（留給 09 的 Checkpointer）、向量資料庫與 RAG。
