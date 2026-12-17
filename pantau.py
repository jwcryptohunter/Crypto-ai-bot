#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PEMANTAU SETUP (pantau.py) - Crypto Hunter Radar
================================================
Memantau setup yang SUDAH direncanakan, lalu mengabari lewat Telegram
saat harga masuk zona, saat pemicu entry terpenuhi, atau saat setup batal.
Bot TIDAK membuka posisi. Eksekusi tetap manual di Bybit.

PERINTAH TELEGRAM (ketik ke bot Crypto Hunter Radar):

  /fibo SOLUSDT long 52.10 56.40
      Cara termudah (metode Fibo Pullback). Isi swing low & swing high
      (urutan bebas). Bot menghitung sendiri:
        zona entry = fib 0.5 - 0.618, batal = 0.786, TP1 = swing (level 0)

  /pantau SOLUSDT long 54.2-54.8 batal 53.6
  /pantau TRUMPUSDT long zona 0.795-0.798 batal 0.790 sampai 19:00   (kata "zona" boleh)
      Zona & level batal diisi manual. Tambahan opsional:
        tp 56.4     -> target, sekaligus untuk menghitung R:R
        sl 53.5     -> stop loss rencana (default = level batal)
        jam 12      -> masa berlaku 12 jam (default 24 jam)
        sampai 19:00 -> berlaku sampai jam 19:00 WIB (lewat = besok)
        pemicu ema  -> pakai pemicu EMA (default: rejection)

  /daftar          lihat setup yang sedang dipantau
  /stop SOLUSDT    berhenti memantau satu koin   (/stop semua = hapus semua)
  /bantuan         contoh perintah

ALUR TIAP SETUP (dicek setiap candle 15m TUTUP):
  1. Harga menyentuh zona          -> "Zona tercapai"
  2. Candle pemicu tutup di zona   -> "Pemicu terpenuhi" (lalu pemantauan selesai)
       rejection (default): pin bar atau engulfing searah setup
       ema                : candle tutup di atas (long) / bawah (short) EMA9 & EMA21
  3. Candle tutup melewati batal   -> "Setup batal"
     Harga bikin high/low baru melewati TP1 sebelum ke zona -> "tarik ulang fib"
     Masa berlaku habis            -> "Setup kedaluwarsa"

