#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bot Screener Koin Futures Bybit
===============================
Tugas bot: MEMILIH koin yang layak dipantau. Untuk skor 5/5 bot juga
menghitung draft setup, tapi keputusan entry tetap dari cek chart manual.

Alur:
  1. Ambil semua pair USDT perpetual dari Bybit (API publik, tanpa key)
  2. Saring koin yang likuid (turnover 24 jam besar)
  3. Ambil candle 1h & 15m, hitung EMA, RSI, ATR, volume
  4. Nilai tiap koin dengan checklist 5 poin, untuk arah LONG dan SHORT
  5. Kirim daftar kandidat terbaik ke Telegram
  6. Khusus kandidat skor 5/5: hitung DRAFT SETUP (aturan metode v0.6:
     searah bias harian, konfluensi 4h, fib 0.5-0.618, SL di luar 0.786 + 0.5 ATR,
     R:R TP2 >= 2, qty risiko 0.5%) lalu kirim sebagai pesan terpisah,
     lengkap dengan perintah /pantau siap salin. Dicatat di draft_log.csv.
     Draft tetap dicek manual di chart sebelum entry.

Hanya pakai library bawaan Python (tidak perlu pip install).

Cara menjalankan:
  python bot_screener.py          -> jalan SEKALI (untuk tes)
  python bot_screener.py --loop   -> jalan OTOMATIS tiap jam (menit ke-1)
  Saldo untuk hitung qty draft: export SALDO_USDT=300 (di ~/.bashrc), default 300.
