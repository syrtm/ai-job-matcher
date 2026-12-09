"""İş Arama Paneli — yerel web uygulaması (bu bilgisayar + Tailscale ağındaki cihazlar).

Çalıştır: python app.py  →  http://127.0.0.1:8765
"""
import ipaddress
import json
import re
import subprocess
import sys
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import markdown
from flask import Flask, abort, jsonify, request, send_file

sys.path.insert(0, str(Path(__file__).resolve().parent))
from src import salary, tracker  # noqa: E402
from src.profile import NAME_STEM  # noqa: E402

ROOT = Path(__file__).resolve().parent
DESKTOP = Path.home() / "Desktop" / "Basvuru CVleri"
CV_DIR = ROOT / "outputs" / "cv"
DAILY = ROOT / "outputs" / "daily"
PREP = ROOT / "outputs" / "prep"
QUEUE = ROOT / "data" / "queue.json"
SCAN_LOG = ROOT / "outputs" / "scan.log"
STATE = ROOT / "data" / "panel_state.json"  # gönderilen mesajlar, bakılan programlar
PYTHON = sys.executable
ALLOWED = [ROOT / "outputs", DESKTOP]

app = Flask(__name__, static_folder=str(ROOT / "web"), static_url_path="/static")
# 2026-11-18: telefondan erişim için 0.0.0.0'da dinlenir, ama yalnızca bu bilgisayar ve Tailscale ağı (100.64.0.0/10,
# fd7a:115c:a1e0::/48) kabul edilir; ev Wi-Fi'sindeki diğer cihazlar ve internet 403 alır.
TRUSTED_NETS = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "::1/128", "100.64.0.0/10", "fd7a:115c:a1e0::/48")]


@app.before_request
def _only_trusted():
    try:
        ip = ipaddress.ip_address((request.remote_addr or "").split("%")[0])
    except ValueError:
        abort(403)
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    if not any(ip in n for n in TRUSTED_NETS):
        abort(403)


scan_state = {"running": False, "started": None, "finished": None, "code": None}


def _md(path: Path) -> str:
    return markdown.markdown(path.read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "sane_lists"])


def _file_url(p: Path | None) -> str | None:
    return f"/files?path={p.resolve()}" if p and p.exists() else None


def _find(name: str, day: str = "") -> Path | None:
    if not name:
        return None
    # 2026-11-30: dosya adları kısaldı ({NAME_STEM}_CV_<Şirket>.pdf); aynı şirkete farklı günlerde başvurulursa ad
    # tekrarlanır. Önce kaydın hazırlandığı günün klasörüne bak.
    if day and (DESKTOP / day / name).is_file():
        return DESKTOP / day / name
    for base in (CV_DIR, DESKTOP):
        hits = sorted(base.rglob(name)) if base.exists() else []
        if hits:
            return hits[-1]
    return None


def _json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _application(r: dict) -> dict:
    slug = r.get("slug", "")
    cv = _find(r.get("cv", ""), r.get("hazirlanma", "")) or (CV_DIR / f"{NAME_STEM}_CV_{slug}.pdf")
    letter = _find(r.get("on_yazi", ""), r.get("hazirlanma", "")) or (CV_DIR / f"{NAME_STEM}_Cover_Letter_{slug}.pdf")
    # 2026-11-16: kariyer.net ön yazıları outputs/cv/kariyernet altında; .txt PDF'in yanında aranır, yoksa tüm alt klasörlerde.
    letter_txt = letter.with_suffix(".txt") if letter else None
    if not (letter_txt and letter_txt.exists()):
        letter_txt = _find(f"{NAME_STEM}_Cover_Letter_{slug}.txt") or CV_DIR / f"{NAME_STEM}_Cover_Letter_{slug}.txt"
    score = _json(CV_DIR / f"{NAME_STEM}_CV_{slug}.score.json", {})
    return r | {
        "cv_url": _file_url(cv), "letter_url": _file_url(letter),
        "letter_text": letter_txt.read_text(encoding="utf-8") if letter_txt.exists() else "",
        "score": score.get("score") or r.get("ats"), "base_score": score.get("base"), "missing": score.get("missing", []),
        "outreach": _json(CV_DIR / f"{slug}_outreach.json", {}),
        "has_prep": (PREP / f"{r['id']}.md").exists(),
        # 2026-11-18: formlardaki maaş sorusu için konuma göre hazır cevap.
        "salary": salary.expectation(salary.location_of(slug), r.get("pazar", ""), salary.is_turkish(slug) if (salary.JOBS / f"{slug}.txt").exists() else None),
    }


