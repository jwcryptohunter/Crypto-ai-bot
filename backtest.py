#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backtest Screener Bybit
=======================
Memutar ulang aturan skor bot_screener.py pada data historis Bybit,
lalu mensimulasikan trade dengan aturan mekanis:

  1. Sinyal muncul saat candle 1 jam tutup (sama seperti bot jalan di menit :01)
  2. Entry LIMIT retest: harga ref -/+ ENTRY_PULLBACK_ATR x ATR1h,
     berlaku ENTRY_BERLAKU_15M candle 15m. Kalau tidak tersentuh = batal.
  3. SL  = entry -/+ SL_ATR x ATR1h  (1R)
  4. TP1 = TP1_R x R (tutup PORSI_TP1 posisi), lalu SL sisa digeser ke breakeven
  5. TP2 = TP2_R x R untuk sisa posisi
  6. Batas waktu: posisi ditutup di harga pasar setelah MAX_TAHAN_15M candle
  7. Biaya: entry limit & TP = maker, SL/BE/time-stop = taker + slippage

Aturan konservatif: kalau SL dan TP tersentuh di candle 15m yang sama,
dianggap SL lebih dulu. Satu koin hanya boleh punya satu trade aktif.

Hasil disajikan dalam R (kelipatan risiko), dikelompokkan per skor (4/5),
arah, dan ada/tidaknya peringatan pump.

Yang TIDAK ikut diuji: berita/makro, dan peringatan funding
(data funding historis per jam tidak dipakai).

Butuh bot_screener.py di folder yang sama. Jalankan dari HP (Termux + WARP),
karena Bybit memblokir server GitHub Actions.

Contoh:
  python backtest.py                     -> 30 hari, 40 koin teramai
  python backtest.py --hari 60 --koin 20
  python backtest.py --simbol BTCUSDT,ETHUSDT,SOLUSDT
  python backtest.py --min-skor 5        -> hanya sinyal skor 5/5
  python backtest.py --mundur 30         -> 30 hari SEBELUM 30 hari terakhir (uji periode lain)
  python backtest.py --min-atr 0.5       -> bandingkan dengan batas ATR lama
  python backtest.py --tp1 1.0 --tp2 2.0 --tahan 16 --sl-atr 1.5
  python backtest.py --entry fibo        -> entry metode Fibo Pullback (lihat di bawah)
  python backtest.py --bantuan           -> semua pilihan

MODE ENTRY FIBO PULLBACK (--entry fibo), dari video mentor Mancing Dollar:
  - Kandidat tetap dari checklist bot (tren, BTC, momentum, volume)
  - Swing terakhir di candle 15m (FIB_LIHAT_15M candle ke belakang):
      LONG : swing low -> swing high, SHORT: swing high -> swing low
  - Zona entry fib 0.5-0.618, batal kalau candle TUTUP melewati 0.786
  - Pemicu: pin bar atau engulfing searah setup yang menyentuh zona
    (rumus sama dengan pantau.py). Entry di harga close candle pemicu.
  - SL: di luar ekor candle pemicu, minimal satu level di bawah entry
    (entry di atas 0.618 -> SL di luar 0.618; di bawahnya -> di luar 0.786)
  - TP1 = swing (level 0), TP2 = ekstensi 1.272; manajemen sama (50/50, BE)
  - Setup dilewati kalau R:R ke TP1 di bawah MIN_RR, atau harga membuat
    high/low baru sebelum menyentuh zona (struktur berubah)
