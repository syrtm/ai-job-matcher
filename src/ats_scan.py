"""Şirket ATS panoları (Greenhouse / Lever / Ashby / Workable / SmartRecruiters / Recruitee) taraması.

Tarih olarak ilk yayın alanı kullanılır (Greenhouse first_published, Lever createdAt,
Ashby publishedAt, Workable published, SmartRecruiters releasedDate, Recruitee published_at);
"updated_at" her gün yenilendiği için hayalet ilanı gizler.
Workable ve SmartRecruiters listeleri açıklama içermez; detay yalnızca unvan filtresini geçen ilanlar için çekilir.
"""
import concurrent.futures as cf
import html
import json
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.evaluator import _required_years
from src.linkedin_scan import Posting, visa_status

COMPANIES = Path(__file__).resolve().parent.parent / "data" / "ats_companies.json"
TITLE = re.compile(
    r"product (analyst|operations|specialist|manager|owner)|associate product|business analyst|systems? analyst"
    r"|data analyst|data scien|data engineer|business intelligence|\bbi\b|reporting|analytics|ai engineer|applied ai|machine learning|automation|solutions engineer|forward deployed"
    r"|deployment strategist|graduate|new grad|junior|early career|growth data|implementation",
    re.I,
)
# Hedef rol aileleri: ATS unvan filtresi + Türkçe ve yetenek programı başlıkları.
ROLE_TITLE = re.compile(
    TITLE.pattern + r"|product specialist|product owner|ürün|analist|analyst|veri|yapay zeka|yapay zekâ|otomasyon"
    r"|management trainee|talent (program|camp)|consultant|data scien|business intelligence|iş zekası|yönetici adayı"
    r"|release (operations|management|manager|coordinator)"  # 2026-11-11: <şirket> Release Ops unvandan eleniyordu
    # 2026-11-16: Türk Telekom "Genç Mühendis 2026" ve Turna "Gelir Yönetimi Uzmanı" unvandan eleniyordu.
    r"|genç (mühendis|yetenek)|yeni mezun|new graduate|gelir yönetimi|revenue manag|pricing|fiyatlandırma"
    # 2026-12-08: TURALI "Yetenek ve Kariyer Gelişim Programı" (eğitim + istihdam) unvandan eleniyordu.
    r"|yetenek (ve kariyer )?(gelişim )?program|kariyer gelişim program"
    # 2026-11-17: kariyer.net "İş Analitiği ... Uzmanı" ve "Satış Raporlama Uzman Adayı" unvandan eleniyordu
    # ("analist" kalıbı "analitiği"ni yakalamıyor; "raporlama uzmanı" LinkedIn anahtar kelimesi olduğu halde unvanda yoktu).
    r"|analiti(ğ|g|k)|raporlama|reporting"
    # 2026-11-20: DHL "Customs Process Excellence Coordinator" (1 yıl, iş analizi + RPA) unvandan eleniyordu; süreç/
    # operasyonel mükemmellik ve strateji giriş rolleri iş analisti profiline uyar. Deneyim filtresi ayrıca uygulanır.
    r"|process (excellence|improvement)|operational excellence|operasyonel mükemmellik|süreç (geliştirme|iyileştirme|yönetimi|analiz)"
    r"|strateji uzman|strategy analyst|business process"
    # 2026-11-24: AIB "Product Management Associates" ve Monee "Product Management (2027 Graduate)" unvandan eleniyordu.
    r"|product management (associate|graduate|trainee|analyst)|product management,? .{0,20}graduate"
    # 2026-11-21: <şirket> "HR Organizational Development Operation Specialist" (1 yıl; veri analizi, raporlama,
    # süreç otomasyonu) unvandan eleniyordu. Operasyon uzmanı unvanları geniş; uygunluğu ilan metninden değerlendir.
    r"|operations? specialist|operasyon uzman|organi[sz]ational development|organizasyonel gelişim|people analytics"
    # 2026-11-21: <şirket> "Seller Experience Quality & Insights Specialist" (veri analizi, AI araçları) unvandan eleniyordu.
    r"|insights? (specialist|analyst|uzman)|quality & insights|deneyim analisti"
    # 2026-11-23: <şirket> "Strategic Planning Specialist" (1-3 yıl, yeni mezun kabul; KPI raporlama, tahmin,
    # kök neden analizi) unvandan eleniyordu.
    r"|strategic planning (specialist|analyst|uzman)|stratejik planlama (uzman|analist)"
    # 2026-11-25: <şirket> "Application Specialist – Digital Pathology & AI" (AI veri seti hazırlama, model doğrulama,
    # entegrasyon; deneyim şartı yok) unvandan eleniyordu. Yalnızca unvanda AI geçen uzman/specialist rolleri.
    r"|(specialist|uzman).{0,40}\bAI\b"
    # 2026-11-27: <şirket> "Artificial Intelligence Engineer" unvandan eleniyordu ("AI engineer" kalıbı açık yazımı yakalamıyor).
    r"|artificial intelligence"
    # 2026-11-30: Infineon "Product Management Specialist" (en az 1 yıl) ve Siemens "AI Application Engineer" unvandan
    # eleniyordu ("product management" yalnızca associate/graduate ile, "AI engineer" yalnızca bitişik yazımla eşleşiyordu).
    r"|product management specialist|\bAI\b.{0,20}engineer"
    # 2026-11-30 (kullanıcının gönderdiği kaçan ilanlar): <şirket> "İnsan Kaynakları Dönüşüm Uzmanı" (süreç analizi,
    # dijitalleşme, deneyim "tercihen") ve <şirket> "Satış Operasyon Uzmanı" (KPI analizi, raporlama) unvandan eleniyordu.
    r"|dönüşüm (uzman|analist)|transformation (specialist|analyst|associate)|sales operations|satış operasyon",
    re.I,
)
SENIOR = re.compile(r"senior|sr\.?\b|staff|principal|lead|head|director|vp\b|manager,? (ii|2)|chief|intern\b|internship|working student|werkstudent"
                    r"|\b(ii|iii|iv)\b|\bmid\b|mid-level|\bqa\b|quality assurance|test engineer|quant\b"
                    # 2026-11-19: <şirket> "Ürün Yönetmeni", <şirket> "Expert Consultant", <şirket> "Undergraduate ... Program" aday oldu.
                    r"|yönetmen|\bexpert\b|undergraduate|öğrenci", re.I)