@app.get("/")
def index():
    return send_file(ROOT / "web" / "index.html")


@app.get("/files")
def files():
    p = Path(request.args.get("path", "")).resolve()
    if not any(p.is_relative_to(a.resolve()) for a in ALLOWED) or not p.is_file():
        abort(404)
    # dl=1: tarayıcıda açmak yerine dosya olarak indir ("Ön yazıyı indir" / "CV'yi indir" butonları)
    return send_file(p, as_attachment=request.args.get("dl") == "1", download_name=p.name)


@app.get("/api/summary")
def summary():
    rows = tracker.load()
    f = tracker.funnel(rows)
    applied = sum(f[s] for s in ("başvuruldu", "dönüş", "mülakat", "teklif", "red"))
    responded = sum(f[s] for s in ("dönüş", "mülakat", "teklif"))
    latest = sorted(DAILY.glob("*/candidates.json"))
    last = _json(latest[-1], {}) if latest else {}
    tracked = {r["link"] for r in rows}
    return jsonify({
        "funnel": f, "applied": applied, "response_rate": round(100 * responded / applied) if applied else None,
        "ready_to_apply": f["hazırlandı"], "followups": len(tracker.due_followups()),
        "interviews": f["mülakat"], "last_scan": last.get("date"), "scanned": last.get("scanned"),
        "eliminated": last.get("eliminated"), "new_by_source": last.get("new_by_source", {}),
        "source_status": last.get("source_status", {}),
        "new_candidates": sum(c is not None for _, c in _open_candidates()),
        "open_programs": sum(p["status"] == "açık" for p in last.get("programs", [])),
        "queue": len(_json(QUEUE, [])), "scan": scan_state,
        "growth_open": (_growth_today(date.today()) or {}).get("open", 0),
    })


@app.get("/api/applications")
def applications():
    return jsonify([_application(r) for r in reversed(tracker.load())])


@app.post("/api/applications/<row_id>/status")
def set_status(row_id):
    body = request.get_json(force=True)
    try:
        row = tracker.set_status(row_id, body["status"], body.get("note", ""))
    except (ValueError, StopIteration) as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(_application(row))


def _open_candidates():
    """(gün verisi, aday) çiftleri: takipte olmayan ve o günün processed.md'sinde elenmemiş adaylar.
    Her gün dosyası için en az bir kez (gün, None) döner ki program listesi okunabilsin."""
    tracked = {r["link"] for r in tracker.load()}
    for f in sorted(DAILY.glob("*/candidates.json"), reverse=True):
        d = _json(f, {})
        done = f.parent / "processed.md"  # değerlendirilip elenen adaylar listede tekrar görünmesin
        evaluated = set(done.read_text(encoding="utf-8").split()) if done.exists() else set()
        yield d, None
        for c in d.get("candidates", []):
            if c["url"] not in tracked and c.get("slug") not in evaluated:
                yield d, c


@app.get("/api/candidates")
def candidates():
    out, programs = [], []
    for d, c in _open_candidates():
        programs = programs or d.get("programs", [])
        if c is not None:
            out.append({k: c.get(k) for k in ("company", "title", "location", "listed", "market", "visa", "url",
                                               "required_years", "applicants", "relevance", "outreach", "source")}
                       | {"scan_date": d.get("date"), "summary": (c.get("description") or "")[:600]})
    return jsonify({"candidates": out, "programs": programs,
                    "followups": tracker.due_followups()})


