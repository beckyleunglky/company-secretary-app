# Ops 公司行政助理系統 — 應用程式規格、雲端運維與 AI 協作總綱（上篇）

## 一、AI 程式碼分段與協作紀律
1. **嚴格短分段輸出**：凡修改或輸出程式碼（含本文件），超過 40-50 行必須按功能拆分為獨立短分段（如 `PART 4B1/6`、`OPS_TODO 1/6`、`OPS_TAG 1/4`），每段加上清晰起止標記（`# === [PART X/6] START/END ===`）與一行中文功能備註；修改任何分段必須輸出 **100% 完整獨立逐行版**供直接覆蓋，絕不省略行數。
2. **模組自足與零轉義防呆原則**：
   - 跨分段使用的標準庫（如 `timedelta`）必須在該分段頂部獨立導入，避免依賴前置分段。
   - Python 內嵌前端 `<script>` 字串一律使用 **`r"""..."""` 原生字串（Raw String）**，外部模組 JS（`OPS_TODO_JS`、`OPS_TAG_JS`）統一透過 `window.eval(json.dumps(...))` 安全注入，徹底杜絕反斜線或換行符被 Python 轉義而引發瀏覽器 `SyntaxError` 白畫面。
3. **全專案檔案與模組索引**：
   - **`ops_todo_module.py`（獨立 To-Do 多清單前後端藍圖模組 `ops_todo_bp`，共 `1/6` 至 `6/6`）**：
     - `OPS_TODO 1/6` & `2/6`：中英文星期（`sun`/`星期日`）、`XX號`（小於今日自動順延下月）、`X月X日` 與相對日期規則解析引擎（`_rule_parse_ops_todo`）。
     - `OPS_TODO 3/6`：`TO-DO` 5 欄試算表讀寫（第 5 欄 `LIST`，空值自動向下相容歸入「一般」清單、支援 `__LIST__` 空清單標記）、四層智慧分組排序（當日置頂 → 無日期 → 未來日期 → 已過期 → 已完成沉底）與 AI 備援解析（`parse_ops_todos`）。
     - `OPS_TODO 4/6`：Flask 路由（`/api/cf_todos`、`/api/cf_todo_add`、`/api/cf_todo_edit`、`/api/cf_todo_toggle` 及 `/api/cf_todo_list_manage` 清單新建／改名／刪除）。
     - `OPS_TODO 5/6`：`OPS_TODO_JS_1` 前端多清單標籤列 UI（`cfTodoListBar`、`➕ 新清單`、`✏️` 重新命名、`🗑️` 刪除清單、未完成數量徽章與 `localStorage["cf_cur_todo_list"]` 記憶）。
     - `OPS_TODO 6/6`：`OPS_TODO_JS_2` 四層排序保護、隱形全形空白對齊、同清單內拖曳手柄 `⠿` 上下拉推調序（`localStorage["cf_todo_order_<清單名>"]`）、增改勾選及合併輸出 `OPS_TODO_JS`。
   - **`ops_tag_module.py`（獨立快捷工具與分類捷徑藍圖模組 `ops_tag_bp`）**：
     - `OPS_TAG 1/4`：Google Sheets `TAGS` 5 欄（`[TagID, Tag名稱, 預設欄位模板, 建立時間, 分類]`，採用純 `append` 兼容讀寫與 `__DELETED__` 軟刪除標記）。
     - `OPS_TAG 2/4`：Flask 路由（`/api/cf_tags`、`/api/cf_tag_save`、`/api/cf_tag_delete`）。
     - `OPS_TAG 3/4` & `4/4`：前端獨立 `OPS_TAG_JS` 引擎（雲端同步 `localStorage["cf_custom_tags"]`、統一 `🧰 Tools` 多列網格彈窗 `opsToolsModal`、頂部即時搜尋框與分類篩選列 `全部 / 📊 Stat / 📋 常用 / 自訂分類...`、點擊捷徑自動切換至 `Record` 填入內容並將光標定位於首個冒號 `：` 後方、右上角 `⚙️ 管理` 切換 `➕ 新增捷徑`／修改／刪除模式）。
   - **`app.py` 全檔模組索引（PART 1 至 PART 6 連續無跳號）**：
     - `PART 1/6`：基礎設定、dotenv 載入、`GAS_WEBAPP_URL` 試算表轉接引擎（`ThreadPoolExecutor` 並行讀取 ＋ 20 秒 TTL 快取 ＋ 寫入失效）與共用 Google Calendar 讀寫引擎。
     - `PART 2/6`：零硬編碼動態模型抓取 ＋ 雙引擎智慧呼叫（Gemini 12 秒超時快切單輪輪詢 ＋ Groq 免費 API 動態模型無縫接力備援）。
     - `PART 3A & 3B/6`：五大業務統計、低庫存計算、`#列號` 區間查詢、關鍵字搜尋及已入表雙向語序修改/刪除引擎。
     - `PART 4A/4B1/4B2/6`：`CF_PROMPT` 結構化解析規則（`Purchasing` 單價或總金額二擇一必填，Python 自動互相補算單價／總金額）、預覽金額格式化（`$00.00`）、確認寫入（動態按實際寫入分頁回報）及直出統計查詢攔截。
     - `PART 5A/5B/5C/6`：網頁前端樣式（`r"""` 原生字串封裝）、精簡底部操作列（`📷`｜`🧰 Tools`｜`✅ OK`｜`🗑️ Del`）、輕點氣泡複製、`window.eval(json.dumps(...))` 安全注入 `OPS_TODO_JS` ＋ `OPS_TAG_JS` 與啟動同步雲端捷徑。
     - `PART 6/6`：OPS 三冊檔案夾 PNG 圖示生成（`/icon.png`）、純白 PWA Manifest、PIN 驗證、首頁與掛載 `ops_todo_bp` 及 `ops_tag_bp` 藍圖。