TR_LOC = re.compile(r"istanbul|türkiye|turkey|turkiye|bursa|ankara|izmir", re.I)
GLOBAL_LOC = re.compile(r"remote|europe|emea|germany|berlin|munich|netherlands|amsterdam|ireland|dublin|london|united kingdom"
                        r"|spain|barcelona|madrid|portugal|lisbon|poland|warsaw|paris|france|milan|vienna|prague", re.I)


def _get(url: str, body: dict | None = None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"})
    for attempt in range(3):
        try:
            return json.load(urllib.request.urlopen(req, timeout=60))
        except urllib.error.HTTPError as e:
            # Workable kısa sürede çok istekte 429 döner; kısa bekleyip yeniden dener.
            if e.code != 429 or attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))
        except urllib.error.URLError as e:
            # 2026-11-23: Recruitee panoları (<şirket>, <şirket>, <şirket>, <şirket>, <şirket>) Windows sertifika deposunda
            # ara sertifika eksik olduğu için CERTIFICATE_VERIFY_FAILED veriyordu; certifi paketiyle yeniden dene.
            if "CERTIFICATE_VERIFY_FAILED" not in str(e.reason):
                raise
            import ssl
            from pip._vendor import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
            return json.load(urllib.request.urlopen(req, timeout=60, context=ctx))


def _title_ok(title: str) -> bool:
    # 2026-11-24: ATS panoları dar TITLE ile süzülüyordu; "Data & Monetization Analyst" (<şirket>), "Veri Analisti",
    # "İş Analisti" gibi unvanlar hiç görülmüyordu. LinkedIn ile aynı geniş ROLE_TITLE kullanılır; off_target ve deneyim
    # filtreleri daily.filter_postings'te ayrıca uygulanır.
    return bool(ROLE_TITLE.search(title)) and not SENIOR.search(title)


def _iso(t: str) -> datetime:
    return datetime.fromisoformat(t.replace(" UTC", "+00:00").replace("Z", "+00:00"))


def _clean(t: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(t or "")))).strip()


