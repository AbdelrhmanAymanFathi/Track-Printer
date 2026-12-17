#!/usr/bin/env python3
"""Printer job log tracker (HP M680). Standard library only."""
import csv, getpass, hashlib, html, http.cookiejar, io, os, re, shutil, sqlite3, ssl, subprocess, tempfile, threading, time, urllib.request
from collections import Counter
from datetime import datetime
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlparse

# رابط صفحة Color Usage Job Log يمرر من متغير البيئة LOG_URL.
LOG_URL = os.environ.get("LOG_URL", "")
EVERY = int(os.environ.get("EVERY", "10"))
PORT = int(os.environ.get("PORT", "8080"))
BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "jobs.db")
CERT = os.path.join(BASE, "printer.pem")
FILES = os.environ.get("FILES_DIR") or os.path.join(BASE, "files")
DATE = "%m/%d/%Y %I:%M:%S %p"
status = "لسه مفيش سحب تلقائي"
PASSWORD = os.environ.get("PRINTER_PASSWORD", "")

class Rows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], None, None
    def handle_starttag(self, tag, attrs):
        if tag == "tr": self.row = []
        elif tag == "td" and self.row is not None: self.cell, self.full = [], ""
        if self.cell is not None:
            self.full = max(self.full, dict(attrs).get("title") or "", key=len)
    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            text = " ".join("".join(self.cell).split())
            short = text.rstrip(". \u2026")
            if short != text and self.full.startswith(short): text = self.full
            self.row.append(text); self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row); self.row = None
    def handle_data(self, data):
        if self.cell is not None: self.cell.append(data)

def parse(text):
    p = Rows(); p.feed(text); out = []
    for r in p.rows:
        if len(r) < 7: continue
        try:
            when = datetime.strptime(r[0], DATE).isoformat(" ")
            out.append((when, r[1], r[2], r[3], int(r[4]), int(r[5]), int(r[6])))
        except ValueError:
            continue
    return out

LABELS = ["شغل", "شخصي", "محتاج مراجعة"]
DEFAULT_WORDS = {
    "work.txt": "كشف\nحضور\nانصراف\nفاتورة\nعقد\nمرتبات\nعرض سعر\nتقرير\nخطاب\ndelton\ninvoice\nquotation\nreport\ncontract\n",
    "personal.txt": "cv\nسيرة ذاتية\nرواية\nلعبة\nتذكرة\nwhatsapp\nfacebook\ngame\nticket\nnetflix\n",
}

def words(name):
    path = os.path.join(BASE, name)
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(DEFAULT_WORDS[name])
    with open(path, encoding="utf-8-sig") as f:
        return [w.strip().lower() for w in f if w.strip()]

def classify(doc, work, personal):
    name = doc.lower().replace("_", " ")
    def has(w):   # الكلمة الإنجليزي لازم تكون لوحدها، عشان cv متطابقش جوه كلمة تانية
        if w.isascii():
            return re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", name) is not None
        return w in name
    w, p = any(map(has, work)), any(map(has, personal))
    if w == p:
        return LABELS[2]
    return LABELS[0] if w else LABELS[1]

def db():
    c = sqlite3.connect(DB, timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, at TEXT, user TEXT,"
              " job TEXT, doc TEXT, mono INT, color INT, sheets INT)")
    c.execute("CREATE TABLE IF NOT EXISTS marks(id TEXT PRIMARY KEY, label TEXT)")
    return c

def save(rows):
    seen, new, c = Counter(), 0, db()
    with c:
        for r in rows:
            seen[r] += 1   # مهمتين متطابقتين في نفس الصفحة = مهمتين
            key = hashlib.sha256(repr((r, seen[r])).encode()).hexdigest()
            new += c.execute("INSERT OR IGNORE INTO jobs VALUES(?,?,?,?,?,?,?,?)", (key, *r)).rowcount
    c.close()
    return new

