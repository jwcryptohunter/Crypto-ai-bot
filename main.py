#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bot Analisis Crypto - Skor Kredibilitas Token + Notifikasi Telegram
====================================================================
Mengambil 100 token teratas dari CoinGecko (gratis, tanpa API key),
memberi skor kredibilitas 0-100, menampilkan 10 token terbaik,
dan kirim hasil ke Telegram.

Cara menjalankan:
    python main.py
"""

import html
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

# Server GitHub memakai jam UTC, jadi waktu dikonversi ke WIB (UTC+7)
WIB = timezone(timedelta(hours=7))


def jam_wib(fmt="%Y-%m-%d %H:%M"):
    return datetime.now(WIB).strftime(fmt) + " WIB"

# ------------------------------------------------------------------
# KONFIGURASI TELEGRAM (dari environment variables - AMAN!)
# Token TIDAK ditulis di kode, jadi tidak ter-expose di GitHub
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
# IMPORT HTTP CLIENT
# ------------------------------------------------------------------
try:
    import requests
    PAKAI_REQUESTS = True
except ImportError:
    import urllib.request
    import urllib.error
    import urllib.parse
    PAKAI_REQUESTS = False

# ------------------------------------------------------------------
# KONFIGURASI COINGECKO
# ------------------------------------------------------------------
API_URL = "https://api.coingecko.com/api/v3/coins/markets"
PARAMS = {
    "vs_currency": "usd",
    "order": "market_cap_desc",
    "per_page": 100,
    "page": 1,
    "sparkline": "false",
    "price_change_percentage": "24h",
}
TIMEOUT = 15
MAX_PERCOBAAN = 3
JEDA_RETRY = 5
JUMLAH_TAMPIL = 10

# Aturan skor
# SKOR BERTINGKAT (0-100). Bobot sama seperti sebelumnya, tapi poin
# diberikan bertahap sesuai peringkat, bukan "dapat penuh atau nol".
POIN_VOLUME = 40          # volume 24j: makin besar dibanding token lain, makin tinggi
POIN_STABIL = 30          # perubahan harga 24j: makin wajar/stabil, makin tinggi
POIN_MARKET_CAP = 30      # market cap: makin besar dibanding token lain, makin tinggi

# Zona stabil: poin penuh di antara STABIL_IDEAL_MIN..STABIL_IDEAL_MAX,
# lalu turun bertahap sampai 0 di STABIL_MIN / STABIL_MAX
STABIL_MIN = -10.0
STABIL_IDEAL_MIN = -3.0
STABIL_IDEAL_MAX = 5.0
STABIL_MAX = 20.0

# ------------------------------------------------------------------
# FILTER TAMPILAN
# Stablecoin (USDT, USDC, ...) dan token wrapped/staked (WBTC, stETH, ...)
# tetap dihitung skornya, tapi TIDAK ditampilkan di Top 10 & Telegram,
# karena tidak berguna untuk dipilih sebagai koin trading.
# Ubah ke False kalau ingin menampilkan semuanya.
# ------------------------------------------------------------------
SEMBUNYIKAN_STABLE_WRAPPED = True
SIMBOL_DISEMBUNYIKAN = {
    # Stablecoin & token yang dipatok ke dolar/aset riil
    "USDT", "USDC", "DAI", "USDE", "USDS", "FDUSD", "TUSD", "PYUSD", "USD1",
    "USDD", "BUSD", "RLUSD", "USDTB", "USD0", "GHO", "FRAX", "LUSD", "CRVUSD",
    "SUSDE", "SUSDS", "BSC-USD", "BUIDL", "USYC", "OUSG", "USTB", "USDF",
    "USDG", "USDX", "EURC", "FIGR_HELOC",
    # Versi wrapped / staked dari koin lain (duplikat BTC, ETH, SOL, BNB)
    "WBTC", "WETH", "STETH", "WSTETH", "WEETH", "EETH", "CBBTC", "RETH",
    "METH", "WBETH", "CBETH", "LBTC", "SOLVBTC", "CLBTC", "BTCB", "TBTC",
    "JITOSOL", "MSOL", "BNSOL", "JUPSOL", "BBSOL", "WBNB", "EZETH", "RSETH",
    "WBT",
}
KATA_DISEMBUNYIKAN = ("wrapped", "staked", "bridged", "usd")
# ------------------------------------------------------------------
# 1. AMBIL DATA DARI COINGECKO
# ------------------------------------------------------------------
def ambil_data():
    """Ambil data 100 token teratas."""
    headers = {"Accept": "application/json", "User-Agent": "crypto-bot/1.0"}

    for percobaan in range(1, MAX_PERCOBAAN + 1):
        try:
            print(f"[INFO] Mengambil data dari CoinGecko (percobaan {percobaan}/{MAX_PERCOBAAN})...")

            if PAKAI_REQUESTS:
                resp = requests.get(API_URL, params=PARAMS, headers=headers, timeout=TIMEOUT)
                status = resp.status_code
                if status == 200:
                    data = resp.json()
                else:
                    data = None
            else:
                url = API_URL + "?" + urllib.parse.urlencode(PARAMS)
                req = urllib.request.Request(url, headers=headers)
                try:
                    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                        status = r.status
                        data = json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    status = e.code
                    data = None

            if status == 200 and isinstance(data, list) and data:
                print(f"[OK] Berhasil mengambil {len(data)} token.\n")
                return data
            elif status == 429:
                print("[PERINGATAN] Kena rate limit CoinGecko. Menunggu...")
                time.sleep(JEDA_RETRY * 3)
                continue
            else:
                print(f"[ERROR] Respons tidak valid (HTTP {status}).")

        except json.JSONDecodeError:
            print("[ERROR] Data dari API bukan JSON yang valid.")
        except Exception as e:
            print(f"[ERROR] Gagal terhubung ke API: {type(e).__name__}: {e}")

        if percobaan < MAX_PERCOBAAN:
            print(f"[INFO] Mencoba lagi dalam {JEDA_RETRY} detik...")
            time.sleep(JEDA_RETRY)

    return None


# ------------------------------------------------------------------
# 2. FUNGSI BANTU
# ------------------------------------------------------------------
def angka(nilai, default=0.0):
    """Ubah nilai ke float dengan aman."""
    try:
        return float(nilai) if nilai is not None else default
    except (TypeError, ValueError):
        return default


def format_uang(n):
    """Format angka besar jadi singkat: 1.23T, 4.56B, 7.89M."""
    for batas, akhiran in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(n) >= batas:
            return f"${n / batas:.2f}{akhiran}"
    return f"${n:.2f}"


def format_harga(n):
    """Format harga."""
    if n >= 1:
        return f"${n:,.2f}"
    if n >= 0.01:
        return f"${n:.4f}"
    return f"${n:.8f}"


# ------------------------------------------------------------------
# 3. ANALISIS & HITUNG SKOR
# ------------------------------------------------------------------
def persentil(nilai, daftar_urut):
    """
    Posisi nilai di antara semua token, 0.0 (terkecil) sampai 1.0 (terbesar).
    daftar_urut harus sudah diurutkan dari kecil ke besar.
    """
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
    if STABIL_MIN < perubahan < STABIL_IDEAL_MIN:      # turun, tapi belum terlalu dalam
        return POIN_STABIL * (perubahan - STABIL_MIN) / (STABIL_IDEAL_MIN - STABIL_MIN)
    if STABIL_IDEAL_MAX < perubahan < STABIL_MAX:      # naik, tapi belum berlebihan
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
        perubahan = angka(perubahan, default=None) if perubahan is not None else None

        p_vol = POIN_VOLUME * persentil(volume, urut_volume)
        p_stb = poin_stabil(perubahan)
        p_mcp = POIN_MARKET_CAP * persentil(mcap, urut_mcap)
        skor = round(p_vol + p_stb + p_mcp)

        hasil.append({
            "rank": t.get("market_cap_rank") or "-",
            "nama": str(t.get("name", "?")),
            "simbol": str(t.get("symbol", "?")).upper(),
            "harga": angka(t.get("current_price")),
            "perubahan": perubahan,
            "volume": volume,
            "mcap": mcap,
            "skor": skor,
            # rincian poin: V = volume, S = stabil, M = market cap
            "alasan": f"V{p_vol:.0f} S{p_stb:.0f} M{p_mcp:.0f}",
        })

    hasil.sort(key=lambda x: (x["skor"], x["volume"]), reverse=True)
    return hasil


def layak_trading(h):
    """
    False jika token adalah stablecoin atau versi wrapped/staked.
    Dicek dari: daftar simbol, kata di nama, atau harga yang menempel di $1.
    """
    simbol = h.get("simbol", "").upper()
    nama = h.get("nama", "").lower()
    if simbol in SIMBOL_DISEMBUNYIKAN:
        return False
    if any(kata in nama for kata in KATA_DISEMBUNYIKAN):
        return False
    perubahan = h.get("perubahan")
    if 0.985 <= h.get("harga", 0) <= 1.015 and perubahan is not None and abs(perubahan) < 1:
        return False   # harga diam di $1 = hampir pasti stablecoin
    return True


# ------------------------------------------------------------------
# 4. TAMPILKAN TABEL DI TERMINAL
# ------------------------------------------------------------------
def tampilkan_tabel(hasil, total_token):
    """Cetak tabel rapi untuk 10 token dengan skor tertinggi."""
    kolom = [
        ("No", 3, "r"), ("Rank", 4, "r"), ("Token", 18, "l"), ("Simbol", 7, "l"),
        ("Harga", 14, "r"), ("24j %", 8, "r"), ("Volume 24j", 11, "r"),
        ("Market Cap", 11, "r"), ("Skor", 4, "r"), ("Kriteria", 16, "l"),
    ]

    def baris(nilai):
        sel = []
        for (_, lebar, rata), v in zip(kolom, nilai):
            v = str(v)
            if len(v) > lebar:
                v = v[: lebar - 1] + "…"
            sel.append(v.rjust(lebar) if rata == "r" else v.ljust(lebar))
        return "| " + " | ".join(sel) + " |"

    garis = "+-" + "-+-".join("-" * l for _, l, _ in kolom) + "-+"
    lebar_total = len(garis)

    print("=" * lebar_total)
    print(f"TOP {JUMLAH_TAMPIL} TOKEN BERDASARKAN SKOR KREDIBILITAS".center(lebar_total))
    print(f"Waktu: {jam_wib('%Y-%m-%d %H:%M:%S')}".center(lebar_total))
    print("=" * lebar_total)
    print(f"Token dianalisis : {total_token}")
    print(f"Zona stabil 24j  : penuh di {STABIL_IDEAL_MIN:+.0f}%..{STABIL_IDEAL_MAX:+.0f}%, "
          f"nol di luar {STABIL_MIN:+.0f}%..{STABIL_MAX:+.0f}%")
    print()

    print(garis)
    print(baris([k[0] for k in kolom]))
    print(garis)
    for i, h in enumerate(hasil[:JUMLAH_TAMPIL], start=1):
        perubahan = f"{h['perubahan']:+.2f}%" if h["perubahan"] is not None else "N/A"
        print(baris([
            i, h["rank"], h["nama"], h["simbol"], format_harga(h["harga"]),
            perubahan, format_uang(h["volume"]), format_uang(h["mcap"]),
            h["skor"], h["alasan"],
        ]))
    print(garis)

    print("\nDistribusi skor:")
    for bawah, atas in ((90, 100), (80, 89), (70, 79), (60, 69), (50, 59), (0, 49)):
        n = sum(1 for h in hasil if bawah <= h["skor"] <= atas)
        if n:
            print(f"  Skor {bawah:>2}-{atas:<3}: {n:>3} token  {'#' * n}")

    print(f"\nKeterangan: V = volume (maks {POIN_VOLUME}), S = stabil harga 24j "
          f"(maks {POIN_STABIL}), M = market cap (maks {POIN_MARKET_CAP})")
    print("Catatan: skor ini hanya alat bantu screening, bukan saran investasi.\n")


# ------------------------------------------------------------------
# 5. TABEL TOP 10 (FORMAT KOTAK)
# ------------------------------------------------------------------
def format_volume(n):
    """Format volume singkat."""
    if n is None or n <= 0:
        return "N/A"
    for batas, akhiran in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= batas:
            return f"${n / batas:.1f}{akhiran}"
    return f"${n:.0f}"


def format_change(perubahan):
    """
    Teks perubahan 24j 1 desimal. Perubahan yang sangat kecil (di bawah ±0.05%)
    dianggap 0, supaya tidak muncul "-0.0%" atau "+0.0%".
    Mengembalikan (teks, arah) dengan arah: 1 naik, -1 turun, 0 datar.
    """
    if abs(perubahan) < 0.05:
        return "0.0%", 0
    return f"{perubahan:+.1f}%", (1 if perubahan > 0 else -1)


def format_harga_ringkas(n):
    """Format harga rapi."""
    if n is None or n <= 0:
        return "N/A"
    if n >= 1000:
        return f"${n:,.0f}"
    if n >= 1:
        return f"${n:,.2f}"
    if n >= 0.01:
        return f"${n:.4f}"
    return f"${n:.6f}"


def tampilkan_top10(data, hasil):
    """Tampilkan 10 token dengan skor tertinggi dalam tabel kotak."""
    if not hasil:
        print("[INFO] Tidak ada hasil analisis untuk ditampilkan.")
        return

    cadangan = {}
    for t in data or []:
        if isinstance(t, dict) and t.get("symbol"):
            cadangan.setdefault(str(t["symbol"]).upper(), t)

    kolom = [
        ("No.", 5, "c"), ("Token", 8, "l"), ("Harga", 13, "r"),
        ("Volume 24h", 12, "r"), ("Change", 9, "r"), ("Skor", 6, "c"),
    ]

    def rata(teks, lebar, mode):
        teks = str(teks)
        if len(teks) > lebar - 2:
            teks = teks[: lebar - 3] + "…"
        isi = lebar - 2
        if mode == "c":
            teks = teks.center(isi)
        elif mode == "r":
            teks = teks.rjust(isi)
        else:
            teks = teks.ljust(isi)
        return f" {teks} "

    def garis(kiri, tengah, kanan):
        return kiri + tengah.join("─" * l for _, l, _ in kolom) + kanan

    def baris(sel, warna=None):
        warna = warna or {}
        bagian = []
        for i, ((_, lebar, mode), v) in enumerate(zip(kolom, sel)):
            teks = rata(v, lebar, mode)
            if i in warna and warna[i]:
                teks = warna[i] + teks + RESET
            bagian.append(teks)
        return "│" + "│".join(bagian) + "│"

    lebar_total = len(garis("┌", "┬", "┐"))
    print()
    print(f"{TEBAL}{'TOP 10 TOKEN TERKREDIBEL'.center(lebar_total)}{RESET}")
    print(garis("┌", "┬", "┐"))
    print(baris([k[0] for k in kolom]))
    print(garis("├", "┼", "┤"))

    for no, h in enumerate(hasil[:10], start=1):
        try:
            simbol = str(h.get("simbol") or "?").upper()
            mentah = cadangan.get(simbol, {})
            harga = h.get("harga") or angka(mentah.get("current_price"), None)
            volume = h.get("volume") or angka(mentah.get("total_volume"), None)
            perubahan = h.get("perubahan")
            if perubahan is None and mentah.get("price_change_percentage_24h") is not None:
                perubahan = angka(mentah.get("price_change_percentage_24h"), None)
            skor = h.get("skor", 0)

            if perubahan is None:
                teks_change, warna_change = "N/A", KUNING
            else:
                teks_change, arah = format_change(perubahan)
                warna_change = HIJAU if arah > 0 else MERAH if arah < 0 else ""

            print(baris(
                [no, simbol, format_harga_ringkas(harga), format_volume(volume),
                 teks_change, skor],
                warna={4: warna_change},
            ))
        except Exception as e:
            print(baris([no, "ERROR", "-", "-", "-", "-"]))

    print(garis("└", "┴", "┘"))
    if len(hasil) < 10:
        print(f"[INFO] Hanya {len(hasil)} token tersedia.")
    print()


# ------------------------------------------------------------------
# 6. KIRIM NOTIFIKASI KE TELEGRAM
# ------------------------------------------------------------------
def kirim_telegram(pesan):
    """Kirim pesan ke Telegram Bot API."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("[INFO] Token atau Chat ID Telegram belum dikonfigurasi. Lewati pengiriman.")
        return False

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": pesan,
        "parse_mode": "HTML",
    }

    try:
        if PAKAI_REQUESTS:
            resp = requests.post(url, json=payload, timeout=10)
            hasil = resp.json()
        else:
            data_bytes = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data_bytes,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as r:
                hasil = json.loads(r.read().decode("utf-8"))

        if hasil.get("ok"):
            print("[OK] Notifikasi Telegram terkirim!")
            return True
        else:
            print(f"[ERROR] Telegram API error: {hasil}")
            return False

    except Exception as e:
        print(f"[ERROR] Gagal kirim ke Telegram: {type(e).__name__}: {e}")
        return False