"""

import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# Zona waktu WIB (UTC+7). Server GitHub/Codespace memakai UTC,
# jadi jam di pesan harus dikonversi supaya sesuai jam Indonesia.
WIB = timezone(timedelta(hours=7))


def jam_wib():
    return datetime.now(WIB).strftime("%Y-%m-%d %H:%M WIB")

# ------------------------------------------------------------
# PERSIAPAN TERMINAL (UTF-8 supaya emoji tidak error di Windows)
# ------------------------------------------------------------
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ------------------------------------------------------------
# KONFIGURASI TELEGRAM (dari environment variables)
# ------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# ------------------------------------------------------------
# KONFIGURASI SCREENER (silakan diubah)
# ------------------------------------------------------------
# Domain API Bybit. Kalau domain pertama diblokir provider internet,
# bot otomatis mencoba domain cadangan resmi Bybit.
BYBIT_DOMAINS = ["https://api.bybit.com", "https://api.bytick.com"]

MIN_TURNOVER_24H = 20_000_000   # minimal nilai transaksi 24 jam (USD)
MAX_KOIN_DICEK = 40             # cek 40 koin teramai saja (hemat waktu)
MIN_ATR_PERSEN = 0.5            # minimal gerak rata-rata per candle 1h (%)
                                # (backtest gabungan 60 hari: ATR <1% dan >=1% sama-sama sekitar -0.05R)
VOL_KUAT = 2.5                  # volume 15m >= 2.5x rata-rata diberi tanda 🔥 (info saja)
MIN_SKOR = 4                    # hanya tampilkan kandidat skor >= 4 dari 5
JUMLAH_KANDIDAT = 5             # maksimal kandidat per arah (long/short)
JEDA_REQUEST = 0.15             # jeda antar request (detik)

# Kalau tidak ada kandidat sama sekali, kirim pesan ke Telegram atau tidak?
# False = diam saja (supaya tidak spam tiap jam saat jalan otomatis)
KIRIM_JIKA_KOSONG = False

# Batas peringatan (koin TETAP ditampilkan, hanya diberi tanda ⚠️)
BATAS_PUMP_24J = 25.0       # naik/turun lebih dari 25% dalam 24 jam
BATAS_FUNDING = 0.1         # funding rate di atas +0.1% atau di bawah -0.1%

# Mode otomatis (--loop): jalan tiap jam pada menit ini (WIB).
# Menit 1 = tepat setelah candle 1 jam tutup (12:01, 13:01, ...).
MENIT_JALAN = 1

# Peringatan bot bermasalah: kirim ke Telegram kalau gagal sekian kali berturut-turut
BATAS_GAGAL_BERUNTUN = 2

# Laporan "bot aktif" sekali sehari, pada jalan pertama mulai jam ini (WIB)
JAM_LAPORAN_AKTIF = 7

# File untuk mengingat hasil jalan sebelumnya (tanda BARU/ULANG, hitungan gagal)
FILE_STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screener_state.json")

# Token saham & ETF (NVDA, META, QQQ, SOXS, dll.) tidak cocok dengan checklist crypto
# (poin "arah BTC" tidak berlaku untuk saham). False = disembunyikan.
TAMPILKAN_SAHAM = False

# Jenis instrumen Bybit (symbolType) yang dianggap saham/ETF dan komoditas.
# Dicek tanpa membedakan huruf besar/kecil. Jenis lain dianggap crypto.
TIPE_SAHAM = {"stock", "etf", "xstocks"}
TIPE_KOMODITAS = {"commodities", "commodity"}
TAMPILKAN_KOMODITAS = True      # emas/perak (XAU, XAG). Ubah ke False untuk menyembunyikan

# Daftar cadangan token saham, dipakai kalau daftar resmi dari Bybit gagal diambil
CADANGAN_SAHAM = {
    "NVDAUSDT", "METAUSDT", "TSLAUSDT", "AAPLUSDT", "AMZNUSDT", "GOOGLUSDT",
    "MSFTUSDT", "COINUSDT", "MSTRUSDT", "HOODUSDT", "SNDKUSDT", "SPCXUSDT",
    "NVDLUSDT", "AMDUSDT", "NFLXUSDT", "PLTRUSDT", "CRCLUSDT",
    "QQQUSDT", "SPYUSDT", "EWYUSDT", "SOXSUSDT", "SOXLUSDT", "TQQQUSDT",
}

# Forward-log: setiap kandidat dicatat ke CSV untuk dinilai belakangan
# dengan nilai_forward.py (hasil nyata dari candle sesudah sinyal).
CATAT_KANDIDAT = True
FILE_LOG_KANDIDAT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kandidat_log.csv")
KOLOM_LOG = ["waktu_wib", "ts_ms", "simbol", "arah", "skor", "harga_ref", "harga_ticker",
             "atr1h", "change24", "funding", "rasio_vol", "ulang", "peringatan", "alasan",
             "bias_harian", "fng", "jam_ke_rilis", "rilis"]

# Konteks pasar yang ikut DICATAT di forward-log (tidak mengubah skor/sinyal).
# Dipakai saat review untuk menguji: apakah sinyal searah bias harian lebih
# sering menang, apakah SHORT saat takut ekstrem sering kena pantulan, dan
# apakah sinyal dekat jam rilis data makro lebih sering kena SL.
CATAT_KONTEKS = True
URL_FEAR_GREED = "https://api.alternative.me/fng/?limit=1"
URL_KALENDER = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]
JAM_SIMPAN_KONTEKS = 3          # F&G & kalender diambil ulang paling cepat tiap 3 jam
JAM_RILIS_DICATAT = 48          # rilis makro lebih jauh dari 48 jam tidak dicatat

# Koin yang tidak perlu dipantau (stablecoin, dll.)
KECUALIKAN = {"USDCUSDT", "USDEUSDT", "FDUSDUSDT", "DAIUSDT", "TUSDUSDT"}

# ------------------------------------------------------------
# DRAFT SETUP OTOMATIS (aturan metode v0.6) untuk kandidat skor 5/5.
# Hanya hitungan bantu: dikirim sebagai pesan terpisah, TIDAK mengubah
# skor/watchlist, dan tetap dicek manual (chart) sebelum entry.
# ------------------------------------------------------------
DRAFT_SETUP = True
DRAFT_SKOR_MIN = 5              # hanya kandidat skor 5/5
SALDO_USDT = float(os.environ.get("SALDO_USDT", "300"))   # saldo Bybit untuk hitung qty
RISIKO_PERSEN = 0.5             # risiko per trade (% saldo)
DRAFT_SWING_1H = 30             # cari swing high/low di 30 candle 1h terakhir
DRAFT_MIN_RENTANG_ATR = 1.5     # swing minimal 1.5x ATR 1h
DRAFT_SL_ATR = 0.5              # SL = level batal (fib 0.786) + 0.5 ATR 1h
DRAFT_MIN_RR = 2.0              # R:R ke TP2 (target utama) minimal 1:2
DRAFT_JAM_BERLAKU = 8           # masa berlaku perintah /pantau (jam)
DRAFT_JEDA_JAM = 6              # koin+arah yang sama tidak dikirim ulang dalam 6 jam
DRAFT_PIVOT_K = 3               # pivot 4h: lebih tinggi/rendah dari 3 candle kiri & kanan
DRAFT_MIN_SENTUHAN = 2          # S&R 4h dianggap kuat bila disentuh minimal 2 kali
FILE_LOG_DRAFT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "draft_log.csv")
KOLOM_LOG_DRAFT = ["waktu_wib", "ts_ms", "simbol", "arah", "harga", "zona_bawah", "zona_atas",
                   "batal", "sl", "tp1", "tp2", "rr_tp1", "rr_tp2", "qty", "risiko_usdt",
                   "konfluensi", "bias_harian", "peringatan"]


# ============================================================
# 1. AMBIL DATA DARI BYBIT
# ============================================================
_domain_aktif = None
_diblokir = False   # True jika Bybit menolak IP server (HTTP 403/451)


def bybit_get(path, params):
    """Panggil API publik Bybit. Coba ulang & ganti domain jika gagal."""
    global _domain_aktif, _diblokir
    domains = [_domain_aktif] if _domain_aktif else BYBIT_DOMAINS
    query = urllib.parse.urlencode(params)

    for percobaan in range(1, 4):
        for domain in domains:
            url = f"{domain}{path}?{query}"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "screener/1.0"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    data = json.loads(r.read().decode("utf-8"))
                if data.get("retCode") == 0:
                    _domain_aktif = domain          # ingat domain yang berhasil
                    return data.get("result", {})
                print(f"[ERROR] Bybit: {data.get('retMsg')} ({path})")
            except urllib.error.HTTPError as e:
                if e.code in (403, 451):
                    _diblokir = True
                    print(f"[PERINGATAN] {domain} diblokir (HTTP {e.code}), coba domain lain...")
                elif e.code == 429:
                    print("[PERINGATAN] Rate limit, tunggu 5 detik...")
                    time.sleep(5)
                else:
                    print(f"[ERROR] HTTP {e.code} dari {domain}")
            except Exception as e:
                print(f"[ERROR] {domain}: {type(e).__name__}: {e}")
        # kalau domain aktif gagal, kembali coba semua domain
        domains = BYBIT_DOMAINS
        if percobaan < 3:
            time.sleep(3)
    return None


def ambil_tickers():
    """Ambil ringkasan 24 jam semua pair futures USDT."""
    hasil = bybit_get("/v5/market/tickers", {"category": "linear"})
    if not hasil:
        return []
    daftar = []
    for t in hasil.get("list", []):
        simbol = t.get("symbol", "")
        if not simbol.endswith("USDT") or simbol in KECUALIKAN:
            continue
        try:
            daftar.append({
                "simbol": simbol,
                "harga": float(t["lastPrice"]),
                "change24": float(t["price24hPcnt"]) * 100,
                "turnover": float(t["turnover24h"]),
                "high24": float(t["highPrice24h"]),
                "low24": float(t["lowPrice24h"]),
                "funding": float(t.get("fundingRate") or 0) * 100,
            })
        except (KeyError, TypeError, ValueError):
            continue    # data tidak lengkap, lewati
    return daftar


def ambil_tipe_semua():
    """
    Ambil jenis (symbolType) semua pair futures USDT dari Bybit, huruf kecil.
    Contoh: {"NVDAUSDT": "stock", "QQQUSDT": "etf", "BTCUSDT": ""}.
    Mengembalikan None kalau gagal.
    """
    hasil, cursor = {}, ""
    for _ in range(20):                              # pengaman pagination
        param = {"category": "linear", "limit": 1000}
        if cursor:
            param["cursor"] = cursor
        r = bybit_get("/v5/market/instruments-info", param)
        if r is None:
            return None
        for i in r.get("list", []):
            if i.get("symbol"):
                hasil[i["symbol"]] = str(i.get("symbolType") or "").lower()
        cursor = r.get("nextPageCursor") or ""
        if not cursor:
            break
    return hasil


def simbol_disembunyikan():
    """Set simbol saham/ETF/komoditas yang disembunyikan sesuai pengaturan."""
    sembunyi_tipe = set()
    if not TAMPILKAN_SAHAM:
        sembunyi_tipe |= TIPE_SAHAM
    if not TAMPILKAN_KOMODITAS:
        sembunyi_tipe |= TIPE_KOMODITAS
    if not sembunyi_tipe:
        return set()
    tipe = ambil_tipe_semua()
    hasil = set(CADANGAN_SAHAM) if not TAMPILKAN_SAHAM else set()
    if tipe is None:
        print("[PERINGATAN] Jenis instrumen gagal diambil dari Bybit, pakai daftar cadangan.")
        return hasil
    return hasil | {s for s, t in tipe.items() if t in sembunyi_tipe}


def ambil_candle(simbol, interval, limit=200):
    """
    Ambil candle (urut dari lama ke baru).
    interval: "60" = 1 jam, "15" = 15 menit.
    """
    hasil = bybit_get("/v5/market/kline", {
        "category": "linear", "symbol": simbol,
        "interval": interval, "limit": limit + 1,   # +1 karena candle berjalan dibuang
    })
    if not hasil:
        return None
    # Bybit mengirim candle TERBARU dulu, dan candle pertama adalah candle
    # yang MASIH BERJALAN (belum tutup). Candle itu dibuang supaya indikator
    # hanya dihitung dari candle yang sudah final dan sinyal tidak berubah-ubah.
    baris = hasil.get("list", [])[1:]
    candle = []
    for k in reversed(baris):                   # ubah jadi urut lama -> baru
        try:
            candle.append({
                "open": float(k[1]), "high": float(k[2]),
                "low": float(k[3]), "close": float(k[4]),
                "volume": float(k[5]),
            })
        except (IndexError, TypeError, ValueError):
            continue
    return candle if len(candle) >= 60 else None


# ============================================================
# 2. INDIKATOR (dihitung manual, tanpa pandas/ta)
# ============================================================
def ema(nilai, periode):
    """Exponential Moving Average. Mengembalikan list sepanjang input."""
    k = 2 / (periode + 1)
    hasil = [nilai[0]]
    for v in nilai[1:]:
        hasil.append(v * k + hasil[-1] * (1 - k))
    return hasil


def rsi(nilai, periode=14):
    """RSI metode Wilder. Mengembalikan nilai RSI terakhir."""
    if len(nilai) <= periode:
        return 50.0
    naik = turun = 0.0
    for i in range(1, periode + 1):
        selisih = nilai[i] - nilai[i - 1]
        naik += max(selisih, 0)
        turun += max(-selisih, 0)
    rata_naik, rata_turun = naik / periode, turun / periode
    for i in range(periode + 1, len(nilai)):
        selisih = nilai[i] - nilai[i - 1]
        rata_naik = (rata_naik * (periode - 1) + max(selisih, 0)) / periode
        rata_turun = (rata_turun * (periode - 1) + max(-selisih, 0)) / periode
    if rata_turun == 0:
        return 100.0
    return 100 - 100 / (1 + rata_naik / rata_turun)


def atr(candle, periode=14):
    """Average True Range: rata-rata jarak gerak per candle."""
    tr = []
    for i in range(1, len(candle)):
        c, prev_close = candle[i], candle[i - 1]["close"]
        tr.append(max(c["high"] - c["low"],
                      abs(c["high"] - prev_close),
                      abs(c["low"] - prev_close)))
    nilai = sum(tr[:periode]) / periode
    for t in tr[periode:]:
        nilai = (nilai * (periode - 1) + t) / periode
    return nilai


def ringkas_indikator(c1h, c15):
    """Hitung semua indikator yang dipakai checklist (dari candle yang sudah tutup)."""
    close1h = [c["close"] for c in c1h]
    close15 = [c["close"] for c in c15]
    vol15 = [c["volume"] for c in c15]

    # Volume: rata-rata 3 candle 15m terakhir vs 20 candle sebelumnya
    vol_baru = sum(vol15[-3:]) / 3
    vol_lama = sum(vol15[-23:-3]) / 20 if len(vol15) >= 23 else vol_baru

    harga = close15[-1]
    atr1h = atr(c1h)
    return {
        "harga": harga,
        "ema21_1h": ema(close1h, 21)[-1],
        "ema50_1h": ema(close1h, 50)[-1],
        "ema9_15": ema(close15, 9)[-1],
        "ema21_15": ema(close15, 21)[-1],
        "rsi15": rsi(close15),
        "rsi1h": rsi(close1h),
        "atr1h": atr1h,
        "atr_persen": atr1h / harga * 100 if harga else 0,
        "rasio_vol": vol_baru / vol_lama if vol_lama else 1,
        "high_20": max(c["high"] for c in c1h[-20:]),   # resisten terdekat 1h
        "low_20": min(c["low"] for c in c1h[-20:]),     # support terdekat 1h
    }


# ============================================================
# 3. CHECKLIST 5 POIN
# ============================================================
def nilai_checklist(ind, arah, btc_naik):
    """
    Nilai 0-5 untuk satu arah ("LONG" atau "SHORT"):
      1. Konteks pasar : arah BTC (1h) searah   (pengganti makro/berita)
      2. Tren          : susunan EMA 1h searah
      3. Momentum      : EMA9/21 15m searah + RSI 15m belum jenuh
      4. Volume        : volume 15m terbaru > 1.3x rata-rata
      5. Posisi/level  : tidak kejar harga & masih ada ruang ke level 1h
    """
    h = ind["harga"]
    skor, alasan = 0, []

    if arah == "LONG":
        if btc_naik:
            skor += 1; alasan.append("BTC naik")
        if h > ind["ema50_1h"] and ind["ema21_1h"] > ind["ema50_1h"]:
            skor += 1; alasan.append("tren 1h naik")
        if ind["ema9_15"] > ind["ema21_15"] and 50 <= ind["rsi15"] <= 68:
            skor += 1; alasan.append(f"RSI15 {ind['rsi15']:.0f}")
        ruang = ind["high_20"] - h          # jarak ke resisten
        jarak_ema = h - ind["ema21_1h"]     # seberapa jauh dari EMA21
    else:
        if not btc_naik:
            skor += 1; alasan.append("BTC turun")
        if h < ind["ema50_1h"] and ind["ema21_1h"] < ind["ema50_1h"]:
            skor += 1; alasan.append("tren 1h turun")
        if ind["ema9_15"] < ind["ema21_15"] and 32 <= ind["rsi15"] <= 50:
            skor += 1; alasan.append(f"RSI15 {ind['rsi15']:.0f}")
        ruang = h - ind["low_20"]           # jarak ke support
        jarak_ema = ind["ema21_1h"] - h

    if ind["rasio_vol"] >= 1.3:
        skor += 1; alasan.append(f"vol {ind['rasio_vol']:.1f}x")

    # Tidak terlalu jauh dari EMA21 (bukan kejar harga) DAN
    # masih ada ruang minimal 1 ATR ke level 1h terdekat
    if jarak_ema <= 1.5 * ind["atr1h"] and ruang >= ind["atr1h"]:
        skor += 1; alasan.append("ada ruang")

    return skor, alasan


# ============================================================
# 3b. KONTEKS PASAR (hanya dicatat & ditampilkan, TIDAK mengubah skor)
# ============================================================
def ambil_json_luar(url):
    """GET JSON dari situs selain Bybit. None jika gagal (tidak mengganggu screening)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (screener)"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"[PERINGATAN] Konteks gagal diambil dari {url.split('/')[2]}: {type(e).__name__}")
        return None


