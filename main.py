import argparse
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from src.evaluator import load_cv, run_mode
from src.profile import NAME_STEM
from src.models import InterviewPrep, JobMatchResult, MarketRadar
from src.ownership import check_bullets, extract_bullets

console = Console()


def read_input(arg: str | None) -> str:
    if arg is None:
        return ""
    if arg == "-":
        return sys.stdin.read()
    p = Path(arg)
    return p.read_text(encoding="utf-8") if p.is_file() else arg


def score_color(score: int) -> str:
    return "green" if score >= 70 else "yellow" if score >= 45 else "red"


def render_analysis(r: JobMatchResult) -> None:
    color = score_color(r.match_score)
    sf = r.seniority_fit
    summary = Table.grid(padding=(0, 2))
    summary.add_row("[bold]Uyum skoru[/]", f"[bold {color}]{r.match_score}/100[/]")
    summary.add_row("[bold]Öneri[/]", f"[{color}]{r.recommendation}[/]")
    summary.add_row("[bold]Rol ailesi[/]", r.role_family)
    summary.add_row("[bold]Pazar[/]", r.market_context)
    summary.add_row(
        "[bold]Kıdem[/]",
        f"[bold red]{sf.level}[/] — {sf.analysis}" if sf.blocker else f"[green]{sf.level}[/] — {sf.analysis}",
    )
    summary.add_row("[bold]Strateji[/]", f"[cyan]{r.strategic_angle.identity}[/] — {r.strategic_angle.rationale}")
    console.print(Panel(summary, title="İlan Analizi", border_style=color))

    skills = Table(show_header=True, header_style="bold", expand=True)
    skills.add_column("✔ Eşleşen", style="green")
    skills.add_column("Kanıt")
    skills.add_column("✘ Eksik", style="red")
    for i in range(max(len(r.matched_skills), len(r.missing_skills))):
        m = r.matched_skills[i] if i < len(r.matched_skills) else None
        skills.add_row(
            m.skill if m else "",
            (m.evidence if m.evidence_level == "cv" else f"[yellow]BEYAN[/] {m.evidence}") if m else "",
            r.missing_skills[i] if i < len(r.missing_skills) else "",
        )
    console.print(skills)

    console.print(Panel("\n".join(f"• {b}" for b in r.tailored_cv_bullets), title="CV Maddeleri"))
    console.print(Panel(
        r.custom_cover_letter, border_style="cyan",
        title=f"Niyet Mektubu ({len(r.custom_cover_letter.split())}/180 kelime)",
    ))
    console.print(Panel(r.recruiter_dm, title=f"Recruiter DM ({len(r.recruiter_dm)}/300)"))


def render_interview(r: InterviewPrep) -> None:
    pit = Table(title="Neden Elenebilirsin?", show_lines=True, expand=True)
    pit.add_column("Tuzak", style="red")
    pit.add_column("Offer'ı neden kaybettirir")
    pit.add_column("Düzeltme", style="green")
    for p in r.pitfalls:
        pit.add_row(p.trap, p.why_it_kills_offer, p.fix)
    console.print(pit)
    console.print(Panel(r.upcoming_role_positioning, title="Yaklaşan Pozisyon Konumlandırması", border_style="cyan"))
    for q in r.questions:
        body = (
            f"[bold]S:[/] {q.situation}\n[bold]T:[/] {q.task}\n[bold]A:[/] {q.action}\n[bold]R:[/] {q.result}\n"
            f"[dim]Kaynak: {', '.join(q.source_refs)}[/]"
        )
        if q.evidence_gaps:
            body += "\n[yellow]Doldurman gereken: " + "; ".join(q.evidence_gaps) + "[/]"
        console.print(Panel(body, title=f"[{q.type}] {q.question}"))


def render_radar(r: MarketRadar) -> None:
    qt = Table(title="Boolean Arama Dizgeleri", show_lines=True, expand=True)
    for col in ("Platform", "Pazar", "Rol ailesi", "Sorgu"):
        qt.add_column(col)
    for q in r.boolean_queries:
        qt.add_row(q.platform, q.market, q.role_family, f"[cyan]{q.query}[/]")
    console.print(qt)
    nt = Table(title="Niş Alanlar", show_lines=True, expand=True)
    for col in ("Alan", "Neden uygun", "Rekabet", "Kanıt eksiği"):
        nt.add_column(col)
    for n in r.niche_areas:
        nt.add_row(n.area, n.why_fit, n.competition_note, "; ".join(n.evidence_gaps))
    console.print(nt)


