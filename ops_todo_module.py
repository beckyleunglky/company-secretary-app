# === [OPS_TODO 1/5] START ===
# 功能：OPS 獨立 To-Do 模組（第1段：中英文星期/日期規則解析引擎與 ISO 時間標準化）
import re
import calendar
from datetime import datetime, timedelta
import pytz
from flask import Blueprint, request, jsonify

ops_todo_bp = Blueprint("ops_todo_bp", __name__)

_WK_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
_WK_MAP = {
    "一": 0, "mon": 0, "monday": 0,
    "二": 1, "tue": 1, "tues": 1, "tuesday": 1,
    "三": 2, "wed": 2, "wednesday": 2,
    "四": 3, "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "五": 4, "fri": 4, "friday": 4,
    "六": 5, "sat": 5, "saturday": 5,
    "日": 6, "天": 6, "sun": 6, "sunday": 6,
}

def _next_month_day(hk_now, day_num):
    y, m = hk_now.year, hk_now.month
    if day_num < hk_now.day:
        m += 1
        if m > 12:
            m, y = 1, y + 1
    max_d = calendar.monthrange(y, m)[1]
    return datetime(y, m, min(day_num, max_d), tzinfo=hk_now.tzinfo)

def _rule_parse_ops_todo(raw_txt, hk_now):
    s = str(raw_txt or "").strip()
    target_dt, body = None, s

    m_ymd = re.match(r"^(?:(\d{4})[-/])?(\d{1,2})[-/](\d{1,2})\s*(?:(?:星期|週|周)[一二三四五六日天]|mon|tue|wed|thu|fri|sat|sun)?\s*(.*)$", s, re.I)
    m_md = re.match(r"^(\d{1,2})月(\d{1,2})[日號]?\s*(?:(?:星期|週|周)[一二三四五六日天]|mon|tue|wed|thu|fri|sat|sun)?\s*(.*)$", s, re.I)
    m_day = re.match(r"^(\d{1,2})[日號]\s*(?:(?:星期|週|周)[一二三四五六日天]|mon|tue|wed|thu|fri|sat|sun)?\s*(.*)$", s, re.I)
    m_wk = re.match(r"^(下)?(?:星期|週|周)([一二三四五六日天])\s*(.*)$", s)
    m_ewk = re.match(r"^(next\s+)?(mon|monday|tue|tues|tuesday|wed|wednesday|thu|thur|thurs|thursday|fri|friday|sat|saturday|sun|sunday)\b\s*(.*)$", s, re.I)
    m_rel = re.match(r"^(今日|今天|今晚|聽日|明日|聽晚|後日|大後日)\s*(.*)$", s)
# === [OPS_TODO 1/5] END ===

# === [OPS_TODO 2/5] START ===
# 功能：OPS 獨立 To-Do 模組（第2段：相對日期/星期換算為標準 YYYY-MM-DD HH:MM 與統一前綴）
    if m_ymd:
        y = int(m_ymd.group(1)) if m_ymd.group(1) else hk_now.year
        mo, dy, body = int(m_ymd.group(2)), int(m_ymd.group(3)), m_ymd.group(4).strip()
        target_dt = datetime(y, mo, min(dy, calendar.monthrange(y, mo)[1]), tzinfo=hk_now.tzinfo)
    elif m_md:
        mo, dy, body = int(m_md.group(1)), int(m_md.group(2)), m_md.group(3).strip()
        y = hk_now.year + (1 if (mo, dy) < (hk_now.month, hk_now.day) else 0)
        target_dt = datetime(y, mo, min(dy, calendar.monthrange(y, mo)[1]), tzinfo=hk_now.tzinfo)
    elif m_day:
        dy, body = int(m_day.group(1)), m_day.group(2).strip()
        target_dt = _next_month_day(hk_now, dy)
    elif m_wk:
        is_next, w_idx, body = bool(m_wk.group(1)), _WK_MAP[m_wk.group(2)], m_wk.group(3).strip()
        diff = (w_idx - hk_now.weekday()) % 7 + (7 if is_next else 0)
        target_dt = hk_now + timedelta(days=diff)
    elif m_ewk:
        is_next, w_idx, body = bool(m_ewk.group(1)), _WK_MAP[m_ewk.group(2).lower()], m_ewk.group(3).strip()
        diff = (w_idx - hk_now.weekday()) % 7 + (7 if is_next else 0)
        target_dt = hk_now + timedelta(days=diff)
    elif m_rel:
        kw, body = m_rel.group(1), m_rel.group(2).strip()
        add_d = 1 if kw in ("聽日", "明日", "聽晚") else (2 if kw == "後日" else (3 if kw == "大後日" else 0))
        target_dt = hk_now + timedelta(days=add_d)

    if target_dt:
        due_str = target_dt.strftime("%Y-%m-%d 23:59")
        prefix = f"{target_dt.day:02d}號 {_WK_ZH[target_dt.weekday()]}"
        task_str = f"{prefix} {body}".strip() if body else prefix
        return [{"due": due_str, "task": task_str}]
    return None
