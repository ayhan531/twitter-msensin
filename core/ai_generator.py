"""
Free AI & Condition-Aware Content Generator for BIST, Crypto, Commodities & FX Tweets.
Supports Google Gemini API, Groq API, or an anti-repetitive compositional engine
using live Yahoo Finance data, technical indicators, and Google News RSS headlines.
"""

import os
import re
import sys
import time
import json
import random
import warnings
import requests
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple

warnings.filterwarnings("ignore")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.trending_hashtags import enrich_tweet_with_trends
from config.persona_prompts import (
    PERSONAS,
    BIST_ANALYST_SYSTEM_PROMPT,
    BIST_REPLY_PROMPT,
    FALLBACK_REPLIES,
)


def _get_post_history_path() -> Path:
    from core.browser import get_persistent_base_dir
    p_dir = get_persistent_base_dir() / "config"
    p_dir.mkdir(parents=True, exist_ok=True)
    return p_dir / "post_history.json"


POST_HISTORY_FILE = _get_post_history_path()


def _fmt_num(val: Any) -> str:
    try:
        f = float(val)
    except Exception:
        return str(val)
    av = abs(f)
    if av == 0:
        return "0"
    if av < 0.001:
        return f"{f:.8f}"
    if av < 0.1:
        return f"{f:.5f}"
    if av < 5:
        return f"{f:.4f}"
    return f"{f:,.2f}"


def _clean_tag(sym: str) -> str:
    return re.sub(r"[^A-Za-z0-9ÇĞIİÖŞÜçğıöşü]", "", sym.upper())


def _opening_signature(text: str, num_words: int = 3) -> str:
    words = [w.lower() for w in re.sub(r"[#@$.,!?:;\"'()\[\]📊🚀📉🔥☕⚡🛡️🎯💬🧠🌅🌙💎🙌🧐]+", " ", text).split() if len(w) > 1]
    return " ".join(words[:num_words])


def _clean_llm_output(raw: str) -> str:
    txt = raw.strip()
    if (txt.startswith('"') and txt.endswith('"')) or (txt.startswith("'") and txt.endswith("'")):
        txt = txt[1:-1].strip()
    txt = re.sub(r"\s+", " ", txt)
    if len(txt) > 276:
        txt = txt[:275].rsplit(" ", 1)[0]
    return txt