RENDERERS = {"analyze": render_analysis, "interview": render_interview, "radar": render_radar}


def cmd_verify_cv(path: Path) -> int:
    bullets = extract_bullets(path)
    if not bullets:
        console.print(f"[yellow]{path} içinde madde bulunamadı (- / * / • / <li> / tailored_cv_bullets).[/]")
        return 1
    issues = check_bullets(bullets, load_cv())
    if not issues:
        console.print(f"[green]✔ {len(bullets)} maddenin hepsi sahiplik kontrolünden geçti.[/]")
        return 0
    t = Table(title=f"Sahiplik Kontrolü — {len(issues)} sorun / {len(bullets)} madde", show_lines=True, expand=True)
    t.add_column("Tür", style="red")
    t.add_column("Detay")
    t.add_column("Madde")
    t.add_column("Eşlenen kaynak", style="dim")
    for i in issues:
        t.add_row(i.kind, i.detail, i.bullet, f"{i.source.org} ({i.source.level})" if i.source else "-")
    console.print(t)
    return 1


def cmd_render_cv(job: str | None, out_dir: str, photo: bool = True) -> int:
    from src import render_cv as rc

    cv = load_cv()
    stem = f"{NAME_STEM}_CV"
    if job:
        bullets = extract_bullets(Path(job))
        try:
            cv, log = rc.apply_tailored(cv, bullets)
        except rc.OwnershipError as e:
            console.print(f"[bold red]Sahiplik kontrolü başarısız, PDF üretilmedi:[/]\n{escape(str(e))}")
            return 1
        for line in log:
            console.print(f"[dim]• {line}[/]")
        stem += f"_{Path(job).stem}"
    with console.status("PDF üretiliyor..."):
        pdf = rc.render(rc.build_document(cv, photo=photo), Path(out_dir), stem)
    console.print(f"[green]✔ {pdf}[/]")
    return 0


# 2026-11-30 (kullanıcı kararı): CV uzunluğu ilan türüne göre. Program ilanlarında (genç yetenek, MT, yönetici adayı,
# uzman yardımcısı, graduate program) katılınan programlar motivasyon sinyali olarak okunur → 2 sayfa; ürün/veri/AI ve
# yurt dışı rollerde hızlı tarama → 1 sayfa. Kullanıcı: "2 sayfada kendimi daha iyi ifade ediyordum".
PROGRAM_ROLE = re.compile(r"genç yetenek|genc yetenek|yetenek program|management trainee|yönetici(si)? aday|yönetmen aday"
                          r"|uzman yardımcısı|uzman aday|graduate (program|scheme|trainee)|trainee program|new graduate program"
                          r"|kariyer program|yeni mezun program", re.I)


def cv_pages(job_text: str) -> int:
    head = "\n".join(job_text.splitlines()[:3])  # url + "Şirket — Unvan (konum)" satırı
    return 2 if PROGRAM_ROLE.search(head) else 1


