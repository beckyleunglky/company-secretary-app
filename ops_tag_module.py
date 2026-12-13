# === [OPS_TAG 1/4] START ===
# 功能：OPS 獨立快捷工具模組（第1段：Google Sheets TAGS 5欄純append雲端讀寫與分類支援）
import time
from datetime import datetime
import pytz
from flask import Blueprint, request, jsonify

ops_tag_bp = Blueprint("ops_tag_bp", __name__)

def get_ops_tags():
    from app import fetch_sheet, col
    _, rows = fetch_sheet("TAGS")
    latest = {}
    for r in (rows or list()):
        if not isinstance(r, list) or len(r) < 2:
            continue
        tid = str(col(r, 0)).strip()
        name = str(col(r, 1)).strip()
        tpl = str(col(r, 2)).strip()
        cat = str(col(r, 4)).strip() or "一般"
        if not tid or tid.startswith("TagID"):
            continue
        if name == "__DELETED__":
            latest.pop(tid, None)
        elif name:
            latest[tid] = {"id": tid, "name": name, "template": tpl, "category": cat}
    return list(latest.values())

def save_ops_tag(tid, name, tpl, cat="一般"):
    from app import write_rows
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M")
    use_id = tid or f"tag_{int(time.time() * 1000)}"
    cat_clean = str(cat or "一般").strip() or "一般"
    if not write_rows("TAGS", [[use_id, name, tpl, hk_now, cat_clean]]):
        raise RuntimeError("寫入 TAGS 分頁失敗，請確認試算表已有 TAGS 分頁")
    return get_ops_tags()

def delete_ops_tag(tid):
    from app import write_rows
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M")
    if not write_rows("TAGS", [[tid, "__DELETED__", "", hk_now, ""]]):
        raise RuntimeError("刪除失敗，請檢查試算表連線")
    return get_ops_tags()
# === [OPS_TAG 1/4] END ===


