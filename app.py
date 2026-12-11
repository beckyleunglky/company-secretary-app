# === [PART 1/6] START ===
# 功能：開端設定、GAS 試算表（含20秒TTL快取、寫入失效、TO-DO三層排序與上限30條）與共用 Google Calendar 讀寫引擎
import os, re, json, time, threading, itertools, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import pytz, requests
from google import genai
from google.genai import types
from flask import Flask, request, jsonify, render_template_string
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GAS_WEBAPP_URL = os.environ.get("GAS_WEBAPP_URL")
APP_PIN = os.environ.get("APP_PIN", "5678")

app = Flask(__name__)
WRITE_LOCK = threading.Lock()
PENDING_ACTIONS = {}
CACHE_TTL = 20.0
CACHE_LOCK = threading.Lock()
SHEET_CACHE = {}

def invalidate_sheet_cache(sheet=None):
    with CACHE_LOCK:
        if sheet is None:
            SHEET_CACHE.clear()
        else:
            SHEET_CACHE.pop(str(sheet).strip(), None)

def col(row, idx):
    return next(itertools.islice(row, idx, idx + 1), "")

def norm_date(val):
    s = str(val).strip()
    if "T" in s and s.endswith("Z"):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00")) + timedelta(hours=8)
            return dt.strftime("%Y-%m-%d")
        except Exception:
            pass
    m = re.search(r"(\d{4})[-/\s](\d{1,2})[-/\s](\d{1,2})", s)
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else s

def norm_dt_str(val):
    s = str(val).strip()
    m_iso = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})", s)
    if m_iso:
        dt = datetime.strptime(f"{m_iso.group(1)} {m_iso.group(2)}", "%Y-%m-%d %H:%M:%S") + timedelta(hours=8)
        return dt.strftime("%Y-%m-%d %H:%M")
    m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:\s+(\d{1,2}):(\d{1,2}))?", s)
    if m:
        hh = int(m.group(4)) if m.group(4) else 23
        mm = int(m.group(5)) if m.group(5) else 59
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d} {hh:02d}:{mm:02d}"
    return s

def parse_num(val):
    m = re.search(r"[-+]?[\d.]+", str(val))
    return float(m.group()) if m else 0.0

def fetch_sheet(name):
    key = str(name).strip()
    now = time.monotonic()
    with CACHE_LOCK:
        cached = SHEET_CACHE.get(key)
        if cached and (now - cached[0]) < CACHE_TTL:
            return name, list(cached[1])
    try:
        params = {"action": "get_cal"} if name == "Calendar" else {"sheet": name}
        r = requests.get(GAS_WEBAPP_URL, params=params, timeout=12)
        if r.status_code == 200:
            d = r.json()
            if name == "Calendar":
                rows = d.get("events", []) if isinstance(d, dict) else []
            elif isinstance(d, list):
                rows = d
            elif isinstance(d, dict):
                rows = d.get("values") or d.get("data") or []
            else:
                rows = []
            with CACHE_LOCK:
                SHEET_CACHE[key] = (time.monotonic(), list(rows))
            return name, list(rows)
    except Exception:
        pass
    return name, []

def read_all_sheets():
    sheets = ["Maintenance", "Purchasing", "Inventory", "ops_logs", "Calendar", "TO-DO"]
    with ThreadPoolExecutor(max_workers=6) as ex:
        return dict(ex.map(fetch_sheet, sheets))

def write_rows(sheet, rows):
    with WRITE_LOCK:
        try:
            if not rows: return True
            invalidate_sheet_cache(sheet)
            res = requests.post(GAS_WEBAPP_URL, json={"action": "append", "sheet": sheet, "rows": rows}, timeout=15)
            invalidate_sheet_cache(sheet)
            return res.status_code == 200
        except Exception:
            return False

def get_sorted_todos(todo_rows=None):
    if todo_rows is None:
        _, todo_rows = fetch_sheet("TO-DO")
    hk_today = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d")
    latest_map = {}
    for idx, r in enumerate(todo_rows or [], start=1):
        if not isinstance(r, list) or len(r) < 2: continue
        c0, task_txt = str(col(r, 0)).strip(), str(col(r, 1)).strip()
        if c0.startswith("執行時間") or task_txt.startswith("事項內容") or not task_txt: continue
        status = str(col(r, 2)).strip().lower() or "todo"
        dt_s = norm_dt_str(c0)
        created_s = str(col(r, 3)).strip()
        key = f"{dt_s}|{task_txt}"
        latest_map[key] = {"row_index": idx, "due": dt_s, "task": task_txt, "status": status, "created": created_s}

    def _todo_sort_key(x):
        d = x["due"]
        if not d:
            return (1, "", x["row_index"])
        d_day = d[:10]
        if d_day <= hk_today:
            return (0, d, x["row_index"])
        return (2, d, x["row_index"])

    valid_items = [v for v in latest_map.values() if v["status"] != "deleted"]
    active = [v for v in valid_items if v["status"] != "done"]
    done_list = [v for v in valid_items if v["status"] == "done"]
    active.sort(key=_todo_sort_key)
    return (active + done_list[-6:])[:30]

def exec_cal_action(payload):
    with WRITE_LOCK:
        try:
            invalidate_sheet_cache("Calendar")
            res = requests.post(GAS_WEBAPP_URL, json=payload, timeout=15)
            invalidate_sheet_cache("Calendar")
            d = res.json() if res.status_code == 200 else {}
            if d.get("ok"): return True, ""
            return False, d.get("error") or f"HTTP {res.status_code}"
        except Exception as ex:
            return False, str(ex)

def push_ops_log(role, txt, ts_str, note="chat"):
    clean_txt = str(txt).strip()[:1500]
    invalidate_sheet_cache("ops_logs")
    threading.Thread(target=write_rows, args=("ops_logs", [[role, clean_txt, ts_str, note]]), daemon=True).start()

def get_recent_ops_chat(logs_rows):
    valid = []
    for r in reversed(logs_rows or []):
        if not isinstance(r, list) or len(r) < 2: continue
        if str(col(r, 3)).strip() == "clear": break
        role = "用戶" if str(col(r, 0)).strip() == "u" else "秘書"
        valid.append(f"{role}: {str(col(r, 1)).strip()}")
        if len(valid) >= 12: break
    return "\n".join(reversed(valid))
# === [PART 1/6] END ===







# === [PART 1B/6] START ===
# 功能：Inventory 6欄[日期,項目,位置,數量,單位,總數]最新結餘計算、入庫/出庫/更新庫存寫入與像素級對齊格式化引擎
def _disp_width(s):
    return sum(2 if ord(ch) > 127 else 1 for ch in str(s))

