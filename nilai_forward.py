#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Penilai Forward-Log
===================
Membaca kandidat_log.csv (ditulis otomatis oleh bot_screener.py setiap jam),
lalu menilai hasil setiap kandidat dari candle 15m SESUDAH sinyal, dengan
aturan entry/SL/TP yang SAMA PERSIS dengan backtest.py.

Kandidat yang muncul berulang (🔁) tidak dihitung dua kali: satu koin hanya
punya satu trade aktif, sinyal berikutnya diabaikan sampai trade itu selesai.

Hasil yang sudah dinilai disimpan di kandidat_hasil.csv, jadi saat dijalankan
lagi hanya kandidat baru yang perlu mengambil data dari Bybit.

Jalankan dari Termux (WARP menyala kalau pakai data seluler):
  python nilai_forward.py
  python nilai_forward.py --min-skor 5 --tp2 2.0   (pilihan sama seperti backtest.py)

Catatan: kandidat_hasil.csv menyimpan hasil per aturan. Kalau aturan diubah,
hapus dulu file itu (rm kandidat_hasil.csv) supaya semua dinilai ulang.
"""

import argparse
import csv
import os
import sys
import time

import backtest as bt
from backtest import MENIT_15

FOLDER = os.path.dirname(os.path.abspath(__file__))
FILE_LOG = os.path.join(FOLDER, "kandidat_log.csv")
FILE_HASIL = os.path.join(FOLDER, "kandidat_hasil.csv")


def kunci(row):
    return f"{row['ts_ms']}|{row['simbol']}|{row['arah']}"


def baca_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser(description="Nilai hasil kandidat_log.csv", add_help=False)
    ap.add_argument("--bantuan", "-h", "--help", action="help", help="tampilkan semua pilihan")
    bt.tambah_pilihan_trade(ap)
    bt.terapkan_pilihan_trade(ap.parse_args())
    if bt.MODE_ENTRY != "atr":
        print("[INFO] nilai_forward.py baru mendukung --entry atr. Mode fibo hanya untuk backtest.py/gerbang.py.")
        sys.exit(1)
    horizon_ms = (bt.ENTRY_BERLAKU_15M + bt.MAX_TAHAN_15M + 1) * MENIT_15

    log = baca_csv(FILE_LOG)
    if not log:
        print(f"[INFO] {FILE_LOG} belum ada atau kosong. Biarkan bot jalan dulu beberapa jam.")
        return

    cache = {kunci(r): r for r in baca_csv(FILE_HASIL)}
    sekarang = int(time.time() * 1000)
    log.sort(key=lambda r: (int(r["ts_ms"]), -int(r["skor"])))

    sibuk_sampai, hasil_semua, menunggu, dilewati = {}, [], 0, 0
    for row in log:
        ts, simbol, arah = int(row["ts_ms"]), row["simbol"], row["arah"]
        if int(row["skor"]) < bt.bot.MIN_SKOR:
            continue
        if ts < sibuk_sampai.get(simbol, 0):
            dilewati += 1                              # koin masih punya trade aktif
            continue

        k = kunci(row)
        if k in cache and cache[k]["hasil"] != "DATA_KURANG":
            h = cache[k]
            hasil = {"hasil": h["hasil"], "r": float(h["r"]),
                     "ts_selesai": int(h["ts_selesai"]) if h["ts_selesai"] else None}
        else:
            if ts + horizon_ms > sekarang:
                menunggu += 1                          # belum cukup waktu untuk dinilai
                sibuk_sampai[simbol] = ts + horizon_ms
                continue
            candle = bt.ambil_kline(simbol, 15, ts, ts + horizon_ms)
            if candle is None:
                print(f"[GAGAL] Data {simbol} tidak bisa diambil. Cek internet/WARP.")
                sys.exit(1)
            candle = [c for c in candle if c["ts"] >= ts]
            rencana = bt.rencana_trade(arah, float(row["harga_ref"]), float(row["atr1h"]))
            hasil = bt.simulasi_trade(arah, rencana, candle)
            time.sleep(0.2)

        if hasil["ts_selesai"]:
            sibuk_sampai[simbol] = hasil["ts_selesai"]
        hasil_semua.append({
            **row, **hasil,
            "skor": int(row["skor"]),
            "pump": "naik" in row.get("peringatan", "") or "turun" in row.get("peringatan", ""),
        })

    kolom = list(log[0].keys()) + ["hasil", "r", "ts_selesai"]
    with open(FILE_HASIL, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=kolom, extrasaction="ignore")
        w.writeheader()
        w.writerows(hasil_semua)

    print(f"\n=== FORWARD-LOG | {len(log)} baris di log ===")
    print(f"[INFO] Dinilai: {len(hasil_semua)} | menunggu candle: {menunggu} | "
          f"diabaikan (koin masih aktif / 🔁): {dilewati}")
    if hasil_semua:
        bt.laporan(hasil_semua, "HASIL FORWARD-LOG")
    print(f"\n[OK] Detail disimpan di {FILE_HASIL}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[INFO] Dihentikan oleh pengguna.")