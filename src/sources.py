"""LinkedIn ve şirket ATS'leri dışındaki ilan kaynakları.

Doğrudan erişilenler: RemoteOK (API), We Work Remotely (RSS), Relocate.me, Arbeitnow (API), Techcareer
(kariyer.net'in teknoloji ilanları), Youthall. kariyer.net genel araması sabahki görevde yerleşik tarayıcıyla
(günde tek sayfa) okunur; kariyer.net alarmı e-posta göndermez. Welcome to the Jungle iş alarmı
maillerinden okunur (`src/email_alerts.py`). Giriş gerektirenler (Contra, Wellfound) sabahki
görevde kullanıcının Chrome oturumuyla okunur ve `main.py ingest` ile aynı filtrelerden geçirilir.
"""
import concurrent.futures as cf
import html
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from src.ats_scan import ROLE_TITLE, SENIOR
from src.evaluator import _required_years
from src.linkedin_scan import Posting, classify_global, remote_scope  # noqa: F401

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8"}


def _get(url: str) -> str:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25).read().decode("utf-8", "ignore")


def _text(body: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", body, flags=re.S))).strip()


def _ok_title(t: str) -> bool:
    return bool(ROLE_TITLE.search(t)) and not SENIOR.search(t) and not re.search(r"kıdemli|müdür|direktör|yönetici(?! adayı)", t, re.I)


def _posting(src: str, title: str, company: str, loc: str, posted: datetime | None, url: str, desc: str, market: str,
             remote: bool | None = None) -> Posting:
    p = Posting(id=url, title=title.strip(), company=company.strip(), location=loc.strip(),
                listed=posted.date().isoformat() if posted else "", remote=market == "Global" if remote is None else remote,
                market=market, description=desc, required_years=_required_years(desc))
    p.notes.append(f"kaynak: {src}")
    if market == "Global":
        classify_global(p, desc)
    return p


def remoteok(cutoff: datetime) -> list[Posting]:
    out = []
    for j in json.loads(_get("https://remoteok.com/api"))[1:]:
        posted = datetime.fromisoformat(j["date"])
        if posted < cutoff or not _ok_title(j.get("position", "")):
            continue
        out.append(_posting("RemoteOK", j["position"], j.get("company", ""), j.get("location") or "Remote", posted,
                            j.get("url") or j.get("apply_url"), _text(j.get("description", "")), "Global"))
    return out


def weworkremotely(cutoff: datetime) -> list[Posting]:
    out = []
    items = []
    for feed in ("remote-jobs", "categories/remote-product-jobs", "categories/remote-management-and-finance-jobs"):
        try:
            items += re.findall(r"<item>(.*?)</item>", _get(f"https://weworkremotely.com/{feed}.rss"), re.S)
        except Exception:
            pass
    for it in dict.fromkeys(items):
        f = lambda tag: html.unescape((re.search(rf"<{tag}>(.*?)</{tag}>", it, re.S) or [None, ""])[1]).strip()
        company, _, title = f("title").partition(": ")
        posted = datetime.strptime(f("pubDate"), "%a, %d %b %Y %H:%M:%S %z")
        if posted < cutoff or not _ok_title(title):
            continue
        out.append(_posting("WeWorkRemotely", title, company, f("region") or "Remote", posted, f("link"),
                            _text(re.sub(r"<!\[CDATA\[|\]\]>", "", f("description"))), "Global"))
    return out


RELOCATE_QUERIES = ["product analyst", "product manager", "data analyst", "business analyst", "ai engineer", "automation"]


def relocateme(cutoff: datetime) -> list[Posting]:
    links = set()
    for q in RELOCATE_QUERIES:
        try:
            body = _get("https://relocate.me/international-jobs?" + urllib.parse.urlencode({"query": q}))
        except Exception:
            continue
        links |= set(re.findall(r'href="(/[a-z\-]+/[a-z\-]+/[a-z0-9\-]+/[a-z0-9\-]+-\d+)"', body))
    out = []
    for path in sorted(links):
        country, city, company, slug = path.strip("/").split("/")
        title = re.sub(r"-\d+$", "", slug).replace("-", " ").title()
        if not _ok_title(title):
            continue
        try:
            text = _text(_get("https://relocate.me" + path))
        except Exception:
            continue
        # Sitenin ortak menü/altbilgi metni vize kelimesi içerir; yalnızca ilan gövdesine bak.
        body = text.split("Relocation made easy")[0]
        p = _posting("Relocate.me", title, company.replace("-", " ").title(), f"{city.title()}, {country.title()}",
                     None, "https://relocate.me" + path, body[-6000:], "Global", remote=False)
        if p.visa in ("unknown", "n/a") and re.search(r"relocation package|relocation support", body, re.I):
            p.visa = "sponsor"  # Relocate.me yalnızca relokasyon paketi sunan ilanları listeler
        out.append(p)
    return out


TECHCAREER_POSITIONS = ["veri-analisti", "veri-analitigi-uzmani", "is-analisti", "sistem-analisti", "urun-yoneticisi",
                        "urun-sahibi", "urun-uzmani", "yapay-zeka-muhendisi", "veri-bilimci", "is-zekasi-uzmani",
                        "raporlama-uzmani", "surec-gelistirme-uzmani", "otomasyon-uzmani", "yazilim-muhendisi"]


def techcareer(cutoff: datetime) -> list[Posting]:
    """Techcareer = kariyer.net'in teknoloji ilanları (Türkiye). Pozisyon filtresiyle sorgulanır."""
    jobs = {}
    for pos in TECHCAREER_POSITIONS:
        try:
            body = _get(f"https://www.techcareer.net/jobs?position={pos}")
            data = json.loads(re.search(r"__NEXT_DATA__[^>]*>(.*?)</script>", body, re.S).group(1))
        except Exception:
            continue
        for j in (data["props"]["pageProps"].get("initialJobList") or {}).get("jobListItems", []):
            jobs.setdefault(j["slug"], j)
    out = []
    for slug, j in jobs.items():
        title = j.get("title") or j.get("jobTitle") or ""
        if not (_ok_title(title) or _ok_title(j.get("jobTitleEn") or "")):
            continue
        url = f"https://www.techcareer.net/jobs/detail/{slug}"
        try:
            text = _text(_get(url))
        except Exception:
            continue
        start = text.find(title.strip())
        desc = text[start if start >= 0 else 0:][:8000]
        m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", desc)
        posted = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)), tzinfo=timezone.utc) if m else None
        if posted and posted < cutoff:
            continue
        company = (j.get("owner") or {}).get("name") or "Gizli şirket"
        p = _posting("Techcareer/kariyer.net", title, company, j.get("location") or "Türkiye", posted, url, desc, "TR")
        if re.search(r"Deneyim:\s*(Deneyimsiz|Yeni Mezun)", desc, re.I):
            p.required_years = 0
        out.append(p)
    return out


