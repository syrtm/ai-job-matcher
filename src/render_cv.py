"""cv_ground_truth.json (+ isteğe bağlı ilana özel maddeler) → HTML → PDF (Chrome headless).

Tasarım, adayın kendi PDF CV'sinin birebir kopyasıdır: Amiri serif, #355c7d vurgu,
sağ üstte yuvarlak fotoğraf, ikonlu bölüm başlıkları, solda tarih/konum sütunu.
İlana özel maddeler sahiplik kontrolünden geçerse eşlendikleri kaynak maddenin
YERİNE konur; yeni madde eklenmez.
"""
import calendar
import copy
import os
import re
import subprocess
import tempfile
from html import escape
from pathlib import Path

from src.models import TailoredCV
from src.ownership import _best_source, check_bullets, load_sources

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
CHROME = os.getenv("CHROME_BIN", "C:/Program Files/Google/Chrome/Application/chrome.exe")
ACCENT = "#355c7d"


class OwnershipError(ValueError):
    pass


# Bölüm başlıkları ve sabit etiketler. Türkçe metin çevirileri data/cv_tr.json'da.
LABELS = {
    "en": {"profile": "Profile", "experience": "Professional Experience", "education": "Education", "languages": "Languages",
           "projects": "Projects", "skills": "Skills", "programs": "Programs &amp; Bootcamps", "certificates": "Certificates",
           "volunteering": "Organizations &amp; Volunteering", "gpa": "GPA", "hours": "Hours", "core": "Core Competencies",
           "tools": "Tools", "tech": "Technical & Data", "highlights": "Highlights", "other_exp": "Other Internships",
           "langs_line": "Languages", "vol_line": "Volunteering"},
    "tr": {"profile": "Profil", "experience": "Deneyim", "education": "Eğitim", "languages": "Yabancı Dil",
           "projects": "Projeler", "skills": "Yetkinlikler", "programs": "Programlar ve Eğitimler", "certificates": "Sertifikalar",
           "volunteering": "Topluluklar ve Gönüllülük", "gpa": "GNO", "hours": "Saat", "core": "Temel Yetkinlikler",
           "tools": "Araçlar", "tech": "Teknik ve Veri", "highlights": "Öne Çıkanlar", "other_exp": "Diğer Stajlar",
           "langs_line": "Diller", "vol_line": "Gönüllülük"},
}
TR_MONTHS = ["", "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
_lang = "en"


def L(key: str) -> str:
    return LABELS[_lang][key]


def localize(cv: dict, lang: str) -> dict:
    """cv_ground_truth'taki sabit metinleri birebir çeviriyle değiştirir (yeni bilgi eklemez)."""
    if lang == "en":
        return cv
    import json
    table = json.loads((ROOT / "data" / f"cv_{lang}.json").read_text(encoding="utf-8"))["metin"]

    def walk(o):
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        return table.get(o, o) if isinstance(o, str) else o
    return walk(copy.deepcopy(cv))


def apply_tailored(cv: dict, bullets: list[str]) -> tuple[dict, list[str]]:
    """Her ilana özel maddeyi en yakın kaynak maddenin yerine koyar."""
    issues = check_bullets(bullets, cv)
    if issues:
        raise OwnershipError("\n".join(f"[{i.kind}] {i.detail} → {i.bullet}" for i in issues))
    cv = copy.deepcopy(cv)
    sources = load_sources(cv)
    log = []
    for b in bullets:
        src, _ = _best_source(b, sources)
        for s in cv["stajlar"]:
            for m in s["maddeler"]:
                if m["metin"] == src.text:
                    m["metin"] = b
        for p in cv["projeler"]:
            if p["metin"] == src.text:
                p["metin"] = b
        log.append(f"{src.org}: madde değiştirildi")
    return cv, log


# ---------- yardımcılar ----------

def _icon(name: str, cls: str = "ic") -> str:
    svg = (ASSETS / "icons" / f"{name}.svg").read_text(encoding="utf-8")
    svg = re.sub(r'\s(class|width|height)="[^"]*"', "", svg, count=3)
    return re.sub(r"<svg\b", f'<svg class="{cls}"', svg, count=1)


def _link(url: str | None) -> str:
    return f' <a class="ext" href="{escape(url)}">{_icon("arrow-up-right-from-square", "ext-ic")}</a>' if url else ""


def _mmyyyy(ym: str) -> str:
    if ym == "devam":  # süren staj/pozisyon
        return "Devam ediyor" if _lang == "tr" else "Present"
    y, m = ym.split("-")
    return f"{m}/{y}"


def _month_name(token: str) -> str:
    """'2026-05' → 'May 2026'; '2024' olduğu gibi kalır."""
    if re.fullmatch(r"\d{4}-\d{2}", token):
        y, m = token.split("-")
        return f"<i>{TR_MONTHS[int(m)] if _lang == 'tr' else calendar.month_name[int(m)]}</i> {y}"
    return token


def _program_date(tarih: str) -> str:
    return " – ".join(_month_name(t.strip()) for t in tarih.split("–"))


def _section(icon: str, title: str, body: str, cls: str = "") -> str:
    return (f'<section class="{cls}"><h2>{_icon(icon, "sec-ic")}<span>{title}</span></h2>'
            f'<div class="sec-body">{body}</div></section>')


def _entry(date: str, place: str, title: str, org: str, body: str) -> str:
    # ATS ayrıştırıcıları (Workday vb.) için metin sırası: tarih → unvan → "kurum, konum" → maddeler.
    # 2026-11-12: konum tarih sütunundaydı ve madde işaretleri absolute konumluydu; Chrome PDF'te maddeler
    # metin akışının sonuna düşüyor, Workday kurum alanını boş bırakıyordu.
    # 2026-11-12 (2): "Kurum Lda., Lisbon, Portugal" virgülle birleşince ayrıştırıcı kurumu konum sanıp boş bıraktı → " | ".
    where = f" | {escape(place)}" if place and org else ""
    org_line = org.replace("</i>", "</i>" + where, 1) if "</i>" in org else org + where
    return (f'<div class="entry"><div class="when">{date}</div>'
            f'<div class="what"><div class="title">{title}</div>'
            f'{f"<div class=org>{org_line}</div>" if org else ""}{body}</div></div>')


def _bullets(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{escape(i)}</li>" for i in items) + "</ul>"


# ---------- bölümler ----------

def _header(cv: dict, photo: bool, title: str | None = None) -> str:
    k = cv["kisisel"]
    links = k.get("linkler", {})
    contacts = (
        f'<span>{_icon("location-dot")}{escape(k["konum"])} | {escape(k["relokasyon"])}</span>'
        f'<a href="mailto:{k["email"]}">{_icon("envelope")}{escape(k["email"])}</a>'
        f'<a href="tel:{k["telefon"]}">{_icon("phone")}{escape(k["telefon"])}</a>'
    )
    socials = "".join(
        f'<a href="{escape(u)}">{_icon(n)}{n.capitalize() if n != "linkedin" else "LinkedIn"}</a>'
        .replace(">Github<", ">GitHub<")
        for n, u in links.items()
    )
    img = ""
    if photo and (ASSETS / "photo.jpeg").exists():
        img = f'<img class="photo" src="{(ASSETS / "photo.jpeg").as_uri()}" alt="">'
    return (f'<header><div class="hl"><h1>{escape(k["ad_soyad"])}<span class="role">{escape(title or k["unvan_cv"])}</span></h1>'
            f'<div class="contacts">{contacts}</div><div class="contacts">{socials}</div></div>{img}</header>')


def _match(name: str, items: list, attr: str):
    return next((i for i in items if name.casefold().startswith(getattr(i, attr).casefold())), None)


def _experience(cv: dict, t: TailoredCV | None) -> str:
    out = []
    for s in cv["stajlar"]:
        date = f"{_mmyyyy(s['baslangic'])} – {_mmyyyy(s['bitis'])}"
        te = _match(s["kurum"], t.experience, "org") if t else None
        if te and te.condensed:
            # Tek satırlık "Unvan | Kurum | özet" biçimi ATS'de kurumu kaybettiriyordu (DSI hiç aktarılmadı);
            # kısaltılmış kayıt da unvan → kurum → tek madde düzeninde yazılır.
            out.append(_entry(date, s["konum"], escape(s["rol"]), f"<i>{escape(s['kurum'])}</i>", _bullets([te.condensed])))
            continue
        # Temel CV: yalnızca PDF CV'deki maddeler (teyitli ek detaylar sadece uyarlamada kullanılır).
        bullets = te.bullets if te and te.bullets else [m["metin"] for m in s["maddeler"] if "kaynak" not in m]
        # Link ikonu kurum satırında değil unvan satırında: kurum satırı ayrıştırıcı için düz metin kalsın.
        out.append(_entry(date, s["konum"], escape(s["rol"]) + _link(s.get("link")), f"<i>{escape(s['kurum'])}</i>", _bullets(bullets)))
    return _section("t-briefcase", L("experience"), "".join(out))


def _education(cv: dict) -> str:
    out = []
    for e in cv["egitim"]:
        degree = e["derece"]
        gpa = f'{L("gpa")}: {escape(e["gno"])}' + (f' <b>({escape(e["not"].split(" (")[0])})</b>' if e.get("not") else "")
        out.append(_entry(f"{_mmyyyy(e['baslangic'])} – {_mmyyyy(e['bitis'])}", e.get("konum", ""),
                          escape(e["kurum"]), f"<i>{escape(degree)}</i>", f'<div class="para">{gpa}</div>'))
    return _section("t-school", L("education"), "".join(out))


def _languages(cv: dict) -> str:
    pills = "".join(f'<span class="pill"><b>{escape(d["dil"])}:</b> {escape(d["seviye"])}</span>' for d in cv["diller"])
    return _section("t-world", L("languages"), f'<div class="pills">{pills}</div>')


def _projects(cv: dict, t: TailoredCV | None) -> str:
    out = []
    for p in cv["projeler"]:
        if p.get("sadece_uyarlama") and not t:
            continue
        tp = _match(p["ad"], t.projects, "name") if t else None
        if t and not tp:  # 2026-11-30: uyarlamada seçilmeyen proje çevrilmemiş (İngilizce) kaynak metinle basılıyordu
            continue
        date = p.get("tarih_etiketi") or f"{_mmyyyy(p['baslangic'])} – {_mmyyyy(p['bitis'])}"
        out.append(_entry(date, "",
                          f"{escape(p['ad'])}{_link(p.get('link'))}", "", f'<div class="para">{escape(tp.text if tp else p["metin"])}</div>'))
    return _section("t-folder", L("projects"), "".join(out), "page-start")


def _skills(cv: dict, t: TailoredCV | None, cap: int = 99) -> str:
    grp = lambda h, items: f'<div class="grp"><div class="gh">{escape(h)}</div>{_bullets(items)}</div>'
    if t:
        cols = [t.skills[0:1], t.skills[1:]]
        body = "".join(f"<div>{''.join(grp(g.group, g.items if len(g.items) <= cap else g.items[:cap - 1] + [', '.join(g.items[cap - 1:])]) for g in c)}</div>" for c in cols)
        return _section("t-brain", L("skills"), f'<div class="cols">{body}</div>')
    sk = cv["beceriler"]["cv_kanitli"]
    # Orijinal CV'deki gruplar; PRD/KPI ve proje kaynaklı notlar burada listelenmez.
    core = [s for s in sk["temel_yetkinlikler"] if s not in ("PRD Writing", "KPI Definition")]
    tech = ["Python (Pandas, NumPy)", "SQL", "Data Visualization", "Exploratory Data Analysis (EDA)", "API Integration Logic"]
    tech = [t for t in tech if t.split(" (")[0] in " ".join(sk["teknik_ve_veri"])]
    left = grp(L("core"), core) + grp(L("tools"), sk["araclar"])
    return _section("t-brain", L("skills"), f'<div class="cols"><div>{left}</div><div>{grp(L("tech"), tech)}</div></div>')


def _programs(cv: dict, compact: bool = False) -> str:
    out = []
    for p in cv["programlar"]:
        # 2026-11-26: tarih/saat bilinmeyen programlar (ör. <şirket>) parantezsiz yazılır; uydurma tarih girilmez.
        meta = " | ".join(x for x in (_program_date(p["tarih"]) if p.get("tarih") else "",
                                      f'{p["saat"]} <i>{L("hours")}</i>' if p.get("saat") else "") if x)
        line = (f'<div class="prog"><b>{escape(p["ad"])}</b>{_link(p.get("link"))} '
                + (f"({meta})" if meta else "") + "</div>")
        # Uyarlanmış CV'lerde 2 sayfaya sığmak için açıklamalar düşer (claude.ai CV'si gibi).
        out.append(line + (_bullets([p["aciklama"]]) if p.get("aciklama") and not compact else ""))
    return _section("t-puzzle", L("programs"), f'<div class="flat">{"".join(out)}</div>')


def _certificates(cv: dict) -> str:
    items = "".join(f'<li>{escape(c["ad"])} ({c["yil"]} | {c["saat"]} {L("hours")}){_link(c.get("link"))}</li>'
                    for c in cv["sertifikalar"])
    return _section("t-certificate", L("certificates"), f'<ul class="two">{items}</ul>')


def _volunteering(cv: dict) -> str:
    simple = [g for g in cv["gonulluluk"] if "program" not in g]
    progs = [g for g in cv["gonulluluk"] if "program" in g]
    first = " &nbsp;|&nbsp; ".join(f'<b>{escape(g["rol"])}</b>, {escape(g["kurum"])} ({g["tarih"]})' for g in simple)
    rest = "".join(f'<div class="vol"><b>{escape(g["program"])}</b><br><i>{escape(g["rol"])} | {escape(g["yer"])}</i> ({g["tarih"]})</div>'
                   for g in progs)
    return _section("t-home-heart", L("volunteering"), f'<div class="flat"><div class="prog">{first}</div></div>{rest}')


# ---------- tek sayfa (uyarlanmış CV) ----------
# 2026-11-30 (kullanıcı onayı): 172 başvuruda yalnızca program başvurularından mülakat geldi; 2 sayfalık CV'de
# ikinci sayfa 9 program + sertifika ile doluydu, en güçlü kanıtlar (<şirket> 250/17.000, 4-5 saat → 1,5 saat)
# kayboluyordu. Uyarlanmış CV tek sayfa: deneyim, en fazla 3 proje, eğitim, beceriler, "Öne çıkanlar".

def _ym_year(ym: str) -> str:
    return ym.split("-")[0] if ym != "devam" else ("Devam" if _lang == "tr" else "Present")


def _experience_compact(cv: dict, t: TailoredCV, density: int = 0) -> str:
    out, minor = [], []
    # density>=1: en çok maddeli staj tam kalır, diğerlerinde 1 madde (sayfaya sığdırma). Beceri satırları kesilmez,
    # son satırda birleştirilir: anahtar kelime kaybolmasın (2026-11-30: kesmek ATS'yi 89 → 74 düşürmüştü).
    longest = max((len(e.bullets) for e in t.experience), default=0)
    for s in cv["stajlar"]:
        date = f"{_mmyyyy(s['baslangic'])} – {_mmyyyy(s['bitis'])}"
        te = _match(s["kurum"], t.experience, "org")
        if te and te.condensed:
            minor.append(s)
            continue
        bullets = te.bullets if te and te.bullets else [m["metin"] for m in s["maddeler"] if "kaynak" not in m]
        if density >= 1 and len(bullets) < longest:
            bullets = bullets[:1]
        out.append(_entry(date, s["konum"], escape(s["rol"]) + _link(s.get("link")), f"<i>{escape(s['kurum'])}</i>", _bullets(bullets)))
    if minor:
        years = sorted({_ym_year(x["baslangic"]) for x in minor} | {_ym_year(x["bitis"]) for x in minor})
        line = " · ".join(f"{escape(x['rol'])}, <i>{escape(x['kurum'])}</i> "
                          f"({_mmyyyy(x['baslangic'])} – {_mmyyyy(x['bitis'])})" for x in minor)
        out.append(_entry(f"{years[0]} – {years[-1]}", "", L("other_exp"), "", f'<div class="para">{line}</div>'))
    return _section("t-briefcase", L("experience"), "".join(out))


def _projects_compact(cv: dict, t: TailoredCV, density: int = 0) -> str:
    out = []
    for tp in t.projects[:3 if density < 2 else 2]:
        gp = next((p for p in cv["projeler"] if p["ad"].casefold().startswith(tp.name.casefold())), None)
        name = gp["ad"] if gp else tp.name
        date = (gp.get("tarih_etiketi") or f"{_mmyyyy(gp['baslangic'])} – {_mmyyyy(gp['bitis'])}") if gp else ""
        out.append(_entry(date, "", f"{escape(name)}{_link(gp.get('link') if gp else None)}", "",
                          f'<div class="para">{escape(tp.text)}</div>'))
    return _section("t-folder", L("projects"), "".join(out))


def _education_compact(cv: dict) -> str:
    main, *rest = cv["egitim"]
    gpa = f'{L("gpa")}: {escape(main["gno"])}' + (f' <b>({escape(main["not"].split(" (")[0])})</b>' if main.get("not") else "")
    extra = "".join(f' · {escape(e["derece"])}: {escape(e["kurum"])}, {_mmyyyy(e["baslangic"])} – {_mmyyyy(e["bitis"])} '
                    f'({L("gpa")} {escape(e["gno"])})' for e in rest)
    return _section("t-school", L("education"), _entry(f"{_mmyyyy(main['baslangic'])} – {_mmyyyy(main['bitis'])}",
                    main.get("konum", ""), escape(main["kurum"]), f"<i>{escape(main['derece'])}</i>",
                    f'<div class="para">{gpa}{extra}</div>'))


def _highlights(cv: dict) -> str:
    """En güçlü 3 program/sertifika + diller + gönüllülük. Metinler cv_ground_truth alanlarından kurulur."""
    items = []
    for p in cv["programlar"]:
        if p.get("not") and any(c.isdigit() for c in p["not"]):  # <şirket>: 17.000 başvurudan 250
            items.append(f'{p["ad"]}: {p["not"] if _lang == "tr" else "one of 250 participants selected from 17,000 applicants"} '
                         f'({p["tarih"].split("–")[0].strip()[:4]}–{p["tarih"].split("–")[-1].strip()[:4]}, {p["saat"]} {L("hours")})')
    for c in cv["sertifikalar"][:1]:
        items.append(f'{c["ad"]} ({c["yil"]}, {c["saat"]} {L("hours")})')
    for p in cv["programlar"]:
        if "Coderspace" in p["ad"]:
            items.append(f'{p["ad"]} ({p["tarih"][:4]}, {p["saat"]} {L("hours")})')
    langs = "; ".join(f'{d["dil"]}: {d["seviye"]}' for d in cv["diller"])
    vol = ", ".join(f'{g["rol"]}, {g["kurum"]} ({g["tarih"]})' for g in cv["gonulluluk"] if "kurum" in g and "TEGV" in g["kurum"])
    items.append(f'{L("langs_line")}: {langs}' + (f' · {L("vol_line")}: {vol}' if vol else ""))
    return _section("t-certificate", L("highlights"), _bullets(items))


DENSE_CSS = " body{font-size:9.6pt;line-height:1.06} section{margin-top:5pt} .sec-body>.entry{margin-bottom:3pt}"
COMPACT_CSS = ("body{font-size:10pt;line-height:1.08} header{height:auto;margin-bottom:0} h1{margin-bottom:5pt}"
               " .contacts{margin-bottom:4pt} .photo{width:74pt;height:74pt;margin-top:0} section{margin-top:6pt}"
               " h2{margin-bottom:3pt} .sec-body>.entry{margin-bottom:4pt} .grp{margin-bottom:2pt}")


CSS = """
@font-face{font-family:Amiri;src:url('{F}/Amiri-Regular.ttf')}
@font-face{font-family:Amiri;font-weight:700;src:url('{F}/Amiri-Bold.ttf')}
@font-face{font-family:Amiri;font-style:italic;src:url('{F}/Amiri-Italic.ttf')}
@font-face{font-family:Amiri;font-weight:700;font-style:italic;src:url('{F}/Amiri-BoldItalic.ttf')}
@page{size:A4;margin:27pt 28pt 24pt 28.5pt}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Amiri,serif;font-size:10.5pt;line-height:1.13;color:#000}
a{color:inherit;text-decoration:none}
.ic{width:10.5pt;height:10.5pt;fill:{A};vertical-align:-1.5pt;margin-right:5pt}
.ext-ic{width:7pt;height:7pt;fill:#555;vertical-align:0}
.ext{margin-left:2pt}
header{display:flex;justify-content:space-between;align-items:flex-start;height:104pt;margin-bottom:6pt}
h1{font-size:24.5pt;color:{A};font-weight:700;line-height:1.1;margin-bottom:8pt}
h1 .role{font-size:18.5pt;font-weight:400;margin-left:12pt}
.contacts{display:flex;gap:16pt;margin-bottom:8pt}
.photo{width:97.5pt;height:97.5pt;border-radius:50%;object-fit:cover;margin-top:3.75pt}
section{margin-top:9pt}
h2{display:flex;align-items:center;font-size:11.5pt;font-weight:700;color:{A};text-transform:uppercase;letter-spacing:.3pt;
   border-bottom:1.5pt solid {A};padding-bottom:1pt;margin-bottom:5pt;break-after:avoid}
.sec-ic{width:13pt;height:13pt;fill:none;color:{A};stroke-width:1.6;margin-right:6pt}
.sec-body>.entry{display:grid;grid-template-columns:123.5pt 1fr;margin-bottom:7pt;break-inside:avoid}
.title{font-weight:700}
ul{padding-left:10pt;list-style:none}
li{padding-left:8.5pt;text-indent:-8.5pt}
li::before{content:"•";display:inline-block;width:8.5pt;text-indent:0}
.para{padding-left:8pt}
.pills{display:flex;gap:8pt;margin-top:2pt}
.pill{border:1px solid #000;border-radius:4pt;padding:3pt 8pt}
.cols{display:grid;grid-template-columns:1fr 1fr}
.grp{margin-bottom:8pt}.gh{font-weight:700}
.grp ul{padding-left:9pt}
.flat{padding-left:9pt}
.flat ul{padding-left:0}
.two{display:grid;grid-template-columns:1fr 1fr;column-gap:20pt;padding-left:0}
.vol{margin-top:8pt}
.cond{font-weight:400}
.page-start{break-before:page}
"""


def build_document(cv: dict, photo: bool = True, t: TailoredCV | None = None, lang: str = "en", density: int = 0,
                   pages: int = 1) -> str:
    global _lang
    _lang = lang
    cv = localize(cv, lang)
    css = CSS.replace("{A}", ACCENT).replace("{F}", (ASSETS / "fonts").as_uri())
    if t and pages == 1:  # uyarlanmış CV: tek sayfa (2026-11-30); program ilanlarında pages=2 → klasik 2 sayfa
        css += COMPACT_CSS + (DENSE_CSS if density >= 1 else "")
        body = "".join([
            _header(cv, photo, t.target_title),
            _section("t-id", L("profile"), f"<p>{escape(t.profile)}</p>"),
            _experience_compact(cv, t, density), _projects_compact(cv, t, density), _education_compact(cv),
            _skills(cv, t, cap=4 if density >= 1 else 99), _highlights(cv),
        ])
    else:
        body = "".join([
            _header(cv, photo, t.target_title if t else None),
            _section("t-id", L("profile"), f"<p>{escape(t.profile if t else cv['profil_ozeti'])}</p>"),
            _experience(cv, t), _education(cv), _languages(cv), _projects(cv, t),
            _skills(cv, t), _programs(cv, compact=t is not None), _certificates(cv), _volunteering(cv),
        ])
    title = escape(cv["kisisel"]["ad_soyad"]) + " – CV"
    return f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>{title}</title><style>{css}</style></head><body>{body}</body></html>'


def render(doc: str, out_dir: Path, stem: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = (out_dir / f"{stem}.html").resolve()
    html_path.write_text(doc, encoding="utf-8")
    pdf_path = (out_dir / f"{stem}.pdf").resolve()
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run(
            [CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--allow-file-access-from-files",
             f"--user-data-dir={profile}", f"--print-to-pdf={pdf_path}", html_path.as_uri()],
            check=True, capture_output=True, timeout=120,
        )
    return pdf_path