def buat_pesan_telegram(hasil, total_token, jumlah_disembunyikan=0):
    """Buat pesan Telegram berisi ringkasan + Top 10 token."""
    skor_80 = sum(1 for h in hasil if h["skor"] >= 80)
    skor_60 = sum(1 for h in hasil if h["skor"] >= 60)
    skor_40 = sum(1 for h in hasil if h["skor"] >= 40)

    baris_top = []
    for i, h in enumerate(hasil[:JUMLAH_TAMPIL], start=1):
        simbol = html.escape(h.get("simbol", "?"))     # aman untuk format HTML
        harga = format_harga_ringkas(h.get("harga"))
        volume = format_volume(h.get("volume"))
        perubahan = h.get("perubahan")
        if perubahan is None:
            change = "⚪ N/A"
        else:
            teks, arah = format_change(perubahan)
            change = f"{'🟢' if arah > 0 else '🔴' if arah < 0 else '⚪'} {teks}"
        baris_top.append(
            f"{i}. <b>{simbol}</b> {harga} | {change}\n"
            f"    Vol {volume} | Skor {h.get('skor', 0)} ({h.get('alasan', '')})"
        )
    top_text = "\n".join(baris_top) if baris_top else "(tidak ada data)"

    catatan_filter = ""
    if jumlah_disembunyikan:
        catatan_filter = f"• Disembunyikan: {jumlah_disembunyikan} stablecoin/wrapped\n"

    pesan = (
        "🤖 <b>Crypto AI Bot - Analisis Harian</b>\n"
        f"📅 {jam_wib()}\n\n"
        "📊 <b>Ringkasan:</b>\n"
        f"• Token dianalisis: {total_token}\n"
        f"{catatan_filter}"
        f"• Skor 80+: {skor_80} | 60+: {skor_60} | 40+: {skor_40}\n\n"
        f"🏆 <b>Top {JUMLAH_TAMPIL} Token:</b>\n"
        f"{top_text}\n\n"
        f"ℹ️ Skor bertingkat: V = volume (maks {POIN_VOLUME}), "
        f"S = stabil 24j (maks {POIN_STABIL}), M = market cap (maks {POIN_MARKET_CAP})\n"
        "⚠️ <i>Bukan saran investasi!</i>"
    )
    return pesan