Hanya perintah dari TELEGRAM_CHAT_ID Anda yang dilayani.
Jalankan di sesi Termux tersendiri:   python pantau.py
"""

import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

try:
    import bot_screener as bot
except ImportError:
    print("[ERROR] bot_screener.py harus ada di folder yang sama dengan pantau.py")
    sys.exit(1)

# ------------------------------------------------------------
# KONFIGURASI
# ------------------------------------------------------------
MAKS_SETUP = 3                  # batas koin dipantau sekaligus (cegah overtrading)
JAM_BERLAKU_DEFAULT = 24        # masa berlaku setup (jam)
PEMICU_DEFAULT = "rejection"    # "rejection" atau "ema"
DETIK_SETELAH_TUTUP = 20        # cek candle 20 detik setelah candle 15m tutup
DETIK_TUNGGU_PESAN = 10         # lama menunggu pesan Telegram per putaran (pendek = lebih tahan gangguan jaringan)
FILE_STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pantau_state.json")
FILE_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pantau_log.csv")

# Level Fibonacci (metode Fibo Pullback v0.1)
FIB_ZONA_ATAS = 0.5             # untuk long: batas atas zona (lebih dekat ke swing high)
FIB_ZONA_BAWAH = 0.618          # golden ratio
FIB_BATAL = 0.786               # tembus = setup batal

# Definisi candle rejection
PINBAR_EKOR_MIN = 2.0           # ekor minimal 2x badan candle
PINBAR_EKOR_PORSI = 0.5         # ekor minimal 50% dari panjang candle

URL_BINANCE_FUTURES = "https://fapi.binance.com/fapi/v1/klines"
URL_BINANCE_SPOT = "https://data-api.binance.vision/api/v3/klines"
MENIT_15_MS = 15 * 60 * 1000


# ------------------------------------------------------------
# DATA CANDLE (Bybit, cadangan Binance)
# ------------------------------------------------------------
def _ubah_baris(baris, urut_terbaru_dulu):
    hasil = []
    for k in (reversed(baris) if urut_terbaru_dulu else baris):
        try:
            hasil.append({"ts": int(k[0]), "open": float(k[1]), "high": float(k[2]),
                          "low": float(k[3]), "close": float(k[4])})
        except (IndexError, TypeError, ValueError):
            continue
    return hasil


def candle_15m(simbol, limit=60):
    """Candle 15m yang SUDAH TUTUP (urut lama -> baru), dengan timestamp."""
    hasil = bot.bybit_get("/v5/market/kline", {
        "category": "linear", "symbol": simbol, "interval": "15", "limit": limit + 1})
    if hasil and hasil.get("list"):
        return _ubah_baris(hasil["list"][1:], True), "Bybit"   # [0] = candle berjalan

    sekarang_ms = int(time.time() * 1000)
    for url in (URL_BINANCE_FUTURES, URL_BINANCE_SPOT):
        try:
            q = urllib.parse.urlencode({"symbol": simbol, "interval": "15m", "limit": limit + 1})
            req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "pantau/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode("utf-8"))
            if isinstance(data, list) and data:
                tutup = [b for b in data if int(b[6]) < sekarang_ms]
                return _ubah_baris(tutup, False), "Binance"
        except Exception as e:
            print(f"[PERINGATAN] Binance {url.split('/')[2]}: {type(e).__name__}")
    return None, None


# ------------------------------------------------------------
# POLA CANDLE
# ------------------------------------------------------------
def pin_bar(c, arah):
    """Pin bar searah setup: ekor panjang ke arah zona, tutup jauh dari ekor."""
    rentang = c["high"] - c["low"]
    if rentang <= 0:
        return False
    badan = abs(c["close"] - c["open"])
    if arah == "LONG":
        ekor = min(c["open"], c["close"]) - c["low"]
        tutup_bagus = c["close"] >= c["low"] + rentang * 0.5
    else:
        ekor = c["high"] - max(c["open"], c["close"])
        tutup_bagus = c["close"] <= c["high"] - rentang * 0.5
    return (ekor >= PINBAR_EKOR_MIN * max(badan, rentang * 0.05)
            and ekor >= PINBAR_EKOR_PORSI * rentang and tutup_bagus)


def engulfing(sebelum, c, arah):
    """Engulfing searah setup: badan candle menelan badan candle sebelumnya."""
    if arah == "LONG":
        return (sebelum["close"] < sebelum["open"] and c["close"] > c["open"]
                and c["close"] >= sebelum["open"] and c["open"] <= sebelum["close"])
    return (sebelum["close"] > sebelum["open"] and c["close"] < c["open"]
            and c["close"] <= sebelum["open"] and c["open"] >= sebelum["close"])


# ------------------------------------------------------------
# STATE & LOG
# ------------------------------------------------------------
def baca_state():
    try:
        with open(FILE_STATE, encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("offset", 0)
        data.setdefault("setups", {})
        return data
    except (OSError, ValueError):
        return {"offset": 0, "setups": {}}


def simpan_state(state):
    tmp = FILE_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE_STATE)


def catat(setup, kejadian, harga, catatan=""):
    baru = not os.path.exists(FILE_LOG)
    try:
        with open(FILE_LOG, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if baru:
                w.writerow(["waktu_wib", "simbol", "arah", "kejadian", "harga",
                            "zona_bawah", "zona_atas", "batal", "tp", "pemicu", "catatan"])
            w.writerow([bot.jam_wib(), setup["simbol"], setup["arah"], kejadian,
                        harga, setup["zona_bawah"], setup["zona_atas"], setup["batal"],
                        setup.get("tp") or "", setup["pemicu"], catatan])
    except OSError as e:
        print(f"[PERINGATAN] Gagal menulis {FILE_LOG}: {e}")


# ------------------------------------------------------------
# PERINTAH TELEGRAM
# ------------------------------------------------------------
def esc(teks):
    return str(teks).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def h(n):
    return bot.format_harga(n) if n is not None else "-"


def angka(teks):
    return float(str(teks).replace(",", "."))


def rapikan_simbol(teks):
    s = teks.upper().replace("/", "").replace("-", "")
    return s if s.endswith(("USDT", "USDC")) else s + "USDT"


TEKS_BANTUAN = (
    "🛰 <b>PEMANTAU SETUP</b>\n\n"
    "<b>Cara termudah (Fibo Pullback):</b>\n"
    "<code>/fibo SOLUSDT long 52.10 56.40</code>\n"
    "isi swing low &amp; swing high → zona 0.5–0.618, batal 0.786, TP1 = swing\n\n"
    "<b>Manual:</b>\n"
    "<code>/pantau SOLUSDT long 54.2-54.8 batal 53.6 tp 56.4</code>\n"
    "opsional: <code>sl 53.5</code> | <code>jam 12</code> atau <code>sampai 19:00</code> | <code>pemicu ema</code>\n\n"
    "<code>/daftar</code> lihat yang dipantau\n"
    "<code>/stop SOLUSDT</code> atau <code>/stop semua</code>\n\n"
    f"Maks {MAKS_SETUP} koin. Dicek tiap candle 15m tutup. Bot tidak membuka posisi."
)


def ringkas_setup(s):
    teks = (f"<b>{esc(s['simbol'])}</b> {'🟢 LONG' if s['arah'] == 'LONG' else '🔴 SHORT'} | "
            f"zona {h(s['zona_bawah'])}–{h(s['zona_atas'])} | batal {h(s['batal'])}")
    if s.get("tp"):
        teks += f" | TP1 {h(s['tp'])}"
    status = {"menunggu": "⏳ menunggu zona", "di_zona": "🎯 di zona, tunggu pemicu"}
    berakhir = datetime.fromtimestamp(s["berakhir"], bot.WIB).strftime("%d/%m %H:%M")
    teks += f"\n   {status.get(s['status'], s['status'])} | pemicu {s['pemicu']} | s/d {berakhir} WIB"
    return teks


def buat_setup(simbol, arah, zona_bawah, zona_atas, batal, tp=None, sl=None,
               jam=JAM_BERLAKU_DEFAULT, pemicu=PEMICU_DEFAULT, sumber="manual"):
    """Validasi & susun setup. Mengembalikan (setup, pesan_error)."""
    zona_bawah, zona_atas = sorted((zona_bawah, zona_atas))
    if arah == "LONG":
        if batal >= zona_bawah:
            return None, "Untuk LONG, level batal harus DI BAWAH zona."
        if tp is not None and tp <= zona_atas:
            return None, "Untuk LONG, TP harus DI ATAS zona."
    else:
        if batal <= zona_atas:
            return None, "Untuk SHORT, level batal harus DI ATAS zona."
        if tp is not None and tp >= zona_bawah:
            return None, "Untuk SHORT, TP harus DI BAWAH zona."
    if not 0.25 <= jam <= 168:
        return None, "Masa berlaku harus antara 15 menit dan 168 jam."
    sekarang = time.time()
    return {
        "simbol": simbol, "arah": arah, "zona_bawah": zona_bawah, "zona_atas": zona_atas,
        "batal": batal, "tp": tp, "sl": sl if sl is not None else batal,
        "pemicu": pemicu, "sumber": sumber, "status": "menunggu",
        "dibuat": sekarang, "berakhir": sekarang + jam * 3600,
        "ts_terakhir": 0,
    }, None


def jam_berlaku(opsi):
    """
    Masa berlaku dari opsi:  jam 12  (12 jam)  atau  sampai 19:00  (jam WIB;
    kalau jam itu sudah lewat hari ini, berarti besok).
    """
    if "sampai" in opsi:
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", opsi["sampai"])
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ValueError("format sampai harus jam WIB, contoh: sampai 19:00")
        sekarang = datetime.now(bot.WIB)
        target = sekarang.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        if target <= sekarang:
            target += timedelta(days=1)
        return max(1.0, (target - sekarang).total_seconds() / 3600)
    return float(opsi.get("jam", JAM_BERLAKU_DEFAULT))


def urai_pantau(kata):
    """/pantau SIMBOL long|short [zona] A-B batal X [tp Y] [sl Z] [jam N | sampai HH:MM] [pemicu ema|rejection]"""
    kata = [k for i, k in enumerate(kata) if not (i == 3 and k.lower() == "zona")]
    if len(kata) < 5:
        raise ValueError("format kurang lengkap")
    simbol, arah = rapikan_simbol(kata[1]), kata[2].upper()
    if arah not in ("LONG", "SHORT"):
        raise ValueError("arah harus long atau short")
    zona = re.split(r"\s*-\s*|~", kata[3])
    if len(zona) != 2:
        raise ValueError("zona ditulis seperti 54.2-54.8")
    zb, za = angka(zona[0]), angka(zona[1])
    opsi = {}
    sisa = kata[4:]
    for i in range(0, len(sisa) - 1, 2):
        opsi[sisa[i].lower()] = sisa[i + 1]
    if "batal" not in opsi:
        raise ValueError("level batal wajib diisi, contoh: batal 53.6")
    pemicu = opsi.get("pemicu", PEMICU_DEFAULT).lower()
    if pemicu not in ("rejection", "ema"):
        raise ValueError("pemicu: rejection atau ema")
    return buat_setup(simbol, arah, zb, za, angka(opsi["batal"]),
                      tp=angka(opsi["tp"]) if "tp" in opsi else None,
                      sl=angka(opsi["sl"]) if "sl" in opsi else None,
                      jam=jam_berlaku(opsi), pemicu=pemicu)


def urai_fibo(kata):
    """/fibo SIMBOL long|short SWING1 SWING2 [jam N] [pemicu ema]"""
    if len(kata) < 5:
        raise ValueError("format: /fibo SOLUSDT long 52.10 56.40")
    simbol, arah = rapikan_simbol(kata[1]), kata[2].upper()
    if arah not in ("LONG", "SHORT"):
        raise ValueError("arah harus long atau short")
    rendah, tinggi = sorted((angka(kata[3]), angka(kata[4])))
    if tinggi <= rendah:
        raise ValueError("swing low dan swing high tidak boleh sama")
    rentang = tinggi - rendah
    opsi = {kata[i].lower(): kata[i + 1] for i in range(5, len(kata) - 1, 2)}
    pemicu = opsi.get("pemicu", PEMICU_DEFAULT).lower()
    if pemicu not in ("rejection", "ema"):
        raise ValueError("pemicu: rejection atau ema")
    if arah == "LONG":      # tarik dari low ke high, koreksi turun
        level = lambda x: tinggi - rentang * x
        tp = tinggi
    else:                   # tarik dari high ke low, koreksi naik
        level = lambda x: rendah + rentang * x
        tp = rendah
    setup, err = buat_setup(simbol, arah, level(FIB_ZONA_ATAS), level(FIB_ZONA_BAWAH),
                            level(FIB_BATAL), tp=tp, jam=jam_berlaku(opsi),
                            pemicu=pemicu, sumber="fibo")
    if setup:
        setup["swing"] = [rendah, tinggi]
    return setup, err


def tambah_setup(state, setup):
    setups = state["setups"]
    if setup["simbol"] not in setups and len(setups) >= MAKS_SETUP:
        return (f"⛔ Sudah {MAKS_SETUP} koin dipantau (batas anti-overtrading). "
                f"Hapus dulu dengan /stop SIMBOL.")
    candle, sumber = candle_15m(setup["simbol"], limit=30)
    if not candle:
        return f"⛔ Data {esc(setup['simbol'])} tidak ditemukan. Cek ejaan simbol."
    harga = candle[-1]["close"]
    setup["ts_terakhir"] = candle[-1]["ts"]          # hanya candle sesudah ini yang dinilai
    long_ = setup["arah"] == "LONG"
    if (long_ and harga <= setup["batal"]) or (not long_ and harga >= setup["batal"]):
        return f"⛔ Harga sekarang ({h(harga)}) sudah melewati level batal. Setup tidak dipasang."

    ganti = setup["simbol"] in setups
    setups[setup["simbol"]] = setup
    if (long_ and harga <= setup["zona_atas"]) or (not long_ and harga >= setup["zona_bawah"]):
        posisi = "🎯 harga sudah DI ZONA, menunggu candle pemicu"
        setup["status"] = "di_zona"
    else:
        jarak = (harga - setup["zona_atas"]) / harga * 100 if long_ else (setup["zona_bawah"] - harga) / harga * 100
        posisi = f"⏳ harga {h(harga)}, jarak ke zona {abs(jarak):.2f}%"
    catat(setup, "PASANG", harga, setup["sumber"])
    teks = f"✅ Setup {'diperbarui' if ganti else 'dipasang'} ({sumber}):\n{ringkas_setup(setup)}\n{posisi}"
    if setup.get("swing"):
        teks += f"\n📐 swing {h(setup['swing'][0])} – {h(setup['swing'][1])}"
    return teks


def proses_perintah(state, teks):
    kata = teks.strip().split()
    if not kata:
        return None
    cmd = kata[0].lower().split("@")[0]
    try:
        if cmd in ("/start", "/bantuan", "/help"):
            return TEKS_BANTUAN
        if cmd == "/daftar":
            if not state["setups"]:
                return "📭 Tidak ada setup yang dipantau."
            return "📋 <b>Setup dipantau:</b>\n" + "\n".join(
                f"{i}. {ringkas_setup(s)}" for i, s in enumerate(state["setups"].values(), 1))
        if cmd == "/stop":
            if len(kata) < 2:
                return "Contoh: <code>/stop SOLUSDT</code> atau <code>/stop semua</code>"
            if kata[1].lower() == "semua":
                n = len(state["setups"])
                state["setups"].clear()
                return f"🗑 {n} setup dihapus."
            simbol = rapikan_simbol(kata[1])
            s = state["setups"].pop(simbol, None)
            if s:
                catat(s, "STOP", "", "dihentikan manual")
                return f"🗑 {esc(simbol)} berhenti dipantau."
            return f"{esc(simbol)} tidak ada di daftar."
        if cmd in ("/pantau", "/fibo"):
            setup, err = (urai_fibo if cmd == "/fibo" else urai_pantau)(kata)
            if err:
                return f"⛔ {err}"
            return tambah_setup(state, setup)
    except (ValueError, IndexError) as e:
        return f"⛔ Perintah tidak dikenali: {esc(e)}\n\n{TEKS_BANTUAN}"
    return None


# ------------------------------------------------------------
# PENILAIAN CANDLE
# ------------------------------------------------------------
def info_risiko(s, entry):
    """Teks SL & R:R untuk pesan pemicu."""
    risiko = abs(entry - s["sl"])
    teks = f"🛑 SL rencana: {h(s['sl'])}"
    if s.get("sumber") == "fibo":
        teks += " (level 0.786; kalau entry hanya di 0.5, SL boleh di bawah/atas 0.618)"
    if s.get("tp") and risiko > 0:
        teks += f"\n🎯 TP1: {h(s['tp'])} | R:R ≈ 1:{abs(s['tp'] - entry) / risiko:.1f}"
    return teks


def nilai_setup(s, candle):
    """
    Nilai candle baru untuk satu setup.
    Mengembalikan (daftar_pesan, selesai: bool).
    """
    pesan, long_ = [], s["arah"] == "LONG"
    tutup = [c["close"] for c in candle]
    ema9, ema21 = bot.ema(tutup, 9), bot.ema(tutup, 21)
    baru = [i for i, c in enumerate(candle) if c["ts"] > s["ts_terakhir"]]
    judul = f"<b>{esc(s['simbol'])}</b> {'🟢 LONG' if long_ else '🔴 SHORT'}"

    for i in baru:
        c = candle[i]
        s["ts_terakhir"] = c["ts"]
        jam_c = datetime.fromtimestamp((c["ts"] + MENIT_15_MS) / 1000, bot.WIB).strftime("%H:%M")

        # 1. Batal: candle TUTUP melewati level batal
        if (long_ and c["close"] < s["batal"]) or (not long_ and c["close"] > s["batal"]):
            pesan.append(f"❌ {judul}: <b>SETUP BATAL</b>\nCandle 15m {jam_c} tutup {h(c['close'])}, "
                         f"melewati level batal {h(s['batal'])}. Pemantauan dihentikan.")
            catat(s, "BATAL", c["close"], "tutup melewati level batal")
            return pesan, True

        # 2. Struktur berubah: harga sudah melewati TP1/swing sebelum menyentuh zona
        if s["status"] == "menunggu" and s.get("tp") and (
                (long_ and c["high"] > s["tp"]) or (not long_ and c["low"] < s["tp"])):
            pesan.append(f"🔄 {judul}: harga membuat {'high' if long_ else 'low'} baru "
                         f"({h(c['high'] if long_ else c['low'])}) sebelum menyentuh zona.\n"
                         f"Struktur berubah, <b>tarik ulang fib</b> dari swing baru. Pemantauan dihentikan.")
            catat(s, "STRUKTUR_BARU", c["close"], "lewat TP1 sebelum zona")
            return pesan, True

        # 3. Zona tercapai
        sentuh = (c["low"] <= s["zona_atas"]) if long_ else (c["high"] >= s["zona_bawah"])
        if s["status"] == "menunggu" and sentuh:
            s["status"] = "di_zona"
            pesan.append(f"🎯 {judul}: <b>ZONA TERCAPAI</b> (candle {jam_c})\n"
                         f"Zona {h(s['zona_bawah'])}–{h(s['zona_atas'])}, tutup {h(c['close'])}.\n"
                         f"Tunggu candle pemicu ({s['pemicu']}). Jangan maksa entry.")
            catat(s, "ZONA", c["close"])

        # 4. Pemicu (hanya setelah zona tercapai, boleh di candle yang sama)
        if s["status"] == "di_zona":
            alasan = None
            if s["pemicu"] == "ema":
                if long_ and c["close"] > ema9[i] and c["close"] > ema21[i]:
                    alasan = "candle tutup di atas EMA9 & EMA21"
                elif not long_ and c["close"] < ema9[i] and c["close"] < ema21[i]:
                    alasan = "candle tutup di bawah EMA9 & EMA21"
            else:
                di_zona = (c["low"] <= s["zona_atas"] and c["close"] > s["batal"]) if long_ else \
                          (c["high"] >= s["zona_bawah"] and c["close"] < s["batal"])
                if di_zona and pin_bar(c, s["arah"]):
                    alasan = "pin bar (rejection) di zona"
                elif di_zona and i > 0 and engulfing(candle[i - 1], c, s["arah"]):
                    alasan = f"{'bullish' if long_ else 'bearish'} engulfing di zona"
            if alasan:
                pesan.append(f"🚀 {judul}: <b>PEMICU TERPENUHI</b>\n"
                             f"Candle 15m {jam_c}: {alasan}.\n"
                             f"💰 Entry sekitar {h(c['close'])}\n{info_risiko(s, c['close'])}\n"
                             f"Cek chart dulu, lalu eksekusi manual (1 order + SL, TP parsial dari tab Posisi).\n"
                             f"Pemantauan {esc(s['simbol'])} selesai.")
                catat(s, "PEMICU", c["close"], alasan)
                return pesan, True

    # 5. Kedaluwarsa
    if time.time() > s["berakhir"]:
        pesan.append(f"⌛ {judul}: masa berlaku habis tanpa pemicu. Pemantauan dihentikan.")
        catat(s, "KEDALUWARSA", candle[-1]["close"] if candle else "")
        return pesan, True
    return pesan, False


def cek_semua(state):
    for simbol in list(state["setups"]):
        s = state["setups"][simbol]
        candle, _ = candle_15m(simbol, limit=60)
        if not candle:
            print(f"[PERINGATAN] Candle {simbol} gagal diambil, dicoba lagi candle berikutnya.")
            continue
        daftar_pesan, selesai = nilai_setup(s, candle)
        for p in daftar_pesan:
            bot.kirim_telegram(p)
        if selesai:
            state["setups"].pop(simbol, None)
        print(f"[INFO] {simbol}: {s['status']}{' (selesai)' if selesai else ''}")


# ------------------------------------------------------------
# TELEGRAM getUpdates
# ------------------------------------------------------------
def ambil_pesan(state, timeout):
    url = (f"https://api.telegram.org/bot{bot.TELEGRAM_BOT_TOKEN}/getUpdates?"
           + urllib.parse.urlencode({"offset": state["offset"], "timeout": int(timeout),
                                     "allowed_updates": json.dumps(["message"])}))
    with urllib.request.urlopen(url, timeout=timeout + 15) as r:
        data = json.loads(r.read().decode("utf-8"))
    hasil = []
    for u in data.get("result", []):
        state["offset"] = u["update_id"] + 1
        m = u.get("message") or {}
        if str(m.get("chat", {}).get("id")) != str(bot.TELEGRAM_CHAT_ID):
            print("[PERINGATAN] Pesan dari chat lain diabaikan.")
            continue
        if m.get("text"):
            hasil.append(m["text"])
    return hasil


def waktu_cek_berikut():
    """Saat cek berikutnya: DETIK_SETELAH_TUTUP detik setelah candle 15m berikutnya tutup."""
    sekarang = time.time()
    berikut = (int(sekarang) // 900) * 900 + DETIK_SETELAH_TUTUP
    while berikut <= sekarang:
        berikut += 900
    return berikut


def main():
    if not bot.TELEGRAM_BOT_TOKEN or not bot.TELEGRAM_CHAT_ID:
        print("[ERROR] TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID belum diatur (cek ~/.bashrc).")
        sys.exit(1)
    state = baca_state()
    print(f"=== PEMANTAU SETUP | {bot.jam_wib()} | {len(state['setups'])} setup tersimpan ===")
    print("Kirim /bantuan ke bot Telegram. Tekan CTRL+C untuk berhenti.")
    bot.kirim_telegram(f"🛰 Pemantau setup aktif ({len(state['setups'])} setup). Ketik /bantuan.")

    gagal = 0
    jadwal_cek = waktu_cek_berikut()
    while True:
        try:
            # 1. Terima perintah Telegram. Kalau gagal, pengecekan candle TETAP jalan.
            sisa = jadwal_cek - time.time()
            try:
                for teks in ambil_pesan(state, max(1, min(DETIK_TUNGGU_PESAN, sisa))):
                    print(f"[PERINTAH] {teks}")
                    balasan = proses_perintah(state, teks)
                    if balasan:
                        bot.kirim_telegram(balasan)
                    simpan_state(state)
                if gagal:
                    print(f"[INFO] Koneksi Telegram pulih setelah {gagal}x gagal.")
                gagal = 0
            except Exception as e:
                gagal += 1
                kode = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
                if gagal == 1 or gagal % 20 == 0:     # tidak membanjiri layar
                    print(f"[PERINGATAN] Gagal menerima pesan Telegram ({kode}), "
                          f"{gagal}x berturut-turut. Dicoba terus otomatis.")
                if isinstance(e, urllib.error.HTTPError) and e.code == 409:
                    print("[ERROR] Ada program lain yang juga membaca pesan bot (getUpdates/webhook).")
                time.sleep(max(0, min(5 * min(gagal, 6), jadwal_cek - time.time())))

            # 2. Cek setup setiap candle 15m tutup
            if time.time() >= jadwal_cek:
                jadwal_cek = waktu_cek_berikut()
                if state["setups"]:
                    print(f"[INFO] Cek candle 15m | {bot.jam_wib()}")
                    try:
                        cek_semua(state)
                    except Exception as e:
                        print(f"[ERROR] Cek setup gagal: {type(e).__name__}: {e}")
                    simpan_state(state)
        except KeyboardInterrupt:
            simpan_state(state)
            print("\n[INFO] Pemantau dihentikan.")
            return

if __name__ == "__main__":
    main()