def cmd_tailor(job_file: str, from_json: str | None, photo: bool, out_dir: str, lang: str = "en", pages_opt: int | None = None) -> int:
    import html as _html
    import re as _re

    from src import render_cv as rc
    from src.models import TailoredCV
    from src.tailor import ats_score, verify

    job_path = Path(job_file)
    if from_json:
        t = TailoredCV.model_validate_json(Path(from_json).read_text(encoding="utf-8"))
    else:
        with console.status("Claude CV'yi ilana göre uyarlıyor..."):
            t = run_mode("tailor", read_input(job_file)).result
    cv = load_cv()
    issues = verify(t, cv, lang)
    if issues:
        console.print(f"[bold red]{len(issues)} doğruluk sorunu; PDF üretilmedi:[/]")
        for i in issues:
            console.print(f"  • {escape(i)}")
        return 1
    stem = f"{NAME_STEM}_CV_{job_path.stem}"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{stem}.tailored.json").write_text(t.model_dump_json(indent=2), encoding="utf-8")
    from pypdf import PdfReader as _PR
    # 2026-11-30: tek sayfa; sığmazsa yoğunluğu artır (0: normal, 1: 9,6 pt + kısa ikincil stajlar, 2: en fazla 2 proje)
    want = pages_opt or cv_pages(job_path.read_text(encoding="utf-8"))
    if want == 1:
        for density in range(3):
            doc = rc.build_document(cv, photo=photo, t=t, lang=lang, density=density)
            pdf = rc.render(doc, out, stem)
            pages = len(_PR(str(pdf)).pages)
            if pages == 1:
                break
        if density:
            console.print(f"[yellow]Tek sayfaya sığdırmak için yoğunluk {density} kullanıldı.[/]")
        if pages > 1:
            console.print(f"[bold red]CV {pages} sayfa; tek sayfaya indir: madde sayısını (en alakalı staj en fazla 3, diğerleri 1-2), "
                          f"proje metinlerini (en fazla 3 proje, 1-2 cümle) veya profili (60-75 kelime) kısalt.[/]")
            return 1
    else:
        doc = rc.build_document(cv, photo=photo, t=t, lang=lang, pages=2)
        pdf = rc.render(doc, out, stem)
        pages = len(_PR(str(pdf)).pages)
        if pages > 2:
            console.print(f"[bold red]CV {pages} sayfa; 2 sayfaya indir (madde ve proje metinlerini kısalt).[/]")
            return 1
    console.print(f"[cyan]CV düzeni: {pages} sayfa ({'program ilanı' if want == 2 else 'tek sayfa'}).[/]")
    text = _html.unescape(_re.sub(r"<style.*?</style>|<svg.*?</svg>|<[^>]+>", " ", doc, flags=_re.S))
    score, hit, miss = ats_score(text, t.jd_keywords)
    base_score, _, _ = ats_score(_html.unescape(_re.sub(r"<style.*?</style>|<svg.*?</svg>|<[^>]+>", " ",
                                                          rc.build_document(cv, photo=photo, lang=lang), flags=_re.S)), t.jd_keywords)
    import json as _json
    (out / f"{stem}.score.json").write_text(_json.dumps(
        {"score": score, "base": base_score, "missing": [k.term for k in miss]}, ensure_ascii=False), encoding="utf-8")
    color = score_color(score)
    console.print(Panel(f"[bold {color}]{score}/100[/]  (uyarlanmamış CV: {base_score}/100)\n"
                        f"[green]Bulunan:[/] {', '.join(k.term for k in hit)}\n"
                        f"[red]Eksik:[/] {', '.join(f'{k.term} (w{k.weight})' for k in miss) or '-'}",
                        title="ATS anahtar kelime puanı", border_style=color))
    console.print(f"[green]✔ {pdf}[/]")
    from src.tracker import min_ats
    floor = min_ats()
    if score < floor:
        console.print(f"[bold red]⚠ ZAYIF UYUM: ATS {score} < {floor}. Günlük seçimde bu ilan paketlenmez "
                      f"(ön yazı yazma, takip tablosuna ekleme; raporda 'Zayıf uyum' listesine yaz).[/]")
    return 0


def cmd_letter(job_file: str, text_file: str, out_dir: str) -> int:
    from src import letter

    cv = load_cv()
    text = Path(text_file).read_text(encoding="utf-8")
    issues, warnings = letter.check(text, cv)
    for w in warnings:
        console.print(f"[yellow]⚠ {escape(w)}[/]")
    if issues:
        for i in issues:
            console.print(f"[bold red]✘ {escape(i)}[/]")
        return 1
    pdf = letter.render(cv, text, Path(out_dir), f"{NAME_STEM}_Cover_Letter_{Path(job_file).stem}")
    console.print(f"[green]✔ {pdf}[/] (+ .txt formlara yapıştırmak için)")
    return 0