def hitung_bias_harian():
    """
    Bias harian, aturan SAMA dengan laporan pagi (main.py):
      harga BTC vs EMA50 harian  +  EMA21 vs EMA50 di candle 4 jam
    Keduanya naik = "LONG", keduanya turun = "SHORT", berlawanan = "NETRAL".
    """
    harian = ambil_candle("BTCUSDT", "D")
    empat_jam = ambil_candle("BTCUSDT", "240")
    if not harian or not empat_jam:
        return ""
    tutup_h = [c["close"] for c in harian]
    tutup_4 = [c["close"] for c in empat_jam]
    skor = (1 if tutup_h[-1] > ema(tutup_h, 50)[-1] else -1)
    skor += (1 if ema(tutup_4, 21)[-1] > ema(tutup_4, 50)[-1] else -1)
    return "LONG" if skor == 2 else "SHORT" if skor == -2 else "NETRAL"


def ambil_fng():
    data = ambil_json_luar(URL_FEAR_GREED)
    try:
        return int(data["data"][0]["value"])
    except (TypeError, KeyError, IndexError, ValueError):
        return None


def ambil_agenda_makro():
    """Daftar rilis data AS berdampak besar: [(waktu_utc_iso, judul), ...]. None jika gagal."""
    hasil, berhasil = {}, False
    for url in URL_KALENDER:
        data = ambil_json_luar(url)
        if not isinstance(data, list):
            continue
        berhasil = True
        for ev in data:
            try:
                if ev.get("country") != "USD" or ev.get("impact") != "High":
                    continue
                w = datetime.fromisoformat(str(ev["date"]))
                if w.tzinfo is None:
                    w = w.replace(tzinfo=timezone.utc)
                w = w.astimezone(timezone.utc)
                hasil[(w.isoformat(), ev.get("title", "?"))] = True
            except (KeyError, TypeError, ValueError):
                continue
    return sorted(hasil) if berhasil else None