def _pad_right(s, target_w):
    cur = _disp_width(s)
    diff = max(0, target_w - cur)
    return str(s) + ("\u3000" * (diff // 2)) + (" " * (diff % 2))

def get_inventory_state(inv_rows=None):
    if inv_rows is None:
        _, inv_rows = fetch_sheet("Inventory")
    state = {}
    for r in (inv_rows or []):
        if not isinstance(r, list) or len(r) < 2:
            continue
        d_raw, item = str(col(r, 0)).strip(), str(col(r, 1)).strip()
        if d_raw.startswith("日期") or item.startswith("項目") or not item:
            continue
        d_s = norm_date(d_raw)
        loc = str(col(r, 2)).strip()
        qty_v = parse_num(col(r, 3))
        unit = str(col(r, 4)).strip()
        tot_raw = str(col(r, 5)).strip()
        cur = state.get(item, {"date": "", "loc": "", "qty": 0.0, "unit": ""})
        if d_s:
            cur["date"] = d_s
        if loc:
            cur["loc"] = loc
        if unit:
            cur["unit"] = unit
        if tot_raw != "":
            cur["qty"] = round(parse_num(tot_raw), 2)
        else:
            cur["qty"] = round(cur["qty"] + qty_v, 2)
        state[item] = cur
    return state

def format_inventory_list(inv_rows=None):
    state = get_inventory_state(inv_rows)
    if not state:
        return "📦 目前 Inventory 尚無任何庫存紀錄。"
    rows_info = []
    for item, info in state.items():
        q_s = f"{int(info['qty'])}" if info["qty"] == int(info["qty"]) else f"{info['qty']:g}"
        qu_s = f"{q_s}{info['unit']}"
        d_disp = info["date"]
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", d_disp)
        if m:
            d_disp = f"{int(m.group(1))}年{int(m.group(2))}月{int(m.group(3))}日"
        rows_info.append((item, qu_s, info["loc"], d_disp))
    max_item_w = max(_disp_width(x[0]) for x in rows_info) + 2
    max_qu_w = max(_disp_width(x[1]) for x in rows_info)
    lines = []
    for item, qu_s, loc, d_disp in rows_info:
        col1 = _pad_right(item, max_item_w) + (" " * max(0, max_qu_w - _disp_width(qu_s))) + qu_s
        seg = [col1]
        if loc:
            seg.append(loc)
        if d_disp:
            seg.append(d_disp)
        lines.append(" | ".join(seg))
    return "\n".join(lines)

def apply_inventory_ops(inv_ops, cur_date):
    if not inv_ops:
        return True
    state = get_inventory_state()
    rows_to_write = []
    for op in inv_ops:
        item = str(op.get("item", "")).strip()
        if not item:
            continue
        mode = str(op.get("mode", "add")).strip()
        val = parse_num(op.get("qty", 0))
        unit = str(op.get("unit", "")).strip()
        loc = str(op.get("loc", "")).strip()
        prev = state.get(item, {"qty": 0.0, "unit": "", "loc": ""})
        use_unit = unit or prev["unit"]
        use_loc = loc or prev["loc"]
        if mode == "set":
            new_tot = round(val, 2)
            diff = round(new_tot - prev["qty"], 2)
        elif mode == "sub":
            diff = -abs(round(val, 2))
            new_tot = round(prev["qty"] + diff, 2)
        else:
            diff = abs(round(val, 2))
            new_tot = round(prev["qty"] + diff, 2)
        state[item] = {"qty": new_tot, "unit": use_unit, "loc": use_loc, "date": cur_date}
        diff_s = int(diff) if diff == int(diff) else diff
        tot_s = int(new_tot) if new_tot == int(new_tot) else new_tot
        rows_to_write.append([cur_date, item, use_loc, diff_s, use_unit, tot_s])
    return write_rows("Inventory", rows_to_write)
# === [PART 1B/6] END ===






# === [PART 1C/6] START ===
# 功能：OPS 試算表 #列號 區間查詢（如 Maintenance #40-#50）與已入表紀錄雙向語序精準修改/刪除引擎
OPS_ALIASES = {
    "maintenance": "Maintenance", "維修": "Maintenance",
    "purchasing": "Purchasing", "採購": "Purchasing",
    "inventory": "Inventory", "庫存": "Inventory", "存貨": "Inventory",
}

def _resolve_ops_sheet(raw_name):
    return OPS_ALIASES.get(str(raw_name or "").strip().lower(), "")

def write_rows_with_tag(sheet, rows):
    if not rows:
        return True, ""
    _, existing = fetch_sheet(sheet)
    start_r = len(existing or []) + 1
    ok = write_rows(sheet, rows)
    if not ok:
        return False, ""
    end_r = start_r + len(rows) - 1
    tag = f"{sheet} #{start_r}" if len(rows) == 1 else f"{sheet} #{start_r}-#{end_r}"
    return True, tag

def _gas_ops_row(sheet_title, payload):
    with WRITE_LOCK:
        try:
            invalidate_sheet_cache(sheet_title)
            body = {"sheet": sheet_title}
            body.update(payload)
            res = requests.post(GAS_WEBAPP_URL, json=body, timeout=15)
            invalidate_sheet_cache(sheet_title)
            d = res.json() if res.status_code == 200 else {}
            if d.get("ok"):
                return True, ""
            return False, d.get("error") or f"HTTP {res.status_code}"
        except Exception as ex:
            return False, str(ex)

def handle_ops_range_query(history, clean_txt):
    kw_rep = handle_ops_keyword_search(history, clean_txt)
    if kw_rep is not None:
        return kw_rep
    low = clean_txt.strip().lower()
    if low in ("查紀錄", "最近紀錄", "查編號"):
        out = ["📑 最近已入表紀錄（可用 `改 分頁 #列號 內容` 修改）："]
        for s_title in ("Maintenance", "Purchasing", "Inventory"):
            rows = history.get(s_title) or []
            start_i = max(2, len(rows) - 2)
            for idx in range(start_i, len(rows) + 1):
                r = rows[idx - 1]
                if isinstance(r, list) and any(str(x).strip() for x in r):
                    disp = _fmt_ops_line(s_title, idx, r, show_sheet=True)
                    out.append(disp)
        return "\n".join(out) if len(out) > 1 else "📭 目前尚無已入表紀錄。"

    m = re.match(r"^(maintenance|purchasing|inventory|維修|採購|庫存|存貨)\s*#?(\d+)(?:\s*[-~至到]\s*#?(\d+))?\s*\Z", low)
    if not m:
        return None
    s_title = _resolve_ops_sheet(m.group(1))
    r1, r2 = int(m.group(2)), int(m.group(3) or m.group(2))
    if r1 > r2:
        r1, r2 = r2, r1
    r2 = min(r2, r1 + 49)
    rows = history.get(s_title) or []
    if r1 < 1 or r1 > len(rows):
        return f"⚠️ {s_title} 目前共有 {len(rows)} 列，找不到 #{r1}。"
    end_idx = min(r2, len(rows))
    lines = [f"📑 {s_title} #{r1}" + (f"-#{end_idx}" if end_idx > r1 else "") + "："]
    for idx in range(r1, end_idx + 1):
        lines.append(_fmt_ops_line(s_title, idx, rows[idx - 1], show_sheet=False))
    return "\n".join(lines)

def handle_ops_edit_or_delete(history, clean_txt):
    txt_s = clean_txt.strip()
    m = re.match(r"^(刪|刪除|del|delete|改|修改|update)\s*(maintenance|purchasing|inventory|維修|採購|庫存|存貨)\s*#?(\d+)\s*(.*)", txt_s, flags=re.I | re.S)
    if m:
        op, raw_sh, row_s, edit_spec = m.group(1).lower(), m.group(2), m.group(3), (m.group(4) or "").strip()
    else:
        m2 = re.match(r"^(maintenance|purchasing|inventory|維修|採購|庫存|存貨)\s*#?(\d+)\s*(刪|刪除|del|delete|改|修改|update)\s*(.*)", txt_s, flags=re.I | re.S)
        if not m2:
            return None
        raw_sh, row_s, op, edit_spec = m2.group(1), m2.group(2), m2.group(3).lower(), (m2.group(4) or "").strip()

    s_title, row_idx = _resolve_ops_sheet(raw_sh), int(row_s)
    rows = history.get(s_title) or []
    if row_idx < 2 or row_idx > len(rows):
        return f"⚠️ {s_title} 第 #{row_idx} 列不存在或為標題列（有效範圍 #2–#{len(rows)}）。"
    old_row = [norm_date(col(rows[row_idx - 1], 0))] + [str(x).strip() for x in rows[row_idx - 1][1:]]

    if op in ("刪", "刪除", "del", "delete"):
        ok, err = _gas_ops_row(s_title, {"action": "delete", "row_index": row_idx})
        return f"🗑️ 已從 {s_title} 刪除 #{row_idx}（原內容：{' | '.join(old_row)}）！" if ok else f"⚠️ 刪除失敗：{err}"

    if not edit_spec:
        return f"⚠️ 請在 #{row_idx} 後面寫明要修改的內容，例如：`改 {s_title} #{row_idx} 費用 500`"

    sys_p = (
        f"你係 Google Sheets 單列精準修改器。分頁名稱：`{s_title}`，列號：`#{row_idx}`。\n"
        f"原始列資料（必須保持完全相同的欄位長度 {len(old_row)} 欄）：{json.dumps(old_row, ensure_ascii=False)}\n"
        f"用戶修改指令：{edit_spec}\n"
        "規則：只修改用戶要求更改的欄位，其餘欄位原封不動保留；若是 Purchasing 修改單價或數量，同步重算總金額；"
        '嚴格輸出純 JSON：{"new_row": ["欄1", "欄2", ...]}。'
    )
    try:
        res = call_ai(sys_p, "嚴格輸出純JSON", None, as_json=True)
        new_row = res.get("new_row")
        if not isinstance(new_row, list) or len(new_row) != len(old_row):
            return "⚠️ 解析修改欄位失敗，請寫更具體（例如「費用改為 500」或「項目改為 換燈管」）。"
        ok, err = _gas_ops_row(s_title, {"action": "update", "row_index": row_idx, "row": new_row})
        if not ok:
            return f"⚠️ 更新試算表失敗：{err}"
        return f"✅ 已更新 {s_title} #{row_idx}：\n• 原：{' | '.join(str(x) for x in old_row)}\n• 新：{' | '.join(str(x) for x in new_row)}"
    except Exception as ex:
        return f"⚠️ 修改失敗：{str(ex)}"
# === [PART 1C/6] END ===



# === [PART 1D/6] START ===
# 功能：OPS 零AI消耗關鍵字搜尋（查/找 分頁 關鍵字，最近30條）、$00.00金額格式化與全半形垂直對齊引擎
def _ops_vw(s):
    return sum(2 if ord(ch) > 127 else 1 for ch in str(s or ""))

def _ops_pad_r(s, w):
    txt = str(s or "")
    return txt + " " * max(0, w - _ops_vw(txt))

def _fmt_ops_line(s_title, idx, r, show_sheet=False):
    prefix = f"{s_title} #{idx}" if show_sheet else f"#{idx}"
    d_str = norm_date(col(r, 0))
    if s_title == "Maintenance" and len(r) >= 5:
        dept, item, loc = str(col(r, 1)).strip(), str(col(r, 2)).strip(), str(col(r, 3)).strip()
        fee_s = f"${parse_num(col(r, 4)):,.2f}"
        who = str(col(r, 5)).strip()
        parts = [prefix, d_str, dept, item] + ([loc] if loc else []) + [fee_s] + ([who] if who else [])
        return " | ".join(parts)
    if s_title == "Purchasing" and len(r) >= 6:
        dept, item = str(col(r, 1)).strip(), str(col(r, 2)).strip()
        qty_s = f"{parse_num(col(r, 3)):g}"
        up_s = f"${parse_num(col(r, 4)):,.2f}"
        tot_s = f"${parse_num(col(r, 5)):,.2f}"
        return " | ".join([prefix, d_str, dept, item, qty_s, up_s, tot_s])
    vals = [d_str] + [str(x).strip() for x in r[1:] if str(x).strip()]
    return f"{prefix} | " + " | ".join(vals)

def handle_ops_keyword_search(history, clean_txt):
    m_kw = re.match(r"^(?:查|找)\s*(?:(maintenance|purchasing|inventory|維修|採購|庫存|存貨)\s+)?(.+)", clean_txt.strip(), flags=re.I | re.S)
    if not m_kw or re.match(r"^(?:紀錄|編號)\Z", m_kw.group(2).strip()):
        return None
    s_raw = m_kw.group(1) or ""
    kw_raw = m_kw.group(2).strip()
    kws = [k.lower() for k in re.split(r"\s+", kw_raw) if k]
    target_sheets = (_resolve_ops_sheet(s_raw),) if s_raw else ("Maintenance", "Purchasing", "Inventory")
    hits = list()
    money_sum = 0.0
    for s_title in target_sheets:
        rows = history.get(s_title) or []
        for idx in range(len(rows), 1, -1):
            r = rows[idx - 1]
            if not isinstance(r, list):
                continue
            disp_r = [norm_date(col(r, 0))] + [str(x).strip() for x in r[1:]]
            row_str = " | ".join(disp_r)
            if all(k in row_str.lower() for k in kws):
                hits.append((s_title, idx, r))
                if s_title == "Maintenance" and len(r) >= 5:
                    money_sum += parse_num(col(r, 4))
                elif s_title == "Purchasing" and len(r) >= 6:
                    money_sum += parse_num(col(r, 5))
                if len(hits) >= 30:
                    break
        if len(hits) >= 30:
            break

    scope_lbl = s_raw if s_raw else "全部分頁"
    if not hits:
        return f"🔍 在「{scope_lbl}」找不到與「{kw_raw}」相關的紀錄。"

    show_sh = not bool(s_raw)
    if s_raw and _resolve_ops_sheet(s_raw) == "Purchasing":
        rows_fmt = [(f"#{idx}", norm_date(col(r, 0)), str(col(r, 1)).strip(), str(col(r, 2)).strip(), f"{parse_num(col(r, 3)):g}", f"${parse_num(col(r, 4)):,.2f}", f"${parse_num(col(r, 5)):,.2f}") for _, idx, r in hits]
        w0 = max(_ops_vw(x[0]) for x in rows_fmt)
        w2 = max(_ops_vw(x[2]) for x in rows_fmt)
        w3 = max(_ops_vw(x[3]) for x in rows_fmt)
        w4 = max(_ops_vw(x[4]) for x in rows_fmt)
        w5 = max(_ops_vw(x[5]) for x in rows_fmt)
        w6 = max(_ops_vw(x[6]) for x in rows_fmt)
        lines = [f"{_ops_pad_r(x[0], w0)} | {x[1]} | {_ops_pad_r(x[2], w2)} | {_ops_pad_r(x[3], w3)} | {x[4].rjust(w4)} | {x[5].rjust(w5)} | {x[6].rjust(w6)}" for x in rows_fmt]
    else:
        lines = [_fmt_ops_line(st, idx, r, show_sheet=show_sh) for st, idx, r in hits]

    header = f"🔍「{scope_lbl}」搜尋「{kw_raw}」最近 {len(hits)} 條紀錄"
    if not s_raw or _resolve_ops_sheet(s_raw) in ("Maintenance", "Purchasing"):
        header += f"（合計：${money_sum:,.2f}）"
    return header + "：\n" + "\n".join(lines)
# === [PART 1D/6] END ===



# === [PART 2A/6] START ===
# 功能：過去365日明細修剪、關鍵字搜尋與本月統計（千分位逗號、$00.00兩位小數與金額右對齊格式）
def get_all_history_trimmed(history, cur_date):
    try:
        cutoff = (datetime.strptime(cur_date, "%Y-%m-%d") - timedelta(days=365)).strftime("%Y-%m-%d")
    except Exception:
        cutoff = "2000-01-01"
    trimmed = {}
    for k in ["Maintenance", "Purchasing"]:
        valid = []
        for r in history.get(k, []):
            if not isinstance(r, list) or len(r) == 0: continue
            d_s = norm_date(col(r, 0))
            if re.match(r"^\d{4}-\d{2}-\d{2}$", d_s) and d_s >= cutoff:
                valid.append([d_s] + list(itertools.islice(r, 1, None)))
        trimmed[k] = list(itertools.islice(valid, 0, 300))
    return trimmed

def search_history_records(history, query_text):
    clean_q = re.sub(r"(幾時|邊日|幾號|日期|換過|維修過|買過|採購過|紀錄|記錄|的|嘅|呀|呢|[？?，,。.\s])", " ", query_text).strip().lower()
    tokens = [t for t in clean_q.split() if len(t) >= 2]
    if not tokens: return []
    matches = []
    for sheet_name in ["Maintenance", "Purchasing"]:
        for r in history.get(sheet_name, []):
            if not isinstance(r, list) or len(r) < 3: continue
            d_str = norm_date(col(r, 0))
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_str): continue
            row_str = " | ".join(str(x).strip() for x in r).lower()
            if any(tok in row_str for tok in tokens):
                row_disp = [d_str] + list(itertools.islice(r, 1, None))
                matches.append(f"[{sheet_name}] " + " | ".join(str(x).strip() for x in row_disp))
    return list(itertools.islice(matches, 0, 30))

def fmt_money(val):
    return f"{float(val):,.2f}"

def compute_cf_stats(history, cur_date):
    cur_month = cur_date[:7]
    maint_month, maint_total, maint_by_dept = 0.0, 0.0, {}
    for r in history.get("Maintenance", []):
        if isinstance(r, list) and len(r) >= 5:
            d_str = norm_date(col(r, 0))
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_str): continue
            dept = str(col(r, 1)).strip() or "其他"
            fee = parse_num(col(r, 4))
            maint_total += fee
            if d_str.startswith(cur_month):
                maint_month += fee
                cnt, amt = maint_by_dept.get(dept, (0, 0.0))
                maint_by_dept[dept] = (cnt + 1, amt + fee)

    purch_month, purch_total, purch_by_dept = 0.0, 0.0, {}
    for r in history.get("Purchasing", []):
        if isinstance(r, list) and len(r) >= 6:
            d_str = norm_date(col(r, 0))
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_str): continue
            dept = str(col(r, 1)).strip() or "其他"
            amt = parse_num(col(r, 5))
            purch_total += amt
            if d_str.startswith(cur_month):
                purch_month += amt
                purch_by_dept[dept] = purch_by_dept.get(dept, 0.0) + amt

    tot_month = maint_month + purch_month
    top_strs = [fmt_money(maint_month), fmt_money(purch_month), fmt_money(tot_month)]
    w_top = max(len(s) for s in top_strs) + 1
    head_block = (
        f"維修 : \${top_strs[0].rjust(w_top)}\n"
        f"採購 : \${top_strs[1].rjust(w_top)}\n"
        f"---------------\n"
        f"合共 : \${top_strs[2].rjust(w_top)}"
    )

    if maint_by_dept:
        m_items = [(k, cnt, fmt_money(amt)) for k, (cnt, amt) in maint_by_dept.items()]
        wm_d = max(_disp_width(x[0]) for x in m_items) + 1
        wm_a = max(len(x[2]) for x in m_items) + 1
        m_lines = [f"{_pad_right(k, wm_d)}{cnt}次 共 \${s.rjust(wm_a)}" for k, cnt, s in m_items]
    else:
        m_lines = ["無紀錄"]

    if purch_by_dept:
        p_items = [(k, fmt_money(amt)) for k, amt in purch_by_dept.items()]
        wp_d = max(_disp_width(x[0]) for x in p_items) + 2
        wp_a = max(len(x[1]) for x in p_items) + 1
        p_lines = [f"{_pad_right(k, wp_d)}\${s.rjust(wp_a)}" for k, s in p_items]
    else:
        p_lines = ["無紀錄"]

    summary_txt = f"{head_block}\n\n**維修 :**\n" + "\n".join(m_lines) + "\n\n**採購 :**\n" + "\n".join(p_lines)
    return {"summary_txt": summary_txt, "maint_all_time": round(maint_total, 2), "purch_all_time": round(purch_total, 2)}