"""

import argparse
import bisect
import csv
import json
import os
import sys
import time

try:
    import bot_screener as bot          # nama file bot di Termux
except ImportError:
    import signal_bot as bot            # nama lain yang pernah dipakai di repo

# ------------------------------------------------------------
# PARAMETER SIMULASI (silakan diubah)
# ------------------------------------------------------------
# Nilai default disesuaikan dengan cara trade selama ini (dari jurnal:
# SUI, DOT, AAVE, BTC, PENDLE, STRK): TP1 ~1.3R, TP2 ~3R, tahan sampai ~5 jam,
# satu order limit + TP parsial 50/50 + SL ke breakeven setelah TP1.
# Semua bisa diubah lewat pilihan perintah (lihat --bantuan).
ENTRY_PULLBACK_ATR = 0.3    # limit dipasang 0.3 x ATR1h di bawah (long) / di atas (short) harga ref
ENTRY_BERLAKU_15M = 4       # limit berlaku 4 candle 15m (1 jam, sampai scan berikutnya)
SL_ATR = 1.0                # jarak SL = 1 x ATR1h
TP1_R = 1.3                 # TP1 di 1.3R
TP2_R = 3.0                 # TP2 di 3R
PORSI_TP1 = 0.5             # 50% ditutup di TP1, sisa 50% ke TP2
MAX_TAHAN_15M = 20          # maksimal tahan 5 jam (20 x 15m), lalu tutup di harga pasar
BIAYA_MAKER = 0.0002        # 0.02%: entry limit & TP limit
BIAYA_TAKER = 0.00055       # 0.055%: SL, breakeven, dan tutup karena waktu habis (order pasar/stop)
SLIPPAGE = 0.0005           # 0.05% merugikan untuk exit stop/market (SL, BE, time-stop)

# --- Mode entry Fibo Pullback (--entry fibo) ---
MODE_ENTRY = "atr"          # "atr" = limit pullback ATR (lama), "fibo" = Fibo Pullback
FIB_LIHAT_15M = 48          # cari swing di 48 candle 15m terakhir (12 jam)
FIB_TUNGGU_15M = 16         # tunggu zona + pemicu maksimal 16 candle 15m (4 jam)
FIB_MIN_RENTANG_ATR = 1.5   # swing minimal 1.5 x ATR1h (swing kecil diabaikan)
FIB_TP2_EKSTENSI = 0.272    # TP2 = 1.272 dari rentang swing
FIB_BUFFER = 0.001          # SL diberi jarak 0.1% di luar level/ekor
MIN_RR = 1.0                # lewati setup kalau R:R ke TP1 < 1

IKUTI_BATAS_KANDIDAT = True # True = hanya top JUMLAH_KANDIDAT per arah per jam (seperti Telegram)
MIN_SINYAL_DIPERCAYA = 100  # di bawah ini hasil diberi peringatan

JENDELA = 200               # jumlah candle yang dipakai bot (sama dengan live)
MENIT_15 = 15 * 60_000
JAM_1 = 60 * 60_000
FOLDER = os.path.dirname(os.path.abspath(__file__))
FOLDER_CACHE = os.path.join(FOLDER, "backtest_cache")
UMUR_CACHE_DETIK = 6 * 3600


# ============================================================
# 1. AMBIL CANDLE HISTORIS (dengan timestamp)
# ============================================================
def ambil_kline(simbol, interval_menit, mulai_ms, akhir_ms):
    """
    Ambil candle Bybit dari mulai_ms sampai akhir_ms (UTC ms), urut lama -> baru.
    Hanya candle yang SUDAH TUTUP. Mengembalikan list dict atau None kalau gagal.
    """
    durasi = interval_menit * 60_000
    sekarang = int(time.time() * 1000)
    hasil = {}
    end = akhir_ms
    for _ in range(50):                               # pengaman agar tidak loop tanpa akhir
        r = bot.bybit_get("/v5/market/kline", {
            "category": "linear", "symbol": simbol,
            "interval": str(interval_menit), "end": end, "limit": 1000,
        })
        if r is None:
            return None
        baris = r.get("list", [])
        if not baris:
            break
        for k in baris:
            try:
                ts = int(k[0])
                hasil[ts] = {"ts": ts, "open": float(k[1]), "high": float(k[2]),
                             "low": float(k[3]), "close": float(k[4]), "volume": float(k[5])}
            except (IndexError, TypeError, ValueError):
                continue
        tertua = min(int(k[0]) for k in baris)
        if tertua <= mulai_ms or len(baris) < 1000:
            break
        end = tertua - 1
        time.sleep(bot.JEDA_REQUEST)
    return [c for ts, c in sorted(hasil.items())
            if ts >= mulai_ms and ts + durasi <= min(akhir_ms, sekarang)]


def ambil_kline_cache(simbol, interval_menit, mulai_ms, akhir_ms):
    """Sama seperti ambil_kline, tapi disimpan ke folder cache (berlaku 6 jam)."""
    os.makedirs(FOLDER_CACHE, exist_ok=True)
    path = os.path.join(FOLDER_CACHE, f"{simbol}_{interval_menit}_{mulai_ms}_{akhir_ms}.json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < UMUR_CACHE_DETIK:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    data = ambil_kline(simbol, interval_menit, mulai_ms, akhir_ms)
    if data:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    return data


# ============================================================
# 2. SIMULASI SATU TRADE (dipakai juga oleh nilai_forward.py)
# ============================================================
def rencana_trade(arah, harga_ref, atr1h):
    """Hitung harga entry, SL, TP1, TP2 dari harga ref dan ATR 1 jam."""
    s = 1 if arah == "LONG" else -1
    entry = harga_ref - s * ENTRY_PULLBACK_ATR * atr1h
    risiko = SL_ATR * atr1h
    return {
        "entry": entry,
        "sl": entry - s * risiko,
        "tp1": entry + s * TP1_R * risiko,
        "tp2": entry + s * TP2_R * risiko,
    }


def simulasi_trade(arah, rencana, candle_sesudah):
    """
    Simulasikan satu trade pada candle 15m SESUDAH sinyal.
    Mengembalikan dict: hasil, r (net setelah biaya), ts_selesai.
    hasil: TIDAK_TERISI / SL / TP1_BE / TP1_WAKTU / TP2 / WAKTU / DATA_KURANG
    """
    s = 1 if arah == "LONG" else -1
    entry, sl, tp1, tp2 = rencana["entry"], rencana["sl"], rencana["tp1"], rencana["tp2"]
    risiko = abs(entry - sl)
    if risiko <= 0:
        return {"hasil": "DATA_KURANG", "r": 0.0, "ts_selesai": None}

    def kena_bawah(c, harga):   # harga tersentuh ke arah merugikan (long: turun)
        return c["low"] <= harga if s == 1 else c["high"] >= harga

    def kena_atas(c, harga):    # harga tersentuh ke arah menguntungkan
        return c["high"] >= harga if s == 1 else c["low"] <= harga

    def slip(harga):            # exit stop/market lebih buruk karena slippage
        return harga * (1 - s * SLIPPAGE)

    exits = []                  # (porsi, harga_exit, tarif_biaya)

    def selesai(hasil, ts):
        pnl = sum(p * s * (h - entry) for p, h, _ in exits)
        biaya = BIAYA_MAKER * entry + sum(p * h * f for p, h, f in exits)
        return {"hasil": hasil, "r": round((pnl - biaya) / risiko, 4), "ts_selesai": ts}

    # Fase 1: menunggu limit terisi
    i_isi = None
    for i, c in enumerate(candle_sesudah[:ENTRY_BERLAKU_15M]):
        if kena_bawah(c, entry):
            i_isi = i
            break
    if i_isi is None:
        if len(candle_sesudah) < ENTRY_BERLAKU_15M:
            return {"hasil": "DATA_KURANG", "r": 0.0, "ts_selesai": None}
        return {"hasil": "TIDAK_TERISI", "r": 0.0,
                "ts_selesai": candle_sesudah[ENTRY_BERLAKU_15M - 1]["ts"] + MENIT_15}

    c = candle_sesudah[i_isi]
    if kena_bawah(c, sl):       # terisi lalu langsung kena SL di candle yang sama (konservatif)
        exits.append((1.0, slip(sl), BIAYA_TAKER))
        return selesai("SL", c["ts"] + MENIT_15)

    # Fase 2: posisi terbuka
    return kelola_posisi(arah, rencana, candle_sesudah, i_isi + 1, BIAYA_MAKER)


def kelola_posisi(arah, rencana, candle, i_mulai, biaya_entry):
    """
    Kelola posisi yang sudah terisi mulai candle[i_mulai]: SL, TP1 parsial
    + SL ke breakeven, TP2, dan batas waktu. Dipakai mode ATR dan Fibo.
    """
    s = 1 if arah == "LONG" else -1
    entry, sl, tp1, tp2 = rencana["entry"], rencana["sl"], rencana["tp1"], rencana["tp2"]
    risiko = abs(entry - sl)
    exits = []

    def kena_bawah(c, harga):
        return c["low"] <= harga if s == 1 else c["high"] >= harga

    def kena_atas(c, harga):
        return c["high"] >= harga if s == 1 else c["low"] <= harga

    def slip(harga):
        return harga * (1 - s * SLIPPAGE)

    def selesai(hasil, ts):
        pnl = sum(p * s * (h - entry) for p, h, _ in exits)
        biaya = biaya_entry * entry + sum(p * h * f for p, h, f in exits)
        return {"hasil": hasil, "r": round((pnl - biaya) / risiko, 4), "ts_selesai": ts}

    sisa, sl_aktif, tp1_kena = 1.0, sl, False
    akhir = i_mulai + MAX_TAHAN_15M
    if len(candle) < akhir:
        return {"hasil": "DATA_KURANG", "r": 0.0, "ts_selesai": None}
    for c in candle[i_mulai:akhir]:
        if kena_bawah(c, sl_aktif):                     # SL dicek dulu (konservatif)
            exits.append((sisa, slip(sl_aktif), BIAYA_TAKER))
            return selesai("TP1_BE" if tp1_kena else "SL", c["ts"] + MENIT_15)
        if not tp1_kena and kena_atas(c, tp1):
            exits.append((PORSI_TP1, tp1, BIAYA_MAKER))
            sisa -= PORSI_TP1
            tp1_kena, sl_aktif = True, entry            # SL sisa ke breakeven
            continue                                    # TP2 baru dicek candle berikutnya
        if tp1_kena and kena_atas(c, tp2):
            exits.append((sisa, tp2, BIAYA_MAKER))
            return selesai("TP2", c["ts"] + MENIT_15)

    terakhir = candle[akhir - 1]
    exits.append((sisa, slip(terakhir["close"]), BIAYA_TAKER))
    return selesai("TP1_WAKTU" if tp1_kena else "WAKTU", terakhir["ts"] + MENIT_15)


# ------------------------------------------------------------
# MODE ENTRY FIBO PULLBACK
# ------------------------------------------------------------
def _pola():
    """Rumus pin bar & engulfing diambil dari pantau.py supaya sama persis dengan notifikasi live."""
    import pantau
    return pantau.pin_bar, pantau.engulfing


def swing_fibo(arah, c15_sebelum, atr1h):
    """
    Cari swing terakhir dari candle 15m yang sudah tutup sebelum sinyal.
    Mengembalikan dict level fib, atau None kalau tidak ada swing yang layak.
    """
    w = c15_sebelum[-FIB_LIHAT_15M:]
    if len(w) < 10:
        return None
    if arah == "LONG":
        i_ujung = max(range(len(w)), key=lambda i: w[i]["high"])      # swing high
        if i_ujung == 0:
            return None
        i_awal = min(range(i_ujung), key=lambda i: w[i]["low"])       # swing low sebelumnya
        tinggi, rendah = w[i_ujung]["high"], w[i_awal]["low"]
        level = lambda x: tinggi - (tinggi - rendah) * x
        tp2 = tinggi + (tinggi - rendah) * FIB_TP2_EKSTENSI
    else:
        i_ujung = min(range(len(w)), key=lambda i: w[i]["low"])       # swing low
        if i_ujung == 0:
            return None
        i_awal = max(range(i_ujung), key=lambda i: w[i]["high"])      # swing high sebelumnya
        tinggi, rendah = w[i_awal]["high"], w[i_ujung]["low"]
        level = lambda x: rendah + (tinggi - rendah) * x
        tp2 = rendah - (tinggi - rendah) * FIB_TP2_EKSTENSI
    if tinggi - rendah < FIB_MIN_RENTANG_ATR * atr1h:
        return None
    harga = w[-1]["close"]
    batal = level(0.786)
    if (arah == "LONG" and harga <= batal) or (arah == "SHORT" and harga >= batal):
        return None                                                    # sudah tembus 0.786
    return {"l500": level(0.5), "l618": level(0.618), "l786": batal,
            "tp1": level(0.0), "tp2": tp2, "rendah": rendah, "tinggi": tinggi}


def simulasi_fibo(arah, fib, candle_sesudah, candle_sebelum_terakhir):
    """
    Tunggu zona 0.5-0.618 + candle pemicu (maks FIB_TUNGGU_15M candle),
    lalu kelola posisi. Mengembalikan (rencana, hasil).
    """
    pin_bar, engulfing = _pola()
    s = 1 if arah == "LONG" else -1
    kosong = {"entry": 0, "sl": 0, "tp1": fib["tp1"], "tp2": fib["tp2"]}
    if len(candle_sesudah) < FIB_TUNGGU_15M:
        return kosong, {"hasil": "DATA_KURANG", "r": 0.0, "ts_selesai": None}
    sentuh_zona = False
    sebelum = candle_sebelum_terakhir
    for i, c in enumerate(candle_sesudah[:FIB_TUNGGU_15M]):
        ts_tutup = c["ts"] + MENIT_15
        if (s == 1 and c["close"] < fib["l786"]) or (s == -1 and c["close"] > fib["l786"]):
            return kosong, {"hasil": "TIDAK_TERISI", "r": 0.0, "ts_selesai": ts_tutup}   # batal
        if not sentuh_zona and ((s == 1 and c["high"] > fib["tp1"]) or (s == -1 and c["low"] < fib["tp1"])):
            return kosong, {"hasil": "TIDAK_TERISI", "r": 0.0, "ts_selesai": ts_tutup}   # struktur baru
        candle_di_zona = (s == 1 and c["low"] <= fib["l500"]) or (s == -1 and c["high"] >= fib["l500"])
        sentuh_zona = sentuh_zona or candle_di_zona
        if candle_di_zona and (pin_bar(c, arah) or engulfing(sebelum, c, arah)):
            entry = c["close"]
            dalam = (c["low"] <= fib["l618"]) if s == 1 else (c["high"] >= fib["l618"])
            level_sl = fib["l786"] if dalam else fib["l618"]
            if s == 1:
                sl = min(level_sl, c["low"]) * (1 - FIB_BUFFER)
            else:
                sl = max(level_sl, c["high"]) * (1 + FIB_BUFFER)
            rencana = {"entry": entry, "sl": sl, "tp1": fib["tp1"], "tp2": fib["tp2"]}
            risiko = abs(entry - sl)
            if risiko <= 0 or s * (fib["tp1"] - entry) / risiko < MIN_RR:
                return rencana, {"hasil": "TIDAK_TERISI", "r": 0.0, "ts_selesai": ts_tutup}  # R:R kurang
            return rencana, kelola_posisi(arah, rencana, candle_sesudah, i + 1, BIAYA_TAKER)
        sebelum = c
    ts = candle_sesudah[FIB_TUNGGU_15M - 1]["ts"] + MENIT_15
    return kosong, {"hasil": "TIDAK_TERISI", "r": 0.0, "ts_selesai": ts}             # tidak ada pemicu


# ============================================================
# 3. STATISTIK
# ============================================================
def ringkasan(trades, label):
    """Cetak satu baris statistik untuk sekelompok trade."""
    semua = [t for t in trades if t["hasil"] != "DATA_KURANG"]
    terisi = [t for t in semua if t["hasil"] != "TIDAK_TERISI"]
    n = len(terisi)
    if not semua:
        return
    if n == 0:
        print(f"  {label:<26} sinyal {len(semua):>4} | tidak ada yang terisi")
        return
    rs = [t["r"] for t in terisi]
    menang = sum(1 for r in rs if r > 0)
    untung = sum(r for r in rs if r > 0)
    rugi = -sum(r for r in rs if r < 0)
    pf = untung / rugi if rugi > 0 else float("inf")
    puncak = kum = dd = 0.0
    for r in rs:
        kum += r
        puncak = max(puncak, kum)
        dd = max(dd, puncak - kum)
    tanda = "" if n >= MIN_SINYAL_DIPERCAYA else "  ⚠️ <100 trade, belum bisa dipercaya"
    print(f"  {label:<26} sinyal {len(semua):>4} | terisi {n:>4} ({n / len(semua):.0%}) | "
          f"menang {menang / n:.0%} | rata2 {sum(rs) / n:+.2f}R | total {sum(rs):+.1f}R | "
          f"PF {pf:.2f} | maxDD {dd:.1f}R{tanda}")


def laporan(trades, judul="HASIL BACKTEST"):
    print("\n" + "=" * 70)
    print(f"{judul} (dalam R, sudah termasuk biaya & slippage)")
    print("=" * 70)
    ringkasan(trades, "SEMUA")
    print("\nPer skor:")
    for skor in sorted({t["skor"] for t in trades}, reverse=True):
        ringkasan([t for t in trades if t["skor"] == skor], f"Skor {skor}/5")
    print("\nPer skor & arah:")
    for skor in sorted({t["skor"] for t in trades}, reverse=True):
        for arah in ("LONG", "SHORT"):
            ringkasan([t for t in trades if t["skor"] == skor and t["arah"] == arah],
                      f"Skor {skor}/5 {arah}")
    print("\nPeringatan pump/dump 24j:")
    ringkasan([t for t in trades if not t["pump"]], "Tanpa ⚠️ pump")
    ringkasan([t for t in trades if t["pump"]], "Dengan ⚠️ pump")

    print("\nRincian hasil (semua sinyal):")
    hitung = {}
    for t in trades:
        hitung[t["hasil"]] = hitung.get(t["hasil"], 0) + 1
    for k in ("TP2", "TP1_BE", "TP1_WAKTU", "WAKTU", "SL", "TIDAK_TERISI", "DATA_KURANG"):
        if k in hitung:
            print(f"  {k:<13} {hitung[k]}")
    print("\nCatatan: 'menang' = R bersih > 0. TP1_BE biasanya sedikit positif "
          "(untung TP1 dikurangi biaya).")


# ============================================================
# 4. REPLAY SINYAL
# ============================================================
def peta_btc(c1h_btc):
    """ts tutup candle -> True kalau BTC 1h di atas EMA50 (aturan bot)."""
    hasil = {}
    for k in range(JENDELA - 1, len(c1h_btc)):
        w = [c["close"] for c in c1h_btc[k - JENDELA + 1:k + 1]]
        hasil[c1h_btc[k]["ts"] + JAM_1] = w[-1] > bot.ema(w, 50)[-1]
    return hasil


def sinyal_koin(simbol, c1h, c15, btc, mulai_periode):
    """Putar ulang checklist bot setiap kali candle 1 jam tutup."""
    tutup15 = [c["ts"] + MENIT_15 for c in c15]
    hasil = []
    for k in range(max(JENDELA - 1, 24), len(c1h)):
        T = c1h[k]["ts"] + JAM_1                      # waktu candle 1 jam tutup
        if T < mulai_periode or T not in btc:
            continue
        j = bisect.bisect_right(tutup15, T)           # jumlah candle 15m yang sudah tutup di T
        if j < JENDELA:
            continue
        ind = bot.ringkas_indikator(c1h[k - JENDELA + 1:k + 1], c15[j - JENDELA:j])
        if ind["atr_persen"] < bot.MIN_ATR_PERSEN or ind["atr1h"] <= 0:
            continue
        change24 = (c1h[k]["close"] / c1h[k - 24]["close"] - 1) * 100
        for arah in ("LONG", "SHORT"):
            skor, alasan = bot.nilai_checklist(ind, arah, btc[T])
            if skor < bot.MIN_SKOR:
                continue
            pump = (arah == "LONG" and change24 >= bot.BATAS_PUMP_24J) or \
                   (arah == "SHORT" and change24 <= -bot.BATAS_PUMP_24J)
            hasil.append({"T": T, "simbol": simbol, "arah": arah, "skor": skor,
                          "harga_ref": ind["harga"], "atr1h": ind["atr1h"],
                          "rasio_vol": ind["rasio_vol"], "change24": change24,
                          "pump": pump, "alasan": ", ".join(alasan), "i15": j})
    return hasil


def pilih_top_per_jam(sinyal):
    """Hanya top JUMLAH_KANDIDAT per arah per jam, dengan urutan yang sama seperti bot."""
    grup = {}
    for s in sinyal:
        grup.setdefault((s["T"], s["arah"]), []).append(s)
    terpilih = []
    for daftar in grup.values():
        daftar.sort(key=lambda s: (s["skor"], not s["pump"], s["rasio_vol"]), reverse=True)
        terpilih.extend(daftar[:bot.JUMLAH_KANDIDAT])
    return terpilih


def daftar_koin(jumlah):
    """Koin teramai SAAT INI (ada bias: koin yang dulu ramai tapi sekarang sepi tidak ikut)."""
    tickers = bot.ambil_tickers()
    if not tickers:
        return None
    sembunyi = bot.simbol_disembunyikan()
    likuid = [t for t in tickers
              if t["turnover"] >= bot.MIN_TURNOVER_24H and t["simbol"] not in sembunyi]
    likuid.sort(key=lambda t: t["turnover"], reverse=True)
    return [t["simbol"] for t in likuid[:jumlah]]


# ============================================================
# 5. PILIHAN PERINTAH (dipakai juga oleh nilai_forward.py)
# ============================================================
def tambah_pilihan_trade(ap):
    """Pilihan aturan trade yang bisa diubah tanpa mengedit file."""
    ap.add_argument("--min-skor", type=int, default=None, help="skor minimal sinyal (default: sama dengan bot, 4)")
    ap.add_argument("--min-atr", type=float, default=None, help="ATR 1h minimal dalam persen (default: sama dengan bot)")
    ap.add_argument("--pullback", type=float, default=ENTRY_PULLBACK_ATR, help="jarak limit entry dalam ATR1h")
    ap.add_argument("--sl-atr", type=float, default=SL_ATR, help="jarak SL dalam ATR1h")
    ap.add_argument("--tp1", type=float, default=TP1_R, help="TP1 dalam R")
    ap.add_argument("--tp2", type=float, default=TP2_R, help="TP2 dalam R")
    ap.add_argument("--tahan", type=int, default=MAX_TAHAN_15M, help="maksimal tahan, jumlah candle 15m")
    ap.add_argument("--maker", type=float, default=BIAYA_MAKER * 100, help="biaya maker dalam persen")
    ap.add_argument("--taker", type=float, default=BIAYA_TAKER * 100, help="biaya taker dalam persen")
    ap.add_argument("--entry", choices=("atr", "fibo"), default=MODE_ENTRY,
                    help="cara entry: atr (limit pullback ATR) atau fibo (Fibo Pullback)")
    ap.add_argument("--fib-lihat", type=int, default=FIB_LIHAT_15M, help="fibo: candle 15m untuk mencari swing")
    ap.add_argument("--fib-tunggu", type=int, default=FIB_TUNGGU_15M, help="fibo: maksimal tunggu zona+pemicu (candle 15m)")
    ap.add_argument("--min-rr", type=float, default=MIN_RR, help="fibo: R:R minimal ke TP1")


def terapkan_pilihan_trade(arg):
    global ENTRY_PULLBACK_ATR, SL_ATR, TP1_R, TP2_R, MAX_TAHAN_15M, BIAYA_MAKER, BIAYA_TAKER
    global MODE_ENTRY, FIB_LIHAT_15M, FIB_TUNGGU_15M, MIN_RR
    MODE_ENTRY = getattr(arg, "entry", MODE_ENTRY)
    FIB_LIHAT_15M = getattr(arg, "fib_lihat", FIB_LIHAT_15M)
    FIB_TUNGGU_15M = getattr(arg, "fib_tunggu", FIB_TUNGGU_15M)
    MIN_RR = getattr(arg, "min_rr", MIN_RR)
    ENTRY_PULLBACK_ATR, SL_ATR = arg.pullback, arg.sl_atr
    TP1_R, TP2_R, MAX_TAHAN_15M = arg.tp1, arg.tp2, arg.tahan
    BIAYA_MAKER, BIAYA_TAKER = arg.maker / 100, arg.taker / 100
    if arg.min_skor is not None:
        bot.MIN_SKOR = arg.min_skor
    if arg.min_atr is not None:
        bot.MIN_ATR_PERSEN = arg.min_atr
    print(f"[ATURAN] skor >= {bot.MIN_SKOR} | ATR >= {bot.MIN_ATR_PERSEN}% | entry limit {ENTRY_PULLBACK_ATR} ATR | "
          f"SL {SL_ATR} ATR | TP1 {TP1_R}R ({PORSI_TP1:.0%}) | TP2 {TP2_R}R | "
          f"tahan {MAX_TAHAN_15M * 15 // 60}j{MAX_TAHAN_15M * 15 % 60:02d}m | "
          f"maker {BIAYA_MAKER * 100:.3f}% taker {BIAYA_TAKER * 100:.3f}%")
    if MODE_ENTRY == "fibo":
        print(f"[ATURAN] ENTRY FIBO: swing {FIB_LIHAT_15M} candle 15m (min {FIB_MIN_RENTANG_ATR} ATR) | "
              f"zona 0.5-0.618 + pin bar/engulfing | batal close lewat 0.786 | tunggu maks "
              f"{FIB_TUNGGU_15M * 15 // 60}j | TP1 swing, TP2 1.272 | R:R min {MIN_RR} "
              f"(angka entry limit/SL/TP ATR di atas tidak dipakai)")


# ============================================================
# 6. PROGRAM UTAMA
# ============================================================
def main():
    ap = argparse.ArgumentParser(description="Backtest aturan skor bot_screener",
                                 add_help=False)
    ap.add_argument("--bantuan", "-h", "--help", action="help", help="tampilkan semua pilihan")
    ap.add_argument("--hari", type=int, default=30, help="periode backtest (hari)")
    ap.add_argument("--koin", type=int, default=40, help="jumlah koin teramai")
    ap.add_argument("--simbol", default="", help="daftar simbol, pisahkan koma")
    ap.add_argument("--mundur", type=int, default=0,
                    help="geser periode ke belakang sekian hari (uji periode lain yang tidak tumpang tindih)")
    tambah_pilihan_trade(ap)
    arg = ap.parse_args()

    # Batas akhir dibulatkan ke 6 jam supaya cache bisa dipakai ulang
    # (sebelumnya berubah tiap 15 menit sehingga cache jarang terpakai)
    enam_jam = 6 * JAM_1
    sekarang = int(time.time() * 1000) // enam_jam * enam_jam - arg.mundur * 24 * JAM_1
    mulai_periode = sekarang - arg.hari * 24 * JAM_1
    pemanasan = (JENDELA + 30) * JAM_1                # candle tambahan untuk indikator
    mulai_data = mulai_periode - pemanasan

    from datetime import datetime
    tgl = lambda ms: datetime.fromtimestamp(ms / 1000, bot.WIB).strftime("%d %b %Y")
    print(f"\n=== BACKTEST SCREENER | {arg.hari} hari: {tgl(mulai_periode)} - {tgl(sekarang)} ===")
    terapkan_pilihan_trade(arg)
    if arg.simbol:
        koin = [s.strip().upper() for s in arg.simbol.split(",") if s.strip()]
    else:
        koin = daftar_koin(arg.koin)
        if not koin:
            print("[GAGAL] Tidak bisa ambil daftar koin dari Bybit. Cek internet/WARP.")
            sys.exit(1)
    print(f"[INFO] {len(koin)} koin: {', '.join(koin[:10])}{' ...' if len(koin) > 10 else ''}")

    c1h_btc = ambil_kline_cache("BTCUSDT", 60, mulai_data, sekarang)
    if not c1h_btc:
        print("[GAGAL] Data BTC tidak bisa diambil.")
        sys.exit(1)
    btc = peta_btc(c1h_btc)

    semua_sinyal, data15 = [], {}
    for n, simbol in enumerate(koin, 1):
        c1h = ambil_kline_cache(simbol, 60, mulai_data, sekarang)
        c15 = ambil_kline_cache(simbol, 15, mulai_data, sekarang)
        if not c1h or not c15 or len(c1h) < JENDELA + 24:
            print(f"  [{n:>2}] {simbol:<14} data kurang, dilewati")
            continue
        data15[simbol] = c15
        s = sinyal_koin(simbol, c1h, c15, btc, mulai_periode)
        semua_sinyal.extend(s)
        print(f"  [{n:>2}] {simbol:<14} {len(s)} sinyal")

    if IKUTI_BATAS_KANDIDAT:
        semua_sinyal = pilih_top_per_jam(semua_sinyal)
    semua_sinyal.sort(key=lambda s: (s["T"], -s["skor"]))

    # Simulasi kronologis, satu trade aktif per koin
    sibuk_sampai, trades, tanpa_swing = {}, [], 0
    for s in semua_sinyal:
        if s["T"] < sibuk_sampai.get(s["simbol"], 0):
            continue
        c15 = data15[s["simbol"]]
        if MODE_ENTRY == "fibo":
            fib = swing_fibo(s["arah"], c15[:s["i15"]], s["atr1h"])
            if fib is None:
                tanpa_swing += 1
                continue
            rencana, hasil = simulasi_fibo(s["arah"], fib, c15[s["i15"]:], c15[s["i15"] - 1])
        else:
            rencana = rencana_trade(s["arah"], s["harga_ref"], s["atr1h"])
            hasil = simulasi_trade(s["arah"], rencana, c15[s["i15"]:])
        if hasil["ts_selesai"]:
            sibuk_sampai[s["simbol"]] = hasil["ts_selesai"]
        trades.append({**s, **rencana, **hasil})

    if MODE_ENTRY == "fibo":
        print(f"\n[INFO] Mode Fibo: {tanpa_swing} sinyal dilewati karena tidak ada swing yang layak.")
    if not trades:
        print("\n[INFO] Tidak ada sinyal pada periode ini.")
        return
    laporan(trades)

    path = os.path.join(FOLDER, "backtest_trades.csv")
    kolom = ["T", "simbol", "arah", "skor", "pump", "change24", "harga_ref", "atr1h",
             "entry", "sl", "tp1", "tp2", "hasil", "r", "ts_selesai", "alasan"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=kolom, extrasaction="ignore")
        w.writeheader()
        w.writerows(trades)
    print(f"\n[OK] Detail setiap trade disimpan di {path}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[INFO] Dihentikan oleh pengguna.")