def context():
    # الطابعة شهادتها self-signed: بنحفظها أول مرة ونتأكد منها بعد كده
    u = urlparse(LOG_URL)
    if not os.path.exists(CERT):
        with open(CERT, "w") as f:
            f.write(ssl.get_server_certificate((u.hostname, u.port or 443)))
    ctx = ssl.create_default_context(cafile=CERT)
    ctx.check_hostname = False
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx

class Form(HTMLParser):
    """بيطلع فورم تسجيل الدخول (اللي فيها خانة باسورد) بكل خاناتها."""
    def __init__(self):
        super().__init__()
        self.forms, self.form, self.select = [], None, None
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.form = {"action": a.get("action") or "", "data": {}, "password": None, "selects": {}}
            self.forms.append(self.form)
        elif self.form is None:
            return
        elif tag == "select":
            self.select = a.get("name")
            self.form["selects"][self.select] = []
        elif tag == "option" and self.select:
            self.form["selects"][self.select].append((a.get("value", ""), "selected" in a))
        elif tag in ("input", "button") and a.get("name"):
            kind = (a.get("type") or "text").lower()
            if kind == "password":
                self.form["password"] = a["name"]
            elif kind in ("submit", "button", "image"):
                if "cancel" not in a["name"].lower():
                    self.form["data"].setdefault(a["name"], a.get("value") or "")
            elif kind not in ("checkbox", "radio", "reset") or "checked" in a:
                self.form["data"][a["name"]] = a.get("value") or ""
    def handle_endtag(self, tag):
        if tag == "select": self.select = None
        elif tag == "form": self.form = None

def login_form(text):
    p = Form(); p.feed(text)
    return next((f for f in p.forms if f["password"]), None)

def get(opener, url, data=None):
    body = urlencode(data).encode() if data else None
    with opener.open(url, body, timeout=30) as res:
        return res.geturl(), res.read().decode("utf-8", "replace")

def dump(text):
    with open(os.path.join(BASE, "last_page.html"), "w", encoding="utf-8") as f:
        f.write(re.sub(r'(?i)(name="CSRFToken"[^>]*value=")[^"]*', r"\1", text))

def fetch(opener):
    """يجيب صفحة السجل، ولو مفيهاش مهام يسجل دخول ويحاول تاني."""
    url, text = get(opener, LOG_URL)
    if parse(text):
        dump(text)
    if parse(text) or not PASSWORD:
        return parse(text)
    form = login_form(text)
    if not form:
        url, text = get(opener, urljoin(LOG_URL, "/hp/device/SignIn/Index"))
        form = login_form(text)
    if not form:
        raise RuntimeError("ملقتش فورم تسجيل الدخول")
    target = urljoin(url, form["action"] or url)
    if urlparse(target).netloc != urlparse(LOG_URL).netloc:
        raise RuntimeError("فورم الدخول بتبعت لعنوان غير الطابعة")
    data = dict(form["data"])
    for name, options in form["selects"].items():
        values = [v for v, _ in options]
        chosen = [v for v, sel in options if sel]
        admin = [v for v in values if "admin" in v.lower()]
        data[name] = (admin or chosen or values or [""])[0]
    data[form["password"]] = PASSWORD
    _, answer = get(opener, target, data)
    if login_form(answer):
        # محاولة واحدة بس، عشان الحساب ميتقفلش
        raise PermissionError("الطابعة رفضت الدخول، اتأكد من الباسورد وشغّل البرنامج تاني")
    text = get(opener, LOG_URL)[1]
    dump(text)
    return parse(text)

def poll():
    global status
    opener, last = None, ""
    while True:
        try:
            if opener is None:
                handlers = [urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())]
                if LOG_URL.startswith("https"):
                    handlers.append(urllib.request.HTTPSHandler(context=context()))
                opener = urllib.request.build_opener(*handlers)
            rows = fetch(opener)
            now = datetime.now().strftime("%H:%M:%S")
            status = (f"آخر سحب {now}: {save(rows)} مهمة جديدة" if rows else
                      f"{now}: الصفحة مفيهاش مهام ")
        except PermissionError as e:
            status = str(e)
            print(status)
            return
        except Exception as e:
            status, opener = f"فشل السحب: {e}", None
        line = status.split(": ", 1)[-1]
        if line != last and not line.startswith("0 "):
            print(status, flush=True)
        last = line
        time.sleep(EVERY)