# === [OPS_TAG 2/4] START ===
# 功能：OPS 獨立快捷工具模組（第2段：/api/cf_tags 讀取、新增修改與刪除路由）
@ops_tag_bp.route("/api/cf_tags")
def api_cf_tags():
    from app import check_pin
    if not check_pin(request.args.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        return jsonify({"tags": get_ops_tags()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@ops_tag_bp.route("/api/cf_tag_save", methods=["POST"])
def api_cf_tag_save():
    from app import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    tid = str(data.get("id", "")).strip()
    name = str(data.get("name", "")).strip()
    tpl = str(data.get("template", "")).strip()
    cat = str(data.get("category", "一般")).strip() or "一般"
    if not name or not tpl:
        return jsonify({"error": "請填寫捷徑名稱及內容"}), 400
    try:
        return jsonify({"tags": save_ops_tag(tid, name, tpl, cat)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@ops_tag_bp.route("/api/cf_tag_delete", methods=["POST"])
def api_cf_tag_delete():
    from app import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    tid = str(data.get("id", "")).strip()
    if not tid:
        return jsonify({"error": "缺少捷徑 ID"}), 400
    try:
        return jsonify({"tags": delete_ops_tag(tid)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
# === [OPS_TAG 2/4] END ===


# === [OPS_TAG 3/4] START ===
# 功能：OPS 獨立快捷工具模組（第3段：前端 OPS_TAG_JS 雲端同步、Stat與常用融入分類列及光標填入）
OPS_TAG_JS = r"""
let opsCustomTags = new Array();
let opsTagManageMode = false;
let opsSelectedCat = "全部";
const OPS_STAT_TOOLS = [
  {name: "📊 本月統計", cmd: "本月統計"},
  {name: "📅 日程", cmd: "日程"},
  {name: "📦 庫存", cmd: "庫存"}
];
const OPS_BUILTIN_TPLS = [
  {name: "🔧 維修", tpl: "維修部門： | 項目： | 位置： | 費用： | 維修人："},
  {name: "🛒 採購", tpl: "採購部門： | 項目： | 數量： | 單價： | 總金額： | 入庫："}
];
try { opsCustomTags = JSON.parse(localStorage.getItem("cf_custom_tags") || "[]"); } catch(e) { opsCustomTags = new Array(); }

async function loadOpsCloudTags(){
  try {
    let r = await fetch("/api/cf_tags?pin=" + encodeURIComponent(pin || ""), {cache: "no-store"});
    if(!r.ok) return;
    let d = await r.json();
    if(Array.isArray(d.tags)){
      opsCustomTags = d.tags;
      try { localStorage.setItem("cf_custom_tags", JSON.stringify(opsCustomTags)); } catch(e) {}
      let m = document.getElementById("opsToolsModal");
      if(m && m.style.display === "flex") renderOpsToolsGrid();
    }
  } catch(e) {}
}

function closeOpsTools(){
  let m = document.getElementById("opsToolsModal");
  if(m) m.style.display = "none";
}

function applyOpsTplText(tpl){
  closeOpsTools();
  switchTab("record");
  let inp = document.getElementById("txt");
  if(!inp) return;
  inp.value = tpl;
  inp.focus();
  let pos = tpl.indexOf("：");
  if(pos === -1) pos = tpl.indexOf(":");
  if(pos !== -1) inp.setSelectionRange(pos + 1, pos + 1);
}

function renderOpsCatBar(){
  let bar = document.getElementById("opsToolsCatBar");
  if(!bar) return;
  let cats = ["全部", "📊 Stat", "📋 常用"];
  opsCustomTags.forEach(t => { let c = (t.category || "一般").trim(); if(c && !cats.includes(c)) cats.push(c); });
  if(!cats.includes(opsSelectedCat)) opsSelectedCat = "全部";
  bar.innerHTML = "";
  cats.forEach(c => {
    let b = document.createElement("button");
    b.className = "chip" + (opsSelectedCat === c ? " ok" : "");
    b.style.cssText = "padding:4px 10px;font-size:12px;flex:0 0 auto;height:28px";
    b.innerText = c;
    b.onclick = () => { opsSelectedCat = c; renderOpsToolsGrid(); };
    bar.appendChild(b);
  });
}
"""
# === [OPS_TAG 3/4] END ===


# === [OPS_TAG 4/4] START ===
# 功能：OPS 獨立快捷工具模組（第4段：前端 OPS_TAG_JS Tools網格視窗與精簡捷徑管理）
OPS_TAG_JS += r"""
async function addOrEditOpsTag(existing){
  let name = prompt("1/3 捷徑名稱：", existing ? existing.name : "");
  if(name === null || !name.trim()) return;
  let defCat = existing ? (existing.category || "一般") : (!["全部", "📊 Stat", "📋 常用"].includes(opsSelectedCat) ? opsSelectedCat : "一般");
  let cat = prompt("2/3 捷徑分類：", defCat);
  if(cat === null) return;
  let tpl = prompt("3/3 捷徑內容：", existing ? existing.template : "");
  if(tpl === null || !tpl.trim()) return;
  try {
    let r = await fetch("/api/cf_tag_save", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: existing ? existing.id : "", name: name.trim(), category: cat.trim() || "一般", template: tpl.trim()})
    });
    let d = await r.json();
    if(!r.ok || d.error) throw new Error(d.error || "儲存失敗");
    opsCustomTags = d.tags || new Array();
    try { localStorage.setItem("cf_custom_tags", JSON.stringify(opsCustomTags)); } catch(e) {}
    renderOpsToolsGrid();
  } catch(e) { alert("❌ " + e.message); }
}

async function deleteOpsTagItem(tg){
  let ok = true;
  try { ok = confirm("⚠️ 確定要刪除捷徑「" + tg.name + "」嗎？"); } catch(e) { ok = true; }
  if(!ok) return;
  try {
    let r = await fetch("/api/cf_tag_delete", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: tg.id})
    });
    let d = await r.json();
    if(!r.ok || d.error) throw new Error(d.error || "刪除失敗");
    opsCustomTags = d.tags || new Array();
    try { localStorage.setItem("cf_custom_tags", JSON.stringify(opsCustomTags)); } catch(e) {}
    renderOpsToolsGrid();
  } catch(e) { alert("❌ " + e.message); }
}

function renderOpsToolsGrid(){
  renderOpsCatBar();
  let list = document.getElementById("opsToolsList");
  let kwInp = document.getElementById("opsToolsSearch");
  if(!list) return;
  let kw = kwInp ? kwInp.value.trim().toLowerCase() : "";
  list.innerHTML = "";
  let grid = document.createElement("div");
  grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:8px;margin-top:4px";

  if(opsTagManageMode){
    let addBtn = document.createElement("button");
    addBtn.className = "chip ok";
    addBtn.style.cssText = "width:100%;height:38px;font-weight:bold";
    addBtn.innerText = "➕ 新增捷徑";
    addBtn.onclick = () => addOrEditOpsTag(null);
    grid.appendChild(addBtn);
  }

  let hasAny = false;
  if(!opsTagManageMode && (opsSelectedCat === "全部" || opsSelectedCat === "📊 Stat")){
    OPS_STAT_TOOLS.forEach(st => {
      if(kw && !st.name.toLowerCase().includes(kw) && !st.cmd.toLowerCase().includes(kw)) return;
      hasAny = true;
      let btn = document.createElement("button");
      btn.className = "chip";
      btn.style.cssText = "width:100%;height:38px";
      btn.innerText = st.name;
      btn.onclick = () => { closeOpsTools(); quick(st.cmd); };
      grid.appendChild(btn);
    });
  }

  if(!opsTagManageMode && (opsSelectedCat === "全部" || opsSelectedCat === "📋 常用")){
    OPS_BUILTIN_TPLS.forEach(bt => {
      if(kw && !bt.name.toLowerCase().includes(kw) && !bt.tpl.toLowerCase().includes(kw)) return;
      hasAny = true;
      let btn = document.createElement("button");
      btn.className = "chip";
      btn.style.cssText = "width:100%;height:38px";
      btn.innerText = bt.name;
      btn.onclick = () => applyOpsTplText(bt.tpl);
      grid.appendChild(btn);
    });
  }

  if(!["📊 Stat", "📋 常用"].includes(opsSelectedCat)){
    let filtered = opsCustomTags.filter(t => {
      let catOk = opsSelectedCat === "全部" || (t.category || "一般") === opsSelectedCat;
      let kwOk = !kw || t.name.toLowerCase().includes(kw) || t.template.toLowerCase().includes(kw) || (t.category || "").toLowerCase().includes(kw);
      return catOk && kwOk;
    });
    filtered.forEach(tg => {
      hasAny = true;
      if(!opsTagManageMode){
        let btn = document.createElement("button");
        btn.className = "chip";
        btn.style.cssText = "width:100%;height:38px";
        btn.title = "[" + (tg.category || "一般") + "] " + tg.name + " → " + tg.template;
        btn.innerText = tg.name;
        btn.onclick = () => applyOpsTplText(tg.template);
        grid.appendChild(btn);
      } else {
        let card = document.createElement("div");
        card.style.cssText = "display:flex;flex-direction:column;gap:4px;padding:6px;border:1px solid #475569;border-radius:10px";
        let nm = document.createElement("div");
        nm.style.cssText = "font-size:13px;font-weight:bold;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:center";
        nm.innerText = tg.name;
        let sub = document.createElement("div");
        sub.style.cssText = "font-size:11px;color:#94a3b8;text-align:center";
        sub.innerText = tg.category || "一般";
        let act = document.createElement("div");
        act.style.cssText = "display:flex;gap:4px";
        let eb = document.createElement("button");
        eb.className = "td-edit"; eb.style.flex = "1"; eb.innerText = "✏️";
        eb.onclick = () => addOrEditOpsTag(tg);
        let db = document.createElement("button");
        db.className = "td-edit"; db.style.cssText = "flex:1;color:#fca5a5;border-color:#991b1b"; db.innerText = "🗑️";
        db.onclick = () => deleteOpsTagItem(tg);
        act.appendChild(eb); act.appendChild(db);
        card.appendChild(nm); card.appendChild(sub); card.appendChild(act);
        grid.appendChild(card);
      }
    });
  }

  if(!hasAny && !opsTagManageMode){
    let empty = document.createElement("div");
    empty.style.cssText = "text-align:center;color:#94a3b8;font-size:13px;padding:18px 0";
    empty.innerText = kw ? "找不到符合的捷徑" : "此分類暫無捷徑，按右上角「⚙️ 管理」新增";
    list.appendChild(empty);
  } else {
    list.appendChild(grid);
  }
}

function openOpsTools(){
  let m = document.getElementById("opsToolsModal");
  if(!m) return;
  opsTagManageMode = false;
  let mBtn = document.getElementById("opsTagModeBtn");
  if(mBtn) mBtn.innerText = "⚙️ 管理";
  let kwInp = document.getElementById("opsToolsSearch");
  if(kwInp) kwInp.value = "";
  renderOpsToolsGrid();
  m.style.display = "flex";
}

function toggleOpsTagManage(){
  opsTagManageMode = !opsTagManageMode;
  let mBtn = document.getElementById("opsTagModeBtn");
  if(mBtn) mBtn.innerText = opsTagManageMode ? "✅ 完成" : "⚙️ 管理";
  renderOpsToolsGrid();
}
"""
# === [OPS_TAG 4/4] END ===