def cmd_track(action: str | None, row_id: str | None, status: str | None, note: str) -> int:
    from src import tracker

    if action == "set":
        row = tracker.set_status(row_id, status, note)
        console.print(f"[green]✔ #{row['id']} {row['sirket']} — {row['rol']}: {row['durum']}[/]")
        return 0
    rows = tracker.load()
    f = tracker.funnel(rows)
    applied = sum(f[s] for s in ("başvuruldu", "dönüş", "mülakat", "teklif", "red"))
    responded = sum(f[s] for s in ("dönüş", "mülakat", "teklif"))
    console.print(Panel(" → ".join(f"{s}: {n}" for s, n in f.items()) +
                        (f"\nDönüş oranı: %{100 * responded // applied}" if applied else ""), title="Başvuru hunisi"))
    t = Table(show_header=True, header_style="bold", expand=True)
    for c in ("#", "Hazırlanma", "Şirket", "Rol", "Durum", "Başvuru", "Link"):
        t.add_column(c)
    for r in rows:
        t.add_row(r["id"], r["hazirlanma"], r["sirket"], r["rol"], r["durum"], r["basvuru_tarihi"], r["link"])
    console.print(t)
    for r in tracker.due_followups():
        console.print(f"[yellow]↺ Takip zamanı: #{r['id']} {r['sirket']} — {r['rol']} ({r['basvuru_tarihi']})[/]")
    return 0