def rilis_terdekat(agenda, sekarang=None):
    """
    Rilis makro terdekat dari sekarang: (jam, judul).
    jam positif = rilis akan datang, negatif = sudah lewat. ("", "") jika tidak ada.
    """
    if not agenda:
        return "", ""
    sekarang = sekarang or datetime.now(timezone.utc)
    terbaik = None
    for iso, judul in agenda:
        jam = (datetime.fromisoformat(iso) - sekarang).total_seconds() / 3600
        if abs(jam) <= JAM_RILIS_DICATAT and (terbaik is None or abs(jam) < abs(terbaik[0])):
            terbaik = (jam, judul)
    if terbaik is None:
        return "", ""
    return round(terbaik[0], 1), terbaik[1]


def ambil_konteks(state):
    """
    Kumpulkan konteks pasar. F&G & kalender disimpan di state supaya tidak
    diambil tiap jam (hemat & sopan ke situs gratis). Selalu aman: kalau
    sumber gagal, nilainya kosong dan screening tetap jalan.
    """
    konteks = {"bias": "", "fng": None, "jam_rilis": "", "rilis": ""}
    if not CATAT_KONTEKS:
        return konteks
    try:
        konteks["bias"] = hitung_bias_harian()
    except Exception as e:
        print(f"[PERINGATAN] Bias harian gagal dihitung: {e}")

    simpan = state.get("konteks_simpan") or {}
    umur = time.time() - simpan.get("waktu", 0)
    if umur > JAM_SIMPAN_KONTEKS * 3600:
        fng = ambil_fng()
        agenda = ambil_agenda_makro()
        simpan = {
            "waktu": time.time() if (fng is not None and agenda is not None) else simpan.get("waktu", 0),
            "fng": fng if fng is not None else simpan.get("fng"),
            "agenda": agenda if agenda is not None else simpan.get("agenda", []),
        }
        state["konteks_simpan"] = simpan
    konteks["fng"] = simpan.get("fng")
    konteks["jam_rilis"], konteks["rilis"] = rilis_terdekat(simpan.get("agenda") or [])
    return konteks


def baris_konteks(konteks):
    """Satu baris ringkas untuk pesan Telegram. Kosong jika tidak ada data."""
    bagian = []
    ikon = {"LONG": "🟢", "SHORT": "🔴", "NETRAL": "⚪"}
    if konteks.get("bias"):
        bagian.append(f"🧭 Bias harian {ikon.get(konteks['bias'], '')} {konteks['bias']}")
    if konteks.get("fng") is not None:
        bagian.append(f"F&amp;G {konteks['fng']}")
    jam = konteks.get("jam_rilis")
    if jam != "" and jam is not None:
        judul = konteks.get("rilis", "").replace("&", "&amp;").replace("<", "&lt;")
        if 0 <= jam <= 3:
            bagian.append(f"⚠️ {judul} {jam:g} jam lagi")
        elif -1 <= jam < 0:
            bagian.append(f"⚠️ {judul} baru rilis")
    return " | ".join(bagian)


# ============================================================
# 4. FORMAT & KIRIM
# ============================================================
def format_harga(n):
    """Format harga sesuai besarnya."""
    if n >= 1000:
        return f"{n:,.1f}"
    if n >= 1:
        return f"{n:.3f}"
    if n >= 0.01:
        return f"{n:.4f}"
    return f"{n:.6f}"


def format_uang(n):
    for batas, akhiran in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= batas:
            return f"${n / batas:.1f}{akhiran}"
    return f"${n:.0f}"


def format_funding(n):
    """Funding rate 4 desimal; nilai sangat kecil ditulis 0 (bukan -0.000%)."""
    if abs(n) < 0.00005:
        return "0.0000%"
    return f"{n:+.4f}%"


def peringatan(k, arah):
    """Daftar peringatan risiko untuk satu kandidat (bisa kosong)."""
    hasil = []
    ch, fr = k["change24"], k["funding"]
    if arah == "LONG" and ch >= BATAS_PUMP_24J:
        hasil.append(f"Sudah naik {ch:+.0f}% (24j), rawan koreksi tajam")
    if arah == "SHORT" and ch <= -BATAS_PUMP_24J:
        hasil.append(f"Sudah turun {ch:+.0f}% (24j), rawan pantulan tajam")
    if fr >= BATAS_FUNDING:
        hasil.append(f"Funding tinggi {fr:+.3f}%: long ramai, rawan long squeeze")
    elif fr <= -BATAS_FUNDING:
        hasil.append(f"Funding ekstrem {fr:+.3f}%: short ramai, rawan short squeeze")
    return hasil


def format_pesan(longs, shorts, btc_naik, jumlah_dicek, konteks=None):
    """Susun pesan Telegram (HTML)."""
    p = "🔎 <b>WATCHLIST SCREENER BYBIT</b>\n"
    p += f"📅 {jam_wib()}\n"
    p += f"₿ BTC 1h: {'🟢 naik' if btc_naik else '🔴 turun'} | dicek {jumlah_dicek} koin\n"
    info = baris_konteks(konteks or {})
    if info:
        p += info + "\n"
    p += "\n"

    def blok(judul, daftar):
        s = f"<b>{judul}</b>\n"
        if not daftar:
            return s + "  (tidak ada kandidat kuat)\n\n"
        for i, k in enumerate(daftar, 1):
            ulang = k.get("ulang", 1)
            label = "🆕" if ulang <= 1 else f"🔁{ulang}x"
            if k.get("rasio_vol", 0) >= VOL_KUAT:
                label += "🔥"
            s += (f"{i}. {label} <b>{k['simbol']}</b> {format_harga(k['harga'])} "
                  f"({k['change24']:+.1f}%) skor {k['skor']}/5\n")
            s += (f"   ATR1h {k['atr_persen']:.1f}% | {format_uang(k['turnover'])} | "
                  f"funding {format_funding(k['funding'])}\n")
            s += f"   ✅ {', '.join(k['alasan'])}\n"
            for w in k.get("peringatan", []):
                s += f"   ⚠️ {w}\n"
        return s + "\n"

    p += blok("🟢 KANDIDAT LONG", longs)
    p += blok("🔴 KANDIDAT SHORT", shorts)
    p += f"🆕 = baru masuk daftar | 🔁3x = muncul 3 kali berturut-turut | 🔥 = volume ≥ {VOL_KUAT:g}x\n"
    p += "📸 Buka chart 15m kandidat, kirim screenshot untuk dianalisa &amp; dibuatkan setup.\n"
    p += "<i>Skor memakai arah BTC 1h. Bias harian, F&amp;G &amp; jadwal rilis hanya info/dicatat, belum mengubah skor.</i>"
    return p


