#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Crypto Hunter - LAPORAN PAGI (main.py versi 2)
==============================================
Laporan harian ke Telegram, disesuaikan dengan cara trading kita:

  1. Kondisi BTC   : harga, tren harian (EMA50/EMA200) & 4 jam (EMA21/50)
  2. Level BTC     : support & resisten otomatis dari swing 4 jam (30 hari)
  3. Sentimen      : Fear & Greed, dominasi BTC, perubahan total market cap
  4. Funding BTC   : dari Bybit dan Binance (jika bisa diakses)
  5. BIAS HARI INI : LONG / SHORT / NETRAL + catatan risiko
  6. Agenda makro  : rilis data AS berdampak besar 7 hari ke depan
  7. Berita        : judul berita crypto terbaru (Cointelegraph & CoinDesk)
  8. Top 10 token  : skor kredibilitas dari CoinGecko (seperti sebelumnya)

DUA SUMBER BURSA: data BTC diambil dari Bybit DAN Binance.
- Bybit memblokir server GitHub (403) -> otomatis pakai Binance.
- Binance utama juga bisa memblokir server AS (451) -> otomatis pakai
  cermin resminya data-api.binance.vision.
- Jika kedua bursa gagal -> pakai CoinGecko.
Setiap bagian berdiri sendiri: kalau satu sumber gagal, bagian itu
dilewati dan laporan tetap terkirim. Baris "Sumber" di laporan
menunjukkan sumber mana yang berhasil.

Hanya memakai pustaka bawaan Python (tanpa pip install).

Cara menjalankan:
    python main.py