def query(q):
    c = db(); like = f"%{q}%"
    rows = c.execute("SELECT at,user,job,doc,mono,color,sheets,label,jobs.id FROM jobs"
                     " LEFT JOIN marks ON marks.id=jobs.id"
                     " WHERE user LIKE ? OR doc LIKE ? OR at LIKE ? ORDER BY at DESC", (like,)*3).fetchall()
    c.close()
    work, personal = words("work.txt"), words("personal.txt")
    out = [(*r[:7], r[7] or classify(r[3], work, personal), r[8]) for r in rows]
    if q in LABELS:
        return [r for r in query("") if r[7] == q]
    return out

def mark(job_id, label):
    c = db()
    with c:
        c.execute("INSERT OR REPLACE INTO marks VALUES(?,?)", (job_id, label))
    c.close()

HEAD = ["الوقت", "المستخدم", "المهمة", "الملف", "أبيض", "ألوان", "ورق", "التصنيف"]

def table(head, rows):
    cells = lambda r, t: "".join(f"<{t}>{html.escape(str(v))}</{t}>" for v in r)
    return "<table><tr>" + cells(head, "th") + "</tr>" + "".join(f"<tr>{cells(r, 'td')}</tr>" for r in rows) + "</table>"

CSS = """
*{box-sizing:border-box}body{margin:0;font-family:'Segoe UI',Cairo,'Noto Sans Arabic',sans-serif;background:#eef2f7;color:#182139}
header{position:sticky;top:0;z-index:10;background:linear-gradient(120deg,#101934,#314986);color:#fff;padding:7px 20px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;border-bottom:2px solid #d5ad56;box-shadow:0 3px 12px #10193420}
.brand{display:flex;align-items:center;gap:10px}.brand img{width:144px;height:48px;object-fit:contain;background:#fff;border-radius:8px;padding:4px 8px}
.brand span{font-size:18px;font-weight:700}h2{font-size:16px;margin:0;padding:14px 16px}
main{max-width:1280px;margin:auto;padding:20px}
.pill{background:#ffffff18;border:1px solid #ffffff26;border-radius:20px;padding:7px 13px;font-size:13px}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#42df91;margin-left:8px;animation:p 1.5s infinite}
.off .dot{background:#ff6868;animation:none}@keyframes p{50%{opacity:.3}}
.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:16px}
input[type=search],input[type=text]{flex:1;min-width:200px;padding:10px 14px;border:1px solid #d3dae7;border-radius:10px;font:inherit;background:#fff}
.btn{border:1px solid #d3dae7;background:#fff;color:#182139;border-radius:10px;padding:9px 14px;font:inherit;font-size:14px;text-decoration:none;cursor:pointer;transition:.15s}
.btn:hover{transform:translateY(-1px);border-color:#9ba8c2;box-shadow:0 4px 12px #18213912}.btn.on{background:#314986;border-color:#314986;color:#fff}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:16px}
.card,.box{background:#fff;border-radius:14px;box-shadow:0 3px 14px #18213910;border:1px solid #edf0f5}
.card{padding:14px 16px}.card b{display:block;font-size:28px}.card span{color:#727b91;font-size:13px}
.box{margin-bottom:16px;overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:14px}
th{color:#69738a;font-weight:600;background:#f7f9fc;white-space:nowrap}th,td{padding:11px 16px;text-align:right;border-top:1px solid #edf0f5}
tbody tr{transition:.12s}tbody tr:hover{background:#f7f9ff}.user,.doc{unicode-bidi:plaintext;word-break:break-word}
select{border:0;border-radius:20px;padding:5px 12px;font:inherit;font-size:13px}
.l0{background:#dff3e5;color:#17693a}.l1{background:#fde3e3;color:#a32020}.l2{background:#fff0cc;color:#8a6100}
.actions{display:flex;gap:6px;flex-wrap:wrap}.action-view{background:#eef3ff;border-color:#cad6f7;color:#314986}.action-download{background:#eaf7ef;border-color:#c8e6d3;color:#17693a}
.modal-backdrop{position:fixed;inset:0;background:#10193499;display:none;align-items:center;justify-content:center;padding:20px;z-index:20}
.modal-backdrop.open{display:flex}.modal{width:min(520px,100%);background:#fff;border-radius:16px;padding:20px;box-shadow:0 20px 60px #10193455}
.modal h2{padding:0 0 14px}.upload-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}.upload-grid input{width:100%}.upload-grid .full{grid-column:1/-1}.modal-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:16px}
@media(max-width:700px){main{padding:12px}header{padding:6px 12px}.brand{gap:7px}.brand img{width:112px;height:40px;padding:3px 6px}.brand span{font-size:16px}.pill{padding:5px 9px}.bar input[type=search]{flex-basis:100%}.upload-grid{grid-template-columns:1fr}th,td{padding:9px 10px}}
"""

