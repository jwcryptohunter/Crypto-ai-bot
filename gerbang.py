#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GERBANG LOLOS/GAGAL (gerbang.py) - Crypto Hunter Radar
=======================================================
Menguji satu set aturan di DUA periode yang tidak tumpang tindih, lalu
memberi putusan LOLOS / GAGAL dengan syarat yang ditetapkan SEBELUM tes.

  Periode A = N hari terakhir            (backtest.py --hari N)
  Periode B = N hari sebelum periode A   (backtest.py --hari N --mundur N)

Aturan yang hanya bagus di satu periode kemungkinan besar kebetulan
(overfitting). Aturan baru (misalnya dari video mentor) baru boleh dipakai
kalau LOLOS di sini DAN kemudian terbukti di forward-log.

Setiap tes dicatat di gerbang_riwayat.csv. Makin banyak variasi yang dicoba,
makin besar peluang ada yang lolos karena kebetulan, jadi jumlah tes
ikut ditampilkan.

Cara pakai (semua pilihan backtest.py bisa ditambahkan):
    python gerbang.py
    python gerbang.py --hari 30 --min-atr 0.5
    python gerbang.py --hari 30 --sl-atr 1.2 --tp1 1.5 --kirim   (kirim ringkasan ke Telegram)
"""

import csv
import math
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

FOLDER = os.path.dirname(os.path.abspath(__file__))
WIB = timezone(timedelta(hours=7))

# ------------------------------------------------------------
# SYARAT LOLOS (ditetapkan sebelum tes; jangan diubah setelah melihat hasil)
# ------------------------------------------------------------
MIN_TRADE = 100        # minimal trade terisi per periode
MIN_PF = 1.10          # profit factor minimal per periode
MIN_RATA_R = 0.0       # rata-rata R per trade harus di atas ini, per periode
MIN_RECOVERY = 1.0     # total R minimal = 1x drawdown terdalam (recovery factor), per periode
FILE_RIWAYAT = os.path.join(FOLDER, "gerbang_riwayat.csv")
HASIL_DIABAIKAN = {"TIDAK_TERISI", "DATA_KURANG"}


def baca_hari(argumen):
    """Ambil nilai --hari dari argumen (default 30, sama dengan backtest.py)."""
    for i, a in enumerate(argumen):
        if a == "--hari" and i + 1 < len(argumen):
            return int(argumen[i + 1])
        if a.startswith("--hari="):
            return int(a.split("=", 1)[1])
    return 30


def jalankan_backtest(argumen, label, file_tujuan):
    print(f"\n{'=' * 60}\n▶ Periode {label}: python backtest.py {' '.join(argumen)}\n{'=' * 60}")
    sumber = os.path.join(FOLDER, "backtest_trades.csv")
    if os.path.exists(sumber):
        os.remove(sumber)
    hasil = subprocess.run([sys.executable, os.path.join(FOLDER, "backtest.py")] + argumen, cwd=FOLDER)
    if hasil.returncode != 0 or not os.path.exists(sumber):
        print(f"[GAGAL] Backtest periode {label} tidak menghasilkan data.")
        return False
    shutil.move(sumber, file_tujuan)
    return True


def statistik(path):
    """Statistik trade terisi dari satu file hasil backtest."""
    rs = []
    with open(path, newline="", encoding="utf-8") as f:
        for baris in csv.DictReader(f):
            if baris.get("hasil") in HASIL_DIABAIKAN:
                continue
            try:
                rs.append(float(baris["r"]))
            except (KeyError, TypeError, ValueError):
                continue
    n = len(rs)
    if n == 0:
        return {"n": 0, "menang": 0, "rata": 0, "se": 0, "pf": 0, "dd": 0, "total": 0, "rs": []}
    rata = sum(rs) / n
    var = sum((r - rata) ** 2 for r in rs) / (n - 1) if n > 1 else 0
    untung = sum(r for r in rs if r > 0)
    rugi = -sum(r for r in rs if r < 0)
    puncak = kum = dd = 0.0
    for r in rs:
        kum += r
        puncak = max(puncak, kum)
        dd = max(dd, puncak - kum)
    return {"n": n, "menang": sum(1 for r in rs if r > 0) / n, "rata": rata,
            "se": math.sqrt(var / n) if n > 1 else 0, "pf": untung / rugi if rugi > 0 else 99.0,
            "dd": dd, "total": sum(rs), "rs": rs}


def periksa(s):
    """Daftar syarat yang TIDAK terpenuhi untuk satu periode."""
    gagal = []
    if s["n"] < MIN_TRADE:
        gagal.append(f"trade {s['n']} < {MIN_TRADE}")
    if s["pf"] < MIN_PF:
        gagal.append(f"PF {s['pf']:.2f} < {MIN_PF}")
    if s["rata"] <= MIN_RATA_R:
        gagal.append(f"rata2 {s['rata']:+.3f}R tidak positif")
    if s["dd"] > 0 and s["total"] / s["dd"] < MIN_RECOVERY:
        gagal.append(f"total {s['total']:+.1f}R lebih kecil dari maxDD {s['dd']:.1f}R")
    return gagal


def baris_stat(label, s):
    return (f"{label}: {s['n']} trade | menang {s['menang']:.0%} | rata2 {s['rata']:+.3f}R "
            f"(±{2 * s['se']:.3f}) | PF {s['pf']:.2f} | maxDD {s['dd']:.1f}R | total {s['total']:+.1f}R")


def jumlah_tes_sebelumnya():
    if not os.path.exists(FILE_RIWAYAT):
        return 0
    with open(FILE_RIWAYAT, newline="", encoding="utf-8") as f:
        return max(0, sum(1 for _ in f) - 1)


def catat_riwayat(argumen, a, b, putusan):
    baru = not os.path.exists(FILE_RIWAYAT)
    with open(FILE_RIWAYAT, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if baru:
            w.writerow(["waktu_wib", "argumen", "n_A", "rata_A", "pf_A", "dd_A",
                        "n_B", "rata_B", "pf_B", "dd_B", "putusan"])
        w.writerow([datetime.now(WIB).strftime("%Y-%m-%d %H:%M"), " ".join(argumen) or "(default)",
                    a["n"], round(a["rata"], 4), round(a["pf"], 2), round(a["dd"], 1),
                    b["n"], round(b["rata"], 4), round(b["pf"], 2), round(b["dd"], 1), putusan])


def main():
    argumen = [a for a in sys.argv[1:] if a != "--kirim"]
    kirim = "--kirim" in sys.argv[1:]
    if any(a.startswith("--mundur") for a in argumen):
        print("[ERROR] Jangan isi --mundur; gerbang.py mengatur periodenya sendiri.")
        sys.exit(1)
    hari = baca_hari(argumen)
    file_a = os.path.join(FOLDER, "gerbang_A.csv")
    file_b = os.path.join(FOLDER, "gerbang_B.csv")

    if not jalankan_backtest(argumen, f"A ({hari} hari terakhir)", file_a):
        sys.exit(1)
    if not jalankan_backtest(argumen + ["--mundur", str(hari)], f"B ({hari} hari sebelumnya)", file_b):
        sys.exit(1)

    a, b = statistik(file_a), statistik(file_b)
    gab = statistik_gabungan(a, b)
    gagal_a, gagal_b = periksa(a), periksa(b)
    tes_ke = jumlah_tes_sebelumnya() + 1

    if gagal_a or gagal_b:
        putusan = "GAGAL"
    elif gab["rata"] - 2 * gab["se"] > 0:
        putusan = "LOLOS KUAT"
    else:
        putusan = "LOLOS LEMAH"

    garis = [
        f"🚦 GERBANG LOLOS/GAGAL (tes ke-{tes_ke})",
        f"Aturan: {' '.join(argumen) or '(default bot)'}",
        baris_stat("A", a),
        baris_stat("B", b),
        baris_stat("Gabungan", gab),
    ]
    if gagal_a:
        garis.append("❌ Periode A: " + "; ".join(gagal_a))
    if gagal_b:
        garis.append("❌ Periode B: " + "; ".join(gagal_b))
    ikon = {"GAGAL": "❌", "LOLOS LEMAH": "🟡", "LOLOS KUAT": "✅"}[putusan]
    garis.append(f"{ikon} PUTUSAN: {putusan}")
    if putusan == "LOLOS LEMAH":
        garis.append("Positif di kedua periode, tapi gabungannya belum melewati batas ±2SE. "
                     "Perlu bukti forward-log sebelum dipakai.")
    elif putusan == "LOLOS KUAT":
        garis.append("Layak diuji di forward-log. Belum otomatis dipakai di bot.")
    else:
        garis.append("Jangan dipakai. Aturan ini tidak konsisten di dua periode.")
    if tes_ke > 5:
        garis.append(f"⚠️ Sudah {tes_ke} variasi diuji. Makin banyak percobaan, makin besar "
                     f"peluang ada yang lolos karena kebetulan.")

    print("\n" + "\n".join(garis))
    catat_riwayat(argumen, a, b, putusan)
    print(f"\n[OK] Dicatat di {os.path.basename(FILE_RIWAYAT)}")

    if kirim:
        try:
            import bot_screener as bot
            import html
            bot.kirim_telegram("\n".join(html.escape(g) for g in garis))
        except Exception as e:
            print(f"[PERINGATAN] Gagal kirim Telegram: {e}")


def statistik_gabungan(a, b):
    rs = a["rs"] + b["rs"]
    n = len(rs)
    if n == 0:
        return {"n": 0, "menang": 0, "rata": 0, "se": 0, "pf": 0, "dd": 0, "total": 0, "rs": []}
    rata = sum(rs) / n
    var = sum((r - rata) ** 2 for r in rs) / (n - 1) if n > 1 else 0
    untung = sum(r for r in rs if r > 0)
    rugi = -sum(r for r in rs if r < 0)
    return {"n": n, "menang": sum(1 for r in rs if r > 0) / n, "rata": rata,
            "se": math.sqrt(var / n) if n > 1 else 0, "pf": untung / rugi if rugi > 0 else 99.0,
            "dd": max(a["dd"], b["dd"]), "total": sum(rs), "rs": rs}


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[INFO] Dihentikan oleh pengguna.")