# === [PART 2A/6] END ===





# === [PART 2B/6] START ===
# 功能：未來7日共用Google Calendar日程格式化引擎
def format_upcoming_cal(events, cur_date):
    hk_tz = pytz.timezone("Asia/Hong_Kong")
    base_dt = datetime.strptime(cur_date, "%Y-%m-%d")
    end_dt = base_dt + timedelta(days=7)
    grouped = {}
    for ev in (events or []):
        try:
            st = datetime.fromisoformat(ev.get("start", "").replace("Z", "+00:00")).astimezone(hk_tz)
            d_key = st.strftime("%Y-%m-%d")
            if cur_date <= d_key < end_dt.strftime("%Y-%m-%d"):
                title = ev.get("title", "").strip()
                if not ev.get("all_day"):
                    t_str = st.strftime("%H:%M")
                    title = f"{title.split(':', 1)[0]}: {t_str} {title.split(':', 1)[1].strip()}" if ":" in title else f"{t_str} {title}"
                grouped.setdefault(d_key, []).append(title)
        except Exception:
            continue
    if not grouped: return "📅 未來 7 日暫無已安排日程。"
    out = []
    for d_key in sorted(grouped.keys()):
        dt_obj = datetime.strptime(d_key, "%Y-%m-%d")
        header = f"{dt_obj.day} {dt_obj.strftime('%b (%a)')}"
        out.append(header + "\n" + "\n".join(grouped[d_key]))
    return "\n\n".join(out)