## 二、AI 模型與效能紀律
1. **禁用舊版 SDK 與寫死型號**：嚴禁使用 `google-generativeai` 或寫死具體模型版本；統一使用新版 `from google import genai` 與 `types.Part.from_bytes()` 封裝圖片，即時透過 `client.models.list()` 動態過濾 `preview/exp/image/tts/audio/live` 等模型，優先選用最新穩定版 `Flash-Lite` / `Flash`。
2. **12 秒超時快切 ＋ Groq 無縫接力**：Gemini 設定 `http_options={"timeout": 12000}`（12 秒超時）且僅做單輪最多 2 個模型輪詢，避免浪費每日免費 RPD 配額；遇 `429`、`503` 或 `504` 時立即無感切換至 Groq 免費 API。

# Ops 公司行政助理系統 — 業務規則、Tools 工作台與部署（下篇）

## 三、業務分頁與功能規則（Asia/Hong_Kong）
1. **📝 Record 行政登記與查詢**：
   - **補記過去日期**：輸入寫明日期自動換算 `YYYY-MM-DD`，預覽卡片顯示 `[MM-DD]` 標籤，正式入表寫入該指定日期；無提日期預設今日。
   - **業務分頁與欄位規則**：
     - `Maintenance` 維修表（6 欄）：`[日期, 維修部門, 項目, 位置, 費用, 維修人]`（位置選填；免費填 0）。
     - `Purchasing` 採購表（6 欄）：`[日期, 部門, 項目, 數量, 單價, 總金額]`（必填：部門、項目、數量，以及「單價」或「總金額」其中一項即可；若漏空單價由 Python 自動以 `總金額 ÷ 數量` 補算；若漏空總金額自動以 `數量 × 單價` 補算；有寫「入庫：入」才同步寫入 `Inventory`）。
     - `Inventory` 庫存表（6 欄）：`[日期, 項目, 出入庫數量, 單位, 位置, 剩餘]`（支援入庫 `add`、出庫 `sub`、更新庫存 `set`）。
     - `Calendar` 共用日曆：支援新增、更改與取消行程。
   - **編號預覽、動態寫入回報與已入表操作**：
     - 預覽帶 `1. 2. 3.` 編號，支援 `改 1 費用 500`、`刪 1`；按 `✅ OK` 正式寫入後，**僅按實際寫入的目標分頁動態回報**（如 `✅ 已正式寫入 Purchasing（Purchasing #11）！`），不顯示未觸發的庫存或日曆字樣。
     - 支援 `#列號` 區間調閱、關鍵字搜尋（`查 Purchasing 巴士`）及雙向語序修改/刪除已入表（`改 Purchasing #10 $95` 或 `Purchasing #10 改 $95`）。
   - **統一 `🧰 Tools` 快捷工具與分類捷徑工作台（獨立模組 `ops_tag_module.py`）**：
     - 底部操作列精簡為：`📷` ｜ `🧰 Tools` ｜ `✅ OK` ｜ `🗑️ Del`（全站無多餘 `Copy` 按鈕，輕點氣泡直接複製）。
     - 點按 `🧰 Tools` 打開多列網格彈窗（`opsToolsModal`），頂部附設**即時搜尋框**與**動態分類篩選列**（`全部`、`📊 Stat`、`📋 常用`、以及自訂分類）：
       - **`📊 Stat` 三大零 AI 統計**：`📊 本月統計`、`📅 日程`、`📦 庫存`。
       - **`📋 常用` 內置模板**：`🔧 維修`、`🛒 採購`。
       - **雲端自訂分類捷徑**：對應 Google Sheets `TAGS` 分頁（5 欄：`[TagID, Tag名稱, 預設欄位模板, 建立時間, 分類]`，純 `append` 兼容寫入），點按任何捷徑自動關閉視窗、切回 `Record` 頁填入內容並將光標定位於首個冒號 `：` 後方；點按右上角 `⚙️ 管理` 切換管理模式，提供 `➕ 新增捷徑`、`✏️` 修改與 `🗑️` 刪除（三步簡潔提示：`1/3 捷徑名稱`、`2/3 捷徑分類`、`3/3 捷徑內容`）。