def kirim_telegram(pesan):
    """Kirim pesan ke Telegram Bot API."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("[INFO] Token/Chat ID Telegram belum diatur, pesan hanya tampil di terminal.")
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    body = json.dumps({"chat_id": TELEGRAM_CHAT_ID, "text": pesan,
                       "parse_mode": "HTML"}).encode("utf-8")
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            hasil = json.loads(r.read().decode("utf-8"))
        if hasil.get("ok"):
            print("[OK] Pesan terkirim ke Telegram!")
            return True
        print(f"[ERROR] Telegram: {hasil}")
    except urllib.error.HTTPError as e:
        print(f"[ERROR] Telegram HTTP {e.code}: {e.read().decode('utf-8', 'ignore')}")
    except Exception as e:
        print(f"[ERROR] Gagal kirim Telegram: {e}")
    return False


# ============================================================
# 5. INGATAN ANTAR-JALAN (STATE)
# ============================================================
def baca_state():
    """Baca file state; kalau belum ada atau rusak, mulai dari kosong."""
    dasar = {
        "kandidat": {"LONG": {}, "SHORT": {}},   # simbol -> berapa kali berturut-turut
        "gagal_beruntun": 0,
        "sudah_lapor_gagal": False,
        "laporan_aktif_terakhir": "",
        "statistik": {"jalan": 0, "gagal": 0, "terkirim": 0},
    }
    try:
        with open(FILE_STATE, encoding="utf-8") as f:
            data = json.load(f)
        for kunci, nilai in dasar.items():
            data.setdefault(kunci, nilai)
        return data
    except Exception:
        return dasar


def simpan_state(state):
    try:
        with open(FILE_STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except Exception as e:
        print(f"[PERINGATAN] Gagal menyimpan state: {e}")


def tandai_ulang(daftar, arah, state):
    """
    Beri setiap kandidat angka 'ulang' (berapa kali berturut-turut muncul).
    Koin yang tidak muncul di jalan ini dihapus dari ingatan (hitungan reset).
    """
    lama = state["kandidat"].get(arah, {})
    baru = {}
    for k in daftar:
        k["ulang"] = lama.get(k["simbol"], 0) + 1
        baru[k["simbol"]] = k["ulang"]
    state["kandidat"][arah] = baru


def siapkan_file_log():
    """
    Pastikan header kandidat_log.csv sesuai KOLOM_LOG. File lama (kolom lebih
    sedikit) diubah otomatis: baris lama tetap ada, kolom baru dibiarkan kosong.
    """
    if not os.path.exists(FILE_LOG_KANDIDAT):
        return
    with open(FILE_LOG_KANDIDAT, newline="", encoding="utf-8") as f:
        baris = list(csv.reader(f))
    if not baris or baris[0] == KOLOM_LOG:
        return
    lama = baris[0]
    with open(FILE_LOG_KANDIDAT + ".bak", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(baris)                 # cadangan sebelum diubah
    with open(FILE_LOG_KANDIDAT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(KOLOM_LOG)
        for b in baris[1:]:
            d = dict(zip(lama, b))
            w.writerow([d.get(k, "") for k in KOLOM_LOG])
    print(f"[INFO] {os.path.basename(FILE_LOG_KANDIDAT)} diperbarui ke format baru "
          f"(cadangan: {os.path.basename(FILE_LOG_KANDIDAT)}.bak)")


def catat_kandidat(longs, shorts, konteks=None):
    """
    Tambahkan kandidat jam ini ke kandidat_log.csv.
    ts_ms = waktu tutup candle 15m terakhir yang dipakai (UTC, milidetik).
    Candle SESUDAH waktu ini dipakai nilai_forward.py untuk menilai hasilnya.
    """
    ts_ms = int(time.time() * 1000) // 900_000 * 900_000
    konteks = konteks or {}
    try:
        siapkan_file_log()
    except Exception as e:
        print(f"[PERINGATAN] Gagal memeriksa format {FILE_LOG_KANDIDAT}: {e}")
    baru = not os.path.exists(FILE_LOG_KANDIDAT)
    try:
        with open(FILE_LOG_KANDIDAT, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if baru:
                w.writerow(KOLOM_LOG)
            for arah, daftar in (("LONG", longs), ("SHORT", shorts)):
                for k in daftar:
                    w.writerow([
                        jam_wib(), ts_ms, k["simbol"], arah, k["skor"],
                        k["harga_ref"], k["harga"], k["atr1h"],
                        round(k["change24"], 3), round(k["funding"], 5),
                        round(k["rasio_vol"], 3), k.get("ulang", 1),
                        " | ".join(k.get("peringatan", [])), ", ".join(k["alasan"]),
                        konteks.get("bias", ""),
                        "" if konteks.get("fng") is None else konteks["fng"],
                        konteks.get("jam_rilis", ""), konteks.get("rilis", ""),
                    ])
    except Exception as e:
        print(f"[PERINGATAN] Gagal menulis {FILE_LOG_KANDIDAT}: {e}")


# ============================================================
# 6. SATU KALI SCREENING
# ============================================================
def jalankan_sekali(state):
    """
    Jalankan screening satu kali.
    Mengembalikan (berhasil, alasan_gagal, pesan_terkirim).
    """
    global _domain_aktif, _diblokir
    _domain_aktif, _diblokir = None, False
    print(f"\n=== BOT SCREENER BYBIT | {jam_wib()} ===\n")

    # Langkah 1: daftar koin likuid
    tickers = ambil_tickers()
    if not tickers:
        if _diblokir:
            alasan = "Bybit menolak koneksi (HTTP 403). Server/IP ini diblokir Bybit."
        else:
            alasan = ("Tidak bisa terhubung ke Bybit. Cek internet, dan pastikan "
                      "VPN (1.1.1.1 WARP) menyala kalau memakai data seluler.")
        print(f"[GAGAL] {alasan}")
        return False, alasan, False

    # Sembunyikan token saham / ETF / komoditas sesuai pengaturan
    disembunyikan = simbol_disembunyikan()
    if disembunyikan:
        sebelum = len(tickers)
        tickers = [t for t in tickers if t["simbol"] not in disembunyikan]
        print(f"[INFO] {sebelum - len(tickers)} token saham/ETF/komoditas disembunyikan.")

    likuid = [t for t in tickers if t["turnover"] >= MIN_TURNOVER_24H]
    likuid.sort(key=lambda t: t["turnover"], reverse=True)
    likuid = likuid[:MAX_KOIN_DICEK]
    print(f"[INFO] {len(tickers)} pair ditemukan, {len(likuid)} koin likuid akan dicek.\n")

    # Langkah 2: arah BTC sebagai konteks pasar (candle 1h yang sudah tutup)
    btc_1h = ambil_candle("BTCUSDT", "60")
    if btc_1h:
        close_btc = [c["close"] for c in btc_1h]
        btc_naik = close_btc[-1] > ema(close_btc, 50)[-1]
    else:
        print("[PERINGATAN] Data BTC gagal, konteks pasar dianggap netral (turun).")
        btc_naik = False

    # Langkah 3: nilai setiap koin
    longs, shorts = [], []
    gagal_candle = 0
    for i, t in enumerate(likuid, 1):
        simbol = t["simbol"]
        try:
            c1h = ambil_candle(simbol, "60")
            time.sleep(JEDA_REQUEST)
            c15 = ambil_candle(simbol, "15")
            time.sleep(JEDA_REQUEST)
            if not c1h or not c15:
                gagal_candle += 1
                print(f"  [{i:>2}] {simbol:<14} data candle kurang, dilewati")
                continue

            ind = ringkas_indikator(c1h, c15)
            if ind["atr_persen"] < MIN_ATR_PERSEN:
                print(f"  [{i:>2}] {simbol:<14} gerak terlalu kecil (ATR {ind['atr_persen']:.2f}%)")
                continue

            skor_l, alasan_l = nilai_checklist(ind, "LONG", btc_naik)
            skor_s, alasan_s = nilai_checklist(ind, "SHORT", btc_naik)
            # "harga" tetap harga terkini dari ticker (untuk ditampilkan);
            # indikator sudah dihitung dari candle tertutup
            data = {**t, "atr_persen": ind["atr_persen"],
                    "rasio_vol": ind["rasio_vol"],
                    "atr1h": ind["atr1h"],          # untuk forward-log (SL/TP)
                    "harga_ref": ind["harga"]}      # close 15m terakhir yang sudah tutup
            if skor_l >= MIN_SKOR:
                longs.append({**data, "skor": skor_l, "alasan": alasan_l})
            if skor_s >= MIN_SKOR:
                shorts.append({**data, "skor": skor_s, "alasan": alasan_s})
            print(f"  [{i:>2}] {simbol:<14} LONG {skor_l}/5  SHORT {skor_s}/5")
        except Exception as e:
            gagal_candle += 1
            print(f"  [{i:>2}] {simbol:<14} error: {e}")

    # Kalau sebagian besar koin gagal diambil, anggap jalan ini gagal
    if likuid and gagal_candle > len(likuid) // 2:
        alasan = f"Data candle gagal diambil untuk {gagal_candle} dari {len(likuid)} koin (koneksi tidak stabil)."
        print(f"[GAGAL] {alasan}")
        return False, alasan, False

    # Langkah 4: peringatan risiko, urutkan, tandai BARU/ULANG
    for k in longs:
        k["peringatan"] = peringatan(k, "LONG")
    for k in shorts:
        k["peringatan"] = peringatan(k, "SHORT")

    # Urutan: skor tertinggi dulu; jika skor sama, yang TANPA peringatan
    # ditaruh di atas; lalu yang volumenya paling naik
    urut = lambda k: (k["skor"], not k["peringatan"], k["rasio_vol"])
    longs = sorted(longs, key=urut, reverse=True)[:JUMLAH_KANDIDAT]
    shorts = sorted(shorts, key=urut, reverse=True)[:JUMLAH_KANDIDAT]
    tandai_ulang(longs, "LONG", state)
    tandai_ulang(shorts, "SHORT", state)
    konteks = ambil_konteks(state)
    if CATAT_KANDIDAT:
        catat_kandidat(longs, shorts, konteks)

    pesan = format_pesan(longs, shorts, btc_naik, len(likuid), konteks)
    print("\n" + "=" * 50)
    # Tampilkan versi terminal tanpa tag HTML
    print(pesan.replace("<b>", "").replace("</b>", "").replace("<i>", "")
               .replace("</i>", "").replace("&amp;", "&").replace("&lt;", "<"))
    print("=" * 50 + "\n")

    if not longs and not shorts and not KIRIM_JIKA_KOSONG:
        print("[INFO] Tidak ada kandidat, pesan Telegram tidak dikirim.")
        return True, "", False
    terkirim = kirim_telegram(pesan)
    kirim_draft(longs, shorts, konteks, state)     # pesan terpisah, hanya untuk 5/5
    return True, "", terkirim



# ============================================================
# 6b. DRAFT SETUP OTOMATIS 5/5 (aturan metode v0.6)
# ============================================================
def ambil_info_instrumen(simbol):
    """tickSize, qtyStep, minOrderQty dari Bybit. None jika gagal."""
    r = bybit_get("/v5/market/instruments-info", {"category": "linear", "symbol": simbol})
    try:
        i = r["list"][0]
        return {"tick": float(i["priceFilter"]["tickSize"]),
                "step": float(i["lotSizeFilter"]["qtyStep"]),
                "min_qty": float(i["lotSizeFilter"]["minOrderQty"])}
    except (TypeError, KeyError, IndexError, ValueError):
        return None


def bulat_ke(nilai, langkah, arah="dekat"):
    """Bulatkan ke kelipatan langkah (tick/qtyStep). arah: dekat | bawah | atas."""
    if not langkah or langkah <= 0:
        return nilai
    n = nilai / langkah
    n = (int(n + 1e-9) if arah == "bawah" else
         -int(-n + 1e-9) if arah == "atas" else round(n))
    desimal = max(0, len(f"{langkah:.10f}".rstrip("0").split(".")[1]))
    return round(n * langkah, desimal)


def desimal_tick(tick):
    """Jumlah angka di belakang koma sesuai tickSize (0.01 -> 2)."""
    t = f"{tick:.10f}".rstrip("0")
    return len(t.split(".")[1]) if "." in t else 0


def pivot_4h(c4, k=DRAFT_PIVOT_K):
    """Daftar harga pivot high & low 4h (calon S&R)."""
    level = []
    for i in range(k, len(c4) - k):
        sekitar = c4[i - k:i] + c4[i + 1:i + k + 1]
        if all(c4[i]["high"] > c["high"] for c in sekitar):
            level.append(c4[i]["high"])
        if all(c4[i]["low"] < c["low"] for c in sekitar):
            level.append(c4[i]["low"])
    return level


def cari_swing(c1h, arah):
    """
    Swing 1h terakhir searah tren.
    LONG : swing high = high tertinggi 30 candle terakhir, swing low = low terendah
           di 48 candle SEBELUM high itu. SHORT kebalikannya.
    Mengembalikan (swing_awal, swing_akhir) atau None.
    """
    n = len(c1h)
    awal = max(0, n - DRAFT_SWING_1H)
    if arah == "LONG":
        i_ujung = max(range(awal, n), key=lambda i: c1h[i]["high"])
        sebelum = c1h[max(0, i_ujung - 48):i_ujung + 1]
        return min(c["low"] for c in sebelum), c1h[i_ujung]["high"]
    i_ujung = min(range(awal, n), key=lambda i: c1h[i]["low"])
    sebelum = c1h[max(0, i_ujung - 48):i_ujung + 1]
    return max(c["high"] for c in sebelum), c1h[i_ujung]["low"]


def susun_draft(k, arah, konteks):
    """
    Hitung draft setup fib pullback untuk satu kandidat 5/5.
    Mengembalikan (draft, alasan_dilewati). Salah satunya None.
    """
    bias = (konteks or {}).get("bias", "")
    if bias and bias != "NETRAL" and bias != arah:
        return None, f"melawan bias harian {bias}"

    c1h = ambil_candle(k["simbol"], "60")
    time.sleep(JEDA_REQUEST)
    c4 = ambil_candle(k["simbol"], "240")
    time.sleep(JEDA_REQUEST)
    info = ambil_info_instrumen(k["simbol"])
    if not c1h or not c4 or not info:
        return None, "data 1h/4h/instrumen kurang"

    atr1h = atr(c1h)
    harga = k["harga"]
    swing_awal, swing_akhir = cari_swing(c1h, arah)
    rentang = abs(swing_akhir - swing_awal)
    if rentang < DRAFT_MIN_RENTANG_ATR * atr1h:
        return None, "swing 1h terlalu kecil"

    tanda = 1 if arah == "LONG" else -1
    lv = lambda f: swing_akhir - tanda * f * rentang        # level retracement fib
    z1, z2, batal = lv(0.5), lv(0.618), lv(0.786)
    if (harga - batal) * tanda <= 0:
        return None, "harga sudah tembus fib 0.786 (struktur rusak)"

    # Konfluensi TF besar (4h) di sekitar zona
    toleransi = 0.5 * atr1h
    zb, za = min(z1, z2) - toleransi, max(z1, z2) + toleransi
    tutup4 = [c["close"] for c in c4]
    konfluensi = []
    for nama, nilai in (("EMA50 4h", ema(tutup4, 50)[-1]), ("EMA200 4h", ema(tutup4, 200)[-1])):
        if zb <= nilai <= za:
            konfluensi.append(f"{nama} {format_harga(nilai)}")
    sentuhan = sum(1 for p in pivot_4h(c4) if zb <= p <= za)
    if sentuhan >= DRAFT_MIN_SENTUHAN:
        konfluensi.append(f"S&amp;R 4h ({sentuhan} sentuhan)")
    if not konfluensi:
        return None, "tanpa konfluensi 4h di zona"

    tick = info["tick"]
    zona_bawah = bulat_ke(min(z1, z2), tick)
    zona_atas = bulat_ke(max(z1, z2), tick)
    batal = bulat_ke(batal, tick)
    sl = bulat_ke(batal - tanda * DRAFT_SL_ATR * atr1h, tick, "bawah" if arah == "LONG" else "atas")
    tp1 = bulat_ke(swing_akhir, tick)
    tp2 = bulat_ke(swing_akhir + tanda * 0.272 * rentang, tick)
    if sl <= 0:
        return None, "SL tidak valid"

    entry = (zona_bawah + zona_atas) / 2
    risiko_harga = abs(entry - sl)
    rr1 = abs(tp1 - entry) / risiko_harga
    rr2 = abs(tp2 - entry) / risiko_harga
    if rr2 < DRAFT_MIN_RR:
        return None, f"R:R TP2 hanya {rr2:.1f}"

    # Qty dihitung dari ujung zona TERJAUH dari SL, supaya risiko tidak lewat batas
    terjauh = zona_atas if arah == "LONG" else zona_bawah
    risiko_usdt = SALDO_USDT * RISIKO_PERSEN / 100
    qty = bulat_ke(risiko_usdt / abs(terjauh - sl), info["step"], "bawah")
    if qty < info["min_qty"]:
        risiko_min = info["min_qty"] * abs(terjauh - sl)
        return None, f"ukuran minimum berisiko ${risiko_min:.2f} (> {RISIKO_PERSEN:g}%)"

    perhatian = list(k.get("peringatan", []))
    if bias in ("", "NETRAL"):
        perhatian.append("Bias harian NETRAL/kosong: wajib cek chart 4h")
    jam = (konteks or {}).get("jam_rilis")
    if jam not in ("", None) and 0 <= jam <= 3:
        perhatian.append(f"Rilis {konteks.get('rilis', '')} {jam:g} jam lagi: jangan entry sebelum rilis")
    if datetime.now(WIB).weekday() >= 5:
        perhatian.append("Akhir pekan: likuiditas tipis")

    return {
        "simbol": k["simbol"], "arah": arah, "harga": harga, "bias": bias,
        "swing_awal": swing_awal, "swing_akhir": swing_akhir,
        "zona_bawah": zona_bawah, "zona_atas": zona_atas, "batal": batal, "sl": sl,
        "tp1": tp1, "tp2": tp2, "rr1": rr1, "rr2": rr2, "qty": qty,
        "risiko": qty * abs(terjauh - sl), "nilai": qty * entry,
        "konfluensi": konfluensi, "peringatan": perhatian,
        "desimal": desimal_tick(tick),
    }, None


def format_draft(daftar, dilewati):
    """Pesan Telegram (HTML) untuk draft setup."""
    p = "📝 <b>DRAFT SETUP 5/5 (aturan v0.6)</b>\n"
    p += f"📅 {jam_wib()} | saldo ${SALDO_USDT:g}, risiko {RISIKO_PERSEN:g}%\n\n"
    for d in daftar:
        h = lambda v, dd=d["desimal"]: f"{v:.{dd}f}"     # presisi sesuai tickSize koin
        ikon = "🟢" if d["arah"] == "LONG" else "🔴"
        p += f"{ikon} <b>{d['arah']} {d['simbol']}</b> (harga {h(d['harga'])})\n"
        p += (f"   Zona entry: {h(d['zona_bawah'])} – {h(d['zona_atas'])} "
              f"(fib 0.5–0.618 swing 1h {h(d['swing_awal'])} → {h(d['swing_akhir'])})\n")
        p += f"   SL: {h(d['sl'])} | batal jika tembus {h(d['batal'])} (fib 0.786)\n"
        p += f"   TP1: {h(d['tp1'])} (R:R {d['rr1']:.1f}) | TP2: {h(d['tp2'])} (R:R {d['rr2']:.1f})\n"
        p += (f"   Qty: {d['qty']:g} | risiko ≈ ${d['risiko']:.2f} | "
              f"nilai ≈ ${d['nilai']:.0f} (margin 10x ≈ ${d['nilai'] / 10:.0f})\n")
        p += f"   ✅ Konfluensi: {', '.join(d['konfluensi'])}\n"
        if d["bias"] in ("LONG", "SHORT"):
            p += f"   ✅ Searah bias harian {d['bias']}\n"
        for w in d["peringatan"]:
            p += f"   ⚠️ {w.replace('&', '&amp;').replace('<', '&lt;')}\n"
        p += (f"   Pantau: <code>/pantau {d['simbol']} {d['arah'].lower()} zona "
              f"{h(d['zona_bawah'])}-{h(d['zona_atas'])} batal {h(d['batal'])} "
              f"tp {h(d['tp1'])} sl {h(d['sl'])} jam {DRAFT_JAM_BERLAKU}</code>\n\n")
    if dilewati:
        p += "⏭️ <b>5/5 dilewati:</b> " + "; ".join(dilewati) + "\n\n"
    p += ("📸 Kirim screenshot chart 15m &amp; 4h ke forum setup crypto untuk cek terakhir. "
          "Draft = hitungan otomatis, bukan perintah entry. Satu order + SL, TP parsial "
          "diatur dari tab Posisi setelah terisi.")
    return p


def catat_draft(daftar, konteks):
    ts_ms = int(time.time() * 1000) // 900_000 * 900_000
    baru = not os.path.exists(FILE_LOG_DRAFT)
    try:
        with open(FILE_LOG_DRAFT, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if baru:
                w.writerow(KOLOM_LOG_DRAFT)
            for d in daftar:
                w.writerow([jam_wib(), ts_ms, d["simbol"], d["arah"], d["harga"],
                            d["zona_bawah"], d["zona_atas"], d["batal"], d["sl"],
                            d["tp1"], d["tp2"], round(d["rr1"], 2), round(d["rr2"], 2),
                            d["qty"], round(d["risiko"], 2),
                            " | ".join(x.replace("&amp;", "&") for x in d["konfluensi"]),
                            (konteks or {}).get("bias", ""), " | ".join(d["peringatan"])])
    except Exception as e:
        print(f"[PERINGATAN] Gagal menulis {FILE_LOG_DRAFT}: {e}")


def kirim_draft(longs, shorts, konteks, state):
    """Susun & kirim draft untuk kandidat 5/5. Tidak pernah menghentikan screener."""
    if not DRAFT_SETUP:
        return
    try:
        jeda = state.setdefault("draft_terkirim", {})
        sekarang = time.time()
        for kunci in [k for k, t in jeda.items() if sekarang - t > DRAFT_JEDA_JAM * 3600]:
            del jeda[kunci]
        daftar, dilewati = [], []
        for arah, kandidat in (("LONG", longs), ("SHORT", shorts)):
            for k in kandidat:
                if k["skor"] < DRAFT_SKOR_MIN or f"{k['simbol']}|{arah}" in jeda:
                    continue
                draft, alasan = susun_draft(k, arah, konteks)
                if draft:
                    daftar.append(draft)
                    print(f"[DRAFT] {k['simbol']} {arah}: zona {draft['zona_bawah']}-{draft['zona_atas']}, "
                          f"SL {draft['sl']}, R:R TP2 {draft['rr2']:.1f}")
                else:
                    dilewati.append(f"{k['simbol']} {arah} ({alasan})")
                    print(f"[DRAFT] {k['simbol']} {arah} dilewati: {alasan}")
                jeda[f"{k['simbol']}|{arah}"] = sekarang
        if not daftar and not dilewati:
            return
        if daftar:
            catat_draft(daftar, konteks)
        kirim_telegram(format_draft(daftar, dilewati))
    except Exception as e:
        print(f"[PERINGATAN] Draft setup gagal: {type(e).__name__}: {e}")

# ============================================================
# 7. PENGAWAS: PERINGATAN GAGAL & LAPORAN "BOT AKTIF"
# ============================================================
def proses(state):
    """Satu siklus: screening + catat statistik + kirim peringatan bila perlu."""
    try:
        berhasil, alasan, terkirim = jalankan_sekali(state)
    except Exception as e:                      # jaga-jaga, loop tidak boleh mati
        berhasil, alasan, terkirim = False, f"Error tak terduga: {type(e).__name__}: {e}", False
        print(f"[GAGAL] {alasan}")

    stat = state["statistik"]
    stat["jalan"] += 1
    if terkirim:
        stat["terkirim"] += 1

    if berhasil:
        # Kalau sebelumnya sempat dilaporkan gagal, kabarkan bot sudah pulih
        if state["sudah_lapor_gagal"]:
            kirim_telegram("✅ <b>Screener pulih</b>\n"
                           f"📅 {jam_wib()}\n"
                           f"Bot kembali normal setelah gagal {state['gagal_beruntun']} kali berturut-turut.")
        state["gagal_beruntun"] = 0
        state["sudah_lapor_gagal"] = False
    else:
        stat["gagal"] += 1
        state["gagal_beruntun"] += 1
        if state["gagal_beruntun"] >= BATAS_GAGAL_BERUNTUN and not state["sudah_lapor_gagal"]:
            ok = kirim_telegram("⚠️ <b>Screener bermasalah</b>\n"
                                f"📅 {jam_wib()}\n"
                                f"Gagal {state['gagal_beruntun']} kali berturut-turut.\n"
                                f"Penyebab: {alasan}\n"
                                "Bot akan terus mencoba setiap jam.")
            # Kalau internet benar-benar putus, peringatan belum terkirim;
            # akan dicoba lagi di jalan berikutnya
            state["sudah_lapor_gagal"] = ok

    # Laporan "bot aktif" sekali sehari (pada jalan pertama mulai JAM_LAPORAN_AKTIF)
    sekarang = datetime.now(WIB)
    hari_ini = sekarang.strftime("%Y-%m-%d")
    if sekarang.hour >= JAM_LAPORAN_AKTIF and state["laporan_aktif_terakhir"] != hari_ini:
        ok = kirim_telegram("🤖 <b>Screener aktif</b>\n"
                            f"📅 {jam_wib()}\n"
                            f"Sejak laporan terakhir: jalan {stat['jalan']}x, "
                            f"gagal {stat['gagal']}x, watchlist terkirim {stat['terkirim']}x.")
        if ok:
            state["laporan_aktif_terakhir"] = hari_ini
            state["statistik"] = {"jalan": 0, "gagal": 0, "terkirim": 0}

    simpan_state(state)
    return berhasil


def detik_ke_jadwal_berikutnya():
    """Hitung berapa detik lagi sampai jam berikutnya pada menit MENIT_JALAN."""
    sekarang = datetime.now(WIB)
    target = sekarang.replace(minute=MENIT_JALAN, second=0, microsecond=0)
    if target <= sekarang:
        target += timedelta(hours=1)
    return (target - sekarang).total_seconds(), target


def main():
    mode_loop = "--loop" in sys.argv
    if not mode_loop:
        # Jalan sekali (untuk tes)
        berhasil = proses(baca_state())
        sys.exit(0 if berhasil else 1)

    print("[INFO] Mode otomatis: jalan sekarang, lalu tiap jam pada menit "
          f"ke-{MENIT_JALAN} WIB. Tekan CTRL+C untuk berhenti.")
    while True:
        proses(baca_state())
        tunggu, target = detik_ke_jadwal_berikutnya()
        print(f"[INFO] Jalan berikutnya: {target.strftime('%H:%M')} WIB "
              f"(menunggu {int(tunggu // 60)} menit)")
        time.sleep(tunggu)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[INFO] Dihentikan oleh pengguna.")
        sys.exit(0)
