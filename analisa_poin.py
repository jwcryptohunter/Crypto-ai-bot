#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Analisa Per Poin Checklist
==========================
Membaca hasil backtest (backtest_trades.csv) atau forward-log
(kandidat_hasil.csv), lalu memecah hasilnya per:

  1. Poin checklist   : BTC searah, tren 1h, RSI15, volume, ada ruang
                        -> dengan poin itu vs tanpa poin itu
  2. Kekuatan volume  : rasio volume 15m (dibaca dari teks "vol 1.8x")
  3. Volatilitas      : ATR 1 jam dalam persen
  4. Jam sinyal (WIB) : sesi Asia / Eropa / Amerika
  5. Arah             : LONG vs SHORT
  6. Bias harian      : sinyal searah / berlawanan / netral terhadap bias BTC
  7. Fear & Greed     : sentimen saat sinyal muncul
  8. Rilis makro      : sinyal dekat jam rilis data besar AS vs jauh
  (6-8 hanya ada di forward-log yang dicatat setelah pembaruan konteks)

Tidak perlu internet: hanya membaca file CSV yang sudah ada.

Cara membaca: lihat kolom "rata2". Angka di dalam kurung (±) adalah
batas ketidakpastian. Kalau dua kelompok selisihnya lebih kecil dari
angka ± itu, perbedaannya kemungkinan hanya kebetulan.

Jalankan:
  python analisa_poin.py                       -> baca backtest_trades.csv
  python analisa_poin.py kandidat_hasil.csv    -> baca hasil forward-log
