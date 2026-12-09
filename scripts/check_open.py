"""İlanın hâlâ başvuruya açık olup olmadığını kontrol eder (2026-11-30 kullanıcı isteği: kapanmış ilana paket hazırlanmasın).

Kullanım:
  python scripts/check_open.py --urls <link1> <link2> ...   # paketlemeden hemen önce seçilen ilanlar
  python scripts/check_open.py --candidates 2026-11-30      # o günün tüm LinkedIn adayları (seçimden önce)
  python scripts/check_open.py --prepared                   # "hazırlandı" durumundaki tüm paketler; kapananları
                                                            # takip tablosunda "kapandı" yapar
Çıktı satırı: KAPALI|AÇIK|BİLİNMİYOR <link> [neden]. Çıkış kodu her zaman 0.
Kapalılık kesin sinyaldir; AÇIK yalnızca "kapandığına dair iz yok" demektir.
"""
import argparse
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import linkedin_scan as li  # noqa: E402
from src import ats_scan, tracker  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
CLOSED_PAGE = re.compile(
    r"no longer accepting applications|job (is )?no longer available|position has been filled|this job has (been )?closed"
    r"|job posting (has )?expired|this position is no longer|ilan yayından kaldırıldı|ilanın süresi doldu", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower().replace("ı", "i").replace("ş", "s").replace("ğ", "g")
                  .replace("ü", "u").replace("ö", "o").replace("ç", "c"))


_STOP = {"m", "f", "d", "w", "x", "div", "gn", "all", "genders", "and", "the", "of", "in", "for", "remote", "hybrid"}


def _words(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if w not in _STOP}


def _board(company: str) -> list[tuple] | None:
    """Şirketin kendi ATS panosundaki ilanlar (yalnızca data/ats_companies.json'daki kayıtlı panolar); yoksa None."""
    import json
    key = _norm(company)
    if not key:
        return None
    data = json.loads(ats_scan.COMPANIES.read_text(encoding="utf-8"))
    tried = []
    for v in data.values():
        if isinstance(v, list):
            for kind, slug, name in v:
                # Yalnızca kayıtlı panolar: slug tahmini başka şirketin panosunu bulabiliyor (2026-11-30: "keen").
                if any(n == key or (min(len(n), len(key)) >= 6 and (n.startswith(key) or key.startswith(n)))
                       for n in (_norm(name), _norm(slug))):
                    tried.append((kind, slug))
    for kind, slug in tried:
        try:
            jobs = ats_scan._fetch(kind, slug)
        except Exception:  # noqa: BLE001
            continue
        if jobs:
            return jobs
    return None


def board_check(company: str, title: str) -> tuple[str, str] | None:
    """Şirket panosu bulunur ve ilan orada yoksa KAPALI. 2026-11-30: <şirket> "Product Operations Analyst -
    Growth Operations" LinkedIn'de Apply gösterirken şirketin Greenhouse panosunda (40 ilan) yoktu."""
    jobs = _board(company)
    if not jobs:
        return None
    want = _words(title)
    best = max((len(want & _words(t)) / max(1, len(want | _words(t))) for t, *_ in jobs), default=0)
    if best >= 0.6:
        return "AÇIK", "şirket panosunda da var"
    return "KAPALI", f"şirketin kendi panosunda yok ({len(jobs)} ilan tarandı)"


def check(url: str, company: str = "", title: str = "") -> tuple[str, str]:
    m = re.search(r"linkedin\.com/jobs/view/(?:[^/]*?-)?(\d+)", url)
    if m:
        try:
            body = li._get(li.DETAIL_URL.format(m.group(1)))
        except urllib.error.HTTPError as e:
            return ("KAPALI", f"HTTP {e.code}") if e.code in (404, 410) else ("BİLİNMİYOR", f"HTTP {e.code}")
        except Exception as e:  # noqa: BLE001
            return "BİLİNMİYOR", str(e)[:80]
        if li.is_closed(body):
            return "KAPALI", "LinkedIn: Apply butonu yok / başvuru kabul edilmiyor"
        if company and title and (res := board_check(company, title)):
            return res
        return "AÇIK", ""
    if "kariyer.net" in url:
        return "BİLİNMİYOR", "kariyer.net otomatik kontrol edilmez (bot koruması)"
    try:
        req = urllib.request.Request(url, headers=UA)
        resp = urllib.request.urlopen(req, timeout=20)
        body = resp.read().decode("utf-8", "ignore")
        final = resp.geturl()
    except urllib.error.HTTPError as e:
        return ("KAPALI", f"HTTP {e.code}") if e.code in (404, 410) else ("BİLİNMİYOR", f"HTTP {e.code}")
    except Exception as e:  # noqa: BLE001
        return "BİLİNMİYOR", str(e)[:80]
    if CLOSED_PAGE.search(body):
        return "KAPALI", "sayfada kapanma ifadesi"
    # Greenhouse/Lever kapanan ilanı panonun ana sayfasına yönlendirir
    if re.search(r"greenhouse\.io|lever\.co|ashbyhq\.com", url) and re.search(r"(error=true|/jobs/?$|\.co/[^/]+/?$)", final):
        return "KAPALI", "ilan sayfası panoya yönlendirdi"
    return "AÇIK", ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--urls", nargs="+")
    g.add_argument("--prepared", action="store_true")
    g.add_argument("--candidates", metavar="TARIH")
    a = ap.parse_args()
    if a.urls:
        for u in a.urls:
            st, why = check(u)
            print(st, u, why)
            time.sleep(1.2)
        return 0
    if a.candidates:
        import json
        c = json.loads((Path(__file__).resolve().parent.parent / "outputs" / "daily" / a.candidates / "candidates.json")
                       .read_text(encoding="utf-8"))
        for x in c["candidates"]:
            st, why = check(x["url"], x["company"], x["title"])
            print(st, x["slug"], x["company"], "|", x["title"], why)
            time.sleep(1.2)
        return 0
    closed = 0
    for r in [r for r in tracker.load() if r["durum"] == "hazırlandı"]:
        st, why = check(r["link"], r["sirket"], r["rol"])
        print(st, r["link"], r["sirket"], "|", r["rol"], why)
        if st == "KAPALI":
            tracker.set_status(r["id"], "kapandı", f"otomatik kontrol: ilan başvuruya kapanmış ({why})")
            closed += 1
        time.sleep(1.2)
    print(f"kapandı olarak işaretlenen: {closed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