"""

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

# Server GitHub memakai jam UTC, jadi waktu dikonversi ke WIB (UTC+7)
WIB = timezone(timedelta(hours=7))
HARI = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]
HARI_PANJANG = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def jam_wib(fmt="%Y-%m-%d %H:%M"):
    return datetime.now(WIB).strftime(fmt) + " WIB"


def tanggal_indo(dt):
    """Contoh: Selasa, 15 Des 2026"""
    return f"{HARI_PANJANG[dt.weekday()]}, {dt.day} {BULAN[dt.month - 1]} {dt.year}"


# ------------------------------------------------------------------
# KONFIGURASI TELEGRAM (dari environment variables - AMAN!)
# ------------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# ------------------------------------------------------------------
# PERSIAPAN TERMINAL
# ------------------------------------------------------------------
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
if os.name == "nt":
    os.system("")

PAKAI_WARNA = sys.stdout.isatty()
HIJAU = "\033[92m" if PAKAI_WARNA else ""
MERAH = "\033[91m" if PAKAI_WARNA else ""
KUNING = "\033[93m" if PAKAI_WARNA else ""
TEBAL = "\033[1m" if PAKAI_WARNA else ""
RESET = "\033[0m" if PAKAI_WARNA else ""

# ------------------------------------------------------------------
# KONFIGURASI UMUM
# ------------------------------------------------------------------
TIMEOUT = 15
MAX_PERCOBAAN = 3
JEDA_RETRY = 5
JUMLAH_TAMPIL = 10
USER_AGENT = "Mozilla/5.0 (compatible; CryptoHunterRadar/2.0)"

SIMBOL_BTC = "BTCUSDT"
DOMAIN_BYBIT = ["https://api.bybit.com", "https://api.bytick.com"]
DOMAIN_BINANCE = ["https://api.binance.com", "https://data-api.binance.vision"]
URL_BINANCE_FUTURES = "https://fapi.binance.com"

COINGECKO = "https://api.coingecko.com/api/v3"
URL_FEAR_GREED = "https://api.alternative.me/fng/"
URL_KALENDER = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]
RSS_BERITA = [
    ("CT", "https://cointelegraph.com/rss"),
    ("CD", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
]

# --- Aturan analisis BTC ---
SWING_KIRI_KANAN = 3        # pivot 4 jam: high/low tertinggi/terendah 3 candle kiri & kanan
JARAK_LEVEL_MIN = 0.5       # % - level terlalu dekat dengan harga dilewati
HARI_LEVEL = 30             # level dicari dari swing 30 hari terakhir

# --- Batas catatan risiko ---
FNG_TAKUT_EKSTREM = 20
FNG_SERAKAH_EKSTREM = 80
FUNDING_TINGGI = 0.03       # % per 8 jam
FUNDING_NEGATIF = -0.01     # % per 8 jam

# --- Agenda & berita ---
NEGARA_KALENDER = {"USD"}
DAMPAK_KALENDER = {"High"}
MAKS_AGENDA = 5
HARI_AGENDA = 7
JAM_AGENDA_DEKAT = 24       # rilis < 24 jam lagi diberi peringatan
MAKS_BERITA = 4

BATAS_PESAN_TELEGRAM = 4000

# ------------------------------------------------------------------
# KONFIGURASI SKOR KREDIBILITAS (TOP 10, sama seperti versi lama)
# ------------------------------------------------------------------
PARAMS_TOP100 = {
    "vs_currency": "usd",
    "order": "market_cap_desc",
    "per_page": 100,
    "page": 1,
    "sparkline": "false",
    "price_change_percentage": "24h",
}
POIN_VOLUME = 40
POIN_STABIL = 30
POIN_MARKET_CAP = 30
STABIL_MIN = -10.0
STABIL_IDEAL_MIN = -3.0
STABIL_IDEAL_MAX = 5.0
STABIL_MAX = 20.0

SEMBUNYIKAN_STABLE_WRAPPED = True
SIMBOL_DISEMBUNYIKAN = {
    "USDT", "USDC", "DAI", "USDE", "USDS", "FDUSD", "TUSD", "PYUSD", "USD1",
    "USDD", "BUSD", "RLUSD", "USDTB", "USD0", "GHO", "FRAX", "LUSD", "CRVUSD",
    "SUSDE", "SUSDS", "BSC-USD", "BUIDL", "USYC", "OUSG", "USTB", "USDF",
    "USDG", "USDX", "EURC", "FIGR_HELOC",
    "WBTC", "WETH", "STETH", "WSTETH", "WEETH", "EETH", "CBBTC", "RETH",
    "METH", "WBETH", "CBETH", "LBTC", "SOLVBTC", "CLBTC", "BTCB", "TBTC",
    "JITOSOL", "MSOL", "BNSOL", "JUPSOL", "BBSOL", "WBNB", "EZETH", "RSETH",
    "WBT",
}
KATA_DISEMBUNYIKAN = ("wrapped", "staked", "bridged", "usd")

# Status tiap sumber data, ditampilkan di laporan: {"Bybit": "✅", ...}
STATUS_SUMBER = {}


def catat_sumber(nama, berhasil, keterangan=""):
    """Simpan status sumber. Sekali berhasil, tetap ditandai berhasil."""
    if STATUS_SUMBER.get(nama) == "✅":
        return
    STATUS_SUMBER[nama] = "✅" if berhasil else f"❌{(' ' + str(keterangan)) if keterangan else ''}"


# ------------------------------------------------------------------
# 1. HTTP
# ------------------------------------------------------------------
def http_get(url, params=None, teks=False, timeout=TIMEOUT):
    """
    GET sederhana. Mengembalikan (status, data).
    status = kode HTTP (200, 403, ...) atau nama error ("URLError", "JSON").
    data   = hasil JSON (atau teks jika teks=True), None jika gagal.
    """
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            mentah = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        return type(e).__name__, None
    if teks:
        return status, mentah
    try:
        return status, json.loads(mentah)
    except ValueError:
        return "JSON", None


# ------------------------------------------------------------------
# 2. DATA BTC DARI BYBIT & BINANCE
# ------------------------------------------------------------------
def angka(nilai, default=0.0):
    """Ubah nilai ke float dengan aman."""
    try:
        return float(nilai) if nilai is not None else default
    except (TypeError, ValueError):
        return default


def candle_bybit(interval, limit):
    """Candle BTCUSDT perpetual Bybit (sudah tutup, urut lama -> baru)."""
    galat = "?"
    for domain in DOMAIN_BYBIT:
        status, data = http_get(domain + "/v5/market/kline", {
            "category": "linear", "symbol": SIMBOL_BTC,
            "interval": interval, "limit": limit + 1,
        })
        if status == 200 and isinstance(data, dict) and data.get("retCode") == 0:
            baris = data.get("result", {}).get("list") or []
            # Bybit: terbaru di depan, dan baris pertama = candle yang masih berjalan
            baris = baris[1:]
            return [(int(b[0]), angka(b[1]), angka(b[2]), angka(b[3]), angka(b[4]))
                    for b in reversed(baris)], None
        galat = status if status != 200 else f"retCode {data.get('retCode') if isinstance(data, dict) else '?'}"
    return None, galat


def candle_binance(interval, limit):
    """Candle BTCUSDT spot Binance (sudah tutup, urut lama -> baru)."""
    galat = "?"
    sekarang_ms = int(time.time() * 1000)
    for domain in DOMAIN_BINANCE:
        status, data = http_get(domain + "/api/v3/klines", {
            "symbol": SIMBOL_BTC, "interval": interval, "limit": limit + 1,
        })
        if status == 200 and isinstance(data, list) and data:
            # Binance: urut lama -> baru; candle terakhir masih berjalan jika belum tutup
            baris = [b for b in data if int(b[6]) < sekarang_ms]
            return [(int(b[0]), angka(b[1]), angka(b[2]), angka(b[3]), angka(b[4]))
                    for b in baris], None
        galat = status
    return None, galat


def candle_coingecko():
    """Cadangan terakhir: harian (dari market_chart) & 4 jam (dari ohlc 30 hari)."""
    harian, empat_jam = None, None
    status, data = http_get(f"{COINGECKO}/coins/bitcoin/market_chart",
                            {"vs_currency": "usd", "days": 220, "interval": "daily"})
    if status == 200 and isinstance(data, dict) and data.get("prices"):
        harga = data["prices"][:-1]      # titik terakhir = harga saat ini (belum tutup)
        harian = [(int(t), p, p, p, p) for t, p in harga]
    status, data = http_get(f"{COINGECKO}/coins/bitcoin/ohlc", {"vs_currency": "usd", "days": 30})
    if status == 200 and isinstance(data, list) and data:
        empat_jam = [(int(b[0]), angka(b[1]), angka(b[2]), angka(b[3]), angka(b[4])) for b in data[:-1]]
    return harian, empat_jam


def ambil_candle_btc():
    """
    Ambil candle harian & 4 jam BTC. Urutan: Bybit -> Binance -> CoinGecko.
    Mengembalikan (harian, empat_jam, nama_sumber).
    """
    harian, galat = candle_bybit("D", 220)
    if harian:
        empat_jam, _ = candle_bybit("240", 200)
        if empat_jam:
            catat_sumber("Bybit", True)
            return harian, empat_jam, "Bybit"
    catat_sumber("Bybit", False, galat)

    harian, galat = candle_binance("1d", 220)
    if harian:
        empat_jam, _ = candle_binance("4h", 200)
        if empat_jam:
            catat_sumber("Binance", True)
            return harian, empat_jam, "Binance"
    catat_sumber("Binance", False, galat)

    harian, empat_jam = candle_coingecko()
    if harian and empat_jam:
        catat_sumber("CoinGecko", True)
        return harian, empat_jam, "CoinGecko"
    return None, None, None


def ticker_bybit():
    """Harga, perubahan 24j (%) dan funding (%) BTCUSDT perp Bybit."""
    for domain in DOMAIN_BYBIT:
        status, data = http_get(domain + "/v5/market/tickers",
                                {"category": "linear", "symbol": SIMBOL_BTC})
        if status == 200 and isinstance(data, dict) and data.get("retCode") == 0:
            daftar = data.get("result", {}).get("list") or []
            if daftar:
                t = daftar[0]
                catat_sumber("Bybit", True)
                return {
                    "harga": angka(t.get("lastPrice"), None),
                    "ubah": angka(t.get("price24hPcnt"), 0.0) * 100,
                    "funding": angka(t.get("fundingRate"), 0.0) * 100,
                }
        catat_sumber("Bybit", False, status)
    return None


def ticker_binance():
    """Harga & perubahan 24j (%) spot Binance, plus funding perp jika terbuka."""
    hasil = None
    for domain in DOMAIN_BINANCE:
        status, data = http_get(domain + "/api/v3/ticker/24hr", {"symbol": SIMBOL_BTC})
        if status == 200 and isinstance(data, dict) and data.get("lastPrice"):
            hasil = {"harga": angka(data.get("lastPrice"), None),
                     "ubah": angka(data.get("priceChangePercent"), 0.0),
                     "funding": None}
            catat_sumber("Binance", True)
            break
        catat_sumber("Binance", False, status)
    # Funding futures Binance (sering diblokir dari server AS - boleh gagal)
    status, data = http_get(URL_BINANCE_FUTURES + "/fapi/v1/premiumIndex", {"symbol": SIMBOL_BTC})
    if status == 200 and isinstance(data, dict) and data.get("lastFundingRate") is not None:
        if hasil is None:
            hasil = {"harga": angka(data.get("markPrice"), None), "ubah": None, "funding": None}
        hasil["funding"] = angka(data.get("lastFundingRate"), 0.0) * 100
    return hasil


# ------------------------------------------------------------------
# 3. INDIKATOR & LEVEL
# ------------------------------------------------------------------
def ema(nilai, periode):
    """EMA standar (awal = SMA). Mengembalikan nilai terakhir, None jika data kurang."""
    if len(nilai) < periode:
        return None
    k = 2 / (periode + 1)
    e = sum(nilai[:periode]) / periode
    for v in nilai[periode:]:
        e = v * k + e * (1 - k)
    return e


def cari_level(empat_jam, harga):
    """
    Support = swing low terdekat DI BAWAH harga, resisten = swing high terdekat
    DI ATAS harga, dari candle 4 jam HARI_LEVEL hari terakhir. Level yang lebih
    dekat dari JARAK_LEVEL_MIN % dilewati (terlalu dekat untuk dipakai).
    """
    jumlah = HARI_LEVEL * 6
    data = empat_jam[-jumlah:]
    k = SWING_KIRI_KANAN
    swing_high, swing_low = [], []
    for i in range(k, len(data) - k):
        jendela = data[i - k: i + k + 1]
        if data[i][2] >= max(c[2] for c in jendela):
            swing_high.append(data[i][2])
        if data[i][3] <= min(c[3] for c in jendela):
            swing_low.append(data[i][3])

    batas = harga * JARAK_LEVEL_MIN / 100
    di_bawah = [x for x in swing_low + swing_high if x < harga - batas]
    di_atas = [x for x in swing_high + swing_low if x > harga + batas]
    support = max(di_bawah) if di_bawah else None
    resisten = min(di_atas) if di_atas else None
    return support, resisten


def analisa_btc(harian, empat_jam, harga):
    """Ringkasan tren BTC dari candle harian & 4 jam."""
    tutup_h = [c[4] for c in harian]
    tutup_4 = [c[4] for c in empat_jam]
    if harga is None:
        harga = tutup_4[-1] if tutup_4 else None
    ema50_h = ema(tutup_h, 50)
    ema200_h = ema(tutup_h, 200)
    ema21_4 = ema(tutup_4, 21)
    ema50_4 = ema(tutup_4, 50)
    support, resisten = cari_level(empat_jam, harga) if harga else (None, None)
    return {
        "harga": harga, "ema50_h": ema50_h, "ema200_h": ema200_h,
        "ema21_4": ema21_4, "ema50_4": ema50_4,
        "support": support, "resisten": resisten,
    }


def tentukan_bias(btc, fng, funding, agenda_dekat):
    """
    Bias sederhana, searah poin "BTC searah" di checklist bot:
      +1 / -1  harga di atas / di bawah EMA50 harian
      +1 / -1  EMA21 4j di atas / di bawah EMA50 4j
    Skor +2 = LONG diutamakan, -2 = SHORT diutamakan, lainnya = NETRAL.
    Fear & Greed, funding dan agenda makro menjadi catatan risiko.
    """
    skor, ada = 0, 0
    if btc and btc.get("ema50_h") and btc.get("harga"):
        skor += 1 if btc["harga"] > btc["ema50_h"] else -1
        ada += 1
    if btc and btc.get("ema21_4") and btc.get("ema50_4"):
        skor += 1 if btc["ema21_4"] > btc["ema50_4"] else -1
        ada += 1

    if ada < 2:
        judul = "⚪ TIDAK DIKETAHUI (data BTC kurang)"
    elif skor == 2:
        judul = "🟢 LONG diutamakan"
    elif skor == -2:
        judul = "🔴 SHORT diutamakan"
    else:
        judul = "⚪ NETRAL (tren harian dan 4 jam berlawanan)"

    catatan = []
    if skor == 2:
        catatan.append("SHORT hanya dengan konfirmasi kuat dan ukuran kecil")
    elif skor == -2:
        catatan.append("LONG hanya dengan konfirmasi kuat dan ukuran kecil")
    elif ada == 2:
        catatan.append("tunggu arah jelas, ukuran posisi kecil")

    if fng is not None:
        nilai = fng["nilai"]
        if nilai <= FNG_TAKUT_EKSTREM:
            catatan.append("takut ekstrem: rawan pantulan tajam, jangan kejar short dekat support")
        elif nilai >= FNG_SERAKAH_EKSTREM:
            catatan.append("serakah ekstrem: rawan koreksi, jangan kejar long dekat resisten")
    if funding is not None:
        if funding >= FUNDING_TINGGI:
            catatan.append("funding tinggi: posisi long ramai, rawan long squeeze")
        elif funding <= FUNDING_NEGATIF:
            catatan.append("funding negatif: posisi short ramai, rawan short squeeze")
    if agenda_dekat:
        catatan.append("ada rilis data besar &lt;24 jam: kurangi ukuran, hindari entry ±30 menit sekitar rilis")
    return judul, catatan


# ------------------------------------------------------------------
# 4. SENTIMEN, AGENDA MAKRO, BERITA
# ------------------------------------------------------------------
TERJEMAH_FNG = {
    "extreme fear": "Takut Ekstrem", "fear": "Takut", "neutral": "Netral",
    "greed": "Serakah", "extreme greed": "Serakah Ekstrem",
}


def ambil_fear_greed():
    status, data = http_get(URL_FEAR_GREED, {"limit": 2})
    if status == 200 and isinstance(data, dict) and data.get("data"):
        try:
            hari_ini = data["data"][0]
            kemarin = data["data"][1] if len(data["data"]) > 1 else None
            kelas = str(hari_ini.get("value_classification", "")).lower()
            catat_sumber("F&amp;G", True)
            return {
                "nilai": int(hari_ini["value"]),
                "label": TERJEMAH_FNG.get(kelas, hari_ini.get("value_classification", "")),
                "kemarin": int(kemarin["value"]) if kemarin else None,
            }
        except (KeyError, TypeError, ValueError):
            pass
    catat_sumber("F&amp;G", False, status)
    return None


def ambil_global():
    status, data = http_get(f"{COINGECKO}/global")
    if status == 200 and isinstance(data, dict) and isinstance(data.get("data"), dict):
        d = data["data"]
        return {
            "dominasi": angka(d.get("market_cap_percentage", {}).get("btc"), None),
            "ubah_mcap": angka(d.get("market_cap_change_percentage_24h_usd"), None),
            "total_mcap": angka(d.get("total_market_cap", {}).get("usd"), None),
        }
    return None


def ambil_agenda(sekarang=None):
    """Rilis data AS berdampak besar dalam HARI_AGENDA hari ke depan (jam WIB)."""
    sekarang = sekarang or datetime.now(timezone.utc)
    batas_akhir = sekarang + timedelta(days=HARI_AGENDA)
    semua, berhasil, galat = {}, False, None
    for url in URL_KALENDER:
        status, data = http_get(url)
        if status != 200 or not isinstance(data, list):
            galat = galat or status
            continue
        berhasil = True
        for ev in data:
            try:
                if ev.get("country") not in NEGARA_KALENDER or ev.get("impact") not in DAMPAK_KALENDER:
                    continue
                waktu = datetime.fromisoformat(str(ev["date"]))
                if waktu.tzinfo is None:
                    waktu = waktu.replace(tzinfo=timezone.utc)
                if not (sekarang - timedelta(hours=1) <= waktu <= batas_akhir):
                    continue
                kunci = (ev.get("title"), waktu.isoformat())
                semua[kunci] = {"judul": str(ev.get("title", "?")), "waktu": waktu,
                                "perkiraan": ev.get("forecast") or "",
                                "sebelumnya": ev.get("previous") or ""}
            except (KeyError, TypeError, ValueError):
                continue
    catat_sumber("Kalender", berhasil, galat)
    if not berhasil:
        return None
    return sorted(semua.values(), key=lambda e: e["waktu"])[:MAKS_AGENDA]


def ambil_berita():
    """Judul berita crypto terbaru dari beberapa RSS, digabung & diurutkan."""
    semua, judul_dilihat = [], set()
    for kode, url in RSS_BERITA:
        status, teks = http_get(url, teks=True)
        if status != 200 or not teks:
            catat_sumber(kode, False, status)
            continue
        try:
            akar = ET.fromstring(teks.encode("utf-8"))
        except ET.ParseError:
            catat_sumber(kode, False, "XML")
            continue
        jumlah = 0
        for item in akar.iter("item"):
            judul = (item.findtext("title") or "").strip()
            tautan = (item.findtext("link") or "").strip()
            if not judul or judul.lower() in judul_dilihat:
                continue
            try:
                waktu = parsedate_to_datetime(item.findtext("pubDate") or "")
                if waktu.tzinfo is None:
                    waktu = waktu.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError, IndexError):
                waktu = datetime(1970, 1, 1, tzinfo=timezone.utc)
            judul_dilihat.add(judul.lower())
            semua.append({"kode": kode, "judul": judul, "tautan": tautan, "waktu": waktu})
            jumlah += 1
        catat_sumber(kode, jumlah > 0, "kosong")
    semua.sort(key=lambda b: b["waktu"], reverse=True)
    return semua[:MAKS_BERITA]


# ------------------------------------------------------------------
# 5. TOP 10 KREDIBILITAS (COINGECKO) - logika sama seperti versi lama
# ------------------------------------------------------------------
def ambil_data():
    """Ambil data 100 token teratas dari CoinGecko."""
    for percobaan in range(1, MAX_PERCOBAAN + 1):
        print(f"[INFO] Mengambil top 100 dari CoinGecko (percobaan {percobaan}/{MAX_PERCOBAAN})...")
        status, data = http_get(f"{COINGECKO}/coins/markets", PARAMS_TOP100)
        if status == 200 and isinstance(data, list) and data:
            print(f"[OK] Berhasil mengambil {len(data)} token.")
            catat_sumber("CoinGecko", True)
            return data
        if status == 429:
            print("[PERINGATAN] Kena rate limit CoinGecko. Menunggu...")
            time.sleep(JEDA_RETRY * 3)
            continue
        print(f"[ERROR] Respons tidak valid ({status}).")
        if percobaan < MAX_PERCOBAAN:
            time.sleep(JEDA_RETRY)
    catat_sumber("CoinGecko", False)
    return None


def persentil(nilai, daftar_urut):
    """Posisi nilai di antara semua token: 0.0 (terkecil) sampai 1.0 (terbesar)."""
    n = len(daftar_urut)
    if n <= 1 or nilai <= 0:
        return 0.0
    lebih_kecil = sum(1 for x in daftar_urut if x < nilai)
    return lebih_kecil / (n - 1)


def poin_stabil(perubahan):
    """Poin stabilitas harga 24j (0 sampai POIN_STABIL)."""
    if perubahan is None:
        return 0.0
    if STABIL_IDEAL_MIN <= perubahan <= STABIL_IDEAL_MAX:
        return float(POIN_STABIL)
    if STABIL_MIN < perubahan < STABIL_IDEAL_MIN:
        return POIN_STABIL * (perubahan - STABIL_MIN) / (STABIL_IDEAL_MIN - STABIL_MIN)
    if STABIL_IDEAL_MAX < perubahan < STABIL_MAX:
        return POIN_STABIL * (STABIL_MAX - perubahan) / (STABIL_MAX - STABIL_IDEAL_MAX)
    return 0.0


def analisis(data):
    """Beri skor bertingkat 0-100 ke setiap token."""
    urut_volume = sorted(angka(t.get("total_volume")) for t in data)
    urut_mcap = sorted(angka(t.get("market_cap")) for t in data)
    hasil = []
    for t in data:
        volume = angka(t.get("total_volume"))
        mcap = angka(t.get("market_cap"))
        perubahan = t.get("price_change_percentage_24h")
        perubahan = angka(perubahan, None) if perubahan is not None else None
        p_vol = POIN_VOLUME * persentil(volume, urut_volume)
        p_stb = poin_stabil(perubahan)
        p_mcp = POIN_MARKET_CAP * persentil(mcap, urut_mcap)
        hasil.append({
            "rank": t.get("market_cap_rank") or "-",
            "nama": str(t.get("name", "?")),
            "simbol": str(t.get("symbol", "?")).upper(),
            "harga": angka(t.get("current_price")),
            "perubahan": perubahan,
            "volume": volume,
            "mcap": mcap,
            "skor": round(p_vol + p_stb + p_mcp),
            "alasan": f"V{p_vol:.0f} S{p_stb:.0f} M{p_mcp:.0f}",
        })
    hasil.sort(key=lambda x: (x["skor"], x["volume"]), reverse=True)
    return hasil


def layak_trading(h):
    """False jika token adalah stablecoin atau versi wrapped/staked."""
    simbol = h.get("simbol", "").upper()
    nama = h.get("nama", "").lower()
    if simbol in SIMBOL_DISEMBUNYIKAN:
        return False
    if any(kata in nama for kata in KATA_DISEMBUNYIKAN):
        return False
    perubahan = h.get("perubahan")
    if 0.985 <= h.get("harga", 0) <= 1.015 and perubahan is not None and abs(perubahan) < 1:
        return False
    return True


# ------------------------------------------------------------------
# 6. FORMAT ANGKA
# ------------------------------------------------------------------
def format_volume(n):
    if n is None or n <= 0:
        return "N/A"
    for batas, akhiran in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= batas:
            return f"${n / batas:.1f}{akhiran}"
    return f"${n:.0f}"


def format_change(perubahan):
    """(teks, arah). Perubahan di bawah ±0.05% dianggap 0."""
    if abs(perubahan) < 0.05:
        return "0.0%", 0
    return f"{perubahan:+.1f}%", (1 if perubahan > 0 else -1)


def format_harga_ringkas(n):
    if n is None or n <= 0:
        return "N/A"
    if n >= 1000:
        return f"${n:,.0f}"
    if n >= 1:
        return f"${n:,.2f}"
    if n >= 0.01:
        return f"${n:.4f}"
    return f"${n:.6f}"


def tanda(perubahan):
    if perubahan is None:
        return "⚪ N/A"
    teks, arah = format_change(perubahan)
    return f"{'🟢' if arah > 0 else '🔴' if arah < 0 else '⚪'} {teks}"


def format_funding(f):
    return "N/A" if f is None else f"{f:+.3f}%"


def selisih_persen(a, b):
    return (a - b) / b * 100 if a and b else None


# ------------------------------------------------------------------
# 7. SUSUN PESAN
# ------------------------------------------------------------------
def bagian_pagi(btc, sumber_candle, tick_bybit, tick_binance, tick_cadangan, fng, glob,
                agenda, berita, bias, catatan, sekarang_wib):
    b = []
    b.append(f"🌅 <b>LAPORAN PAGI — Crypto Hunter Radar</b>")
    b.append(f"📅 {tanggal_indo(sekarang_wib)} ({sekarang_wib:%H:%M} WIB)")
    b.append("")

    # --- BTC ---
    tick = tick_bybit or tick_binance or tick_cadangan
    harga = btc.get("harga") if btc else None
    ubah = tick.get("ubah") if tick else None
    if harga:
        b.append(f"₿ <b>BTC {format_harga_ringkas(harga)}</b> | 24j {tanda(ubah)}")
        if tick_bybit and tick_binance and tick_bybit.get("harga") and tick_binance.get("harga"):
            b.append(f"   Bybit {format_harga_ringkas(tick_bybit['harga'])} | "
                     f"Binance {format_harga_ringkas(tick_binance['harga'])}")
        if btc.get("ema50_h"):
            posisi = "di atas" if harga > btc["ema50_h"] else "di bawah"
            ikon = "📈" if harga > btc["ema50_h"] else "📉"
            teks = f"   Harian: {posisi} EMA50 ({format_harga_ringkas(btc['ema50_h'])}) {ikon}"
            if btc.get("ema200_h"):
                teks += f" | EMA200 {format_harga_ringkas(btc['ema200_h'])}"
            b.append(teks)
        if btc.get("ema21_4") and btc.get("ema50_4"):
            arah = "naik 📈" if btc["ema21_4"] > btc["ema50_4"] else "turun 📉"
            b.append(f"   4 jam: tren {arah} (EMA21 vs EMA50)")
    if harga and "support" in btc:
        s, r = btc.get("support"), btc.get("resisten")
        teks_s = (f"{format_harga_ringkas(s)} ({selisih_persen(s, harga):+.1f}%)"
                  if s else "belum ada (harga di bawah semua swing 30 hari ⚠️)")
        teks_r = (f"{format_harga_ringkas(r)} ({selisih_persen(r, harga):+.1f}%)"
                  if r else "belum ada (harga di atas semua swing 30 hari)")
        b.append(f"🎯 Level BTC (swing 4j): S {teks_s} | R {teks_r}")
    if not harga:
        b.append("₿ BTC: data tidak tersedia")

    # --- Funding ---
    f_bybit = tick_bybit.get("funding") if tick_bybit else None
    f_binance = tick_binance.get("funding") if tick_binance else None
    if f_bybit is not None or f_binance is not None:
        bagian = []
        if f_bybit is not None:
            bagian.append(f"Bybit {format_funding(f_bybit)}")
        if f_binance is not None:
            bagian.append(f"Binance {format_funding(f_binance)}")
        b.append(f"💸 Funding BTC: {' | '.join(bagian)}")

    # --- Sentimen ---
    if fng:
        teks = f"😱 Fear &amp; Greed: <b>{fng['nilai']}</b> ({fng['label']})"
        if fng.get("kemarin") is not None:
            teks += f" | kemarin {fng['kemarin']}"
        b.append(teks)
    if glob and glob.get("dominasi") is not None:
        teks = f"📊 Dominasi BTC {glob['dominasi']:.1f}%"
        if glob.get("ubah_mcap") is not None:
            teks += f" | Total mcap {glob['ubah_mcap']:+.1f}%"
        b.append(teks)
    b.append("")

    # --- Bias ---
    b.append(f"🧭 <b>BIAS HARI INI: {bias}</b>")
    for c in catatan:
        b.append(f"   • {c}")
    b.append("")

    # --- Agenda makro ---
    if agenda is None:
        b.append("📅 Agenda makro: kalender tidak bisa diakses")
    elif not agenda:
        b.append(f"📅 Agenda makro: tidak ada rilis besar AS {HARI_AGENDA} hari ke depan")
    else:
        b.append("📅 <b>Agenda makro AS (dampak besar):</b>")
        sekarang_utc = sekarang_wib.astimezone(timezone.utc)
        for ev in agenda:
            w = ev["waktu"].astimezone(WIB)
            dekat = ev["waktu"] - sekarang_utc <= timedelta(hours=JAM_AGENDA_DEKAT)
            teks = (f"   {'⚠️' if dekat else '•'} {HARI[w.weekday()]} {w.day} {BULAN[w.month - 1]} "
                    f"{w:%H:%M} — {html.escape(ev['judul'])}")
            if ev.get("perkiraan"):
                teks += f" (perk. {html.escape(str(ev['perkiraan']))})"
            b.append(teks)
    b.append("")

    # --- Berita ---
    if berita:
        b.append("📰 <b>Berita terbaru:</b>")
        for br in berita:
            judul = html.escape(br["judul"])
            if br.get("tautan", "").startswith("http"):
                tautan = html.escape(br["tautan"], quote=True)
                b.append(f"   • [{br['kode']}] <a href=\"{tautan}\">{judul}</a>")
            else:
                b.append(f"   • [{br['kode']}] {judul}")
        b.append("")

    sumber = " ".join(f"{n} {s}" for n, s in STATUS_SUMBER.items())
    b.append(f"🔌 Sumber: {sumber}")
    if sumber_candle:
        b.append(f"   (candle BTC dari {sumber_candle})")
    return "\n".join(b)


def bagian_top10(tampil, total_token, jumlah_disembunyikan):
    if not tampil:
        return "🏆 <b>Top 10 kredibilitas:</b> data CoinGecko gagal diambil"
    b = [f"🏆 <b>Top {JUMLAH_TAMPIL} kredibilitas</b> ({total_token} token"
         + (f", {jumlah_disembunyikan} stable/wrapped disembunyikan" if jumlah_disembunyikan else "")
         + ")"]
    for i, h in enumerate(tampil[:JUMLAH_TAMPIL], start=1):
        b.append(f"{i}. <b>{html.escape(h['simbol'])}</b> {format_harga_ringkas(h['harga'])} | "
                 f"{tanda(h['perubahan'])}\n"
                 f"    Vol {format_volume(h['volume'])} | Skor {h['skor']} ({h['alasan']})")
    b.append("")
    b.append(f"ℹ️ V = volume (maks {POIN_VOLUME}), S = stabil 24j (maks {POIN_STABIL}), "
             f"M = market cap (maks {POIN_MARKET_CAP})")
    b.append("⚠️ <i>Bukan saran investasi. Analisis setup tetap manual.</i>")
    return "\n".join(b)


# ------------------------------------------------------------------
# 8. TELEGRAM
# ------------------------------------------------------------------
def kirim_telegram(pesan):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("[INFO] Token atau Chat ID Telegram belum diatur. Lewati pengiriman.")
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": pesan,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            hasil = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            hasil = json.loads(e.read().decode("utf-8"))
        except Exception:
            hasil = {"ok": False, "error_code": e.code}
    except Exception as e:
        print(f"[ERROR] Gagal kirim ke Telegram: {type(e).__name__}: {e}")
        return False
    if hasil.get("ok"):
        print("[OK] Pesan Telegram terkirim.")
        return True
    print(f"[ERROR] Telegram menolak: {hasil.get('error_code')} {hasil.get('description', '')}")
    return False


def kirim_laporan(bagian):
    """Gabung semua bagian jadi satu pesan; jika terlalu panjang, kirim terpisah."""
    gabung = "\n\n".join(bagian)
    if len(gabung) <= BATAS_PESAN_TELEGRAM:
        return kirim_telegram(gabung)
    ok = True
    for teks in bagian:
        ok = kirim_telegram(teks[:BATAS_PESAN_TELEGRAM]) and ok
    return ok


def teks_polos(pesan):
    """Versi tanpa tag HTML untuk ditampilkan di terminal."""
    return html.unescape(re.sub(r"<[^>]+>", "", pesan))


# ------------------------------------------------------------------
# 9. PROGRAM UTAMA
# ------------------------------------------------------------------
def coba(nama, fungsi, *args):
    """Jalankan satu bagian; kalau error, catat dan lanjut (laporan tetap terkirim)."""
    try:
        return fungsi(*args)
    except Exception as e:
        print(f"[ERROR] Bagian {nama} gagal: {type(e).__name__}: {e}")
        return None


def main():
    print("\n=== CRYPTO HUNTER - LAPORAN PAGI ===")
    sekarang_wib = datetime.now(WIB)

    # 1. Top 100 CoinGecko (juga cadangan harga BTC)
    data = coba("top100", ambil_data)
    tampil, disembunyikan = [], 0
    harga_cg, ubah_cg = None, None
    if data:
        hasil = analisis(data)
        tampil = [h for h in hasil if layak_trading(h)] if SEMBUNYIKAN_STABLE_WRAPPED else hasil
        disembunyikan = len(hasil) - len(tampil)
        for t in data:
            if str(t.get("symbol", "")).lower() == "btc":
                harga_cg = angka(t.get("current_price"), None)
                ubah_cg = angka(t.get("price_change_percentage_24h"), None)
                break

    # 2. BTC dari dua bursa
    print("[INFO] Mengambil data BTC dari Bybit & Binance...")
    tick_bybit = coba("ticker Bybit", ticker_bybit)
    tick_binance = coba("ticker Binance", ticker_binance)
    hasil_candle = coba("candle BTC", ambil_candle_btc) or (None, None, None)
    harian, empat_jam, sumber_candle = hasil_candle

    harga_btc = ((tick_bybit or {}).get("harga") or (tick_binance or {}).get("harga") or harga_cg)
    # Cadangan perubahan 24j dari CoinGecko jika bursa tidak memberikannya
    tick_cadangan = {"harga": harga_btc, "ubah": ubah_cg, "funding": None}
    for t in (tick_bybit, tick_binance):
        if t and t.get("ubah") is None:
            t["ubah"] = ubah_cg

    btc = None
    if harian and empat_jam:
        btc = coba("analisa BTC", analisa_btc, harian, empat_jam, harga_btc)
    elif harga_btc:
        btc = {"harga": harga_btc}

    # 3. Sentimen, agenda, berita
    print("[INFO] Mengambil sentimen, agenda makro & berita...")
    fng = coba("Fear & Greed", ambil_fear_greed)
    glob = coba("global CoinGecko", ambil_global)
    agenda = coba("agenda makro", ambil_agenda)
    berita = coba("berita", ambil_berita) or []

    # 4. Bias
    funding_list = [x.get("funding") for x in (tick_bybit, tick_binance) if x and x.get("funding") is not None]
    funding = sum(funding_list) / len(funding_list) if funding_list else None
    sekarang_utc = sekarang_wib.astimezone(timezone.utc)
    agenda_dekat = bool(agenda) and any(
        ev["waktu"] - sekarang_utc <= timedelta(hours=JAM_AGENDA_DEKAT) for ev in agenda)
    bias, catatan = tentukan_bias(btc, fng, funding, agenda_dekat)

    # 5. Susun & kirim
    pagi = bagian_pagi(btc, sumber_candle, tick_bybit, tick_binance, tick_cadangan, fng, glob,
                       agenda, berita, bias, catatan, sekarang_wib)
    top = bagian_top10(tampil, len(data) if data else 0, disembunyikan)

    print()
    print(teks_polos(pagi))
    print()
    print(teks_polos(top))
    print()

    if not data and not btc:
        print("[GAGAL] CoinGecko dan data BTC sama-sama gagal. Laporan tidak dikirim.")
        sys.exit(1)
    kirim_laporan([pagi, top])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[INFO] Dihentikan oleh pengguna.")
        sys.exit(0)
