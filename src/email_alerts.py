"""İş alarmı e-postalarından ilan toplama (kariyer.net, Welcome to the Jungle; LinkedIn isteğe bağlı).

Sitelere kazıma yapılmaz: siteler alarm maillerini kendisi gönderir, bu modül Gmail'den
IMAP ile okur ve ilan linklerini `daily.ingest`'e verir.

Kurulum (.env):
  GMAIL_USER=adres@gmail.com
  GMAIL_APP_PASSWORD=...   # Google Hesabı → Güvenlik → Uygulama şifreleri (2 adımlı doğrulama açık olmalı)
Opsiyonel: ALERT_SENDERS (virgülle ayrılmış gönderen parçaları) varsayılanı geçersiz kılar.

LinkedIn linklerinin açıklaması jobs-guest detayından okunur (deneyim filtresi çalışsın diye).
kariyer.net ve WTTJ detayına istek atılmaz: kariyer.net bot korumasına takılır; bu ilanlar
açıklamasız girer, deneyim kontrolü sabahki seçimde ilan sayfası açılınca yapılır.
"""
import email
import html
import imaplib
import os
import re
import time
import urllib.parse
from email.header import decode_header, make_header

from src import linkedin_scan as li

# LinkedIn varsayılan değil: `daily` zaten jobs-guest ile tarıyor; alarm linkleri için ek detay isteği
# IP engeli riskini artırır. Gerekirse ALERT_SENDERS'a "jobalerts-noreply@linkedin.com" eklenir.
# 2026-11-24 (kullanıcı isteği: "bana uygun her ilanı ulaştır"): LinkedIn alarmları da okunur; enrich_linkedin yalnızca
# görülmemiş ID'lerin detayını ister, ek istek sayısı düşüktür.
DEFAULT_SENDERS = ["kariyer.net", "welcometothejungle", "jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com"]

ANCHOR = re.compile(r"<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
LINKEDIN_JOB = re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?\"']*-)?(\d{8,})", re.I)
KARIYER_JOB = re.compile(r"https?://(?:www\.)?kariyer\.net/is-ilani/[a-z0-9\-]+", re.I)
WTTJ_JOB = re.compile(r"https?://(?:www\.)?welcometothejungle\.com/[a-z]{2}/companies/([a-z0-9\-]+)/jobs/[a-z0-9\-_]+", re.I)


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _html_body(msg) -> str:
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        if part.get_content_type() == "text/html":
            return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
    return ""


def parse_message(body: str, sender: str) -> list[dict]:
    """Bir alarm mailinin HTML'inden ilan listesi çıkarır. Takip (redirect) linklerinin içindeki
    asıl URL de aranır; aynı ilan birden fazla linkte geçiyorsa en uzun anchor metni başlık olur."""
    found: dict[str, dict] = {}
    for href, inner in ANCHOR.findall(body):
        url = urllib.parse.unquote(urllib.parse.unquote(html.unescape(href)))
        title = _text(inner)
        if m := LINKEDIN_JOB.search(url):
            key, item = m.group(1), {"url": f"https://www.linkedin.com/jobs/view/{m.group(1)}", "source": "LinkedIn alarm",
                                      "linkedin_id": m.group(1)}
        elif m := KARIYER_JOB.search(url):
            key, item = m.group(0).lower(), {"url": m.group(0), "source": "kariyer.net alarm", "market": "TR"}
        elif m := WTTJ_JOB.search(url):
            key, item = m.group(0).lower(), {"url": m.group(0), "source": "WTTJ alarm", "market": "Global",
                                             "company": m.group(1).replace("-", " ").title()}
        else:
            continue
        prev = found.setdefault(key, item)
        if len(title) > len(prev.get("title", "")) and len(title) < 150:
            prev["title"] = title
    return list(found.values())


def fetch(days: int = 2, log=print) -> list[dict]:
    user, pwd = os.getenv("GMAIL_USER"), os.getenv("GMAIL_APP_PASSWORD")
    if not user or not pwd:
        raise RuntimeError("GMAIL_USER / GMAIL_APP_PASSWORD .env'de tanımlı değil")
    senders = [s.strip() for s in os.getenv("ALERT_SENDERS", ",".join(DEFAULT_SENDERS)).split(",") if s.strip()]
    query = f"newer_than:{days}d (" + " OR ".join(f"from:{s}" for s in senders) + ")"
    items: dict[str, dict] = {}
    with imaplib.IMAP4_SSL("imap.gmail.com") as M:
        M.login(user, pwd)
        # Türkçe Gmail'de klasör adı "[Gmail]/Tüm Postalar" (IMAP: T&APw-m Postalar); \All bayrağıyla bulunur.
        allbox = next((re.search(r'"([^"]+)"\s*$', l.decode()).group(1) for l in M.list()[1] if b"\\All" in l), None)
        if not (allbox and M.select(f'"{allbox}"', readonly=True)[0] == "OK"):
            M.select("INBOX", readonly=True)
        typ, data = M.search(None, "X-GM-RAW", f'"{query}"')
        ids = data[0].split() if typ == "OK" else []
        log(f"  {len(ids)} alarm maili bulundu")
        for i in ids:
            typ, raw = M.fetch(i, "(BODY.PEEK[])")
            if typ != "OK":
                continue
            msg = email.message_from_bytes(raw[0][1])
            sender = str(make_header(decode_header(msg.get("From", ""))))
            for it in parse_message(_html_body(msg), sender):
                items.setdefault(it["url"], it)
    return list(items.values())


def enrich_linkedin(items: list[dict]) -> None:
    """LinkedIn ilanlarının unvan/şirket/konum/kıdem/açıklamasını jobs-guest detayından doldurur."""
    from src.daily import _load_seen
    seen = _load_seen()
    for it in items:
        if not it.get("linkedin_id") or it["linkedin_id"] in seen:
            continue
        try:
            body = li._get(li.DETAIL_URL.format(it["linkedin_id"]))
        except Exception:
            continue
        it["title"] = li._field(r'topcard__title[^>]*>(.*?)<', body) or it.get("title", "")
        it["company"] = li._field(r'topcard__org-name-link[^>]*>(.*?)<', body) or it.get("company", "")
        it["location"] = li._field(r'topcard__flavor--bullet[^>]*>(.*?)<', body)
        crit = re.search(r'job-criteria-subheader">\s*Seniority level\s*</h3>\s*<span[^>]*>\s*(.*?)\s*</span>', body, re.S)
        it["seniority"] = html.unescape(crit.group(1)).strip() if crit else ""
        it["description"] = _text(li._field(r"show-more-less-html__markup[^>]*>(.*?)</div>", body))
        it["market"] = "TR" if li_tr(it["location"]) else "Global"
        time.sleep(0.8)


def li_tr(location: str) -> bool:
    return bool(re.search(r"türkiye|turkey|turkiye|istanbul|ankara|izmir|bursa", location, re.I))


def run(days: int = 2, log=print) -> int:
    from src.daily import ingest
    items = fetch(days, log)
    enrich_linkedin(items)
    log(f"  {len(items)} ilan linki → ingest")
    return ingest(items, log=log)
