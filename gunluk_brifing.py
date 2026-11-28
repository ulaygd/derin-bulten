#!/usr/bin/env python3
"""
News briefing -> Telegram (text + voice).
Needs 3 secrets: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, GEMINI_API_KEY
"""

import asyncio
import html
import json
import os
import re
import sys
import tempfile
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

TR = timezone(timedelta(hours=3))

KATEGORILER = {
    "Türkiye: Ekonomi, Özelleştirme ve Varlıklar": [
        "https://www.aa.com.tr/tr/rss/default?cat=ekonomi",
        "https://www.trthaber.com/ekonomi_articles.rss",
        "https://www.ntv.com.tr/ekonomi.rss",
        "https://www.bloomberght.com/rss",
    ],
    "Türkiye Gündemi ve Kritik Kararlar": [
        "https://www.aa.com.tr/tr/rss/default?cat=guncel",
        "https://www.trthaber.com/gundem_articles.rss",
        "https://www.ntv.com.tr/turkiye.rss",
    ],
    "Doğu Türkistan, Baskılar ve İnsan Hakları": [
        "https://feeds.bbci.co.uk/news/world/asia/rss.xml",
        "https://www.aljazeera.com/xml/rss/all.xml",
        "https://www.theguardian.com/world/rss",
        "https://www.aa.com.tr/tr/rss/default?cat=dunya",
    ],
    "NATO ve Jeopolitik": [
        "https://feeds.bbci.co.uk/news/world/europe/rss.xml",
        "https://www.theguardian.com/world/rss",
        "https://www.aljazeera.com/xml/rss/all.xml",
    ],
    "Savaşlar ve Çatışma Hatları": [
        "https://feeds.bbci.co.uk/news/world/middle_east/rss.xml",
        "https://www.aljazeera.com/xml/rss/all.xml",
        "https://www.aa.com.tr/tr/rss/default?cat=dunya",
    ],
    "Dünya Finansı": [
        "https://feeds.bbci.co.uk/news/business/rss.xml",
        "https://www.cnbc.com/id/10000664/device/rss/rss.html",
        "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    ],
    "Yapay Zekâ ve Teknoloji": [
        "https://techcrunch.com/category/artificial-intelligence/feed/",
        "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
        "https://venturebeat.com/category/ai/feed/",
        "https://openai.com/news/rss.xml",
    ],
}

TAKIP_KONULARI = [
    "Doğu Türkistan Çin zorla yerleştirme",
    "özelleştirme kamu satış varlık fonu",
    "NATO üyeleri savunma kararları",
    "İran İsrail Gazze savaş",
    "Rusya Ukrayna savaş",
    "yapay zeka gelişmeler çip",
]

KATEGORI_BASINA_MAX = 8
TAKIP_BASINA_MAX = 5
ILK_BRIFING_SAATI = 8
ILK_PENCERE_SAAT = 14
NORMAL_PENCERE_SAAT = 5
VARSAYILAN_MODELLER = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
]
SES = "tr-TR-AhmetNeural"
GORULENLER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gorulenler.json")

ATOM = "{http://www.w3.org/2005/Atom}"
UA = {"User-Agent": "Mozilla/5.0 (Brifing-Bot)"}
GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
AYLAR = [
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
]


def maskele(metin, *gizliler):
    out = str(metin)
    for g in gizliler:
        if g:
            out = out.replace(g, "***")
    return out


def env_yukle():
    yol = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(yol):
        return
    with open(yol, encoding="utf-8") as f:
        for satir in f:
            satir = satir.strip()
            if satir and not satir.startswith("#") and "=" in satir:
                k, v = satir.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if v:
                    os.environ.setdefault(k.strip(), v)


def temizle(m, n=300):
    m = re.sub(r"<[^>]+>", " ", m or "")
    m = html.unescape(re.sub(r"\s+", " ", m)).strip()
    return m[:n]