def _state() -> dict:
    return _json(STATE, {})


def _save_state(s: dict) -> None:
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def _run_status(today: date) -> dict:
    d, rep = DAILY / today.isoformat(), DESKTOP / today.isoformat() / "rapor.md"
    if today.weekday() >= 5:
        return {"state": "weekend", "text": "Hafta sonu otomatik tarama yok."}
    if (d / "RUNNING").exists():
        return {"state": "running", "text": "Bugünün taraması sürüyor; bitince yeni paketler buraya düşer."}
    if rep.exists():
        return {"state": "done", "text": f"Bugünün paketi hazır ({datetime.fromtimestamp(rep.stat().st_mtime):%H:%M})."}
    return {"state": "waiting", "text": "Bugünün taraması henüz çalışmadı. Claude açıkken 2 saatte bir denenir."}


def _followup_text(r: dict) -> str:
    return (f"Hi, I applied for the {r['rol']} role at {r['sirket']} on {r['basvuru_tarihi']} and wanted to follow up. "
            "I'm still very interested and would be glad to share anything else that helps your review. Thank you!")


def _summary_html(today: date) -> str:
    """rapor.md'nin "## Günün özeti" bölümü (sabah görevi yazar); panelin Bugün ekranının en üstünde gösterilir."""
    rep = DESKTOP / today.isoformat() / "rapor.md"
    if not rep.exists():
        return ""
    text = rep.read_text(encoding="utf-8")
    m = re.search(r"^## Günün özeti[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    html = markdown.markdown(m.group(1), extensions=["tables", "sane_lists"]) if m else ""
    # kariyer.net "aç ve bak" listesi de Bugün ekranında görünsün (2026-11-11: yalnızca tam raporda kalıyordu,
    # kullanıcı bulamadı). Takip listesinde linki olan (başvurulmuş) satırlar gizlenir.
    k = re.search(r"^## kariyer\.net – aç ve bak[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if k:
        applied = {r["link"] for r in tracker.load() if r["link"]}
        lines = [ln for ln in k.group(1).splitlines()
                 if not (ln.startswith("|") and any(u in ln for u in applied))]
        rows = [ln for ln in lines if ln.startswith("| ") and "kariyer.net/is-ilani/" in ln]
        body = re.sub(r"(?<![<(])(https?://[^\s|]+)", r"[aç](\1)", "\n".join(lines)) if rows \
            else "Bugünkü kariyer.net ilanlarının hepsine başvurdun."
        html += "<h3>kariyer.net – aç ve bak</h3>" + markdown.markdown(body, extensions=["tables", "sane_lists"])
    return html


OUTREACH_DAYS, OUTREACH_MIN_ATS, OUTREACH_PER_DAY = 7, 80, 3
MSG_ORDER = {"alumni": 0, "recruiter": 1, "ekip_yoneticisi": 2}  # referans ihtimali en yüksek kişi önce


def _crowded_links() -> set:
    """LinkedIn'de 200+ başvurulu ilanların linkleri (tarama dosyalarındaki applicants alanından)."""
    out = set()
    for f in DAILY.glob("*/candidates.json"):
        for c in _json(f, {}).get("candidates", []):
            if re.search(r"(Over )?200\+? applicants", str(c.get("applicants") or "")):
                out.add(c.get("url"))
    return out


def _outreach_queue(rows: list[dict], st: dict, today: date) -> list[dict]:
    """2026-12-01 kuralı: son 7 günde başvurulan, ATS >= 80 ya da 200+ başvurulu ilanlar; 200+ önce, sonra ATS.
    İlan başına bir kişiye yazmak yeter: herhangi bir mesajı işaretlenen ilan biter. Günde en çok 3 ilan."""
    sent, sent_on = st.get("sent", {}), st.get("sent_on", {})
    done_today = sum(1 for d in sent_on.values() if d == today.isoformat())
    slots = max(0, OUTREACH_PER_DAY - done_today)
    since = (today - timedelta(days=OUTREACH_DAYS)).isoformat()
    crowded = _crowded_links()
    queue = []
    for r in rows:
        if r["durum"] != "başvuruldu" or (r["basvuru_tarihi"] or "") < since or sent.get(r["id"]):
            continue
        ats = int(r["ats"]) if str(r["ats"]).isdigit() else 0
        hot = r["link"] in crowded or "200+" in r["notlar"]
        if ats < OUTREACH_MIN_ATS and not hot:
            continue
        msgs = sorted(({"key": k, **v, "sent": False} for k, v in _application(r)["outreach"].items() if v and v.get("mesaj")),
                      key=lambda m: MSG_ORDER.get(m["key"], 9))
        if msgs:
            queue.append({"id": r["id"], "sirket": r["sirket"], "rol": r["rol"], "ats": ats, "messages": msgs,
                          "crowded": hot, "applied": r["basvuru_tarihi"]})
    queue.sort(key=lambda o: (not o["crowded"], -o["ats"], o["applied"]), reverse=False)
    return queue[:slots]


@app.get("/api/today")
def today_view():
    today, rows, st = date.today(), tracker.load(), _state()
    apply = sorted((_application(r) for r in rows if r["durum"] == "hazırlandı"),
                   key=lambda a: -(float(a["score"] or 0)))
    outreach = _outreach_queue(rows, st, today)
    latest = sorted(DAILY.glob("*/candidates.json"))
    programs = [p for p in (_json(latest[-1], {}).get("programs", []) if latest else [])
                if p.get("status") in ("açık", "yakında") and p["url"] not in st.get("seen_programs", [])]
    return jsonify({
        "date": today.isoformat(), "run": _run_status(today), "summary": _summary_html(today), "apply": apply, "outreach": outreach,
        "followups": [r | {"text": _followup_text(r)} for r in tracker.due_followups()],
        "interviews": [_application(r) for r in rows if r["durum"] == "mülakat"],
        "programs": programs,
    })


@app.post("/api/outreach/<row_id>")
def outreach_sent(row_id):
    b, st = request.get_json(force=True), _state()
    keys = set(st.setdefault("sent", {}).get(row_id, []))
    keys.add(b["key"]) if b.get("sent", True) else keys.discard(b["key"])
    st["sent"][row_id] = sorted(keys)
    sent_on = st.setdefault("sent_on", {})  # günlük 3 ilan sınırı için ilk gönderim günü
    if keys:
        sent_on.setdefault(row_id, date.today().isoformat())
    else:
        sent_on.pop(row_id, None)
    _save_state(st)
    return jsonify({"ok": True})


@app.post("/api/programs/seen")
def program_seen():
    st = _state()
    st.setdefault("seen_programs", []).append(request.get_json(force=True)["url"])
    _save_state(st)
    return jsonify({"ok": True})


@app.post("/api/applications/<row_id>/followup")
def followed_up(row_id):
    return jsonify(_application(tracker.set_status(row_id, "başvuruldu", "takip mesajı gönderildi")))


@app.get("/api/reports")
def reports():
    items = sorted(DESKTOP.glob("*/rapor.md"), reverse=True) if DESKTOP.exists() else []
    return jsonify([{"date": p.parent.name, "url": f"/api/reports/{p.parent.name}"} for p in items])


@app.get("/api/reports/<day>")
def report(day):
    p = DESKTOP / day / "rapor.md"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not p.exists():
        abort(404)
    return jsonify({"html": _md(p), "files": [{"name": x.name, "url": _file_url(x)} for x in sorted(p.parent.glob("*.pdf"))]})


@app.get("/api/prep")
def prep_list():
    rows = {r["id"]: r for r in tracker.load()}
    return jsonify([{"id": p.stem, "title": f"{rows.get(p.stem, {}).get('sirket', '')} — {rows.get(p.stem, {}).get('rol', '')}",
                     "html": _md(p)} for p in sorted(PREP.glob("*.md"))] if PREP.exists() else [])


@app.get("/api/profile")
def profile():
    p = ROOT / "outputs" / "linkedin_profile.md"
    return jsonify({"html": _md(p) if p.exists() else "", "raw": p.read_text(encoding="utf-8") if p.exists() else ""})


def _run_scan():
    scan_state.update(running=True, started=datetime.now().isoformat(timespec="seconds"), finished=None, code=None)
    with SCAN_LOG.open("w", encoding="utf-8") as log:
        proc = subprocess.run([PYTHON, "main.py", "daily"], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                              env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8", "COLUMNS": "120"})
    scan_state.update(running=False, finished=datetime.now().isoformat(timespec="seconds"), code=proc.returncode)


@app.post("/api/scan")
def start_scan():
    if scan_state["running"]:
        return jsonify(scan_state), 409
    threading.Thread(target=_run_scan, daemon=True).start()
    return jsonify(scan_state)


@app.get("/api/scan")
def scan_status():
    log = SCAN_LOG.read_text(encoding="utf-8", errors="ignore")[-3000:] if SCAN_LOG.exists() else ""
    return jsonify(scan_state | {"log": log})


@app.get("/api/queue")
def queue_list():
    return jsonify(_json(QUEUE, []))


def _scanned_job(url: str) -> Path | None:
    """Taramanın jobs/ altına yazdığı tam ilan metni (ilk satır = ilan linki)."""
    if not url:
        return None
    for f in sorted((ROOT / "jobs").glob("*.txt"), reverse=True):
        if "-manual-" in f.stem:
            continue
        with f.open(encoding="utf-8", errors="ignore") as fh:
            if fh.readline().strip() == url:
                return f
    return None


@app.post("/api/queue")
def queue_add():
    b = request.get_json(force=True)
    text, url = (b.get("text") or "").strip(), (b.get("url") or "").strip()
    company, title = (b.get("company") or "").strip(), (b.get("title") or "").strip()
    q = _json(QUEUE, [])
    if url and any(x["url"] == url for x in q):
        return jsonify({"error": "Bu ilan zaten sırada."}), 400
    scanned = _scanned_job(url)
    if scanned:  # taramada tam metni kaydedilmiş ilan: aynı dosyayı kullan, özetle üzerine yazma
        slug = scanned.stem
    else:
        if len(text) < 200:
            return jsonify({"error": "İlan metnini tam yapıştır (en az birkaç paragraf)."}), 400
        slug = re.sub(r"[^a-z0-9]+", "-", f"{company}-{title}".casefold()).strip("-")[:60] or "ilan"
        slug = f"{date.today():%Y%m%d}-manual-{slug}"
        (ROOT / "jobs" / f"{slug}.txt").write_text(f"{url}\n{company} — {title}\n\n{text}", encoding="utf-8")
    q.append({"slug": slug, "company": company, "title": title, "url": url, "added": date.today().isoformat(),
              "note": b.get("note", "")})
    QUEUE.write_text(json.dumps(q, ensure_ascii=False, indent=2), encoding="utf-8")
    return jsonify({"ok": True, "slug": slug, "queue": len(q)})


# --- Gelişim planı (2026-12-09): kariyer_plani.md'nin uygulanabilir hali; ilerleme growth_state.json'da ---
GROWTH_PLAN = ROOT / "data" / "growth_plan.json"
GROWTH_STATE = ROOT / "data" / "growth_state.json"


def _gstate() -> dict:
    s = _json(GROWTH_STATE, {}) or {}
    for k, v in (("done", {}), ("hours", {}), ("ladder", {}), ("notes", []), ("scorecard", {})):
        s.setdefault(k, v)
    return s


def _gsave(s: dict) -> None:
    GROWTH_STATE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _growth_today(today: date) -> dict:
    """Bugün ekranı için kısa özet: bugünkü ders, yaklaşan son tarih, bu haftanın açık işleri, saat durumu."""
    plan, st = _json(GROWTH_PLAN, {}) or {}, _gstate()
    if not plan:
        return {}
    ws, iso = _week_start(today), today.isoformat()
    week = next((w for w in plan.get("weeks", []) if w["start"] == ws.isoformat()), None)
    month = next((m for m in plan.get("months", []) if m["month"] == iso[:7]), None)
    block = week or month or {}
    tasks = [t | {"done": bool(st["done"].get(t["id"]))} for t in block.get("tasks", [])]
    if week:  # geçmiş haftalarda yarım kalanlar bu haftaya taşınır
        for w in plan["weeks"]:
            if w["start"] < week["start"]:
                tasks += [t | {"done": False, "carried": True} for t in w["tasks"] if not st["done"].get(t["id"])]
    now = datetime.now()
    deadlines = [d for d in plan.get("deadlines", []) if not st["done"].get(d["id"])
                 and datetime.fromisoformat(d["due"]) >= now - timedelta(hours=1)]
    hours = sum(v for k, v in st["hours"].items() if ws.isoformat() <= k <= iso)
    upcoming = [s for s in plan.get("sessions", []) if iso <= s["date"] <= (today + timedelta(days=6)).isoformat()]
    return {"focus": block.get("focus", ""), "period": "hafta" if week else "ay", "tasks": tasks,
            "sessions_today": [s for s in upcoming if s["date"] == iso], "sessions_next": upcoming,
            "deadlines": deadlines, "hours_week": hours, "hours_target": block.get("hours_target"),
            "open": sum(1 for t in tasks if not t["done"]) + len(deadlines)}


@app.get("/api/growth")
def growth():
    today = date.today()
    plan, st = _json(GROWTH_PLAN, {}) or {}, _gstate()
    return jsonify({"today": today.isoformat(), "now": _growth_today(today), "plan": plan, "state": st})


@app.post("/api/growth/done")
def growth_done():
    b = request.get_json(force=True)
    st = _gstate()
    if b.get("done"):
        st["done"][b["id"]] = date.today().isoformat()
    else:
        st["done"].pop(b["id"], None)
    _gsave(st)
    return jsonify({"ok": True})


@app.post("/api/growth/hours")
def growth_hours():
    b = request.get_json(force=True)
    st, d = _gstate(), b.get("date") or date.today().isoformat()
    st["hours"][d] = max(0.0, round(st["hours"].get(d, 0) + float(b.get("delta", 0)), 2))
    _gsave(st)
    return jsonify({"ok": True, "day": st["hours"][d]})


@app.post("/api/growth/ladder")
def growth_ladder():
    b = request.get_json(force=True)
    st = _gstate()
    if b.get("passed"):
        st["ladder"][b["id"]] = date.today().isoformat()
    else:
        st["ladder"].pop(b["id"], None)
    _gsave(st)
    return jsonify({"ok": True})


@app.post("/api/growth/note")
def growth_note():
    text = (request.get_json(force=True).get("text") or "").strip()
    if not text:
        return jsonify({"error": "Not boş."}), 400
    st = _gstate()
    st["notes"].insert(0, {"date": date.today().isoformat(), "text": text[:2000]})
    _gsave(st)
    return jsonify({"ok": True})


@app.post("/api/growth/scorecard")
def growth_scorecard():
    b = request.get_json(force=True)
    st = _gstate()
    st["scorecard"][b["month"]] = {k: str(v)[:100] for k, v in (b.get("values") or {}).items()}
    _gsave(st)
    return jsonify({"ok": True})


if __name__ == "__main__":
    import webbrowser
    threading.Timer(1.2, lambda: webbrowser.open("http://127.0.0.1:8765")).start()
    app.run(host="0.0.0.0", port=8765, debug=False, threaded=True)