def youthall(cutoff: datetime) -> list[Posting]:
    # İlan linkleri hem /tr/ hem /en/ önekiyle gelir; liste ?page=N ile sayfalanır (2026-11-09 düzeltmesi:
    # önceden yalnızca /tr/ ve 1. sayfa okunuyordu, bu yüzden kaynak her gün 0 ilan dönüyordu).
    links: dict[tuple[str, str], str] = {}
    for page in range(1, 6):
        body = _get("https://www.youthall.com/tr/jobs/" + (f"?page={page}" if page > 1 else ""))
        found = re.findall(r'href="(https://www\.youthall\.com/(?:tr|en)/([A-Za-z0-9]+)/[a-z0-9\-]+_(\d+)/)"', body)
        new = {(c.lower(), i): u for u, c, i in found if (c.lower(), i) not in links}
        if not new:
            break
        links |= new
    out = []
    for url in sorted(links.values()):
        company, slug = url.rstrip("/").split("/")[-2:]
        title = re.sub(r"_\d+$", "", slug).replace("-", " ").title()
        if not re.search(r"mezun|graduate|trainee|analist|analyst|ürün|product|veri|data|yapay|ai|yazılım|software|"
                         r"otomasyon|automation|yönetici adayı|uzun dönem", title, re.I) or SENIOR.search(title):
            continue
        try:
            desc = _text(_get(url))[:8000]
        except Exception:
            desc = ""
        out.append(_posting("Youthall", title, company, "Türkiye", None, url, desc, "TR"))
    return out


ARBEITNOW_SKIP_TYPE = re.compile(r"freelance|ind[ée]pendant|intern|praktikum|werkstudent|working student|ausbildung|minijob"
                                  r"|teilzeit|part[- ]time|befristet(?!er)|fixed[- ]term", re.I)


def arbeitnow(cutoff: datetime, max_pages: int = 12) -> list[Posting]:
    """Arbeitnow ücretsiz API'si (Almanya ağırlıklı, saatlik güncel, sayfa başına 300 ilan, yeniden eskiye).

    2026-12-04 kullanıcı kararı: limehome Junior PM gibi vize/relokasyon destekli ilanlar için eklendi. Sitenin
    "visa sponsorship" etiketi güvenilmez (Accurids çalışma izni şart koşuyordu); vize kararı ilan metninden
    classify_global ile verilir, Almanca ilanlar global_block'ta "dil" ile elenir.
    """
    cutoff = max(cutoff, datetime.now(timezone.utc) - timedelta(days=3))  # günlük tarama; derin geçmiş gereksiz
    out = []
    for page in range(1, max_pages + 1):
        data = json.loads(_get(f"https://www.arbeitnow.com/api/job-board-api?page={page}")).get("data", [])
        if not data:
            break
        for j in data:
            posted = datetime.fromtimestamp(j.get("created_at", 0), timezone.utc)
            if posted < cutoff:
                continue
            title = j.get("title", "")
            if not _ok_title(title) or ARBEITNOW_SKIP_TYPE.search(" ".join(j.get("job_types") or []) + " " + title):
                continue
            out.append(_posting("Arbeitnow", title, j.get("company_name", ""), j.get("location") or "Germany", posted,
                                j["url"], _text(j.get("description", "")), "Global", remote=bool(j.get("remote"))))
        if datetime.fromtimestamp(data[-1].get("created_at", 0), timezone.utc) < cutoff:
            break
    return out


SOURCES = {"RemoteOK": remoteok, "WeWorkRemotely": weworkremotely, "Relocate.me": relocateme,
           "Techcareer/kariyer.net": techcareer, "Youthall": youthall, "Arbeitnow": arbeitnow}


def scan(days: int = 30) -> tuple[list[Posting], dict[str, str]]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    postings, status = [], {}
    with cf.ThreadPoolExecutor(5) as ex:
        futures = {ex.submit(fn, cutoff): name for name, fn in SOURCES.items()}
        for f in cf.as_completed(futures):
            name = futures[f]
            try:
                got = f.result()
                postings += got
                status[name] = f"{len(got)} ilan"
            except Exception as e:
                status[name] = f"hata: {str(e)[:80]}"
    return postings, status