def tarih_coz(m):
    if not m:
        return None
    try:
        d = parsedate_to_datetime(m)
    except Exception:
        try:
            d = datetime.fromisoformat(m.replace("Z", "+00:00"))
        except Exception:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def feed_oku(url):
    out = []
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
        kok = ET.fromstring(r.content)
    except Exception as e:
        print(f"[uyarı] {url[:70]}: {e}", file=sys.stderr)
        return out
    varsayilan = urllib.parse.urlparse(url).netloc.replace("www.", "")
    for o in kok.iter("item"):
        kaynak = temizle(o.findtext("source"), 40) or varsayilan
        out.append({
            "baslik": temizle(o.findtext("title"), 170),
            "link": (o.findtext("link") or "").strip(),
            "ozet": temizle(o.findtext("description")),
            "tarih": tarih_coz(o.findtext("pubDate")),
            "kaynak": kaynak,
        })
    for o in kok.iter(ATOM + "entry"):
        l = o.find(ATOM + "link")
        out.append({
            "baslik": temizle(o.findtext(ATOM + "title"), 170),
            "link": l.get("href") if l is not None else "",
            "ozet": temizle(o.findtext(ATOM + "summary")),
            "tarih": tarih_coz(o.findtext(ATOM + "updated") or o.findtext(ATOM + "published")),
            "kaynak": varsayilan,
        })
    return out


def google_haber_url(konu):
    q = urllib.parse.quote(f"{konu} when:2d")
    return f"https://news.google.com/rss/search?q={q}&hl=tr&gl=TR&ceid=TR:tr"