class BISTContentGenerator:
    def __init__(self, provider: str = "auto", api_key: Optional[str] = None):
        self.api_key = (
            api_key
            or os.getenv("GEMINI_API_KEY")
            or os.getenv("GROQ_API_KEY")
            or os.getenv("AI_API_KEY")
            or ""
        ).strip()
        self.provider = (provider or "auto").lower()

        if self.provider == "auto":
            if os.getenv("GEMINI_API_KEY") or self.api_key.startswith("AIza"):
                self.provider = "gemini"
            elif os.getenv("GROQ_API_KEY") or self.api_key.startswith("gsk_"):
                self.provider = "groq"
            elif self.api_key:
                self.provider = "gemini"
            else:
                self.provider = "fallback"

    # ---------------- ANTI-REPETITION HISTORY ----------------

    def get_recent_history(self, limit: int = 20) -> List[Dict[str, Any]]:
        if POST_HISTORY_FILE.exists():
            try:
                with open(POST_HISTORY_FILE, "r", encoding="utf-8") as f:
                    items = json.load(f)
                    if isinstance(items, list):
                        return items[-limit:]
            except Exception:
                pass
        return []

    def record_post(self, archetype: str, symbol: str, text: str, news_title: str = ""):
        history = self.get_recent_history(limit=40)
        history.append({
            "ts": int(time.time()),
            "archetype": archetype,
            "symbol": symbol,
            "opening": _opening_signature(text),
            "news_title": news_title[:120],
            "text": text[:280],
        })
        history = history[-30:]
        POST_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(POST_HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _is_too_similar(self, candidate: str) -> bool:
        sig = _opening_signature(candidate, 3)
        recent = self.get_recent_history(12)
        for item in recent:
            if item.get("text") == candidate:
                return True
            if sig and item.get("opening") == sig:
                return True
        return False

    def _history_prompt_guard(self) -> str:
        recent = self.get_recent_history(6)
        if not recent:
            return ""
        lines = "\n".join(f"- {r.get('text', '')[:120]}" for r in reversed(recent))
        return f"\n\nSON PAYLAŞILAN TWEETLER (BUNLARDAN TAMAMEN FARKLI açılış ve kurgu kullan, aynı kelimelerle başlama):\n{lines}"

    # ---------------- LLM BACKENDS ----------------

    def _call_gemini_api(self, prompt: str, system_prompt: str) -> Optional[str]:
        if not self.api_key:
            return None
        for model in ("gemini-2.5-flash", "gemini-2.0-flash"):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.api_key}"
            payload = {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.9, "maxOutputTokens": 280},
            }
            try:
                resp = requests.post(url, json=payload, timeout=14)
                if resp.status_code == 200:
                    data = resp.json()
                    raw = data["candidates"][0]["content"]["parts"][0]["text"]
                    return _clean_llm_output(raw)
            except Exception:
                continue
        return None

    def _call_groq_api(self, prompt: str, system_prompt: str) -> Optional[str]:
        if not self.api_key:
            return None
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        for model in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": 220,
                "temperature": 0.9,
            }
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=14)
                if resp.status_code == 200:
                    raw = resp.json()["choices"][0]["message"]["content"]
                    return _clean_llm_output(raw)
            except Exception:
                continue
        return None

    def _call_llm(self, prompt: str, system_prompt: str) -> Optional[str]:
        guarded_prompt = prompt + self._history_prompt_guard()
        if self.provider == "gemini":
            return self._call_gemini_api(guarded_prompt, system_prompt)
        if self.provider == "groq":
            return self._call_groq_api(guarded_prompt, system_prompt)
        return None

    # ---------------- COMPOSITIONAL CHART & STOCK GENERATION ----------------

    def _rsi_comment(self, rsi: float) -> str:
        if rsi >= 72:
            return random.choice([
                f"RSI {rsi} aşırı alım bölgesinde şişmiş durumda; kâr satışlarına karşı stoplu gitmekte fayda var.",
                f"RSI {rsi} bandında ısınma sinyali veriyor, yeni alım için geri çekilme beklemek daha sağlıklı.",
            ])
        if rsi >= 60:
            return random.choice([
                f"RSI {rsi} ile güçlü alıcı iştahını doğruluyor, momentum henüz tükenmiş değil.",
                f"RSI {rsi} seviyesinde alıcılı tarafta ilerliyor.",
            ])
        if rsi <= 33:
            return random.choice([
                f"RSI {rsi} ile aşırı satım sınırına inmiş; hacimli tepki alımı potansiyeli masada.",
                f"RSI {rsi} bölgesinde yorulma/aşırı satım işareti veriyor, dip arayışı yakından izlenmeli.",
            ])
        if rsi <= 43:
            return random.choice([
                f"RSI {rsi} ile zayıf momentum bölgesinde dengelenmeye çalışıyor.",
                f"RSI {rsi} bandında alıcıların henüz güçlü dönmediğini gösteriyor.",
            ])
        return random.choice([
            f"RSI {rsi} ile dengeli bölgede, yön kırılımı için hacim bekleniyor.",
            f"RSI {rsi} nötr bantta sıkışmış durumda; net kırılım sonrası hızlanabilir.",
        ])

    def _build_dynamic_chart_tweet(self, indicators: Dict[str, Any], persona_key: str) -> str:
        sym = indicators.get("symbol", "THYAO")
        tag = _clean_tag(sym)
        price = float(indicators.get("current_price") or 0)
        ema9 = float(indicators.get("ema9") or price)
        ema21 = float(indicators.get("ema21") or price)
        support = float(indicators.get("support") or price)
        resistance = float(indicators.get("resistance") or price)
        rsi = float(indicators.get("rsi") or 50)
        chg_pct = indicators.get("change_pct")
        if chg_pct is None:
            chg_pct = round(((price - ema9) / ema9) * 100, 2) if ema9 else 0.0
        trend = indicators.get("trend", "Nötr")
        asset_type = indicators.get("asset_type", "BIST Hissesi")
        c_unit = indicators.get("currency_unit", "TL")

        p_str = f"{_fmt_num(price)} {c_unit}"
        s_str = f"{_fmt_num(support)} {c_unit}"
        r_str = f"{_fmt_num(resistance)} {c_unit}"
        e9_str = _fmt_num(ema9)
        e21_str = _fmt_num(ema21)

        if "Kripto" in asset_type:
            market_tag = "#Kripto #BTC" if tag != "BTC" else "#Kripto #Altcoin"
            market_intro = "Kripto tarafında"
        elif "Emtia" in asset_type:
            market_tag = "#Emtia #Altın" if "ALTIN" not in tag else "#Emtia #OnsAltın"
            market_intro = "Emtia cephesinde"
            if tag == "ONSALTIN":
                tag = "ALTIN"
        elif "Döviz" in asset_type or "Forex" in asset_type or "Endeks" in asset_type:
            market_tag = "#BIST100 #Ekonomi" if "BIST" in asset_type else "#Forex #Piyasa"
            market_intro = "Piyasada"
        elif "ABD" in asset_type:
            market_tag = "#NASDAQ #Borsa"
            market_intro = "ABD piyasasında"
        else:
            market_tag = "#BIST100 #borsa"
            market_intro = "Borsa İstanbul'da"

        rsi_note = self._rsi_comment(rsi)
        move_word = "yükselişle" if chg_pct > 0.3 else ("geri çekilmeyle" if chg_pct < -0.3 else "yatay seyirle")
        ema_cross = "EMA9 > EMA21 pozitif dizilimde" if ema9 >= ema21 else "fiyat EMA ortalamalarının altında baskıda"

        candidates: List[str] = []

        if persona_key == "agresif_trader":
            candidates = [
                f"Ekran başında gözler #{tag} tahtasında! Günlük %{chg_pct:+.2f} {move_word} {p_str} fiyatında. {r_str} üstü kapanışta sert momentum gelebilir, {s_str} altı stop. {market_tag} (YTD)",
                f"#{tag} tarafında bant iyice daraldı ({s_str} - {r_str}). Şu an {p_str} seviyesindeyiz ve {ema_cross}. Kırılım ne tarafa gelirse peşine takılanlar hızlanacak. {market_tag} (YTD)",
                f"Kısa vadeli radarıma #{tag} girdi ⚡ Fiyat {p_str} (%{chg_pct:+.2f}). {rsi_note} {r_str} direnci aşılırsa hacimle beraber hareket sertleşebilir. {market_tag} (YTD)",
            ]
        elif persona_key == "temkinli_yatirimci":
            candidates = [
                f"#{tag} için risk/ödül dengesine sakin bakalım: {p_str} seviyesindeyiz. {s_str} desteği bozulmadıkça kademeli izleme mantıklı, ancak {r_str} direnci geçilmeden acele etmemek gerek. (YTD)",
                f"Dalgalı günde sermayeyi korumak ön planda. #{tag} {p_str} (%{chg_pct:+.2f}) fiyatında; {rsi_note} {s_str} altında stop disiplini şart. {market_tag} (YTD)",
                f"Kademeli plan sevenler için #{tag} seviyeleri: Ana taban {s_str}, tavan bariyer {r_str}. Şu an {p_str} bölgesinde teyit arıyoruz. Sabreden genelde daha az hata yapar. (YTD)",
            ]
        elif persona_key == "sevecen_dost":
            candidates = [
                f"Dostlar #{tag} grafiğine bir göz atalım ☕ {p_str} fiyatında (%{chg_pct:+.2f}) hareket ediyor. {s_str} üzerinde kaldıkça moral bozmaya gerek yok, hedef bölgesi {r_str}. Sizde durum nasıl? {market_tag} (YTD)",
                f"Ekrandaki dalgalanma gözünüzü korkutmasın, #{tag} tarafında {p_str} seviyesindeyiz. {rsi_note} Planı ve stopu belli olan rahat uyur. {market_tag} (YTD)",
                f"Canlar #{tag} bugün %{chg_pct:+.2f} ile {p_str} bandında işlem görüyor. Destek {s_str}, direnç {r_str} olarak görünüyor. FOMO'ya kapılmadan sakin takip edelim! {market_tag} (YTD)",
            ]
        else:  # kurumsal_analist
            candidates = [
                f"#{tag} teknik notu ({p_str} | %{chg_pct:+.2f}): {rsi_note} Kısa vadede EMA9 ({e9_str}) ve EMA21 ({e21_str}) ekseninde {s_str} destek, {r_str} direnç izleniyor. {market_tag} (YTD)",
                f"Görünüm özeti — #{tag}: Güncel fiyat {p_str}, trend: {trend}. {s_str} seviyesi kısa vadeli taban görevi görürken {r_str} aşılımı hacim teyidi gerektiriyor. {market_tag} (YTD)",
                f"{market_intro} #{tag} {p_str} bölgesinde dengeleniyor. Günlük değişim %{chg_pct:+.2f}, RSI {rsi}. Kritik eşikler: {s_str} / {r_str}. {market_tag} (YTD)",
            ]

        random.shuffle(candidates)
        for c in candidates:
            fitted = _clean_llm_output(c)
            if not self._is_too_similar(fitted):
                return fitted
        return _clean_llm_output(candidates[0])

    def generate_bist_tweet(
        self,
        market_data: Dict[str, Any],
        target_symbol: Optional[str] = None,
        persona_key: str = "kurumsal_analist",
    ) -> str:
        index = market_data.get("index") or {}
        stocks = market_data.get("stocks") or []
        sentiment = market_data.get("sentiment", "Yatay")
        persona_data = PERSONAS.get(persona_key, PERSONAS["kurumsal_analist"])

        stock = None
        if target_symbol:
            clean_sym = target_symbol.upper().replace(".IS", "")
            stock = next((s for s in stocks if s.get("symbol", "").upper() == clean_sym), None)
            if not stock:
                from core.market_data import BISTMarketData
                stock = BISTMarketData().get_ticker_data(clean_sym)

        if not stock:
            stock = stocks[0] if stocks else {
                "symbol": "THYAO", "price": 328.0, "change_pct": 0.4, "day_high": 332.0, "day_low": 324.0
            }

        sym = stock.get("symbol", "THYAO")
        price = float(stock.get("price", 100.0))
        chg_pct = float(stock.get("change_pct", 0.0))
        prompt = (
            f"Canlı Piyasa:\n"
            f"- BIST 100: {index.get('price', '--')} (%{index.get('change_pct', 0)}), Hava: {sentiment}\n"
            f"- Varlık: #{sym}, Fiyat: {_fmt_num(price)} TL (%{chg_pct:+.2f}), Aralık: {stock.get('day_low')} - {stock.get('day_high')}\n"
            f"Yukarıdaki verilere dayanarak özgün bir X analizi yaz. Sonuna (YTD) ekle."
        )
        ai_res = self._call_llm(prompt, persona_data["system_prompt"])
        if ai_res:
            return ai_res

        indicators = {
            "symbol": sym,
            "current_price": price,
            "change_pct": chg_pct,
            "rsi": 52.0 if abs(chg_pct) < 1 else (64.0 if chg_pct > 1 else 38.0),
            "ema9": round(price * 0.995, 2),
            "ema21": round(price * 0.985, 2),
            "support": round(price * 0.965, 2),
            "resistance": round(price * 1.035, 2),
            "trend": sentiment,
            "asset_type": "BIST Hissesi",
            "currency_unit": "TL",
        }
        return self._build_dynamic_chart_tweet(indicators, persona_key)

    def generate_chart_tweet(self, indicators: Dict[str, Any], persona_key: str = "kurumsal_analist") -> str:
        sym = indicators.get("symbol", "THYAO")
        price = indicators.get("current_price", 0)
        rsi = indicators.get("rsi", 50)
        ema9 = indicators.get("ema9", price)
        ema21 = indicators.get("ema21", price)
        support = indicators.get("support", price)
        resistance = indicators.get("resistance", price)
        trend = indicators.get("trend", "Nötr")
        asset_type = indicators.get("asset_type", "BIST Hissesi")
        c_unit = indicators.get("currency_unit", "TL")
        chg_pct = indicators.get("change_pct", 0.0)

        persona_data = PERSONAS.get(persona_key, PERSONAS["kurumsal_analist"])
        prompt = (
            f"Grafik Verileri:\n"
            f"- Varlık: #{sym} ({asset_type})\n"
            f"- Fiyat: {_fmt_num(price)} {c_unit} (%{chg_pct:+.2f})\n"
            f"- RSI(14): {rsi} | EMA9: {_fmt_num(ema9)} | EMA21: {_fmt_num(ema21)}\n"
            f"- Destek: {_fmt_num(support)} {c_unit} | Direnç: {_fmt_num(resistance)} {c_unit}\n"
            f"- Trend: {trend}\n\n"
            "Bu mum grafiği verileriyle tamamen özgün, akıcı ve önceki tweetlerden farklı giriş cümlesine sahip bir tweet yaz. Sonuna (YTD) ekle."
        )
        ai_res = self._call_llm(prompt, persona_data["system_prompt"])
        if ai_res:
            return ai_res
        return self._build_dynamic_chart_tweet(indicators, persona_key)

    def generate_news_tweet(self, news_item: Dict[str, Any], persona_key: str = "kurumsal_analist") -> str:
        title = (news_item.get("title") or "").strip()
        source = (news_item.get("source") or "Piyasa").strip()
        persona_data = PERSONAS.get(persona_key, PERSONAS["kurumsal_analist"])

        prompt = (
            f"Güncel Ekonomi / Borsa Haberi:\nBaşlık: {title}\nKaynak: {source}\n\n"
            "Bu haberin BIST, dolar/altın veya ilgili sektör üzerindeki etkisini 190-255 karakter arası çarpıcı bir tweet olarak yorumla. Sonuna (YTD) ekle."
        )
        ai_res = self._call_llm(prompt, persona_data["system_prompt"])
        if ai_res:
            return ai_res

        short_title = title if len(title) <= 105 else title[:102].rsplit(" ", 1)[0] + "..."
        low = title.lower()
        if any(k in low for k in ("dolar", "altın", "kur", "faiz", "tcmb", "enflasyon")):
            tags = "#Ekonomi #BIST100 #Altın"
            angle_pool = [
                f"{source} kaynaklı başlık dikkat çekici: \"{short_title}\" Kur ve faiz beklentisindeki her kayma banka ve sanayi dengesini doğrudan etkiliyor. {tags} (YTD)",
                f"Makro tarafta önemli gelişme — \"{short_title}\" Parasal sıkılaşma ve kur hassasiyeti yüksek sektörlerde oynaklık görülebilir. {tags} (YTD)",
            ]
        elif any(k in low for k in ("kripto", "bitcoin", "btc", "coin")):
            tags = "#BTC #Kripto"
            angle_pool = [
                f"Kripto gündemi hareketli: \"{short_title}\" Küresel risk iştahı ve likidite akışı yakından takip ediliyor. {tags} (YTD)",
                f"{source} akışına düşen gelişme: \"{short_title}\" Kısa vadeli volatilite artabilir, destek bölgelerini izlemekte fayda var. {tags} (YTD)",
            ]
        else:
            tags = "#BIST100 #borsa #hisse"
            angle_pool = [
                f"Gündem başlığı ({source}): \"{short_title}\" Sektörel para giriş-çıkışlarına ve hacim tepkisine odaklanmak kritik. {tags} (YTD)",
                f"Piyasa radarında öne çıkan haber: \"{short_title}\" Kısa vadeli fiyatlamalarda endeks üzerindeki etkisini izleyeceğiz. {tags} (YTD)",
                f"Bugün konuşulan başlıklardan: \"{short_title}\" BIST tarafında hisse bazlı ayrışmaları artırabilecek bir detay. Sizin yorumunuz ne? {tags} (YTD)",
            ]

        random.shuffle(angle_pool)
        for cand in angle_pool:
            fitted = _clean_llm_output(cand)
            if not self._is_too_similar(fitted):
                return fitted
        return _clean_llm_output(angle_pool[0])

    def generate_cross_market_pulse(
        self,
        overview: Dict[str, Any],
        usdtry_ind: Dict[str, Any],
        gold_ind: Dict[str, Any],
        btc_ind: Dict[str, Any],
        persona_key: str = "kurumsal_analist",
    ) -> str:
        idx = overview.get("index") or {}
        bist_p = _fmt_num(idx.get("price", 0))
        bist_c = idx.get("change_pct", 0)
        usd_p = _fmt_num(usdtry_ind.get("current_price", 0))
        usd_c = usdtry_ind.get("change_pct", 0)
        gold_p = _fmt_num(gold_ind.get("current_price", 0))
        gold_c = gold_ind.get("change_pct", 0)
        btc_p = _fmt_num(btc_ind.get("current_price", 0))
        btc_c = btc_ind.get("change_pct", 0)

        persona_data = PERSONAS.get(persona_key, PERSONAS["kurumsal_analist"])
        prompt = (
            f"Anlık Piyasa Ekranı:\n"
            f"- BIST 100: {bist_p} (%{bist_c:+.2f})\n"
            f"- Dolar/TL: {usd_p} (%{usd_c:+.2f})\n"
            f"- Ons Altın: {gold_p}$ (%{gold_c:+.2f})\n"
            f"- Bitcoin: {btc_p}$ (%{btc_c:+.2f})\n\n"
            "Bu canlı rakamları kullanarak para akışını ve piyasa havasını yorumlayan kısa, vurucu ve özgün bir piyasa özeti tweeti yaz. Sonuna (YTD) ekle."
        )
        ai_res = self._call_llm(prompt, persona_data["system_prompt"])
        if ai_res:
            return ai_res

        variants = [
            (
                f"Masadaki güncel tablo:\n"
                f"• #BIST100: {bist_p} (%{bist_c:+.2f})\n"
                f"• Dolar/TL: {usd_p} (%{usd_c:+.2f})\n"
                f"• Ons Altın: {gold_p}$ (%{gold_c:+.2f})\n"
                f"• #BTC: {btc_p}$ (%{btc_c:+.2f})\n"
                f"Şu an ağırlığınız hangi tarafta? #borsa #kripto (YTD)"
            ),
            (
                f"Çapraz piyasa turu ⚡ BIST 100 {bist_p} (%{bist_c:+.2f}) seyrederken, "
                f"Ons Altın {gold_p}$ (%{gold_c:+.2f}) ve #BTC {btc_p}$ (%{btc_c:+.2f}) bandında fiyatlanıyor. "
                f"Dolar/TL {usd_p} TL'de. Sizde pozisyon dağılımı nasıl? #BIST100 #Altın (YTD)"
            ),
            (
                f"Likidite nereye akıyor? Endeks {bist_p} (%{bist_c:+.2f}) seviyesinde, "
                f"kriptoda #BTC {btc_p}$ (%{btc_c:+.2f}), altında {gold_p}$ (%{gold_c:+.2f}) görülüyor. "
                f"Sepet yapanlar için ilginç bir gün. #BIST100 #Ekonomi (YTD)"
            ),
        ]
        random.shuffle(variants)
        for v in variants:
            fitted = _clean_llm_output(v)
            if not self._is_too_similar(fitted):
                return fitted
        return _clean_llm_output(variants[0])

    def generate_mover_spotlight(
        self,
        stocks: List[Dict[str, Any]],
        index_data: Optional[Dict[str, Any]],
        persona_key: str = "agresif_trader",
        exclude_symbols: Optional[List[str]] = None,
    ) -> Tuple[str, Optional[str]]:
        """Highlights today's sharpest gainer or sharpest pullback from live data, skipping recent symbols."""
        if not stocks:
            return self.generate_casual_community_tweet("auto", persona_key), None

        excl = {s.upper() for s in (exclude_symbols or [])}
        eligible = [s for s in stocks if s.get("symbol", "").upper() not in excl] or stocks
        sorted_by_abs = sorted(eligible, key=lambda s: abs(float(s.get("change_pct", 0))), reverse=True)
        picked = sorted_by_abs[0]
        sym = picked.get("symbol", "THYAO")
        price = float(picked.get("price", 0))
        chg = float(picked.get("change_pct", 0))
        idx_chg = float((index_data or {}).get("change_pct", 0))
        low = _fmt_num(picked.get("day_low", price))
        high = _fmt_num(picked.get("day_high", price))

        persona_data = PERSONAS.get(persona_key, PERSONAS["agresif_trader"])
        prompt = (
            f"Günün Öne Çıkan Hissesi: #{sym}\n"
            f"Fiyat: {_fmt_num(price)} TL (%{chg:+.2f}) | Gün içi aralık: {low} - {high} TL | BIST100: %{idx_chg:+.2f}\n"
            "Endeksten ayrışan bu hareketi kısa, dikkat çekici şekilde yorumla. Sonuna (YTD) ekle."
        )
        ai_res = self._call_llm(prompt, persona_data["system_prompt"])
        if ai_res:
            return ai_res, sym

        if chg > 0:
            pool = [
                f"Bugün tahtada pozitif ayrışanlardan biri #{sym}! Endeks %{idx_chg:+.2f} giderken #{sym} {_fmt_num(price)} TL ile %{chg:+.2f} artıda. Gün içi tepe {high} TL görüldü. Devamı gelir mi? #BIST100 (YTD)",
                f"Günün öne çıkan hareketi #{sym} tarafında: %{chg:+.2f} yükselişle {_fmt_num(price)} TL bandında alıcılı seyrediyor. Gün içi {low} - {high} TL aralığı dikkat çekici. #borsa #hisse (YTD)",
                f"Endeks %{idx_chg:+.2f} seyrederken #{sym} {_fmt_num(price)} TL fiyatıyla %{chg:+.2f} primli işlem görüyor. Hacim tarafı gün sonuna kadar takip edilmeli. #BIST100 (YTD)",
            ]
        else:
            pool = [
                f"Endekse göre bugün satıcılı seyreden #{sym} {_fmt_num(price)} TL seviyesinde (%{chg:+.2f}). Gün içi {low} TL dibinden tepki verip vermeyeceği kapanışta netleşecek. #BIST100 (YTD)",
                f"#{sym} tarafında bugün geri çekilme hakim: %{chg:+.2f} ile {_fmt_num(price)} TL'deyiz. Bu düşüş kâr realizasyonu mu, yoksa zayıflık devamı mı sizce? #borsa (YTD)",
                f"Geri çekilme dikkat çekiyor: #{sym} {low} - {high} TL bandında %{chg:+.2f} değişimle {_fmt_num(price)} TL'de. Destek testi sonrası kapanış mumu önemli. #hisse (YTD)",
            ]
        random.shuffle(pool)
        for cand in pool:
            fitted = _clean_llm_output(cand)
            if not self._is_too_similar(fitted):
                return fitted, sym
        return _clean_llm_output(pool[0]), sym

    def generate_casual_community_tweet(self, category: str = "auto", persona_key: str = "sevecen_dost") -> str:
        now_hour = 10
        try:
            from datetime import datetime, timezone, timedelta
            now_hour = datetime.now(timezone(timedelta(hours=3))).hour
        except Exception:
            pass

        if category == "auto":
            if 7 <= now_hour <= 10:
                category = "morning"
            elif 12 <= now_hour <= 15:
                category = "midday"
            elif 17 <= now_hour <= 21:
                category = "closing"
            else:
                category = "sentiment"

        persona_data = PERSONAS.get(persona_key, PERSONAS["sevecen_dost"])
        prompt = (
            f"Kategori: {category}. Borsa İstanbul, kripto ve altın yatırımcı topluluğu için samimi, "
            "klişe olmayan, insan elinden çıkmış sohbet/anket/psikoloji tweeti yaz (150-240 karakter). "
            "Her sabah aynı 'Günaydın millet' kalıbını yazma, yaratıcı ol."
        )
        ai_res = self._call_llm(prompt, persona_data["system_prompt"])
        if ai_res:
            return ai_res

        morning_pool = [
            "Kahveler demlendiyse ekran başına geçelim ☕ Yeni seans başlarken planımıza sadık kalıp acele işlem açmıyoruz. Herkese bereketli bir gün olsun! #BIST100",
            "Yeni güne başlarken küçük bir not: Açılış mumu her zaman günün yönünü vermez, ilk 30 dakikanın sakinleşmesini izlemek çok şey kazandırır. Bol şans! #borsa",
            "Piyasa açılıyor 🌅 Bugün özellikle banka mı yoksa havacılık/sanayi tarafı mı öne çıkar dersiniz? Fikirleri alalım 👇 #BIST100 #hisse",
            "Günaydın borsa dostları! Dün kâr alıp kenara çekilen de, sabırla hedefini bekleyen de bugün aynı ekranda. Stres yapmadan soğukkanlı takip! #BIST100",
        ]
        midday_pool = [
            "Günün yarısı geride kaldı. Testere piyasasında en pahalı hata yön netleşmeden sürekli pozisyon değiştirmektir. Çay molası verip büyük resme bakalım ☕ #BIST100",
            "Saatler öğleni geçti; endekste hacim tarafı nasıl görünüyor sizce? Portföyde nakit oranı korumak bugünlerde ekstra rahatlık veriyor. #borsa",
            "Sadece 5 dakikalık mumlara bakınca insan paniğe kapılıyor; arada günlük ve haftalık grafiğe geçip nefes almak lazım 📊 #BIST100 #yatırım",
        ]
        closing_pool = [
            "Seans zili çaldı, günü kapattık 🌆 Akşam yorgunluğunu atıp yarınki kritik destek-dirençlere sakin kafayla bakacağız. İyi akşamlar herkese! #BIST100",
            "Kapanış geldi dostlar. Bugün stop olan da kâr yazan da tecrübe biriktirdi. Piyasada fırsat hiç bitmez, önemli olan yarın da masada kalabilmek. #borsa",
            "Akşam saati geldiğinde BIST dinlenmeye geçer ama 7/24 açık olan Kripto ve Ons Altın ekranları hiç susmaz. Gece hangi pariteyi izliyorsunuz? 🌙 #BTC #Altın",
        ]
        sentiment_pool = [
            "Piyasada para kazanmaktan daha zor olan şey, doğru pozisyonda sabırla oturabilmektir. Planın varsa her mum seni korkutmaz. #BIST100 #borsa",
            "Portföy dağılımında tek varlığa bağlanmamak (biraz BIST, biraz altın/nakit, biraz fırsat) piyasa sert düştüğünde en büyük sigortadır 🎯 #yatırım",
            "Sosyal medyada herkes aynı anda coşkuyla uçuş bekliyorsa orada kâr alma vakti yaklaşmış olabilir. Kalabalıktan bağımsız düşünebilen kazanır 🧠 #borsa",
            "Her gün işlem tuşuna basmak zorunda değilsin; bazen ekranı izleyip nakitte beklemek en akıllı pozisyondur. #BIST100 #kripto",
            "Anket yapalım 📊 Önümüzdeki 2 haftada sizce en iyi getiriyi hangisi sağlar: BIST 100 hisseleri mi, Ons Altın mı, Bitcoin mi?",
        ]

        pool = {
            "morning": morning_pool,
            "midday": midday_pool,
            "closing": closing_pool,
        }.get(category, sentiment_pool)

        random.shuffle(pool)
        for cand in pool:
            if not self._is_too_similar(cand):
                return cand
        return pool[0]

    def generate_purchasing_or_myth_tweet(self, persona_key: str = "temkinli_yatirimci") -> str:
        """Generates a human, relatable investing myth-buster or purchasing-power story tweet."""
        persona_data = PERSONAS.get(persona_key, PERSONAS["temkinli_yatirimci"])
        prompt = (
            "Türkiye'deki yatırımcılar için alım gücü, enflasyon, bileşik getiri veya yaygın bir yatırım yanılgısı "
            "üzerine tam bir insan yazmış gibi samimi, şaşırtıcı ve paylaşmalık bir tweet yaz (145-220 karakter). "
            "Mekanik (YTD) veya al-sat terimi koyma."
        )
        ai_res = self._call_llm(prompt, persona_data["system_prompt"])
        if ai_res:
            return enrich_tweet_with_trends(ai_res, "enflasyon altın borsa")

        pool = [
            "10 TL'lik hisse 500 TL'lik hisseden 'ucuz' değildir. Ucuzluğu adet fiyatı değil şirketin piyasa değeri ve kârlılığı belirler.",
            "Kimse sosyal medyada yaptığı zararı paylaşmaz; herkes sadece tek yeşil ekranı gösterir. Sabırlı plan her zaman şovdan uzun yaşar.",
            "5 yıl önce kenarda bekleyen TL bugün yarısı bile değil. Yastık altında nakit tutmak da aslında sessiz bir kayıp pozisyonudur.",
            "İki günde zengin olma hayaliyle girenlerin çoğu iki ayda piyasaya küsüyor. Gerçek getiri zamana yayılan disiplinde gizli.",
            "Herkes pasif gelir istiyor ama kimse ilk 2-3 yıl sabırla düzenli biriktirmeye katlanamıyor.",
        ]
        random.shuffle(pool)
        for cand in pool:
            enriched = enrich_tweet_with_trends(cand, "borsa ekonomi altın")
            if not self._is_too_similar(enriched):
                return enriched
        return enrich_tweet_with_trends(pool[0], "borsa ekonomi")

    def generate_smart_scheduled_post(
        self,
        chart_service,
        market_data_svc,
        news_service,
        stocks_pool: List[str],
        persona_key: str = "kurumsal_analist",
        preferred_symbol: str = "auto_rotate_all",
        post_style: str = "smart_mix",
    ) -> Dict[str, Any]:
        """
        Generates human-sounding, trend-tagged content focusing on macro stories,
        news commentary, myths, psychology, and market flow instead of repetitive buy/sell charts.
        """
        history = self.get_recent_history(15)
        recent_archetypes = [h.get("archetype", "") for h in history[-3:]]
        recent_symbols = [h.get("symbol", "").upper() for h in history[-4:]]
        recent_news = {h.get("news_title", "") for h in history}

        fixed_symbol = preferred_symbol not in ("auto_rotate", "auto_rotate_all", "auto_rotate_bist", "auto_rotate_crypto", "auto_rotate_commodities", "")
        if fixed_symbol:
            chosen_sym = preferred_symbol.upper()
        else:
            candidates = [s for s in stocks_pool if s.upper() not in recent_symbols] or stocks_pool
            chosen_sym = random.choice(candidates)

        if post_style == "always_chart":
            archetype = "chart_technical"
        else:
            # Creative human-first rotation: minimize plain buy/sell candle charts!
            pool = ["breaking_news", "purchasing_myth", "cross_market_pulse", "community_debate", "market_mover_spotlight"]
            filtered = [c for c in pool if c not in recent_archetypes[-2:]] or [c for c in pool if c != (recent_archetypes[-1] if recent_archetypes else "")]
            archetype = random.choice(filtered or pool)

        if archetype == "breaking_news":
            news_list = news_service.fetch_latest_news(limit=12) or []
            fresh = [n for n in news_list if (n.get("title") or "")[:120] not in recent_news]
            if fresh:
                chosen_news = random.choice(fresh[:5])
                txt = enrich_tweet_with_trends(self.generate_news_tweet(chosen_news, persona_key=persona_key), chosen_news.get("title", ""))
                return {
                    "text": txt,
                    "media_symbol": None,
                    "archetype": "breaking_news",
                    "symbol": "NEWS",
                    "news_title": (chosen_news.get("title") or "")[:120],
                }
            archetype = "purchasing_myth"

        if archetype == "purchasing_myth":
            txt = self.generate_purchasing_or_myth_tweet(persona_key=persona_key)
            return {
                "text": txt,
                "media_symbol": None,
                "archetype": "purchasing_myth",
                "symbol": "VIZYON",
                "news_title": "",
            }

        if archetype == "cross_market_pulse":
            try:
                ov = market_data_svc.get_market_overview()
                usd = chart_service.analyze_symbol("USDTRY")
                gold = chart_service.analyze_symbol("ALTIN")
                btc = chart_service.analyze_symbol("BTC")
                txt = enrich_tweet_with_trends(self.generate_cross_market_pulse(ov, usd, gold, btc, persona_key=persona_key), "altın dolar btc borsa")
                return {
                    "text": txt,
                    "media_symbol": None,
                    "archetype": "cross_market_pulse",
                    "symbol": "MAKRO",
                    "news_title": "",
                }
            except Exception:
                archetype = "community_debate"

        if archetype == "market_mover_spotlight":
            try:
                ov = market_data_svc.get_market_overview()
                txt, spot_sym = self.generate_mover_spotlight(ov.get("stocks", []), ov.get("index"), persona_key=persona_key, exclude_symbols=recent_symbols)
                txt = enrich_tweet_with_trends(txt, spot_sym or "BIST100")
                return {
                    "text": txt,
                    "media_symbol": None,
                    "archetype": "market_mover_spotlight",
                    "symbol": spot_sym or "BIST100",
                    "news_title": "",
                }
            except Exception:
                archetype = "community_debate"

        if archetype == "community_debate" or post_style == "text_only":
            txt = enrich_tweet_with_trends(self.generate_casual_community_tweet("auto", persona_key=persona_key), "borsa yatırım psikoloji")
            return {
                "text": txt,
                "media_symbol": None,
                "archetype": "community_debate",
                "symbol": "SOHBET",
                "news_title": "",
            }

        # Explicit always_chart mode
        indicators = chart_service.analyze_symbol(chosen_sym)
        if indicators.get("error"):
            chosen_sym = random.choice(["THYAO", "BTC", "ALTIN", "XU100"])
            indicators = chart_service.analyze_symbol(chosen_sym)
        txt = enrich_tweet_with_trends(self.generate_chart_tweet(indicators, persona_key=persona_key), chosen_sym)
        return {
            "text": txt,
            "media_symbol": chosen_sym,
            "archetype": "chart_technical",
            "symbol": chosen_sym,
            "news_title": "",
        }

    def generate_reply(
        self,
        parent_tweet_text: str,
        custom_pool: Optional[List[str]] = None,
        custom_system_prompt: Optional[str] = None,
        persona_key: str = "kurumsal_analist",
    ) -> str:
        if custom_pool and len(custom_pool) > 0 and random.random() < 0.6:
            return random.choice(custom_pool)

        persona_data = PERSONAS.get(persona_key, PERSONAS["kurumsal_analist"])
        system_prompt = custom_system_prompt or persona_data.get("reply_prompt", BIST_REPLY_PROMPT)
        prompt = f'Şu tweete doğal, kısa ve konuya özel yanıt yaz:\n"{parent_tweet_text[:240]}"'

        ai_res = self._call_llm(prompt, system_prompt)
        if ai_res:
            return ai_res

        if custom_pool and len(custom_pool) > 0:
            return random.choice(custom_pool)
        return random.choice(persona_data.get("fallback_replies", FALLBACK_REPLIES))