# ------------------------------------------------------------------
# 7. PROGRAM UTAMA
# ------------------------------------------------------------------
def main():
    print("\n=== BOT ANALISIS CRYPTO ===")
    print(f"[INFO] HTTP client: {'requests' if PAKAI_REQUESTS else 'urllib (bawaan Python)'}\n")

    data = ambil_data()
    if not data:
        print("[GAGAL] Tidak bisa mengambil data dari CoinGecko. "
              "Cek koneksi internet atau coba lagi beberapa menit lagi.")
        sys.exit(1)

    try:
        hasil = analisis(data)

        # Sembunyikan stablecoin & wrapped dari tampilan (skor tetap dihitung)
        if SEMBUNYIKAN_STABLE_WRAPPED:
            tampil = [h for h in hasil if layak_trading(h)]
        else:
            tampil = hasil
        disembunyikan = len(hasil) - len(tampil)
        if disembunyikan:
            print(f"[INFO] {disembunyikan} stablecoin/wrapped disembunyikan dari daftar.\n")

        tampilkan_tabel(tampil, len(data))
        tampilkan_top10(data, tampil)

        print("\n[INFO] Mengirim notifikasi ke Telegram...")
        pesan = buat_pesan_telegram(tampil, len(data), disembunyikan)
        kirim_telegram(pesan)

    except Exception as e:
        print(f"[ERROR] Terjadi kesalahan saat analisis: {type(e).__name__}: {e}")
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[INFO] Dihentikan oleh pengguna.")
        sys.exit(0)
