"""Zamanlanmış günlük görevin tekrar/kilit kontrolü.

python scripts/task_guard.py start   -> DONE | RUNNING | STARTED [SCAN_DONE] | STARTED EVENING
python scripts/task_guard.py finish  -> RUNNING'i siler, DONE yazar

Görev hafta içi 08:30, 12:30 ve 17:30'da tetiklenir (2026-11-27). Askıda kalan bir çalıştırmanın kilidi STALE_MIN
dakikada eskir, böylece bir sonraki tetikleme işi devralır. Bugünün
candidates.json'u varsa kod taraması (main.py daily) tekrar çalıştırılmaz.
"""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

STALE_MIN = 180  # tam tarama + paketler 2 saati aşabilir; erken "eskimiş" sayılıp ikinci çalıştırma başlamasın
DAY = Path(__file__).resolve().parent.parent / "outputs" / "daily" / date.today().isoformat()


EVENING_HOUR = 17  # 2026-11-20 kullanıcı isteği: gün içinde yayınlanan (akşam kapanabilen) ilanlar aynı gün önüne düşsün


def start() -> str:
    evening = (DAY / "DONE").exists()
    if evening and (datetime.now().hour < EVENING_HOUR or (DAY / "EVENING_DONE").exists()):
        return "DONE"
    lock = DAY / "RUNNING"
    if lock.exists():
        try:
            began = datetime.fromisoformat(lock.read_text(encoding="utf-8-sig").strip())
            if datetime.now(began.tzinfo) - began < timedelta(minutes=STALE_MIN):
                return "RUNNING"
        except ValueError:
            pass  # bozuk kilit: eskimiş say
    DAY.mkdir(parents=True, exist_ok=True)
    lock.write_text(datetime.now().astimezone().isoformat(timespec="seconds"), encoding="utf-8")
    if evening:
        return "STARTED EVENING"
    return "STARTED SCAN_DONE" if (DAY / "candidates.json").exists() else "STARTED"


def touch() -> str:
    """Uzun çalıştırmada kilidi tazeler; her paketten sonra çağrılır. Gün bitmişse (elle paket) kilit açmaz."""
    if not (DAY / "RUNNING").exists():
        return "SKIPPED"
    (DAY / "RUNNING").write_text(datetime.now().astimezone().isoformat(timespec="seconds"), encoding="utf-8")
    return "TOUCHED"


def release() -> str:
    """Kuyruk bitmediyse: kilidi bırak, DONE yazma; sonraki tetikleme kaldığı yerden devam eder."""
    (DAY / "RUNNING").unlink(missing_ok=True)
    return "RELEASED"


def finish() -> str:
    (DAY / "RUNNING").unlink(missing_ok=True)
    if (DAY / "DONE").exists():  # akşam taraması bitti
        (DAY / "EVENING_DONE").write_text(datetime.now().astimezone().isoformat(timespec="seconds"), encoding="utf-8")
        return "FINISHED EVENING"
    (DAY / "DONE").write_text(datetime.now().astimezone().isoformat(timespec="seconds"), encoding="utf-8")
    return "FINISHED"


if __name__ == "__main__":
    print({"start": start, "touch": touch, "release": release, "finish": finish}[sys.argv[1]]())