JS = """
const $=id=>document.getElementById(id);
const modal=$('upload-modal');
function openUpload(){modal.classList.add('open');$('capture-file').click();}
function closeUpload(){modal.classList.remove('open');}
async function refresh(){
  if(document.activeElement.tagName=='SELECT')return;
  try{
    const r=await fetch(location.href,{cache:'no-store'});
    const d=new DOMParser().parseFromString(await r.text(),'text/html');
    $('live').innerHTML=d.getElementById('live').innerHTML;
    $('state').textContent=d.getElementById('state').textContent;
    $('conn').className='pill';
  }catch(e){$('conn').className='pill off';$('state').textContent='البرنامج واقف'}
}
setInterval(refresh,3000);
async function setLabel(id,label){
  await fetch('/mark',{method:'POST',body:new URLSearchParams({id,label})});
  document.activeElement.blur();refresh();
}
$('f').onchange=async()=>{
  const r=await fetch('/import',{method:'POST',body:await $('f').files[0].text()});
  alert(await r.text());refresh();
};
$('capture-file').onchange=()=>{
  const file=$('capture-file').files[0];
  if(file)$('capture-doc').value=file.name;
};
async function uploadCapture(){
  const file=$('capture-file').files[0];
  if(!file)return alert('اختر ملفًا أولًا');
  const at=$('capture-at').value;
  const pc=$('capture-pc').value.trim();
  const user=$('capture-user').value.trim();
  const doc=$('capture-doc').value.trim();
  if(!pc||!user||!doc)return alert('أدخل الجهاز والمستخدم واسم الملف');
  const params=new URLSearchParams({at,pc,user,doc});
  const r=await fetch('/capture?'+params,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
  const text=await r.text();
  alert(text);
  if(r.ok){closeUpload();refresh();}
}
"""

def esc(v):
    return html.escape(str(v))

def jobs_table(rows):
    body, files = "", archive()
    for r in rows:
        found = match(r[1], r[3], files)
        user = resolved_user(r[1], found)
        opts = "".join(f"<option{' selected' if l == r[7] else ''}>{l}</option>" for l in LABELS)
        body += (f'<tr><td dir="ltr">{esc(r[0])}</td><td class="user">{esc(user)}</td>'
                 f'<td class="doc" title="{esc(r[2])}">{esc(r[3])}</td><td>{r[4]}</td><td>{r[5]}</td><td>{r[6]}</td>'
                 f'<td><select class="l{LABELS.index(r[7])}" onchange="setLabel(\'{r[8]}\',this.value)">{opts}</select></td><td>{links(found) or "-"}</td></tr>')
    heads = ["الوقت", "المستخدم", "الملف", "أبيض", "ألوان", "ورق", "التصنيف", "الملف المطبوع"]
    return ("<table><thead><tr>" + "".join(f"<th>{h}</th>" for h in heads) + "</tr></thead><tbody>"
            + (body or '<tr><td colspan="8">لا توجد مهام</td></tr>') + "</tbody></table>")