"""

import csv
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone

FOLDER = os.path.dirname(os.path.abspath(__file__))
WIB = timezone(timedelta(hours=7))
MIN_DIPERCAYA = 100

# Nama poin -> cara mengenalinya di kolom "alasan"
POIN = [
    ("BTC searah", lambda a: "BTC naik" in a or "BTC turun" in a),
    ("Tren 1h searah", lambda a: "tren 1h" in a),
    ("Momentum RSI15", lambda a: "RSI15" in a),
    ("Volume naik", lambda a: "vol " in a),
    ("Ada ruang", lambda a: "ada ruang" in a),
]


def angka_atau_none(teks):
    try:
        return float(teks) if teks not in (None, "") else None
    except (TypeError, ValueError):
        return None


def baca(path):
    """Baca CSV dan ambil trade yang terisi (bukan TIDAK_TERISI / DATA_KURANG)."""
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    hasil = []
    for r in rows:
        if r.get("hasil") in ("TIDAK_TERISI", "DATA_KURANG", "", None):
            continue
        try:
            ts = int(float(r.get("T") or r.get("ts_ms")))
            harga = float(r["harga_ref"])
            atr = float(r["atr1h"])
            m = re.search(r"vol ([\d.]+)x", r.get("alasan", ""))
            hasil.append({
                "r": float(r["r"]),
                "skor": int(float(r["skor"])),
                "arah": r["arah"],
                "alasan": r.get("alasan", ""),
                "atr_persen": atr / harga * 100 if harga else 0,
                "vol": float(m.group(1)) if m else None,
                "jam": datetime.fromtimestamp(ts / 1000, WIB).hour,
                "bias": (r.get("bias_harian") or "").strip().upper(),
                "fng": angka_atau_none(r.get("fng")),
                "jam_rilis": angka_atau_none(r.get("jam_ke_rilis")),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return hasil


def baris(label, trades):
    """Satu baris statistik: jumlah, menang, rata-rata R ± 2 x standard error, PF."""
    n = len(trades)
    if n == 0:
        print(f"  {label:<24} -")
        return
    rs = [t["r"] for t in trades]
    rata = sum(rs) / n
    sd = math.sqrt(sum((r - rata) ** 2 for r in rs) / (n - 1)) if n > 1 else 0
    batas = 2 * sd / math.sqrt(n) if n > 1 else 0
    untung = sum(r for r in rs if r > 0)
    rugi = -sum(r for r in rs if r < 0)
    pf = untung / rugi if rugi > 0 else float("inf")
    menang = sum(1 for r in rs if r > 0) / n
    tanda = "" if n >= MIN_DIPERCAYA else "  ⚠️ <100"
    print(f"  {label:<24} {n:>5} trade | menang {menang:>4.0%} | "
          f"rata2 {rata:+.2f}R (±{batas:.2f}) | PF {pf:.2f}{tanda}")


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(FOLDER, "backtest_trades.csv")
    if not os.path.exists(path):
        print(f"[GAGAL] File {path} tidak ada. Jalankan backtest.py dulu.")
        sys.exit(1)
    trades = baca(path)
    if not trades:
        print("[INFO] Belum ada trade terisi di file itu.")
        return

    print(f"\n=== ANALISA PER POIN | {os.path.basename(path)} | {len(trades)} trade terisi ===")
    baris("SEMUA", trades)

    print("\n1) Poin checklist (dengan vs tanpa):")
    print("   Semua sinyal skor >= 4, jadi 'tanpa' = sinyal 4/5 yang tidak memenuhi poin itu.")
    for nama, cek in POIN:
        dengan = [t for t in trades if cek(t["alasan"])]
        tanpa = [t for t in trades if not cek(t["alasan"])]
        print(f"  {nama}")
        baris("    dengan", dengan)
        baris("    tanpa", tanpa)

    print("\n2) Kekuatan volume 15m (hanya sinyal yang lolos poin volume):")
    for label, a, b in (("1.3x - 1.6x", 1.3, 1.6), ("1.6x - 2.5x", 1.6, 2.5), ("> 2.5x", 2.5, 1e9)):
        baris(label, [t for t in trades if t["vol"] is not None and a <= t["vol"] < b])

    print("\n3) Volatilitas (ATR 1 jam):")
    for label, a, b in (("ATR < 1%", 0, 1), ("ATR 1% - 2%", 1, 2), ("ATR 2% - 4%", 2, 4), ("ATR > 4%", 4, 1e9)):
        baris(label, [t for t in trades if a <= t["atr_persen"] < b])

    print("\n4) Jam sinyal (WIB):")
    for label, jam in (("Asia 07-14", range(7, 14)), ("Eropa 14-20", range(14, 20)),
                       ("Amerika 20-03", list(range(20, 24)) + [0, 1, 2]),
                       ("Sepi 03-07", range(3, 7))):
        baris(label, [t for t in trades if t["jam"] in jam])

    print("\n5) Arah:")
    for arah in ("LONG", "SHORT"):
        baris(arah, [t for t in trades if t["arah"] == arah])

    # --- Konteks pasar (kolom baru forward-log) ---
    berkonteks = [t for t in trades if t["bias"] or t["fng"] is not None]
    print(f"\n6-8) Konteks pasar: {len(berkonteks)} trade punya data konteks")
    if not berkonteks:
        print("  Belum ada. Kolom ini baru terisi untuk kandidat yang dicatat setelah "
              "bot_screener.py diperbarui.")
    else:
        print("\n6) Bias harian vs arah sinyal:")
        baris("searah bias", [t for t in berkonteks if t["bias"] == t["arah"]])
        baris("melawan bias", [t for t in berkonteks
                               if t["bias"] in ("LONG", "SHORT") and t["bias"] != t["arah"]])
        baris("bias netral", [t for t in berkonteks if t["bias"] == "NETRAL"])

        print("\n7) Fear & Greed saat sinyal:")
        ada_fng = [t for t in berkonteks if t["fng"] is not None]
        for label, a, b in (("takut ekstrem <=20", 0, 20), ("takut 21-45", 21, 45),
                            ("netral 46-55", 46, 55), ("serakah 56-79", 56, 79),
                            ("serakah ekstrem >=80", 80, 100)):
            baris(label, [t for t in ada_fng if a <= t["fng"] <= b])
        print("  Kombinasi penting:")
        baris("SHORT saat takut <=20", [t for t in ada_fng if t["fng"] <= 20 and t["arah"] == "SHORT"])
        baris("LONG saat takut <=20", [t for t in ada_fng if t["fng"] <= 20 and t["arah"] == "LONG"])
        baris("LONG saat serakah >=80", [t for t in ada_fng if t["fng"] >= 80 and t["arah"] == "LONG"])

        print("\n8) Jarak ke rilis data makro AS (dampak besar):")
        dekat_sebelum = [t for t in berkonteks if t["jam_rilis"] is not None and 0 <= t["jam_rilis"] <= 3]
        dekat_sesudah = [t for t in berkonteks if t["jam_rilis"] is not None and -2 <= t["jam_rilis"] < 0]
        jauh = [t for t in berkonteks if t not in dekat_sebelum and t not in dekat_sesudah]
        baris("0-3 jam SEBELUM rilis", dekat_sebelum)
        baris("0-2 jam SESUDAH rilis", dekat_sesudah)
        baris("jauh dari rilis", jauh)

    print("\nCara membaca: perbedaan dua kelompok baru berarti kalau selisih 'rata2' "
          "lebih besar dari angka (±).\nKelompok bertanda ⚠️ <100 belum bisa dipercaya.")


if __name__ == "__main__":
    main()