# === [PART 2B/6] END ===






# === [PART 3/5] START ===
# 功能：零硬編碼動態模型抓取（過濾 preview/exp）與 Groq + google-genai 雙引擎呼叫
import base64

def get_live_groq_models(g_host, headers, need_vision):
    try:
        m_url = urllib.parse.urlunparse(("https", g_host, "/openai/v1/models", "", "", ""))
        mr = requests.get(m_url, headers=headers, timeout=10)
        if mr.status_code == 200:
            ids = [x.get("id", "") for x in mr.json().get("data", []) if x.get("id")]
            bad = ("whisper", "guard", "tts", "embed", "rerank", "orpheus", "preview", "exp")
            chat_ids = [m for m in ids if not any(b in m.lower() for b in bad)]
            if need_vision:
                vis = [m for m in chat_ids if any(k in m.lower() for k in ("vision", "scout", "maverick", "llava"))]
                return list(dict.fromkeys(vis + chat_ids))
            top = [m for m in chat_ids if any(k in m.lower() for k in ("70b", "llama-4", "qwen", "gpt-oss"))]
            return list(dict.fromkeys(top + chat_ids))
    except Exception:
        pass
    return []

def get_live_gemini_models(client):
    try:
        res = []
        for m in client.models.list():
            name = (m.name or "").replace("models/", "")
            low = name.lower()
            if "flash" in low and not any(b in low for b in ("preview", "exp", "image", "tts", "audio", "lite-001")):
                res.append(name)
        lite = [x for x in res if "lite" in x.lower()]
        std = [x for x in res if "lite" not in x.lower()]
        return list(dict.fromkeys(reversed(lite) + reversed(std)))
    except Exception:
        return []

def call_ai(prompt_text, sys_prompt, img_b64_list=None, as_json=True):
    errs = []
    if GROQ_API_KEY:
        g_host = "".join(["api", ".groq", ".com"])
        groq_url = urllib.parse.urlunparse(("https", g_host, "/openai/v1/chat/completions", "", "", ""))
        headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
        content = [{"type": "text", "text": prompt_text}]
        for item in (img_b64_list or []):
            content.append({"type": "image_url", "image_url": {"url": f"data:{item.get('mime','image/jpeg')};base64,{item.get('data','')}"}})
        for m_id in itertools.islice(get_live_groq_models(g_host, headers, bool(img_b64_list)), 0, 3):
            try:
                payload = {"model": m_id, "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": content if img_b64_list else prompt_text}], "temperature": 0.1}
                if as_json: payload["response_format"] = {"type": "json_object"}
                r = requests.post(groq_url, headers=headers, json=payload, timeout=20)
                if r.status_code == 200:
                    raw = r.json().get("choices", [{}])[0].get("message", {}).get("content", "")
                    if not as_json: return raw.strip()
                    s, e = raw.find("{"), raw.rfind("}")
                    if s != -1 and e > s: return json.loads(raw[s:e+1])
                else: errs.append(f"Groq({m_id}):{r.status_code}")
            except Exception as ex: errs.append(f"Groq:{str(ex)}")

    if GEMINI_API_KEY:
        client = genai.Client(api_key=GEMINI_API_KEY)
        parts = [prompt_text]
        for item in (img_b64_list or []):
            parts.append(types.Part.from_bytes(data=base64.b64decode(item.get("data", "")), mime_type=item.get("mime", "image/jpeg")))
        for m_id in itertools.islice(get_live_gemini_models(client), 0, 3):
            try:
                cfg = types.GenerateContentConfig(system_instruction=sys_prompt, temperature=0.1, response_mime_type="application/json" if as_json else "text/plain")
                resp = client.models.generate_content(model=m_id, contents=parts, config=cfg)
                txt = (resp.text or "").strip()
                if not as_json: return txt
                s, e = txt.find("{"), txt.rfind("}")
                if s != -1 and e > s: return json.loads(txt[s:e+1])
            except Exception as ex: errs.append(f"Gemini({m_id}):{str(ex)}")

    raise Exception("AI 服務繁忙 (" + ", ".join(errs) + ")")
# === [PART 3/5] END ===





# === [PART 4A/6] START ===
# 功能：CF_PROMPT 結構化指令（雙表6欄 + Inventory 6欄 + 日曆 + 編號預覽與#列號區間修改）
CF_PROMPT = """你係專業公司行政秘書（管理 CF record 資料庫、Inventory 庫存與共用 Google Calendar）。嚴格輸出純 JSON（不加任何多餘解釋文字）：
{"intent": "record 或 query", "missing": ["漏填必填欄名"], "writes": [{"sheet": "Maintenance 或 Purchasing", "rows": [["欄1", "欄2"]]}], "inv_ops": [{"mode": "add 或 sub 或 set", "item": "項目名稱", "qty": 數量純數字, "unit": "單位如條/盒/支/包/個", "loc": "位置(無填則留空字串)"}], "cal_ops": [{"action": "cal_add 或 cal_update", "id": "舊活動id(僅update填)", "delete": false, "title": "標題", "all_day": true, "start": "ISO時間如2026-12-01T15:00:00+08:00", "end": "ISO時間", "location": ""}], "reply": ""}
規則：
1. Maintenance 維修表（嚴格 6 欄）：日期(YYYY-MM-DD) | 維修部門 | 項目 | 位置 | 費用(純數字如 450 或 0) | 維修人（必填：維修部門、項目、費用、維修人；位置選填填 ""；免費填 0；日期預設今日）。
2. Purchasing 採購表（嚴格 6 欄）：日期(YYYY-MM-DD) | 部門 | 項目 | 數量(純數字) | 單價(純數字) | 總金額(純數字)（必填：部門、項目、數量、單價、總金額；數量＋單價/總金額自動互相計算）。
   - 採購聯動入庫規則（極重要）：若採購輸入中有寫「入庫：入」（或明確說明要入庫），除寫入 Purchasing 外，必須同時在 inv_ops 加入一筆 {"mode": "add", "item": 項目, "qty": 數量, "unit": 單位(若有), "loc": 位置(若有)}；若「入庫：」留空、寫「否」或無提及入庫，inv_ops 必須為 []！
3. Inventory 庫存直接指令（inv_ops）：
   - 「入庫」（如「發熱線入庫 2條 13號」）：mode 填 "add"，qty 為正數 2，unit 填 "條"，loc 填 "13號"。
   - 「出庫」（如「發熱線出庫 1條」）：mode 填 "sub"，qty 為正數 1，unit 填 "條"，loc 填 ""。
   - 「更新庫存」（如「更新庫存 發熱線 5條 13號」）：mode 填 "set"，qty 為最新總數 5，unit 填 "條"，loc 填 "13號"。
4. 日程管理（cal_ops）：
   - 僅當用戶明確要求 mark 日曆、請假、預約師傅或更改/取消現有日曆活動時輸出 cal_add 或 cal_update。
5. 若 intent 為 query，核對歷史紀錄、現有庫存與未來日程，用專業簡潔廣東話回答（不要使用 ** 星號）。"""
# === [PART 4A/6] END ===



# === [PART 4B/6] START ===
# 功能：OPS 直出攔截引擎與編號預覽卡片生成（統一 $00.00 兩位小數金額格式與無星號排版）
def _fmt_ops_preview_row(sheet_name, r):
    vals = [str(x).strip() for x in r]
    if sheet_name == "Maintenance" and len(vals) >= 5:
        vals[4] = f"${parse_num(vals[4]):,.2f}"
    elif sheet_name == "Purchasing" and len(vals) >= 6:
        vals[3] = f"{parse_num(vals[3]):g}"
        vals[4] = f"${parse_num(vals[4]):,.2f}"
        vals[5] = f"${parse_num(vals[5]):,.2f}"
    return " | ".join(x for x in vals if x)