2. **📌 To-Do 多清單（Multi-List）隨手時間軸（獨立模組 `ops_todo_module.py`，對應試算表 `TO-DO` 5 欄）**：
   - **5 欄結構與向下相容**：`[時間(YYYY-MM-DD HH:MM), 事項內容, 狀態(todo/done), 建立時間, LIST]`；舊資料 E 欄（`LIST`）空白者自動歸入預設清單 **`一般`**（不可刪除），新建空清單自動寫入 `__LIST__` 系統標記持久化。
   - **多清單標籤列操作**：標題自動顯示 `📌 To-Do YYYY-MM-DD 星期幾`；下方橫向標籤列顯示所有清單與待辦計數，支援 **`➕ 新清單`**、**`✏️` 重新命名**（批次搬移該清單項目）及 **`🗑️` 刪除清單**（二次確認後軟刪除）。
   - **智能日期解析與四層智慧排序**：Python 規則引擎優先識別中英文星期、`XX號`（小於今日自動順延下月）、`X月X日`、`YYYY-MM-DD` 及相對日期，標準化顯示為 `XX號 星期幾 事項`；各清單獨立執行 **當日置頂（暖焦糖高亮）→ 無日期居中（隱形全形空白對齊標題起點）→ 未來日期（按先後）→ 已過期 → 已完成（`done`）沉底** 排序，左側 `⠿` 支援同清單拖曳調序（`localStorage["cf_todo_order_<清單名>"]` 記憶），右側 `✏️` 修改，Tick/Untick 透過 `append` 永久保存；上限 100 條。
3. **💬 Chat 通用行政問答**：對話框輸入即可啟用 Google 聯網搜尋與行政文書草擬。

## 四、前端 UI/UX 與部署規範
1. **視覺規範**：全站 `-apple-system, sans-serif` / `"Microsoft JhengHei"`；按鈕、Tag 與輸入框統一 `10px` 圓角；氣泡 `12px`；輕點氣泡無彈窗靜音複製；電腦白底黑字 / 手機深色黑底白字；暖焦糖主題色 `#9a5b13`。
2. **Render 部署**：啟動指令 `python app.py`（監聽 `PORT` 預設 `10000`）；依賴 `flask, google-genai, requests, pytz, python-dotenv`；環境變數 `GEMINI_API_KEY`、`GROQ_API_KEY`、`GAS_WEBAPP_URL`、`APP_PIN`；Google Sheets 標準分頁：`Maintenance`、`Purchasing`、`Inventory`、`Calendar`、`TO-DO`、`TAGS`、`ops_logs`。