def files_table():
    body = "".join(f'<tr><td dir="ltr">{esc(f["at"])}</td><td>{esc(f["pc"])}</td><td class="user">{esc(f["user"])}</td>'
                   f'<td class="doc">{esc(f["doc"])}</td><td>{links([f])}</td></tr>' for f in archive()[:100])
    heads = "".join(f"<th>{h}</th>" for h in ["الوقت", "الجهاز", "المستخدم", "الملف", ""])
    return f"<table><thead><tr>{heads}</tr></thead><tbody>" + (body or '<tr><td colspan="5">لسه مفيش ملفات</td></tr>') + "</tbody></table>"

def page(q):
    rows = query(q); totals = {}
    files = archive()
    for r in rows:
        user = resolved_user(r[1], match(r[1], r[3], files))
        t = totals.setdefault(user, [0, 0, 0, 0, 0])
        for i, v in enumerate((1, r[4], r[5], r[6], r[7] == LABELS[1])):
            t[i] += v
    cards = [("مهام", len(rows)), ("أبيض وأسود", sum(r[4] for r in rows)), ("ألوان", sum(r[5] for r in rows)),
             ("شخصي", sum(r[7] == LABELS[1] for r in rows)), ("محتاج مراجعة", sum(r[7] == LABELS[2] for r in rows))]
    cards = "".join(f'<div class="card"><b>{v}</b><span>{n}</span></div>' for n, v in cards)
    users = "".join(f'<tr><td class="user">{esc(u)}</td>' + "".join(f"<td>{v}</td>" for v in t) + "</tr>"
                    for u, t in totals.items())
    heads = "".join(f"<th>{h}</th>" for h in ["المستخدم", "مهام", "أبيض", "ألوان", "ورق", "شخصي"])
    tabs = "".join(f'<a class="btn{" on" if q == v else ""}" href="{"/?q=" + v if v else "/"}">{n}</a>'
                   for n, v in (("الكل", ""), ("الشخصي", LABELS[1]), ("محتاج مراجعة", LABELS[2])))
    return f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Delton | سجل الطباعة</title><style>{CSS}</style></head><body>