def process_message(user_id, text, img_b64_list=None, mode="chat"):
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    cur_date, cur_time = hk_now.strftime("%Y-%m-%d"), hk_now.strftime("%H:%M")
    ts_full = f"{cur_date} {cur_time}"
    clean_cmd = text.strip().lower()

    if clean_cmd in ["ok", "confirm", "確認", "好", "入表", "yes"]:
        pending = PENDING_ACTIONS.pop(user_id, None)
        if not pending: return "目前沒有待確認的公司紀錄、庫存或日程。"
        tags, ok_w = [], True
        for w in pending.get("writes", []):
            if w.get("sheet") and w.get("rows"):
                ok_one, tag_one = write_rows_with_tag(w.get("sheet"), w.get("rows", []))
                if not ok_one: ok_w = False
                elif tag_one: tags.append(tag_one)
        ok_i = apply_inventory_ops(pending.get("inv_ops", []), cur_date)
        cal_res = [exec_cal_action(c) for c in pending.get("cal_ops", [])]
        ok_c = all(x[0] for x in cal_res)
        err_c = "; ".join(x[1] for x in cal_res if not x[0])
        tag_str = f"（{'、'.join(tags)}）" if tags else ""
        rep = f"✅ 已正式寫入 CF record{tag_str} / 更新庫存 / 同步日曆！" if (ok_w and ok_i and ok_c) else f"⚠️ 寫入失敗：{err_c or '試算表連線異常'}"
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep

    if clean_cmd in ["取消", "cancel", "唔要", "放棄"]:
        PENDING_ACTIONS.pop(user_id, None)
        rep = "🗑️ 已取消該筆待確認操作。"
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep

    history = read_all_sheets()
    range_rep = handle_ops_range_query(history, text)
    if range_rep is not None:
        push_ops_log("u", text, ts_full); push_ops_log("b", range_rep, ts_full)
        return range_rep

    edit_row_rep = handle_ops_edit_or_delete(history, text)
    if edit_row_rep is not None:
        push_ops_log("u", text, ts_full); push_ops_log("b", edit_row_rep, ts_full)
        return edit_row_rep

    stats = compute_cf_stats(history, cur_date)
    if clean_cmd in ["本月統計", "統計", "本月開支"]:
        rep = stats["summary_txt"]
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep
    if clean_cmd in ["日程", "未來日程", "未來7日日程"]:
        rep = format_upcoming_cal(history.get("Calendar", []), cur_date)
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep
    if clean_cmd in ["庫存", "inventory", "存貨"]:
        rep = format_inventory_list(history.get("Inventory"))
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep

    inv_state = get_inventory_state(history.get("Inventory"))
    prev_pending = PENDING_ACTIONS.get(user_id)
    is_edit_pending = bool(prev_pending) and (
        any(k in clean_cmd for k in ("不", "唔", "no", "改", "刪", "除", "走"))
        or bool(re.match(r"^[1-9]\d*\s*", text.strip()))
    )
    edit_hint = (
        "【強制指令】：用戶正在修改「待確認上文」中的預覽（包含不/唔/no/改/刪或指定編號 1, 2...），"
        "請將 intent 設為 record，直接基於待確認上文刪改對應編號項目並完整保留其餘項目後輸出純 JSON。\n"
    ) if is_edit_pending else ""

    prompt = f"香港時間：{ts_full} ({hk_now.strftime('%A')})\n現有庫存狀態：{json.dumps(inv_state, ensure_ascii=False)}\n全表背景統計：{json.dumps(stats, ensure_ascii=False)}\n未來30日現有日程：{json.dumps(history.get('Calendar', []), ensure_ascii=False)}\n關鍵字搜尋命中紀錄：{json.dumps(search_history_records(history, text), ensure_ascii=False)}\n過去365日完整明細：{json.dumps(get_all_history_trimmed(history, cur_date), ensure_ascii=False)}\n最近對話上下文：\n{get_recent_ops_chat(history.get('ops_logs', []))}\n待確認上文：{json.dumps(prev_pending, ensure_ascii=False)}\n{edit_hint}用戶輸入：{text}"
    res = call_ai(prompt, CF_PROMPT, img_b64_list, as_json=True)
    writes, inv_ops, cal_ops = res.get("writes") or [], res.get("inv_ops") or [], res.get("cal_ops") or []

    if res.get("intent") == "query" and not is_edit_pending:
        rep = res.get("reply") or "收到。"
    elif res.get("missing"):
        PENDING_ACTIONS[user_id] = {"writes": writes, "inv_ops": inv_ops, "cal_ops": cal_ops}
        rep = f"⚠️ 請先補充以下資料再執行：{'、'.join(res.get('missing'))}"
    elif writes or inv_ops or cal_ops:
        PENDING_ACTIONS[user_id] = {"writes": writes, "inv_ops": inv_ops, "cal_ops": cal_ops}
        pretty, idx = [], 1
        for w in writes:
            sh_n = w.get("sheet", "")
            for r in w.get("rows", []):
                pretty.append(f"{idx}. [{sh_n}] {_fmt_ops_preview_row(sh_n, r)}")
                idx += 1
        for iv in inv_ops:
            m_tag = {"add": "入庫", "sub": "出庫", "set": "更新庫存"}.get(iv.get("mode", "add"), "庫存")
            q_v = parse_num(iv.get("qty", 0))
            q_s = int(q_v) if q_v == int(q_v) else q_v
            u_s = str(iv.get("unit", "")).strip()
            l_s = f" | 位置:{iv.get('loc')}" if iv.get("loc") else ""
            pretty.append(f"{idx}. [Inventory-{m_tag}] {iv.get('item','')} | {q_s}{u_s}{l_s}")
            idx += 1
        for c in cal_ops:
            tag = "🗑️ 刪除日程" if c.get("delete") else ("🔄 更改日程" if c.get("action") == "cal_update" else "📅 新增日程")
            t_disp = c.get("start", "")[:10] if c.get("all_day") else c.get("start", "")[:16].replace("T", " ")
            pretty.append(f"{idx}. [{tag}] {t_disp} | {c.get('title','')}")
            idx += 1
        rep = "📋 預覽確認（按「✅ OK」執行，或輸入編號修改如 `改 1 費用 500`）：\n" + "\n".join(pretty)
    else:
        rep = res.get("reply") or "⚠️ 無法識別內容，請補充細節。"

    push_ops_log("u", text or "[相片]", ts_full); push_ops_log("b", rep, ts_full)
    return rep
# === [PART 4B/6] END ===