def _fetch(kind: str, slug: str) -> list[tuple]:
    """(title, location, posted_date, url, description) listesi."""
    if kind == "gh":
        jobs = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")["jobs"]
        return [(j["title"], j["location"]["name"], datetime.fromisoformat(j.get("first_published") or j["updated_at"]),
                 j["absolute_url"], _clean(j.get("content"))) for j in jobs]
    if kind == "lever":
        jobs = _get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
        return [(j["text"], " ".join([j["categories"].get("location") or "", *(j["categories"].get("allLocations") or [])]),
                 datetime.fromtimestamp(j["createdAt"] / 1000, timezone.utc), j["hostedUrl"],
                 _clean(j.get("descriptionPlain", "") + " " + " ".join(l["content"] for l in j.get("lists", []))
                        + " " + j.get("additionalPlain", ""))) for j in jobs]
    if kind == "workable":
        out, body = [], {}
        for _ in range(10):
            d = _get(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", body)
            for j in d.get("results", []):
                if not _title_ok(j["title"]):
                    continue
                det = _get(f"https://apply.workable.com/api/v2/accounts/{slug}/jobs/{j['shortcode']}")
                locs = [" ".join(filter(None, (l.get("city"), l.get("country")))) for l in j.get("locations") or [j["location"]]]
                out.append((j["title"], " ".join(locs + (["remote"] if j.get("remote") else [])), _iso(j["published"]),
                            f"https://apply.workable.com/{slug}/j/{j['shortcode']}/",
                            _clean(" ".join(det.get(k) or "" for k in ("description", "requirements", "benefits")))))
            if not d.get("nextPage"):
                break
            body = {"token": d["nextPage"]}
        return out
    if kind == "sr":
        out = []
        for off in range(0, 1000, 100):
            d = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={off}")
            for j in d.get("content", []):
                if not _title_ok(j["name"]):
                    continue
                det = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{j['id']}")
                loc = j.get("location") or {}
                out.append((j["name"], " ".join(filter(None, (loc.get("fullLocation"), "remote" if loc.get("remote") else ""))),
                            _iso(j["releasedDate"]), det.get("postingUrl") or f"https://jobs.smartrecruiters.com/{slug}/{j['id']}",
                            _clean(" ".join((v or {}).get("text", "") for v in det.get("jobAd", {}).get("sections", {}).values()))))
            if off + 100 >= d.get("totalFound", 0):
                break
        return out
    if kind == "recruitee":
        jobs = _get(f"https://{slug}.recruitee.com/api/offers")["offers"]
        return [(j["title"], " ".join(filter(None, (j.get("location"), j.get("country"), "remote" if j.get("remote") else ""))),
                 _iso(j.get("published_at") or j["created_at"]), j["careers_url"],
                 _clean((j.get("description") or "") + " " + (j.get("requirements") or ""))) for j in jobs]
    jobs = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")["jobs"]
    return [(j["title"], " ".join([j.get("location") or "", "remote" if j.get("isRemote") else "",
                                   *(x.get("location", "") for x in j.get("secondaryLocations") or [])]),
             datetime.fromisoformat(j["publishedAt"].replace("Z", "+00:00")), j["jobUrl"], _clean(j.get("descriptionHtml")))
            for j in jobs]


KINDS = ("gh", "lever", "ashby", "workable", "sr", "recruitee")
ATS_URL = re.compile(r"(?:job-boards(?:\.eu)?|boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([a-z0-9\-]+)"
                     r"|jobs(?:\.eu)?\.lever\.co/([a-z0-9\-]+)|jobs\.ashbyhq\.com/([a-z0-9\-\.]+)"
                     r"|apply\.workable\.com/([a-z0-9\-]+)|(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9\-]+)"
                     r"|([a-z0-9\-]+)\.recruitee\.com", re.I)
# URL yolundaki şirket olmayan parçalar (ör. boards.greenhouse.io/embed/...).
GENERIC_SLUGS = {"embed", "jobs", "j", "api", "v1", "careers", "greenhouse", "www", "app"}


def add_companies(urls: list[str]) -> list[str]:
    """ATS ilan/pano linklerinden şirket slug'ını çıkarır, API'si çalışıyorsa Discovered listesine ekler."""
    cfg = json.loads(COMPANIES.read_text(encoding="utf-8"))
    known = {(c[0], c[1].casefold()) for m in ("TR", "Global", "Discovered") for c in cfg.get(m, [])}
    added = []
    for u in urls:
        m = ATS_URL.search(u)
        if not m:
            continue
        kind, slug = next((k, v) for k, v in zip(KINDS, m.groups()) if v)
        if slug.casefold() in GENERIC_SLUGS or (kind, slug.casefold()) in known:
            continue
        try:
            _fetch(kind, slug)
        except Exception:
            continue
        cfg.setdefault("Discovered", []).append([kind, slug, slug.replace("-", " ").title()])
        known.add((kind, slug.casefold()))
        added.append(f"{kind}:{slug}")
    COMPANIES.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return added


def scan(days: int = 30) -> tuple[list[Posting], list[str]]:
    cfg = json.loads(COMPANIES.read_text(encoding="utf-8"))
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    # "Discovered": sabahki görevin site: aramasıyla bulup eklediği şirketler.
    targets = [(m, *c) for m in ("TR", "Global", "Discovered") for c in cfg.get(m, [])]
    out, errors = [], []

    def run(t):
        market, kind, slug, name = t
        try:
            return market, name, _fetch(kind, slug), None
        except Exception as e:
            return market, name, [], f"{name}: {e}"

    with cf.ThreadPoolExecutor(10) as ex:
        for market, name, jobs, err in ex.map(run, targets):
            if err:
                errors.append(err)
            for title, loc, posted, url, desc in jobs:
                if posted < cutoff or not _title_ok(title):
                    continue
                is_tr = bool(TR_LOC.search(loc))
                if not is_tr and not GLOBAL_LOC.search(loc):
                    continue
                p = Posting(id=url, title=title, company=name, location=loc.strip(), listed=posted.date().isoformat(),
                            remote="remote" in loc.lower(), market="TR" if is_tr else "Global", description=desc,
                            required_years=_required_years(desc))
                if p.market == "Global":
                    p.visa = visa_status(desc)
                out.append(p)
    return out, errors
