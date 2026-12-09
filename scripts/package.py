"""Tek ilan için başvuru paketini tamamlar (elle/oturumda toplu üretim için).

Önkoşul: outputs/cv/<slug>_tailored_input.json, <slug>_letter.md ve <slug>_meta.json yazılmış olmalı.
meta: {"sirket","rol","label" (Sirket_Rol, dosya adı),"pazar","kaynak","lang" ("en"|"tr"),
       "mesajlar": {"ekip_yoneticisi","recruiter","alumni"}}

python scripts/package.py <slug> [--zayif-ok]   (ATS < tracker.MIN_ATS ise --zayif-ok olmadan durur)
Adımlar: tailor (PDF + puan) → 2 sayfa kontrolü → letter → outreach.json → masaüstü kopyası
→ tracker.add → kuyruktan çıkar → kilit tazele.
"""
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import tracker  # noqa: E402
from src.profile import NAME_STEM  # noqa: E402

CV = ROOT / "outputs" / "cv"
PY = sys.executable


def run(*args: str) -> str:
    r = subprocess.run([PY, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    out = (r.stdout + r.stderr).strip()
    if r.returncode:
        raise SystemExit(f"HATA ({' '.join(args[:2])}):\n{out[-2500:]}")
    return out


def outreach_urls(url: str) -> dict:
    for f in sorted((ROOT / "outputs" / "daily").glob("*/candidates.json"), reverse=True):
        for c in json.loads(f.read_text(encoding="utf-8")).get("candidates", []):
            if c.get("url") == url and c.get("outreach"):
                return c["outreach"]
    return {}


def main(slug: str, zayif_ok: bool = False) -> None:
    meta = json.loads((CV / f"{slug}_meta.json").read_text(encoding="utf-8"))
    job = ROOT / "jobs" / f"{slug}.txt"
    url = job.read_text(encoding="utf-8").splitlines()[0].strip()

    tail = run("main.py", "tailor", str(job), "--from-json", str(CV / f"{slug}_tailored_input.json"),
               "--lang", meta.get("lang", "en"))
    score = json.loads((CV / f"{NAME_STEM}_CV_{slug}.score.json").read_text(encoding="utf-8"))
    from pypdf import PdfReader
    pages = len(PdfReader(CV / f"{NAME_STEM}_CV_{slug}.pdf").pages)
    if pages != 2:
        raise SystemExit(f"CV {pages} sayfa; 2 olmalı. Metni kısalt/uzat.\n{tail[-800:]}")
    if score.get("score", 0) < tracker.MIN_ATS and not zayif_ok:
        raise SystemExit(f"ZAYIF UYUM: ATS {score.get('score')} < {tracker.MIN_ATS}; paket tamamlanmadı. "
                         f"Kullanıcı yine de istiyorsa: python scripts/package.py {slug} --zayif-ok")

    let = run("main.py", "letter", str(job), str(CV / f"{slug}_letter.md"))

    links = outreach_urls(url)
    m = meta["mesajlar"]
    (CV / f"{slug}_outreach.json").write_text(json.dumps({
        "ekip_yoneticisi": {"baslik": "Ekip yöneticisine bağlantı notu", "url": links.get("ekip_yoneticisi", ""), "mesaj": m["ekip_yoneticisi"]},
        "recruiter": {"baslik": "Recruiter'a mesaj", "url": links.get("recruiter", ""), "mesaj": m["recruiter"]},
        "alumni": {"baslik": "Okul mezununa referans notu", "url": links.get("okul_mezunu", ""), "mesaj": m["alumni"]},
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    desk = Path.home() / "Desktop" / "Basvuru CVleri" / date.today().isoformat()
    desk.mkdir(parents=True, exist_ok=True)
    cv_name, lt_name = f"{NAME_STEM}_CV_{meta['label']}.pdf", f"{NAME_STEM}_Cover_Letter_{meta['label']}.pdf"
    shutil.copy(CV / f"{NAME_STEM}_CV_{slug}.pdf", desk / cv_name)
    shutil.copy(CV / f"{NAME_STEM}_Cover_Letter_{slug}.pdf", desk / lt_name)
    shutil.copy(CV / f"{NAME_STEM}_Cover_Letter_{slug}.txt", desk / lt_name.replace(".pdf", ".txt"))

    row = tracker.add(sirket=meta["sirket"], rol=meta["rol"], link=url, pazar=meta["pazar"], kaynak=meta["kaynak"],
                      cv=cv_name, on_yazi=lt_name, slug=slug, ats=str(score.get("score", "")), zayif_ok=zayif_ok)

    qf = ROOT / "data" / "queue.json"
    q = [x for x in json.loads(qf.read_text(encoding="utf-8")) if x["slug"] != slug]
    qf.write_text(json.dumps(q, ensure_ascii=False, indent=2), encoding="utf-8")
    run("scripts/task_guard.py", "touch")

    warn = [l for l in (tail + "\n" + let).splitlines() if "⚠" in l or any(k in l.lower() for k in ("uyarı", "sorun", "kalıp"))]
    print(f"OK #{row} {meta['sirket']} | ATS {score.get('base')}→{score.get('score')} | eksik: {', '.join(score.get('missing', []))}"
          f" | kuyrukta {len(q)}" + ("\n  " + "\n  ".join(warn) if warn else ""))


if __name__ == "__main__":
    main(sys.argv[1], zayif_ok="--zayif-ok" in sys.argv[2:])