<header><div class="brand"><img src="/assets/delton-logo.png" alt="Delton"><span>سجل الطباعة</span></div>
<div class="pill" id="conn"><span class="dot"></span><span id="state">{esc(status)}</span></div></header>
<main><form class="bar"><input type="search" name="q" value="{esc(q)}" placeholder="ابحث باسم مستخدم أو ملف أو تاريخ">
<button class="btn">بحث</button>{tabs}<a class="btn" href="/csv">تحميل CSV</a>
<label class="btn">استيراد سجل<input type="file" accept=".html,.htm" id="f" hidden></label>
<button type="button" class="btn" onclick="openUpload()">رفع ملف مطبوع</button></form>
<div id="live"><div class="cards">{cards}</div>
<div class="box"><h2>إجمالي كل مستخدم</h2><table><thead><tr>{heads}</tr></thead><tbody>{users}</tbody></table></div>
<div class="box"><h2>المهام</h2>{jobs_table(rows)}</div>
<div class="box"><h2>ملفات الطباعة المحفوظة</h2>{files_table()}</div></div></main>
<div class="modal-backdrop" id="upload-modal"><div class="modal"><h2>رفع ملف مطبوع من الجهاز</h2>
<div class="upload-grid">
<input type="datetime-local" id="capture-at" value="{datetime.now().strftime('%Y-%m-%dT%H:%M')}">
<input type="text" id="capture-pc" placeholder="اسم الجهاز">
<input type="text" class="full" id="capture-user" placeholder="اسم المستخدم الكامل">
<input type="text" class="full" id="capture-doc" placeholder="اسم الملف">
<input type="file" class="full" id="capture-file" accept=".pdf,.spl,.pcl,.ps,.prn">
</div><div class="modal-actions"><button type="button" class="btn" onclick="closeUpload()">إلغاء</button>
<button type="button" class="btn on" onclick="uploadCapture()">رفع وحفظ</button></div></div></div>
<script>{JS}</script></body></html>"""

def archive():
    """ملفات الطباعة: التاريخ__الجهاز__المستخدم__اسم الملف.spl"""
    os.makedirs(FILES, exist_ok=True)
    out = []
    for n in sorted(os.listdir(FILES), reverse=True):
        stem, ext = os.path.splitext(n)
        if ext.lower() not in (".spl", ".pdf"): continue
        part = stem.split("__", 3)
        if len(part) < 4: part = ["", "", "", stem]
        out.append({"file": n, "at": part[0], "pc": part[1], "user": part[2].replace("+", "\\"), "doc": part[3]})
    return out

def match(job_user, doc, files):
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", doc)[:80]
    short = job_user.lower().rstrip(". \u2026").strip()
    if short.endswith("..."): short = short[:-3].rstrip()
    if "..." in short: short = short.split("...", 1)[0].rstrip()
    found = []
    for f in files:
        if f["doc"] != clean: continue
        archived = f["user"].lower().strip()
        if archived == short or archived.startswith(short) or short.startswith(archived):
            found.append(f)
    return found

def resolved_user(job_user, found):
    names = {f["user"] for f in found}
    return next(iter(names)) if len(names) == 1 else job_user

def links(found):
    out = []
    for f in found[:3]:
        encoded = quote(f["file"])
        view = (f'<a class="btn action-view" target="_blank" href="/file/{encoded}">عرض</a>'
                if not f["file"].lower().endswith(".spl") else "")
        out.append(f'<span class="actions">{view}'
                   f'<a class="btn action-download" href="/download/{encoded}" download>تنزيل</a></span>')
    return " ".join(out)

def to_pdf(path):
    """بيرجع (البيانات، النوع، الاسم)"""
    with open(path, "rb") as f:
        data = f.read()
    if data.startswith(b"%PDF"):
        return data, "application/pdf", "file.pdf"
    head = data[:4096].upper()
    if b"LANGUAGE=POSTSCRIPT" in head.replace(b" ", b"") or data.startswith(b"%!"):
        tool = shutil.which("gs")
    elif data.startswith(b"\x1b") or b"@PJL" in head:
        tool = os.environ.get("GPCL6") or shutil.which("gpcl6") or shutil.which("pcl6")
    else:
        raise RuntimeError("الملف مش PCL ولا PostScript. شيل علامة Enable advanced printing features واطبع تاني")
    if not tool:
        raise RuntimeError("محول PDF مش متثبت (gpcl6 لملفات PCL، أو ghostscript لملفات PostScript)")
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out.pdf")
        subprocess.run([tool, "-dSAFER", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite", "-o", out, path],
                       check=True, capture_output=True, timeout=120)
        with open(out, "rb") as f:
            return f.read(), "application/pdf", "file.pdf"

class Web(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def send(self, body, kind="text/html", code=200):
        data = body.encode("utf-8-sig" if kind == "text/csv" else "utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(data)
    def local(self):
        ok = self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
        if not ok: self.send("forbidden", "text/plain", 403)
        return ok
    def do_GET(self):
        if not self.local(): return
        u = urlparse(self.path)
        if u.path == "/assets/delton-logo.png":
            path = os.path.join(BASE, "assets", "delton-logo.png")
            if not os.path.isfile(path):
                return self.send("not found", "text/plain", 404)
            with open(path, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            return self.wfile.write(data)
        if u.path.startswith("/download/"):
            name = unquote(u.path[10:])
            if name not in [f["file"] for f in archive()]:
                return self.send("not found", "text/plain", 404)
            path = os.path.join(FILES, name)
            with open(path, "rb") as f:
                data = f.read()
            stem, ext = os.path.splitext(name)
            original = (stem.split("__", 3)[-1] if "__" in stem else stem) + ext
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition",
                             f'attachment; filename="download"; filename*=UTF-8\'\'{quote(original, safe="")}')
            self.end_headers()
            return self.wfile.write(data)
        if u.path.startswith("/file/"):
            name = unquote(u.path[6:])
            if name not in [f["file"] for f in archive()]:
                return self.send("not found", "text/plain", 404)
            try:
                data, kind, fname = to_pdf(os.path.join(FILES, name))
            except Exception as e:
                return self.send(f"مقدرتش أعرض الملف: {e}", "text/plain", 500)
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'inline; filename="{fname}"')
            self.end_headers()
            return self.wfile.write(data)
        if u.path == "/csv":
            out = io.StringIO(); w = csv.writer(out); w.writerow(HEAD)
            files = archive()
            for r in query(""):
                r = list(r[:8])
                r[1] = resolved_user(r[1], match(r[1], r[3], files))
                # منع تنفيذ أسماء الملفات كمعادلات في Excel
                w.writerow(["'" + v if isinstance(v, str) and v[:1] in "=+-@" else v for v in r])
            return self.send(out.getvalue(), "text/csv")
        self.send(page(parse_qs(u.query).get("q", [""])[0]))
    def do_POST(self):
        if not self.local(): return
        origin = self.headers.get("Origin")
        u = urlparse(self.path)
        if u.path == "/capture":
            length = int(self.headers.get("Content-Length", 0))
            data = self.rfile.read(length)
            if not data:
                return self.send("الملف فارغ", "text/plain", 400)
            params = parse_qs(u.query)
            at = params.get("at", [""])[0].strip()
            pc = params.get("pc", [""])[0].strip()
            user = params.get("user", [""])[0].strip()
            doc = params.get("doc", [""])[0].strip()
            file_format = params.get("format", [""])[0].lower()
            if not pc or not user or not doc:
                return self.send("يجب إدخال الجهاز والمستخدم واسم الملف", "text/plain", 400)
            if at:
                at = re.sub(r"[-T:]", lambda m: "-" if m.group() in ("-", "T") else "", at)
            if not at:
                at = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
            safe = lambda v: re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", v).strip(" .")[:120]
            pc, user, doc = safe(pc), safe(user.replace("\\", "+")), safe(doc)
            if not doc:
                doc = "printed-file"
            if file_format == "spl":
                if not doc.lower().endswith(".spl"):
                    doc += ".spl"
            elif not os.path.splitext(doc)[1]:
                doc += ".pdf" if data.startswith(b"%PDF") else ".spl"
            name = f"{at}__{pc}__{user}__{doc}"
            os.makedirs(FILES, exist_ok=True)
            path = os.path.join(FILES, name)
            if os.path.exists(path):
                stem, ext = os.path.splitext(name)
                suffix = 2
                while os.path.exists(f"{stem} ({suffix}){ext}"):
                    suffix += 1
                path = f"{stem} ({suffix}){ext}"
            with open(path, "wb") as f:
                f.write(data)
            return self.send("تم حفظ الملف المطبع", "text/plain")
        if self.path not in ("/import", "/mark") or origin not in (None, f"http://{self.headers['Host']}"):
            return self.send("forbidden", "text/plain", 403)
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace")
        if self.path == "/mark":
            d = parse_qs(body)
            job_id, label = d.get("id", [""])[0], d.get("label", [""])[0]
            if label not in LABELS:
                return self.send("bad label", "text/plain", 400)
            mark(job_id, label)
            return self.send("ok", "text/plain")
        rows = parse(body)
        self.send(f"اتقرا {len(rows)} مهمة، منهم {save(rows)} جديدة", "text/plain")

if __name__ == "__main__":
    db().close()
    if LOG_URL:
        PASSWORD = PASSWORD or getpass.getpass("Printer admin password: ")
        threading.Thread(target=poll, daemon=True).start()
    print(f"http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Web).serve_forever()