# === [PART 5A/6] START ===
# 功能：前端自適應雙主題網頁（10px俐落小圓角、To-Do字距拉鬆、預設Land To-Do頁、Record頁與可收合Stat抽屜）
HTML_HEAD = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<meta name="theme-color" content="#ffffff"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="default"><meta name="apple-mobile-web-app-title" content="Ops">
<link rel="icon" type="image/png" href="/icon.png"><link rel="manifest" href="/manifest.json">
<script>if(window.matchMedia("(hover: hover) and (pointer: fine)").matches || navigator.maxTouchPoints===0){document.documentElement.classList.add("is-pc");}</script>
<title>Ops</title><style>
*{box-sizing:border-box}
html{margin:0;padding:0;width:100%;height:100%;height:-webkit-fill-available;overflow:hidden;background:#ffffff}
body{margin:0;padding:0;width:100%;height:100dvh;height:100%;min-height:-webkit-fill-available;overflow:hidden;font-family:-apple-system,sans-serif;background:#ffffff;color:#f8fafc;display:flex;justify-content:center}
.app-shell{width:100%;max-width:960px;height:100%;max-height:100dvh;background:#0f172a;display:flex;flex-direction:column;border-left:1px solid #1e293b;border-right:1px solid #1e293b;overflow:hidden}
.top-bar{flex-shrink:0;width:100%;display:flex;gap:8px;padding:8px 10px;background:#1e293b;border-bottom:1px solid #334155;z-index:10}
.nav-tab{flex:1;height:36px;display:inline-flex;align-items:center;justify-content:center;background:#0f172a;color:#cbd5e1;border:1px solid #334155;border-radius:10px;font-size:14px;font-weight:600;letter-spacing:1.5px;cursor:pointer}
.nav-tab.active{background:#9a5b13 !important;color:#fef3c7 !important;border-color:#d97706 !important}
#chat{flex:1;min-height:0;width:100%;overflow-y:auto;overflow-x:hidden;-webkit-overflow-scrolling:touch;padding:12px;display:none;flex-direction:column;gap:10px;background:#0f172a}
.msg{max-width:92%;padding:10px 14px;border-radius:12px;white-space:pre-wrap;line-height:1.5;font-size:14.5px;font-family:"PingFang HK","Noto Sans CJK TC","Microsoft JhengHei",monospace;font-variant-numeric:tabular-nums;word-break:break-word;overflow-wrap:anywhere;cursor:pointer}
.u{align-self:flex-end;background:#78350f;color:#fef3c7;border:1px solid #b45309}.b{align-self:flex-start;background:#1e293b;color:#f8fafc;border:1px solid #334155}
.ts{display:block;font-size:11px;opacity:.65;text-align:right;margin-top:4px;font-family:-apple-system,sans-serif}
.stat-drawer{flex-shrink:0;width:100%;display:none;gap:5px;padding:6px 8px 2px;background:#1e293b;border-top:1px solid #334155}
.bar{flex-shrink:0;width:100%;display:none;gap:4px;padding:6px 8px 4px;background:#1e293b;align-items:center}
.bar.top-bd{border-top:1px solid #334155}
.chip{flex:1;min-width:0;height:34px;display:inline-flex;align-items:center;justify-content:center;background:#334155;color:#fff;border:none;padding:0 3px;border-radius:10px;font-size:12px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:pointer}
.chip.ok{background:#9a5b13;color:#fef3c7;border:1px solid #d97706}
.ico-btn{height:34px;padding:0 9px;font-size:16px;cursor:pointer;flex-shrink:0;display:inline-flex;align-items:center;justify-content:center;background:#0f172a;border:1px solid #334155;border-radius:10px;color:#fff}
.inp{flex-shrink:0;width:100%;display:none;gap:6px;padding:4px 8px calc(10px + env(safe-area-inset-bottom));background:#1e293b;align-items:center}
input[type=text]{flex:1;min-width:0;height:40px;padding:0 12px;border-radius:10px;border:1px solid #334155;background:#0f172a;color:#fff;font-size:15px}
button.send{flex-shrink:0;height:40px;background:#9a5b13;color:#fef3c7;border:1px solid #d97706;padding:0 16px;border-radius:10px;font-weight:600;cursor:pointer}
.td-hd{padding:12px 16px;border-bottom:1px solid #334155;display:flex;justify-content:space-between;align-items:center;font-weight:700;font-size:16px;letter-spacing:1.2px;flex-shrink:0}
.td-add-box{padding:10px 14px;border-bottom:1px solid #334155;display:flex;gap:8px;background:#0f172a;flex-shrink:0}
.td-bd{flex:1;padding:12px 14px calc(16px + env(safe-area-inset-bottom));overflow-y:auto;display:flex;flex-direction:column;gap:8px}
.td-item{background:#0f172a;border:1px solid #334155;border-radius:10px;padding:11px 12px;display:flex;align-items:center;gap:10px;cursor:pointer;font-variant-numeric:tabular-nums}
.td-item.today{background:#2a1808;border-color:#d97706}
.td-chk{font-size:19px;line-height:1;flex-shrink:0}
.td-prefix{width:96px;flex-shrink:0;font-size:15px;font-weight:600;color:#fbbf24;white-space:nowrap}
.td-item.today .td-prefix{color:#fde68a}
.td-title{flex:1;min-width:0;font-size:15px;font-weight:600;color:#f8fafc;word-break:break-word}
.td-edit{background:transparent;border:1px solid #475569;color:#cbd5e1;border-radius:8px;padding:4px 8px;font-size:13px;cursor:pointer;flex-shrink:0}
.td-item.done{opacity:.45;text-decoration:line-through}
html.is-pc,html.is-pc body{background:#f1f5f9 !important;color:#0f172a !important}
html.is-pc .app-shell{background:#ffffff !important;border-left:1px solid #e2e8f0;border-right:1px solid #e2e8f0}
html.is-pc .top-bar,html.is-pc .stat-drawer,html.is-pc .bar,html.is-pc .inp{background:#f8fafc !important;border-color:#e2e8f0 !important}
html.is-pc #chat,html.is-pc #todoView{background:#ffffff !important;color:#0f172a !important}
html.is-pc .nav-tab,html.is-pc .ico-btn,html.is-pc input[type=text]{background:#ffffff !important;color:#0f172a !important;border-color:#cbd5e1 !important}
html.is-pc .nav-tab.active{background:#9a5b13 !important;color:#fef3c7 !important;border-color:#d97706 !important}
html.is-pc .chip{background:#e2e8f0 !important;color:#0f172a !important}
html.is-pc .chip.ok{background:#9a5b13 !important;color:#fef3c7 !important}
html.is-pc .u{background:#fef3c7 !important;color:#78350f !important;border-color:#f59e0b !important}
html.is-pc .b{background:#f1f5f9 !important;color:#0f172a !important;border-color:#e2e8f0 !important}
html.is-pc .td-hd,html.is-pc .td-add-box{background:#f8fafc !important;border-color:#e2e8f0 !important}
html.is-pc .td-item{background:#f8fafc !important;border-color:#cbd5e1 !important}
html.is-pc .td-title{color:#0f172a !important}
html.is-pc .td-item.today{background:#fffbeb !important;border-color:#d97706 !important}
html.is-pc .td-prefix{color:#b45309 !important}
html.is-pc .td-item.today .td-prefix{color:#9a5b13 !important}
html.is-pc .td-edit{border-color:#cbd5e1 !important;color:#334155 !important}
</style></head><body><div class="app-shell">
<div class="top-bar">
  <button class="nav-tab active" id="tabTodo" onclick="switchTab('todo')">📌 To-Do</button>
  <button class="nav-tab" id="tabRecord" onclick="switchTab('record')">📝 Record</button>
</div>
<div id="todoView" style="display:flex;flex:1;min-height:0;flex-direction:column;overflow:hidden">
  <div class="td-hd"><span id="todoHdTitle">📌 To-Do</span></div>
  <div class="td-add-box">
    <input type="text" id="tdInp" placeholder="To do..." onkeydown="if(event.key==='Enter')addTodoInModal()">
    <button class="send" id="tdAddBtn" onclick="addTodoInModal()">➕ 新增</button>
  </div>
  <div class="td-bd" id="todoList">⏳ 載入中...</div>
</div>
<div id="chat"></div>
<div class="stat-drawer" id="statDrawer">
  <button class="chip" onclick="runStat('本月統計')">📊 本月統計</button>
  <button class="chip" onclick="runStat('日程')">📅 日程</button>
  <button class="chip" onclick="runStat('庫存')">📦 庫存</button>
</div>
<div class="bar top-bd" id="actBar">
  <label class="ico-btn" title="上傳單據相片">📷<input type="file" id="imgs" accept="image/*" multiple hidden></label>
  <button class="chip" onclick="toggleStatDrawer()">📊 Stat</button>
  <button class="chip" onclick="fillTpl('m')">🔧 維修</button>
  <button class="chip" onclick="fillTpl('p')">🛒 採購</button>
  <button class="chip ok" onclick="quick('ok')">✅ OK</button>
  <button class="chip" onclick="quick('取消')">🗑️ Del</button>
</div>
<div class="inp" id="inpBar">
  <input type="text" id="txt" placeholder="輸入維修、採購、庫存或日程..." onkeydown="if(event.key==='Enter')sendMsg('chat')">
  <button class="send" onclick="sendMsg('chat')">發送</button>
</div>
</div>
"""
# === [PART 5A/6] END ===






# === [PART 5B/6] START ===
# 功能：前端JS引擎（A段：預設Land To-Do頁、雙主頁簽切換、拖曳手柄⠿上下拉推調序、修改與雙向勾選）
HTML_JS_1 = """<script>
let pin = localStorage.getItem("cf_pin") || prompt("請輸入 Ops PIN 密碼：");
if(pin) localStorage.setItem("cf_pin", pin);
let savedMsgs = [];
try { savedMsgs = JSON.parse(localStorage.getItem("cf_recent_msgs") || "[]"); } catch(e) { savedMsgs = []; }
function saveLocalMsgs(){ try { localStorage.setItem("cf_recent_msgs", JSON.stringify(savedMsgs.slice(-10))); } catch(e) {} }
function copySilent(txt, onDone){
  if(!txt) return;
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(txt).then(()=>{if(onDone)onDone();}).catch(()=>{let ta=document.createElement("textarea");ta.value=txt;document.body.appendChild(ta);ta.select();document.execCommand("copy");document.body.removeChild(ta);if(onDone)onDone();});
  } else { let ta=document.createElement("textarea");ta.value=txt;document.body.appendChild(ta);ta.select();document.execCommand("copy");document.body.removeChild(ta);if(onDone)onDone(); }
}
async function checkAuth(){try{let r=await fetch("/api/cf_dash?pin="+encodeURIComponent(pin||""));if(r.status===401){localStorage.removeItem("cf_pin");alert("PIN 錯誤");location.reload();}}catch(e){}}
function nowHM(){let d=new Date();return String(d.getHours()).padStart(2,"0")+":"+String(d.getMinutes()).padStart(2,"0");}
function getTodayPrefix(){let d=new Date();return String(d.getDate()).padStart(2,"0")+"號";}
function getTodayYMD(){let d=new Date();return d.getFullYear()+"-"+String(d.getMonth()+1).padStart(2,"0")+"-"+String(d.getDate()).padStart(2,"0");}
function fmtBoldHtml(t){
  let esc=String(t||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
  return esc.replace(/\*\*(.+?)\*\*/g,"<b>$1</b>");
}
function addMsg(t,cls,tmStr){
  let d=document.createElement("div");d.className="msg "+cls;d.title="輕點複製內容";
  let body=document.createElement("div");
  body.innerHTML=fmtBoldHtml(t);
  let origT=tmStr||nowHM();
  let s=document.createElement("span");s.className="ts";s.innerText=origT;
  d.onclick=()=>{let sel=window.getSelection?window.getSelection().toString():"";if(sel)return;copySilent(body.innerText,()=>{s.innerText="✅ 已複製";s.style.opacity="1";setTimeout(()=>{s.innerText=origT;s.style.opacity=".65";},1200);});};
  d.appendChild(body);d.appendChild(s);let c=document.getElementById("chat");c.appendChild(d);c.scrollTop=c.scrollHeight;return body;
}
function switchTab(tab){
  let isTodo = (tab === "todo");
  document.getElementById("tabTodo").classList.toggle("active", isTodo);
  document.getElementById("tabRecord").classList.toggle("active", !isTodo);
  document.getElementById("todoView").style.display = isTodo ? "flex" : "none";
  document.getElementById("chat").style.display = isTodo ? "none" : "flex";
  document.getElementById("actBar").style.display = isTodo ? "none" : "flex";
  document.getElementById("inpBar").style.display = isTodo ? "none" : "flex";
  document.getElementById("statDrawer").style.display = "none";
  document.getElementById("actBar").classList.add("top-bd");
  if(isTodo) openTodoModal();
  else { let c=document.getElementById("chat"); c.scrollTop=c.scrollHeight; }
}
function toggleStatDrawer(){
  let dr = document.getElementById("statDrawer"), ab = document.getElementById("actBar");
  let isOpen = dr.style.display === "flex";
  dr.style.display = isOpen ? "none" : "flex";
  ab.classList.toggle("top-bd", isOpen);
}
function splitTodoDisplay(raw){
  let s=String(raw||"").trim().replace(/^(\\d)號/, "0$1號");
  let m=s.match(/^(\\d{2}號\\s*星期[一二三四五六日天])\\s*(.*)$/);
  if(m) return {prefix: m[1].replace(/\\s+/g, " "), title: m[2] || ""};
  return {prefix: "", title: s};
}
function _tdKey(it){ return (it.due || "") + "|" + (it.task || ""); }
function applySavedTodoOrder(list){
  let ord=[];
  try{ ord=JSON.parse(localStorage.getItem("cf_todo_order")||"[]"); }catch(e){ ord=[]; }
  if(!Array.isArray(ord)||!ord.length) return list;
  let active=list.filter(x=>x.status!=="done");
  let done=list.filter(x=>x.status==="done");
  active.sort((a,b)=>{
    let ia=ord.indexOf(_tdKey(a)), ib=ord.indexOf(_tdKey(b));
    if(ia===-1&&ib===-1) return 0;
    if(ia===-1) return 1;
    if(ib===-1) return -1;
    return ia-ib;
  });
  return active.concat(done);
}
function saveTodoDomOrder(){
  let keys=Array.from(document.querySelectorAll("#todoList .td-item")).map(el=>el.dataset.key).filter(Boolean);
  try{ localStorage.setItem("cf_todo_order", JSON.stringify(keys)); }catch(e){}
}
function bindTodoDrag(box,row,handle){
  let dragging=false,startY=0;
  function onMove(clientY){
    if(!dragging) return;
    row.style.transform="translateY("+(clientY-startY)+"px)";
    let siblings=Array.from(box.querySelectorAll(".td-item:not(.td-dragging)"));
    for(let sib of siblings){
      let rect=sib.getBoundingClientRect();
      if(clientY<rect.top+rect.height/2){ box.insertBefore(row,sib); startY=clientY; row.style.transform="translateY(0)"; return; }
    }
    box.appendChild(row); startY=clientY; row.style.transform="translateY(0)";
  }
  function onEnd(){
    if(!dragging) return;
    dragging=false; row.classList.remove("td-dragging"); row.style.transform=""; row.style.zIndex="";
    saveTodoDomOrder();
  }
  handle.addEventListener("touchstart",e=>{e.stopPropagation();dragging=true;startY=e.touches[0].clientY;row.classList.add("td-dragging");row.style.zIndex="20";},{passive:true});
  handle.addEventListener("touchmove",e=>{if(dragging){e.preventDefault();onMove(e.touches[0].clientY);}},{passive:false});
  handle.addEventListener("touchend",onEnd);
  handle.addEventListener("mousedown",e=>{
    e.stopPropagation();e.preventDefault();dragging=true;startY=e.clientY;row.classList.add("td-dragging");row.style.zIndex="20";
    let mm=ev=>onMove(ev.clientY);
    let mu=()=>{window.removeEventListener("mousemove",mm);window.removeEventListener("mouseup",mu);onEnd();};
    window.addEventListener("mousemove",mm);window.addEventListener("mouseup",mu);
  });
}
function renderTodoItems(list){
  let box=document.getElementById("todoList");
  if(!list.length){box.innerHTML="<div style='text-align:center;padding:20px;color:#94a3b8'>目前沒有待辦事項</div>";return;}
  list=applySavedTodoOrder(list);
  box.innerHTML="";
  let tdPref=getTodayPrefix(),tdYmd=getTodayYMD();
  list.forEach(it=>{
    let isDone=it.status==="done";
    let parts=splitTodoDisplay(it.task);
    let isToday=(parts.prefix&&parts.prefix.startsWith(tdPref))||(it.due&&String(it.due||"").startsWith(tdYmd));
    let row=document.createElement("div");
    row.className="td-item"+(isToday&&!isDone?" today":"")+(isDone?" done":"");
    row.dataset.key=_tdKey(it);
    row.innerHTML="<span class='td-drag' title='按住上下拖曳排序' style='cursor:grab;opacity:.55;padding:2px 4px;font-size:16px;user-select:none;touch-action:none'>⠿</span><div class='td-chk'>"+(isDone?"✅":"⬜")+"</div>"+(parts.prefix?"<div class='td-prefix'></div>":"")+"<div class='td-title'></div><button class='td-edit' title='修改'>✏️</button>";
    if(parts.prefix) row.querySelector(".td-prefix").innerText=parts.prefix;
    row.querySelector(".td-title").innerText=parts.title;
    let dragEl=row.querySelector(".td-drag");
    dragEl.onclick=e=>e.stopPropagation();
    bindTodoDrag(box,row,dragEl);
    let editBtn=row.querySelector(".td-edit");
    editBtn.onclick=async(e)=>{
      e.stopPropagation();
      let newTxt=prompt("修改待辦內容（如輸入新日期/星期會自動更新排序）：",it.task);
      if(newTxt===null)return;
      newTxt=newTxt.trim();
      if(!newTxt||newTxt===it.task)return;
      editBtn.innerText="⏳";
      try{
        let r=await fetch("/api/cf_todo_edit",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({pin:pin,old_due:it.due,old_task:it.task,new_text:newTxt,status:isDone?"done":"todo",created:it.created})});
        let d=await r.json();
        if(!r.ok||d.error)throw new Error(d.error||"修改失敗");
        renderTodoItems(d.todos||[]);
      }catch(err){editBtn.innerText="✏️";alert("⚠️ "+err.message);}
    };
    row.onclick=async()=>{
      isDone=!isDone;
      row.classList.toggle("done",isDone);
      row.classList.toggle("today",isToday&&!isDone);
      row.querySelector(".td-chk").innerText=isDone?"✅":"⬜";
      await fetch("/api/cf_todo_toggle",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({pin:pin,row_index:it.row_index,due:it.due,task:it.task,status:isDone?"done":"todo",created:it.created})});
    };
    box.appendChild(row);
  });
}
async function openTodoModal(){
  let box=document.getElementById("todoList"),hd=document.getElementById("todoHdTitle");
  let now=new Date();
  if(hd) hd.innerText="📌 To-Do "+now.getFullYear()+"-"+(now.getMonth()+1)+"-"+now.getDate();
  box.innerHTML="⏳ 載入中...";
  try{
    let r=await fetch("/api/cf_todos?pin="+encodeURIComponent(pin||""));
    let d=await r.json();
    renderTodoItems(d.todos||[]);
  }catch(e){box.innerHTML="⚠️ 載入失敗："+e.message;}
}
async function addTodoInModal(){
  let inp=document.getElementById("tdInp"),btn=document.getElementById("tdAddBtn"),val=inp.value.trim();
  if(!val||btn.disabled)return;
  btn.disabled=true;let sec=0;btn.innerText="⏳ 0s";
  let iv=setInterval(()=>{sec++;btn.innerText="⏳ "+sec+"s";},1000);
  try{
    let r=await fetch("/api/cf_todo_add",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({pin:pin,text:val})});
    let d=await r.json();
    clearInterval(iv);btn.disabled=false;btn.innerText="➕ 新增";
    if(!r.ok||d.error)throw new Error(d.error||"新增失敗");
    inp.value="";
    renderTodoItems(d.todos||[]);
  }catch(e){clearInterval(iv);btn.disabled=false;btn.innerText="➕ 新增";alert("⚠️ "+e.message);}
}
"""
# === [PART 5B/6] END ===







# === [PART 5C/6] START ===
# 功能：前端JS引擎（B段：Stat抽屜執行收合、自動切回Record頁、圖片壓縮、發送請求與預設Land To-Do頁）
HTML_JS_2 = """
function runStat(t){
  document.getElementById("statDrawer").style.display="none";
  document.getElementById("actBar").classList.add("top-bd");
  quick(t);
}
function quick(t){switchTab("record");document.getElementById("txt").value=t;sendMsg("chat");}
function fillTpl(type){switchTab("record");let inp=document.getElementById("txt");inp.value=type==="m"?"維修部門： | 項目： | 位置： | 費用： | 維修人：":"採購部門： | 項目： | 數量： | 單價： | 總金額： | 入庫：";inp.focus();}
function compressImg(file){return new Promise(res=>{let fr=new FileReader();fr.onload=()=>{let img=new Image();img.onload=()=>{let w=img.width,h=img.height,max=1280;if(w>max||h>max){if(w>h){h=Math.round(h*max/w);w=max;}else{w=Math.round(w*max/h);h=max;}}let cv=document.createElement("canvas");cv.width=w;cv.height=h;cv.getContext("2d").drawImage(img,0,0,w,h);res({mime:"image/jpeg",data:cv.toDataURL("image/jpeg",0.75).split(",").pop()});};img.src=fr.result;};fr.readAsDataURL(file);});}
async function sendMsg(mode="chat"){
  switchTab("record");
  let inp=document.getElementById("txt"),fileList=Array.from(document.getElementById("imgs").files).slice(0,3),val=inp.value.trim();
  if(!val&&fileList.length===0)return;
  let uShow=val||("[傳送 "+fileList.length+" 張單據/相片]"),uTm=nowHM();
  addMsg(uShow,"u",uTm);savedMsgs.push({role:"u",text:uShow,tm:uTm});saveLocalMsgs();inp.value="";
  let imgs=[];for(const f of fileList)imgs.push(await compressImg(f));document.getElementById("imgs").value="";
  let sec=0,waitBody=addMsg("⏳ 雲端處理中... (0s)","b");
  let iv=setInterval(()=>{sec++;waitBody.innerText="⏳ 雲端處理中... ("+sec+"s)";},1000);
  const ctrl=new AbortController();const timer=setTimeout(()=>ctrl.abort(),55000);
  try{
    let r=await fetch("/api/cf_chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({pin:pin,text:val,imgs:imgs,mode:mode}),signal:ctrl.signal});
    clearTimeout(timer);clearInterval(iv);let d=await r.json();
    let rep=d.reply||d.error||"無回應";waitBody.innerHTML=fmtBoldHtml(rep);
    savedMsgs.push({role:"b",text:rep,tm:nowHM()});saveLocalMsgs();
  }catch(e){clearTimeout(timer);clearInterval(iv);waitBody.innerText=e.name==="AbortError"?"⚠️ 請求超時（55秒），請重試一次。":"⚠️ 連線錯誤："+e.message;}
  let c=document.getElementById("chat");c.scrollTop=c.scrollHeight;
}
addMsg("🏢 Ops 已就緒","b");
savedMsgs.slice(-10).forEach(m=>addMsg(m.text,m.role,m.tm));
checkAuth();
switchTab("todo");
</script></body></html>"""

HTML_CF = HTML_HEAD + HTML_JS_1 + HTML_JS_2
# === [PART 5C/6] END ===







# === [PART 6/6] START ===
# 功能：OPS 檔案夾 PNG 圖示動態生成、純白 PWA Manifest、Flask 路由（含無日期To-Do、/api/cf_todo_edit修改與防503保底）
def build_ops_png():
    import zlib, struct
    w, h = 192, 192
    raw = bytearray()
    binders = [(34, 70), (78, 114), (122, 158)]
    for y in range(h):
        raw.append(0)
        for x in range(w):
            is_binder = False
            if 28 <= y <= 164:
                for bx1, bx2 in binders:
                    if bx1 <= x <= bx2:
                        is_binder = True
                        cx = (bx1 + bx2) // 2
                        if 44 <= y <= 98 and (bx1 + 6) <= x <= (bx2 - 6):
                            if not ((52 <= y <= 57 or 68 <= y <= 73) and (bx1 + 10) <= x <= (bx2 - 10)):
                                is_binder = False
                        elif (x - cx) ** 2 + (y - 140) ** 2 <= 81:
                            is_binder = False
                        break
            raw.extend((217, 119, 6, 255) if is_binder else (255, 251, 235, 255))
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")

def check_pin(req_pin):
    expected = str(APP_PIN or "").strip()
    return (not expected) or (str(req_pin or "").strip() == expected)

def _parse_ops_todos(txt, hk_now):
    ts_full = hk_now.strftime("%Y-%m-%d %H:%M")
    wk_zh = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    cal_map = []
    for i in range(8):
        d = hk_now + timedelta(days=i)
        tag = "今日" if i == 0 else ("明日" if i == 1 else ("後日" if i == 2 else ""))
        cal_map.append(f"{tag} {d.strftime('%Y-%m-%d')} = {d.day:02d}號 {wk_zh[d.weekday()]}".strip())
    sys_p = (
        '你係隨手待辦記錄員。嚴格遵守：\n'
        '1. 只忠實記錄用戶明確寫出的事項，嚴禁自行腦補、延伸或拆分成未提及的步驟。\n'
        '2. 是否有日期時間判斷（極重要！）：\n'
        '   - 若用戶**有提及**日期、星期或時間（如「今日、聽日、今晚、星期三、5號、下晝」），必須對照「未來7日精準日曆」換算，task 統一為兩位數日期「XX號 星期幾 事項」，due 填「YYYY-MM-DD HH:MM」。\n'
        '   - 若用戶**完全沒有提及**任何日期、星期或時間（例如只打「掉單」、「訂貨」、「洗冷氣」），代表無限期事項：**due 必須留空字串 ""，task 必須原汁原味保留用戶文字（絕不強加日期或星期！）**。\n'
        '輸出純 JSON：{"todos":[{"due":"YYYY-MM-DD HH:MM 或空字串","task":"事項內容"}]}。'
    )
    items = []
    try:
        user_p = f"目前香港時間：{ts_full}\n未來7日精準日曆：\n" + "\n".join(cal_map) + f"\n用戶輸入：{txt}"
        res = call_ai(user_p, sys_p, None, as_json=True)
        items = res.get("todos") or []
    except Exception:
        items = []

    if not items:
        has_time = bool(re.search(r"(\d{1,2}號|星期[一二三四五六日天]|今日|明日|聽日|後日|今晚|聽晚|朝早|中午|下午|下晝|傍晚)", txt))
        if has_time:
            today_prefix = f"{hk_now.day:02d}號 {wk_zh[hk_now.weekday()]}"
            fb_task = txt if re.match(r"^\d{1,2}號", txt) else f"{today_prefix} {txt}"
            items = [{"due": f"{hk_now.strftime('%Y-%m-%d')} 23:59", "task": fb_task}]
        else:
            items = [{"due": "", "task": txt}]
    return items

def _get_ops_todos_filtered():
    return [t for t in get_sorted_todos() if t.get("status") != "deleted"]

@app.route("/icon.png")
def ops_icon():
    from flask import Response
    return Response(build_ops_png(), mimetype="image/png")

@app.route("/manifest.json")
def ops_manifest():
    return jsonify({
        "name": "Ops", "short_name": "Ops", "start_url": "/app", "display": "standalone",
        "background_color": "#ffffff", "theme_color": "#ffffff"
    })

@app.route("/")
@app.route("/app")
def index():
    return render_template_string(HTML_CF)

@app.route("/api/cf_dash")
def api_cf_dash():
    if not check_pin(request.args.get("pin")): return jsonify({"error": "Unauthorized"}), 401
    return jsonify({"ok": True})

@app.route("/api/cf_todos")
def api_cf_todos():
    if not check_pin(request.args.get("pin")): return jsonify({"error": "Unauthorized"}), 401
    return jsonify({"todos": _get_ops_todos_filtered()})

@app.route("/api/cf_todo_add", methods=["POST"])
def api_cf_todo_add():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")): return jsonify({"error": "Unauthorized"}), 401
    txt = str(data.get("text", "")).strip()
    if not txt: return jsonify({"error": "請輸入待辦事項"}), 400
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_full = hk_now.strftime("%Y-%m-%d %H:%M")
    try:
        items = _parse_ops_todos(txt, hk_now)
        rows = [[it.get("due", ""), it.get("task", txt), "todo", ts_full] for it in items if it.get("task")]
        if not write_rows("TO-DO", rows):
            return jsonify({"error": "寫入 TO-DO 分頁失敗，請確認試算表已有 TO-DO 分頁"}), 500
        return jsonify({"todos": _get_ops_todos_filtered()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/cf_todo_edit", methods=["POST"])
def api_cf_todo_edit():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")): return jsonify({"error": "Unauthorized"}), 401
    new_txt = str(data.get("new_text", "")).strip()
    if not new_txt: return jsonify({"error": "內容不可為空"}), 400
    old_due = str(data.get("old_due", "")).strip()
    old_task = str(data.get("old_task", "")).strip()
    status = "done" if str(data.get("status", "")).strip() == "done" else "todo"
    created = str(data.get("created", "")).strip()
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_full = hk_now.strftime("%Y-%m-%d %H:%M")
    try:
        rows = []
        if old_task:
            rows.append([old_due, old_task, "deleted", created])
        items = _parse_ops_todos(new_txt, hk_now)
        for it in items:
            if it.get("task"):
                rows.append([it.get("due", ""), it.get("task"), status, created or ts_full])
        write_rows("TO-DO", rows)
        return jsonify({"todos": _get_ops_todos_filtered()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/cf_todo_toggle", methods=["POST"])
def api_cf_todo_toggle():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")): return jsonify({"error": "Unauthorized"}), 401
    new_status = "done" if str(data.get("status", "")).strip() == "done" else "todo"
    due_s = str(data.get("due", "")).strip()
    task_s = str(data.get("task", "")).strip()
    created_s = str(data.get("created", "")).strip()
    if task_s:
        write_rows("TO-DO", [[due_s, task_s, new_status, created_s]])
    return jsonify({"ok": True})

@app.route("/api/cf_chat", methods=["POST"])
def api_cf_chat():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")): return jsonify({"error": "Unauthorized"}), 401
    try:
        rep = process_message("cf_admin", data.get("text", ""), data.get("imgs", []), data.get("mode", "chat"))
        return jsonify({"reply": rep})
    except Exception as e:
        return jsonify({"reply": f"⚠️ 系統錯誤：{str(e)}"})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
# === [PART 6/6] END ===