def cmd_scan(days: int, details: bool, max_years: int, output: str | None) -> None:
    from src import linkedin_scan as li

    console.print("[dim]LinkedIn jobs-guest ucu kullanılıyor: kişisel, düşük hacimli kullanım; ToS'a aykırı otomasyon.[/]")
    with console.status("LinkedIn taranıyor (birkaç dakika sürer)..."):
        postings = li.search(days=days)
    fresh = [p for p in postings if not p.repost_suspect]
    if details:
        with console.status(f"{len(fresh)} ilanın detayı okunuyor..."):
            li.enrich(fresh)
        fresh = [p for p in fresh if p.required_years is None or p.required_years <= max_years]
    reposts = sum(p.repost_suspect for p in postings)
    t = Table(title=f"LinkedIn TR — {len(fresh)} taze ilan ({reposts} repost şüphelisi elendi)", expand=True)
    for col in ("Tarih", "Başlık", "Şirket", "Konum", "Yıl", "Başvuru", "Link"):
        t.add_column(col)
    for p in fresh:
        t.add_row(p.listed, p.title, p.company, p.location + (" (R)" if p.remote else ""),
                  "" if p.required_years is None else str(p.required_years), p.applicants, p.url)
    console.print(t)
    if output:
        import json
        Path(output).write_text(json.dumps(li.to_dicts(postings), ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"[dim]Tüm sonuçlar (repostlar dahil) kaydedildi: {output}[/]")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="AI Job Matcher & Career Strategist")
    sub = parser.add_subparsers(dest="mode", required=True)
    for name, help_text in [
        ("analyze", "MOD 1: İlan analizi (dosya yolu, metin veya '-')"),
        ("interview", "MOD 2: Mülakat koçluğu (pozisyon/şirket veya elenme deneyimi)"),
    ]:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("input")
        p.add_argument("-o", "--output", help="Sonucu JSON olarak kaydet")
    p = sub.add_parser("radar", help="MOD 3: Pazar radarı ve Boolean sorguları")
    p.add_argument("input", nargs="?", default="Bana güncel ilan filtreleri ve pivot alanları ver.")
    p.add_argument("-o", "--output", help="Sonucu JSON olarak kaydet")
    p = sub.add_parser("verify-cv", help="CV maddelerinde sahiplik şişirmesi kontrolü (.md/.html/.txt/.json)")
    p.add_argument("file")
    p = sub.add_parser("scan", help="LinkedIn TR giriş seviyesi taraması (repost ve deneyim filtresiyle)")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--details", action="store_true", help="İlan detayından deneyim yılı ve başvuru sayısı oku")
    p.add_argument("--max-years", type=int, default=1, help="--details ile: bu yıldan fazla isteyenleri ele")
    p.add_argument("-o", "--output", help="Tüm sonuçları JSON olarak kaydet")
    p = sub.add_parser("render-cv", help="Orijinal tasarımda PDF CV (isteğe bağlı ilana özel maddelerle)")
    p.add_argument("--job", help="analyze çıktısı JSON'u (tailored_cv_bullets kullanılır)")
    p.add_argument("--no-photo", action="store_true", help="Fotoğrafsız (ABD/İngiltere başvuruları için)")
    p.add_argument("-o", "--out-dir", default="outputs/cv")
    p = sub.add_parser("tailor", help="CV'yi ilana göre tamamen uyarla, doğrula, ATS puanla, PDF üret")
    p.add_argument("job", help="İlan metni dosyası")
    p.add_argument("--from-json", help="API yerine hazır TailoredCV JSON'u kullan")
    p.add_argument("--no-photo", action="store_true")
    p.add_argument("-o", "--out-dir", default="outputs/cv")
    p.add_argument("--lang", choices=["en", "tr"], default="en", help="tr: Türkçe başlıklar ve data/cv_tr.json çevirileri")
    p.add_argument("--pages", type=int, choices=[1, 2], default=None, help="CV sayfa sayısı; boşsa ilan türünden (program ilanı → 2)")
    p = sub.add_parser("letter", help="Ön yazıyı kontrol et ve CV tasarımında PDF + .txt üret")
    p.add_argument("job", help="İlan metni dosyası (jobs/<slug>.txt)")
    p.add_argument("text", help="Ön yazı metni (outputs/cv/<slug>_letter.md)")
    p.add_argument("-o", "--out-dir", default="outputs/cv")
    p = sub.add_parser("track", help="Başvuru takip tablosu; 'track set <id> <durum> [not]' ile güncelle")
    p.add_argument("action", nargs="?", choices=["set"])
    p.add_argument("row_id", nargs="?")
    p.add_argument("status", nargs="?")
    p.add_argument("note", nargs="?", default="")
    p = sub.add_parser("ingest", help="Tarayıcı/site: aramasıyla bulunan ilanları (JSON listesi) filtreleyip bugünün adaylarına ekle")
    p.add_argument("file")
    p = sub.add_parser("ats-add", help="Greenhouse/Lever/Ashby/Workable/SmartRecruiters/Recruitee ilan linklerinden yeni şirketleri kalıcı tarama listesine ekle")
    p.add_argument("urls", nargs="+")
    p = sub.add_parser("email-alerts", help="Gmail'deki iş alarmı maillerini (kariyer.net, LinkedIn, WTTJ) okuyup bugünün adaylarına ekle")
    p.add_argument("--days", type=int, default=2)
    p = sub.add_parser("daily", help="Tüm kaynakları tara, yeni ve uygun ilanlardan aday listesi çıkar")
    p.add_argument("--max-years", type=int, default=1)
    p.add_argument("--top", type=int, default=20)
    args = parser.parse_args()

    if args.mode == "ingest":
        import json as _json
        from src.daily import ingest
        ingest(_json.loads(Path(args.file).read_text(encoding="utf-8")), log=lambda m: console.print(m))
        return
    if args.mode == "email-alerts":
        from src.email_alerts import run as email_run
        email_run(args.days, log=lambda m: console.print(m))
        return
    if args.mode == "ats-add":
        from src.ats_scan import add_companies
        added = add_companies(args.urls)
        console.print(f"Eklenen şirketler: {', '.join(added) or 'yok (zaten listede veya API yanıt vermedi)'}")
        return
    if args.mode == "letter":
        sys.exit(cmd_letter(args.job, args.text, args.out_dir))
    if args.mode == "track":
        sys.exit(cmd_track(args.action, args.row_id, args.status, args.note))
    if args.mode == "daily":
        from src.daily import run as daily_run
        daily_run(args.max_years, args.top, log=lambda m: console.print(f"[dim]{m}[/]"))
        return
    if args.mode == "tailor":
        sys.exit(cmd_tailor(args.job, args.from_json, not args.no_photo, args.out_dir, args.lang, args.pages))
    if args.mode == "render-cv":
        sys.exit(cmd_render_cv(args.job, args.out_dir, photo=not args.no_photo))
    if args.mode == "verify-cv":
        sys.exit(cmd_verify_cv(Path(args.file)))
    if args.mode == "scan":
        cmd_scan(args.days, args.details, args.max_years, args.output)
        return

    text = read_input(args.input)
    if args.mode == "analyze" and len(text.strip()) < 50:
        console.print("[red]İlan metni çok kısa (<50 karakter). Dosya yolu doğru mu?[/]")
        sys.exit(1)

    with console.status("Claude çalışıyor..."):
        out = run_mode(args.mode, text)
    RENDERERS[args.mode](out.result)
    for w in out.warnings:
        console.print(f"[bold yellow]⚠ {w}[/]")

    if args.output:
        Path(args.output).write_text(out.result.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[dim]JSON kaydedildi: {args.output}[/]")


if __name__ == "__main__":
    main()