# === [OPS_TODO 2/5] END ===



# === [OPS_TODO 3/5] START ===
# 功能：OPS 獨立 To-Do 模組（第3段：TO-DO 四層智慧排序讀取與 AI 備援解析）
def get_ops_todos(todo_rows=None):
    from app import fetch_sheet, col, norm_dt_str
    if todo_rows is None:
        _, todo_rows = fetch_sheet("TO-DO")
    hk_today = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d")
    latest_map = {}
    for idx, r in enumerate(todo_rows or list(), start=1):
        if not isinstance(r, list) or len(r) < 2:
            continue
        c0, task_txt = str(col(r, 0)).strip(), str(col(r, 1)).strip()
        if c0.startswith("執行時間") or task_txt.startswith("事項內容") or not task_txt:
            continue
        status = str(col(r, 2)).strip().lower() or "todo"
        dt_s = norm_dt_str(c0)
        created_s = str(col(r, 3)).strip()
        latest_map[f"{dt_s}|{task_txt}"] = {"row_index": idx, "due": dt_s, "task": task_txt, "status": status, "created": created_s}

    def _todo_sort_key(x):
        d = x["due"]
        if not d:
            return (1, "", x["row_index"])
        ymd = d[:10]
        if ymd == hk_today:
            return (0, d, x["row_index"])
        if ymd > hk_today:
            return (2, d, x["row_index"])
        return (3, d, x["row_index"])

    valid_items = [v for v in latest_map.values() if v["status"] != "deleted"]
    active = [v for v in valid_items if v["status"] != "done"]
    done_list = [v for v in valid_items if v["status"] == "done"]
    active.sort(key=_todo_sort_key)
    return (active + done_list[-6:])[:30]

def parse_ops_todos(txt, hk_now):
    rule_hit = _rule_parse_ops_todo(txt, hk_now)
    if rule_hit:
        return rule_hit
    from app import call_ai
    cal_map = [f"{(hk_now+timedelta(days=i)).strftime('%Y-%m-%d')} = {(hk_now+timedelta(days=i)).day:02d}號 {_WK_ZH[(hk_now+timedelta(days=i)).weekday()]}" for i in range(14)]
    sys_p = '你係隨手待辦記錄員。若用戶文字含日期/星期，對照日曆換算並輸出 {"todos":[{"due":"YYYY-MM-DD HH:MM","task":"XX號 星期幾 事項"}]}；若完全無提及日期星期，due 填 ""，task 原樣保留。只輸出純 JSON。'
    try:
        res = call_ai(f"目前香港時間：{hk_now.strftime('%Y-%m-%d %H:%M')}\n日曆：\n" + "\n".join(cal_map) + f"\n輸入：{txt}", sys_p, None, as_json=True)
        items = res.get("todos") or list()
        if items:
            return items
    except Exception:
        pass
    return [{"due": "", "task": txt}]
# === [OPS_TODO 3/5] END ===