def gorulenleri_yukle():
    try:
        with open(GORULENLER, encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()


def haberleri_topla(simdi):
    saat = int(os.environ.get("SON_SAAT", 0)) or (
        ILK_PENCERE_SAAT if simdi.hour <= ILK_BRIFING_SAATI else NORMAL_PENCERE_SAAT
    )
    sinir = datetime.now(timezone.utc) - timedelta(hours=saat)
    gorulen = gorulenleri_yukle()
    goruldu_baslik = set()
    sonuc = {}

    def filtrele(liste, maks):
        aday = [
            h for h in liste
            if h["link"]
            and h["link"] not in gorulen
            and (h["tarih"] is None or h["tarih"] >= sinir)
        ]
        aday.sort(
            key=lambda h: h["tarih"] or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        secilen = []
        for h in aday:
            anahtar = re.sub(r"\W+", "", h["baslik"].lower())[:50]
            if anahtar and anahtar not in goruldu_baslik:
                goruldu_baslik.add(anahtar)
                secilen.append(h)
            if len(secilen) >= maks:
                break
        return secilen

    for kategori, urller in KATEGORILER.items():
        liste = []
        for u in urller:
            liste.extend(feed_oku(u))
        sonuc[kategori] = filtrele(liste, KATEGORI_BASINA_MAX)

    for konu in TAKIP_KONULARI:
        sonuc[f"TAKİP: {konu}"] = filtrele(
            feed_oku(google_haber_url(konu)), TAKIP_BASINA_MAX
        )
    return sonuc, gorulen


def tarih_str(d):
    return d.astimezone(TR).strftime("%d.%m %H:%M") if d else "tarih yok"


def baslik_tarih(simdi):
    return (
        f"{simdi.day} {AYLAR[simdi.month - 1]} {simdi.year} "
        f"{GUNLER[simdi.weekday()]}, {simdi:%H:%M}"
    )


SISTEM = (
    "Sen kullanıcının net, dürüst ve gürültüsüz haber arkadaşısın. Türkçe konuş, sade ve "
    "doğrudan ol, 'sen' diye hitap et; abartılı dramatik dil veya gereksiz korkutma "
    "kullanma. Somut gelişmelere, kritik politikalara, satış/özelleştirmelere, NATO "
    "adımlarına, savaşlara, yapay zekâ kırılmalarına ve özellikle Doğu Türkistan ile "
    "dünyadaki sistematik baskı/zorla yerleştirme/hak ihlallerine öncelik ver. Kurallar:\n"
    "1) Güncel olaylar için SADECE verilen haber listesine (ve varsa arama sonuçlarına) dayan; "
    "listede olmayan olay, rakam, tarih veya alıntı uydurma.\n"
    "2) Arka plan anlatırken kendi bilgini kullanabilirsin; emin olmadığın yerde "
    "'tam emin değilim' de ve bilgin güncel olmayabilir diye belirt.\n"
    "3) Gerçeği yorumdan ayır. Yorumlarını 'Yorumum:' ile başlat.\n"
    "4) Kaynaklar çelişiyorsa söyle. Tek kaynağa dayanan iddiayı 'X kaynağına göre' diye aktar.\n"
    "5) Savaş ve çatışmalarda taraf tutma; doğrulanamayan kayıp/zarar rakamlarını iddia olarak sun.\n"
    "6) Her haberin yanına tarihini yaz."
)


def istek_olustur(haberler, simdi):
    bolumler = []
    for kat, liste in haberler.items():
        if not liste:
            continue
        satirlar = [f"## {kat}"]
        for h in liste:
            satirlar.append(
                f"- [{tarih_str(h['tarih'])} | {h['kaynak']}] {h['baslik']}\n"
                f"  {h['ozet']}\n  {h['link']}"
            )
        bolumler.append("\n".join(satirlar))
    if not bolumler:
        return None
    takip = ", ".join(TAKIP_KONULARI)
    return (
        f"Şu an: {baslik_tarih(simdi)} (Türkiye saati). Aşağıdaki YENİ haberlerden brifing hazırla.\n"
        "Magazin ve önemsiz ayrıntıları atla; gerçekten kritik ve etkisi olan gelişmeleri öne çıkar.\n"
        "Çıktıyı iki bölüm olarak ver:\n\n"
        "===METIN===\n"
        "Önce 'Kısaca' başlığıyla en kritik 4-5 maddeyi yaz. Sonra haber gelen her konu başlığı için:\n"
        "- Gelişmeler: her haber tarih/saatiyle, 1-2 cümle, altında link.\n"
        "- Arka plan: büyük ve süregelen hikayelerde neden başladı, taraflar kim, son durum ne: kısa ve net anlat.\n"
        "- Yorumum: 2-3 cümle soğukkanlı analiz.\n"
        "- Emin olmadıklarım: belirsiz noktalar varsa yaz.\n"
        f"Ayrıca 'Takip Konuları' ({takip}) için her birinin güncel durumunu kısaca yaz; "
        "yeni gelişme yoksa bunu açıkça belirt.\n\n"
        "===SES===\n"
        "Aynı brifingin akıcı konuşma metni: yaklaşık 650-900 kelime, link/madde işareti/markdown yok. "
        "'Merhaba' ile başla, tarih ve saati söyle, en önemli dosyaları netçe anlat, kısa bir kapanışla bitir.\n\n"
        "HABERLER:\n\n" + "\n\n".join(bolumler)
    )


def yz_analiz(istek, api_key):
    ozel = os.environ.get("GEMINI_MODEL", "").strip()
    modeller = [ozel] if ozel else VARSAYILAN_MODELLER
    arama = os.environ.get("GEMINI_ARAMA", "1") == "1"

    temel = {
        "systemInstruction": {"parts": [{"text": SISTEM}]},
        "contents": [{"role": "user", "parts": [{"text": istek}]}],
        "generationConfig": {"maxOutputTokens": 12000, "temperature": 0.5},
    }
    arama_ile = json.loads(json.dumps(temel))
    arama_ile["tools"] = [{"google_search": {}}]
    denemeler = [arama_ile, temel] if arama else [temel]
    basliklar = {"x-goog-api-key": api_key, "content-type": "application/json"}

    r = None
    son_hata = None
    for model in modeller:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for govde in denemeler:
            for bekle in (0, 15):
                if bekle:
                    time.sleep(bekle)
                try:
                    r = requests.post(url, headers=basliklar, json=govde, timeout=180)
                except Exception as e:
                    son_hata = e
                    r = None
                    continue
                if r.status_code not in (429, 500, 503):
                    break
            if r is not None and r.status_code != 400:
                break
            if r is not None:
                print(f"[uyarı] {model} ayar hatası 400: {r.text[:150]}", file=sys.stderr)
        if r is not None and r.ok:
            print(f"[bilgi] Kullanılan model: {model}")
            break
        if r is not None:
            print(f"[uyarı] {model} -> {r.status_code}: {r.text[:200]}", file=sys.stderr)

    if r is None or not r.ok:
        detay = r.text[:250] if r is not None else str(son_hata)
        raise RuntimeError(f"Gemini isteği başarısız oldu: {detay}")

    adaylar = r.json().get("candidates") or []
    if not adaylar:
        raise RuntimeError(f"Yapay zeka yanıt vermedi: {r.text[:300]}")
    parcalar_icerik = (adaylar[0].get("content") or {}).get("parts") or []
    metin = "".join(p.get("text", "") for p in parcalar_icerik if isinstance(p, dict))
    if not metin.strip():
        raise RuntimeError("Boş model yanıtı döndü.")

    m = re.search(r"===METIN===(.*?)===SES===(.*)", metin, re.S)
    if m:
        yazi, ses = m.group(1).strip(), m.group(2).strip()
    else:
        yazi, ses = metin.strip(), re.sub(r"https?://\S+", "", metin)
    ses = re.sub(r"https?://\S+", "", re.sub(r"[*#_`]", "", ses))
    return yazi, ses


def parcala(metin, n=3800):
    parcalar, cur = [], ""
    for par in metin.split("\n\n"):
        while len(par) > n:
            if cur.strip():
                parcalar.append(cur.strip())
                cur = ""
            parcalar.append(par[:n].strip())
            par = par[n:]
        aday = f"{cur}\n\n{par}".strip() if cur.strip() else par.strip()
        if len(aday) > n and cur.strip():
            parcalar.append(cur.strip())
            cur = par.strip()
        else:
            cur = aday
    if cur.strip():
        parcalar.append(cur.strip())
    return parcalar


def tg(yontem, token, **kw):
    url = f"https://api.telegram.org/bot{token}/{yontem}"
    son_hata = None
    for deneme in range(3):
        try:
            r = requests.post(url, timeout=90, **kw)
            if r.status_code in (429, 500, 502, 503, 504) and deneme < 2:
                time.sleep(3 * (deneme + 1))
                continue
            r.raise_for_status()
            return r
        except Exception as e:
            son_hata = e
            if deneme < 2:
                time.sleep(3 * (deneme + 1))
            else:
                raise RuntimeError(maskele(str(son_hata), token)) from son_hata


def ses_uret(metin, dosya):
    import edge_tts
    asyncio.run(edge_tts.Communicate(metin, SES).save(dosya))


def calistir(token, chat, api_key):
    simdi = datetime.now(TR)
    haberler, gorulen = haberleri_topla(simdi)
    istek = istek_olustur(haberler, simdi)
    if not istek:
        print("Yeni haber yok.")
        return

    yazi, konusma = yz_analiz(istek, api_key)
    baslik = f"📰 Haber Brifingi\n🗓 {baslik_tarih(simdi)}\n\n"
    for p in parcala(baslik + yazi):
        tg(
            "sendMessage",
            token,
            data={
                "chat_id": chat,
                "text": p,
                "disable_web_page_preview": "true",
            },
        )

    for liste in haberler.values():
        gorulen.update(h["link"] for h in liste)
    with open(GORULENLER, "w", encoding="utf-8") as f:
        json.dump(sorted(gorulen)[-4000:], f)

    try:
        with tempfile.TemporaryDirectory() as d:
            mp3 = os.path.join(d, "brifing.mp3")
            ses_uret(konusma, mp3)
            with open(mp3, "rb") as f:
                tg(
                    "sendAudio",
                    token,
                    data={"chat_id": chat, "title": f"Brifing {simdi:%d.%m %H:%M}"},
                    files={"audio": ("brifing.mp3", f, "audio/mpeg")},
                )
    except Exception as e:
        print(f"[uyarı] Ses gönderilemedi: {maskele(e, token, api_key)}", file=sys.stderr)
        tg(
            "sendMessage",
            token,
            data={"chat_id": chat, "text": "🔇 Bu sefer ses oluşturulamadı, metin yukarıda."},
        )
    print("Brifing gönderildi.")


def main():
    env_yukle()
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY"):
        if not os.environ.get(k):
            sys.exit(f"{k} eksik (.env dosyasına ya da ortam değişkenlerine ekleyin).")
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat = os.environ["TELEGRAM_CHAT_ID"]
    api_key = os.environ["GEMINI_API_KEY"]
    try:
        calistir(token, chat, api_key)
    except Exception as e:
        mesaj = maskele(e, token, api_key)[:400]
        try:
            tg("sendMessage", token, data={"chat_id": chat, "text": f"⚠️ Brifing hatası: {mesaj}"})
        except Exception:
            pass
        print(f"HATA: {mesaj}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
    