# === [OPS_TODO 4/5] START ===
# 功能：OPS 獨立 To-Do 模組（第4段：/api/cf_todos、新增、修改與勾選路由）
@ops_todo_bp.route("/api/cf_todos")
def api_cf_todos():
    from app import check_pin
    if not check_pin(request.args.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    return jsonify({"todos": get_ops_todos()})

@ops_todo_bp.route("/api/cf_todo_add", methods=["POST"])
def api_cf_todo_add():
    from app import check_pin, write_rows
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    txt = str(data.get("text", "")).strip()
    if not txt:
        return jsonify({"error": "請輸入待辦事項"}), 400
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_full = hk_now.strftime("%Y-%m-%d %H:%M")
    try:
        items = parse_ops_todos(txt, hk_now)
        rows = [[it.get("due", ""), it.get("task", txt), "todo", ts_full] for it in items if it.get("task")]
        if not write_rows("TO-DO", rows):
            return jsonify({"error": "寫入 TO-DO 分頁失敗，請確認試算表已有 TO-DO 分頁"}), 500
        return jsonify({"todos": get_ops_todos()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@ops_todo_bp.route("/api/cf_todo_edit", methods=["POST"])
def api_cf_todo_edit():
    from app import check_pin, write_rows
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    new_txt = str(data.get("new_text", "")).strip()
    if not new_txt:
        return jsonify({"error": "內容不可為空"}), 400
    old_due, old_task = str(data.get("old_due", "")).strip(), str(data.get("old_task", "")).strip()
    status = "done" if str(data.get("status", "")).strip() == "done" else "todo"
    created = str(data.get("created", "")).strip()
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_full = hk_now.strftime("%Y-%m-%d %H:%M")
    try:
        rows = [[old_due, old_task, "deleted", created]] if old_task else list()
        for it in parse_ops_todos(new_txt, hk_now):
            if it.get("task"):
                rows.append([it.get("due", ""), it.get("task"), status, created or ts_full])
        write_rows("TO-DO", rows)
        return jsonify({"todos": get_ops_todos()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@ops_todo_bp.route("/api/cf_todo_toggle", methods=["POST"])
def api_cf_todo_toggle():
    from app import check_pin, write_rows
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    new_status = "done" if str(data.get("status", "")).strip() == "done" else "todo"
    due_s, task_s, created_s = str(data.get("due", "")).strip(), str(data.get("task", "")).strip(), str(data.get("created", "")).strip()
    if task_s:
        write_rows("TO-DO", [[due_s, task_s, new_status, created_s]])
    return jsonify({"ok": True})
# === [OPS_TODO 4/5] END ===


# === [OPS_TODO 5/5] START ===
# 功能：OPS 獨立 To-Do 模組（第5段：前端四層排序、標題顯示星期、隱形空白對齊與拖曳調序）
OPS_TODO_JS = """
function updateOpsTodoHeader(){
  let hd = document.getElementById("todoHdTitle");
  if(!hd) return;
  let now = new Date();
  let wks = ["星期日","星期一","星期二","星期三","星期四","星期五","星期六"];
  let ymd = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0") + "-" + String(now.getDate()).padStart(2, "0");
  hd.textContent = "📌 To-Do " + ymd + " " + wks[now.getDay()];
}
function splitTodoDisplay(raw){
  let s = String(raw || "").trim().replace(/^(\\d)號/, "0$1號");
  let m = s.match(/^(\\d{2}號\\s*星期[一二三四五六日天])\\s*(.*)$/);
  if(m) return {prefix: m[1].replace(/\\s+/g, " "), title: m[2] || ""};
  return {prefix: "", title: s};
}
function _tdKey(it){ return (it.due || "") + "|" + (it.task || ""); }
function _tdGroup(it, tdYmd){
  if(it.status === "done") return 4;
  if(!it.due) return 1;
  let ymd = String(it.due).slice(0, 10);
  if(ymd === tdYmd) return 0;
  return ymd > tdYmd ? 2 : 3;
}
function applySavedTodoOrder(list, tdYmd){
  let ord = new Array();
  try { ord = JSON.parse(localStorage.getItem("cf_todo_order") || "[]"); } catch(e) { ord = new Array(); }
  return list.slice().sort((a, b) => {
    let ga = _tdGroup(a, tdYmd), gb = _tdGroup(b, tdYmd);
    if(ga !== gb) return ga - gb;
    if((ga === 2 || ga === 3) && a.due !== b.due) return String(a.due).localeCompare(String(b.due));
    let ia = Array.isArray(ord) ? ord.indexOf(_tdKey(a)) : -1;
    let ib = Array.isArray(ord) ? ord.indexOf(_tdKey(b)) : -1;
    if(ia === -1 && ib === -1) return 0;
    if(ia === -1) return 1;
    if(ib === -1) return -1;
    return ia - ib;
  });
}
function saveTodoDomOrder(){
  let keys = Array.from(document.querySelectorAll("#todoList .td-item")).map(el => el.dataset.key).filter(Boolean);
  try { localStorage.setItem("cf_todo_order", JSON.stringify(keys)); } catch(e) {}
}
function bindTodoDrag(box, row, handle){
  let dragging = false, startY = 0;
  function onMove(clientY){
    if(!dragging) return;
    row.style.transform = "translateY(" + (clientY - startY) + "px)";
    let siblings = Array.from(box.querySelectorAll(".td-item:not(.td-dragging)"));
    for(let sib of siblings){
      let rect = sib.getBoundingClientRect();
      if(clientY < rect.top + rect.height / 2){ box.insertBefore(row, sib); startY = clientY; row.style.transform = "translateY(0)"; return; }
    }
    box.appendChild(row); startY = clientY; row.style.transform = "translateY(0)";
  }
  function onEnd(){
    if(!dragging) return;
    dragging = false; row.classList.remove("td-dragging"); row.style.transform = ""; row.style.zIndex = "";
    saveTodoDomOrder();
  }
  handle.addEventListener("touchstart", e => { e.stopPropagation(); dragging = true; startY = e.touches[0].clientY; row.classList.add("td-dragging"); row.style.zIndex = "20"; }, {passive: true});
  handle.addEventListener("touchmove", e => { if(dragging){ e.preventDefault(); onMove(e.touches[0].clientY); } }, {passive: false});
  handle.addEventListener("touchend", onEnd);
  handle.addEventListener("mousedown", e => {
    e.stopPropagation(); e.preventDefault(); dragging = true; startY = e.clientY; row.classList.add("td-dragging"); row.style.zIndex = "20";
    let mm = ev => onMove(ev.clientY);
    let mu = () => { window.removeEventListener("mousemove", mm); window.removeEventListener("mouseup", mu); onEnd(); };
    window.addEventListener("mousemove", mm); window.addEventListener("mouseup", mu);
  });
}
function renderTodoItems(list){
  updateOpsTodoHeader();
  let box = document.getElementById("todoList");
  if(!list.length){ box.innerHTML = "<div style='text-align:center;padding:20px;color:#94a3b8'>目前沒有待辦事項</div>"; return; }
  let tdPref = getTodayPrefix(), tdYmd = getTodayYMD();
  list = applySavedTodoOrder(list, tdYmd);
  box.innerHTML = "";
  list.forEach(it => {
    let isDone = it.status === "done";
    let parts = splitTodoDisplay(it.task);
    let isToday = (parts.prefix && parts.prefix.startsWith(tdPref)) || (it.due && String(it.due || "").startsWith(tdYmd));
    let row = document.createElement("div");
    row.className = "td-item" + (isToday && !isDone ? " today" : "") + (isDone ? " done" : "");
    row.dataset.key = _tdKey(it);
    row.innerHTML = "<span class='td-drag' title='按住上下拖曳排序' style='cursor:grab;opacity:.55;padding:2px 4px;font-size:16px;user-select:none;touch-action:none'>⠿</span><div class='td-chk'>" + (isDone ? "✅" : "⬜") + "</div><div class='td-prefix'></div><div class='td-title'></div><button class='td-edit' title='修改'>✏️</button>";
    let prefEl = row.querySelector(".td-prefix");
    if(parts.prefix){ prefEl.innerText = parts.prefix; } else { prefEl.innerText = "　　 　　　"; prefEl.style.visibility = "hidden"; }
    row.querySelector(".td-title").innerText = parts.title;
    let dragEl = row.querySelector(".td-drag");
    dragEl.onclick = e => e.stopPropagation();
    bindTodoDrag(box, row, dragEl);
    let editBtn = row.querySelector(".td-edit");
    editBtn.onclick = async (e) => {
      e.stopPropagation();
      let newTxt = prompt("修改待辦內容（如輸入新日期/星期會自動更新排序）：", it.task);
      if(newTxt === null) return;
      newTxt = newTxt.trim();
      if(!newTxt || newTxt === it.task) return;
      editBtn.innerText = "⏳";
      try {
        let r = await fetch("/api/cf_todo_edit", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({pin: pin, old_due: it.due, old_task: it.task, new_text: newTxt, status: isDone ? "done" : "todo", created: it.created})
        });
        let d = await r.json();
        if(!r.ok || d.error) throw new Error(d.error || "修改失敗");
        renderTodoItems(d.todos || new Array());
      } catch(err) { editBtn.innerText = "✏️"; alert("⚠️ " + err.message); }
    };
    row.onclick = async () => {
      isDone = !isDone;
      row.classList.toggle("done", isDone);
      row.classList.toggle("today", isToday && !isDone);
      row.querySelector(".td-chk").innerText = isDone ? "✅" : "⬜";
      await fetch("/api/cf_todo_toggle", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({pin: pin, due: it.due, task: it.task, status: isDone ? "done" : "todo", created: it.created})
      });
    };
    box.appendChild(row);
  });
}
async function openTodoModal(){
  updateOpsTodoHeader();
  let box = document.getElementById("todoList");
  box.innerHTML = "⏳ 載入中...";
  try {
    let r = await fetch("/api/cf_todos?pin=" + encodeURIComponent(pin || ""));
    let d = await r.json();
    renderTodoItems(d.todos || new Array());
  } catch(e) { box.innerHTML = "⚠️ 載入失敗：" + e.message; }
}
async function addTodoInModal(){
  let inp = document.getElementById("tdInp"), btn = document.getElementById("tdAddBtn"), val = inp.value.trim();
  if(!val || btn.disabled) return;
  btn.disabled = true; let sec = 0; btn.innerText = "⏳ 0s";
  let iv = setInterval(() => { sec++; btn.innerText = "⏳ " + sec + "s"; }, 1000);
  try {
    let r = await fetch("/api/cf_todo_add", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, text: val})
    });
    let d = await r.json();
    clearInterval(iv); btn.disabled = false; btn.innerText = "➕ 新增";
    if(!r.ok || d.error) throw new Error(d.error || "新增失敗");
    inp.value = "";
    renderTodoItems(d.todos || new Array());
  } catch(e) { clearInterval(iv); btn.disabled = false; btn.innerText = "➕ 新增"; alert("⚠️ " + e.message); }
}
"""
# === [OPS_TODO 5/5] END ===

