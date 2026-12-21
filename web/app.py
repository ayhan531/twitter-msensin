"""
FastAPI Web Management Dashboard & API for X BIST Bot
Provides a modern Web UI to manage accounts, live news, charts, and auto-engagement.
"""

import os
import sys
import json
import time
import random
import asyncio
import threading
import requests
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, List, Dict, Any

from fastapi import FastAPI, Request, BackgroundTasks, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Turkey Timezone (UTC+3, constant year-round)
TURKEY_TZ = timezone(timedelta(hours=3))

# Ensure root directory is in sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.browser import TwitterBrowserManager, get_persistent_base_dir
from core.ai_generator import BISTContentGenerator
from core.market_data import BISTMarketData
from core.news_service import BISTNewsService
from core.chart_service import BISTChartService
from core.engagement_pod import EngagementPodManager
from core.twitter_actions import TwitterActions
from core.watchlist_monitor import WatchlistMonitor
from core.telegram_bridge import TelegramBridgeManager
from core.growth_engine import OrganicGrowthEngine

def get_config_file_path() -> Path:
    """Detects persistent disk mount paths on Render or returns local config file"""
    p_dir = get_persistent_base_dir() / "config"
    p_dir.mkdir(parents=True, exist_ok=True)
    target = p_dir / "config.json"
    bundled = ROOT_DIR / "config" / "config.json"
    if target != bundled and not target.exists() and bundled.exists():
        import shutil
        try:
            shutil.copy2(bundled, target)
        except Exception:
            pass
    return target

CONFIG_FILE = get_config_file_path()
STATIC_DIR = ROOT_DIR / "web" / "static"
TEMPLATES_DIR = ROOT_DIR / "web" / "templates"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
(STATIC_DIR / "charts").mkdir(parents=True, exist_ok=True)
(STATIC_DIR / "telegram_media").mkdir(parents=True, exist_ok=True)

app = FastAPI(title="𝕏 BIST 100 AI Automation & Engagement Pod")

# Enable CORS so Bookmarklet / Chrome Extensions can push sessions directly to localhost
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Global Services
browser_mgr = TwitterBrowserManager()
market_data = BISTMarketData()
news_service = BISTNewsService()
chart_service = BISTChartService()
watchlist_monitor = None

def get_watchlist_monitor() -> WatchlistMonitor:
    global watchlist_monitor
    if not watchlist_monitor:
        ai_gen = get_ai_generator()
        watchlist_monitor = WatchlistMonitor(browser_mgr, ai_gen)
    return watchlist_monitor

# Ensure UTF-8 output encoding across all platforms
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

# Global Activity Logs (in-memory circular buffer)
activity_logs = []

def log_event(message: str, level: str = "info"):
    timestamp = time.strftime("%H:%M:%S")
    entry = {"time": timestamp, "message": message, "level": level}
    activity_logs.insert(0, entry)
    if len(activity_logs) > 100:
        activity_logs.pop()
    try:
        print(f"[{timestamp}] [{level.upper()}] {message}")
    except Exception:
        safe_msg = message.encode("ascii", errors="replace").decode("ascii")
        print(f"[{timestamp}] [{level.upper()}] {safe_msg}")

log_event("Sistem başlatıldı, servisler hazır.")

# Default Configuration for Smart Scheduler
DEFAULT_SCHEDULER = {
    "enabled": True,
    "mode": "times",  # "times" (belirli saatler) or "interval" (dakika aralığı)
    "times": ["09:45", "13:00", "16:30", "20:30"],
    "frequency": "every_day",  # "every_day", "weekdays", "every_x_days"
    "every_x_days": 1,
    "interval_minutes": 60,
    "post_style": "smart_mix",  # "smart_mix", "always_chart", "text_only"
    "attach_chart": True,
    "auto_boost": True,
    "persona": "rotate",  # "rotate" or specific persona
    "stock_symbol": "auto_rotate_all",  # "auto_rotate_all" or specific symbol
    "last_run_epoch": 0
}

def parse_env_accounts() -> List[Dict[str, Any]]:
    """
    Parses accounts from X_ACCOUNTS_DATA environment variable.
    Supports JSON array, base64-encoded JSON, or username:token lines.
    This guarantees zero session loss even if Render rebuilds/restarts containers.
    """
    raw = os.getenv("X_ACCOUNTS_DATA", "").strip()
    if not raw:
        return []
    import base64
    # Check if base64 encoded
    try:
        decoded = base64.b64decode(raw).decode("utf-8")
        if decoded.startswith("[") or decoded.startswith("{"):
            raw = decoded
    except Exception:
        pass
    
    # Try parsing JSON
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return data
        elif isinstance(data, dict) and "accounts" in data:
            return data["accounts"]
    except Exception:
        pass
    
    # Try parsing lines (username:auth_token[:ct0[:role]])
    parsed = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(":")
        if len(parts) >= 2:
            uname = parts[0].strip().lstrip("@")
            token = parts[1].strip()
            ct0 = parts[2].strip() if len(parts) >= 3 else ""
            role = parts[3].strip() if len(parts) >= 4 else "helper"
            parsed.append({"username": uname, "auth_token": token, "ct0": ct0, "role": role})
    return parsed

DEFAULT_PRIMARY_ACCOUNT = {
    "username": "Borsagenci",
    "role": "analyst",
    "auth_token": "70bcacd3a39523f1f1fdbff3411eaa63ce996e50",
    "ct0": "53ae1c20158dc02db9fe4db6a02a32e62d0bdf2890c4ef440b7bd58041244f3e953399efbda013a2808e0ebe1c0bd377610d0179ce0f371775fbb19c395f628422f55c8323c40acfc13b6148cc2da459"
}

def get_config() -> dict:
    global CONFIG_FILE
    CONFIG_FILE = get_config_file_path()
    
    cfg = {}
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
            
    if not cfg:
        cfg = {
            "accounts": [DEFAULT_PRIMARY_ACCOUNT],
            "ai_settings": {},
            "autopilot": {"enabled": False, "interval_minutes": 60},
            "scheduler": DEFAULT_SCHEDULER
        }

    # Ensure Borsagenci is ALWAYS present and protected as primary account
    accounts = cfg.setdefault("accounts", [])
    if not any(a.get("username", "").lower() == "borsagenci" for a in accounts):
        accounts.insert(0, DEFAULT_PRIMARY_ACCOUNT)

    if "scheduler" not in cfg:
        cfg["scheduler"] = DEFAULT_SCHEDULER

    # Merge persistent accounts from X_ACCOUNTS_DATA environment variable if present
    env_accounts = parse_env_accounts()
    if env_accounts:
        existing_map = {a.get("username", "").lower(): a for a in cfg.get("accounts", [])}
        changed = False
        for ea in env_accounts:
            u = ea.get("username", "").strip().lstrip("@")
            if not u:
                continue
            u_lower = u.lower()
            if u_lower not in existing_map:
                cfg.setdefault("accounts", []).append(ea)
                changed = True
            else:
                curr = existing_map[u_lower]
                if ea.get("auth_token") and ea.get("auth_token") != curr.get("auth_token"):
                    curr["auth_token"] = ea.get("auth_token")
                    changed = True
                if ea.get("ct0") and not curr.get("ct0"):
                    curr["ct0"] = ea.get("ct0")
                    changed = True
        if changed:
            try:
                save_config(cfg)
            except Exception:
                pass

    return cfg

def save_config(cfg: dict):
    global CONFIG_FILE
    CONFIG_FILE = get_config_file_path()
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)

def ensure_sessions_restored():
    """
    Ensures multi-domain session cookies on disk match accounts in config.json.
    Essential for Render container restarts where local storage is fresh.
    """
    cfg = get_config()
    for a in cfg.get("accounts", []):
        u = a.get("username")
        token = a.get("auth_token")
        ct0 = a.get("ct0")
        if u and token and not browser_mgr.has_session(u):
            browser_mgr.create_session_from_cookies(u, token, ct0)
            log_event(f"Oturum çerezleri otomatik oluşturuldu: @{u}", "success")

# Ensure sessions on boot
ensure_sessions_restored()

# ----------------- SESSION KEEP-ALIVE & AUTO-HEALER ENGINE -----------------
keepalive_running = False
keepalive_thread = None

def session_keepalive_worker():
    """
    Background worker that keeps Render awake via /health ping every 12 minutes
    and validates/refreshes Twitter cookies every 25 minutes.
    """
    global keepalive_running
    log_event("🛡️ Oturum Koruma Motoru (Keep-Alive) devrede: Hesaplar 7/24 canlı tutulacak.", "success")
    render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    cycles = 0
    backoff_403 = 0

    while keepalive_running:
        try:
            # Sleep 12 minutes (720s) per keepalive tick; back off if X returned 403
            wait_mins = 12 if backoff_403 == 0 else min(120, 30 * backoff_403)
            for _ in range(wait_mins * 60):
                if not keepalive_running:
                    return
                time.sleep(1)

            if render_url:
                try:
                    requests.get(f"{render_url}/health", timeout=10)
                except Exception:
                    pass

            cycles += 1
            if backoff_403 == 0 and cycles % 2 != 0:
                continue  # Full browser session verification every ~24 minutes

            cfg = get_config()
            accounts = cfg.get("accounts", [])
            if not accounts:
                continue

            log_event("🔄 Hesap oturumları canlı tutuluyor ve çerezler kontrol ediliyor...", "info")
            cfg_changed = False

            for acc in accounts:
                uname = acc.get("username")
                auth = acc.get("auth_token")
                if not uname or not auth:
                    continue

                try:
                    res = browser_mgr.verify_and_refresh_session(uname)
                    if res.get("valid"):
                        backoff_403 = 0
                        new_ct0 = res.get("ct0")
                        if new_ct0 and new_ct0 != acc.get("ct0"):
                            acc["ct0"] = new_ct0
                            cfg_changed = True
                        log_event(f"✅ @{uname} oturumu canlı ve aktif (Doğrulandı).", "info")
                    else:
                        err = res.get("error", "Bilinmeyen")
                        if "403" in err:
                            backoff_403 = min(4, backoff_403 + 1)
                            log_event(f"⚠️ @{uname}: X 403 engeli tespit edildi ({min(120, 30 * backoff_403)} dk soğuma uygulanacak). Tavsiye: Buffer üzerinden X bağlayın.", "warning")
                        else:
                            log_event(f"⚠️ @{uname} oturumu onarılıyor (Sebep: {err})...", "warning")
                            browser_mgr.create_session_from_cookies(uname, auth, acc.get("ct0"))
                except Exception as ex:
                    log_event(f"⚠️ @{uname} keepalive hatası: {ex}", "warning")

            if cfg_changed:
                save_config(cfg)

        except Exception:
            time.sleep(60)

def start_keepalive_worker():
    global keepalive_running, keepalive_thread
    if not keepalive_running:
        keepalive_running = True
        keepalive_thread = threading.Thread(target=session_keepalive_worker, daemon=True)
        keepalive_thread.start()

start_keepalive_worker()

def get_ai_generator() -> BISTContentGenerator:
    cfg = get_config()
    ai_settings = cfg.get("ai_settings", {})
    provider = ai_settings.get("provider", "auto")
    gemini_key = ai_settings.get("gemini_api_key") or os.getenv("GEMINI_API_KEY")
    groq_key = ai_settings.get("groq_api_key") or os.getenv("GROQ_API_KEY")
    return BISTContentGenerator(provider=provider, api_key=gemini_key or groq_key)

# ----------------- ADVANCED SCHEDULER & AUTOPILOT ENGINE -----------------

POPULAR_STOCKS = [
    # BIST Hisseleri
    "THYAO", "ASELS", "EREGL", "TUPRS", "AKBNK", "BIMAS", "XU100", "SASA", "KCHOL", "GARAN", "ISCTR", "SISE", "FROTO", "PGSUS",
    # Kripto / Coinler
    "BTC", "ETH", "SOL", "XRP", "DOGE", "AVAX", "BNB", "PEPE", "SUI",
    # Emtia & Değerli Maden
    "ALTIN", "GUMUS", "BRENT",
    # Döviz & Forex
    "USDTRY", "EURTRY", "EURUSD"
]
CRYPTO_STOCKS = ["BTC", "ETH", "SOL", "XRP", "DOGE", "AVAX", "BNB", "PEPE", "SUI"]
BIST_STOCKS = ["THYAO", "ASELS", "EREGL", "TUPRS", "AKBNK", "BIMAS", "XU100", "SASA", "KCHOL", "GARAN", "ISCTR", "SISE", "FROTO", "PGSUS"]
COMMODITY_STOCKS = ["ALTIN", "GUMUS", "BRENT", "USDTRY", "EURTRY", "EURUSD"]

PERSONAS = ["kurumsal_analist", "agresif_trader", "temkinli_yatirimci", "sevecen_dost"]
rotation_counter = 0

telegram_bridge = None

def get_telegram_bridge() -> TelegramBridgeManager:
    global telegram_bridge
    if not telegram_bridge:
        telegram_bridge = TelegramBridgeManager(
            browser_mgr=browser_mgr,
            ai_gen=get_ai_generator(),
            get_config_fn=get_config,
            save_config_fn=save_config,
            log_event_fn=log_event
        )
    return telegram_bridge

def execute_scheduled_task(source: str = "Zamanlayıcı") -> dict:
    """
    Executes automated varied content generation (Charts, Live News, Cross-Market Pulse,
    Top Movers, Community Debates) without repeating formats or openings, then posts
    and updates anti-repetition history.
    """
    global rotation_counter
    ensure_sessions_restored()
    cfg = get_config()
    accounts = cfg.get("accounts", [])
    if not accounts:
        log_event(f"[{source}] Paylaşım yapacak hesap bulunamadı.", "warning")
        return {"success": False, "error": "Hesap bulunamadı"}

    sched = cfg.get("scheduler", DEFAULT_SCHEDULER)
    analyst = next((a.get("username") for a in accounts if a.get("role") == "analyst"), accounts[0].get("username"))
    helpers = [a.get("username") for a in accounts if a.get("username") != analyst and browser_mgr.has_session(a.get("username"))]

    if not browser_mgr.has_session(analyst):
        acc_data = next((a for a in accounts if a.get("username", "").lower() == analyst.lower()), None)
        if acc_data and acc_data.get("auth_token"):
            browser_mgr.create_session_from_cookies(analyst, acc_data["auth_token"], acc_data.get("ct0", ""))
            log_event(f"[{source}] @{analyst} session otomatik restore edildi.", "info")
        else:
            log_event(f"[{source}] @{analyst} için oturum hazır değil.", "error")
            return {"success": False, "error": f"@{analyst} için oturum hazır değil"}

    stock_pref = sched.get("stock_symbol", "auto_rotate_all")
    if stock_pref == "auto_rotate_crypto":
        symbol_pool = CRYPTO_STOCKS
    elif stock_pref == "auto_rotate_bist":
        symbol_pool = BIST_STOCKS
    elif stock_pref == "auto_rotate_commodities":
        symbol_pool = COMMODITY_STOCKS
    else:
        symbol_pool = POPULAR_STOCKS

    persona_key = sched.get("persona", "rotate")
    if persona_key == "rotate" or not persona_key:
        persona_key = PERSONAS[rotation_counter % len(PERSONAS)]

    rotation_counter += 1
    post_style = sched.get("post_style", "smart_mix")
    ai_gen = get_ai_generator()

    plan = ai_gen.generate_smart_scheduled_post(
        chart_service=chart_service,
        market_data_svc=market_data,
        news_service=news_service,
        stocks_pool=symbol_pool,
        persona_key=persona_key,
        preferred_symbol=stock_pref,
        post_style=post_style,
    )
    tweet_text = plan["text"]
    media_sym = plan.get("media_symbol")
    media_path = None
    if media_sym and sched.get("attach_chart", True) and post_style != "text_only":
        chart_url = chart_service.generate_chart_image(media_sym)
        if chart_url:
            filename = os.path.basename(chart_url.split("?")[0])
            media_path = str(STATIC_DIR / "charts" / filename)

    log_event(
        f"⏰ [{source}] @{analyst} paylaşım hazırladı ({plan['archetype']} / {plan['symbol']}"
        f"{' + Grafik' if media_path else ' - Salt Metin'}): {tweet_text[:55]}...",
        "info",
    )

    def _post_once():
        with browser_mgr.open_standalone_page(analyst, headless=True, save_on_exit=True) as page:
            return TwitterActions(page).post_tweet(tweet_text, media_path=media_path)

    res = None
    for attempt in range(2):
        try:
            res = _post_once()
            if res and res.get("success"):
                break
        except Exception as ex:
            res = {"success": False, "error": str(ex)}
        if attempt == 0:
            log_event(f"⚠️ [{source}] İlk gönderim denemesi başarısız ({(res or {}).get('error')}), 12sn sonra tekrar deneniyor...", "warning")
            time.sleep(12)

    if res and res.get("success"):
        ai_gen.record_post(plan["archetype"], plan["symbol"], tweet_text, plan.get("news_title", ""))
        log_event(f"✅ [{source}] Tweet başarıyla paylaşıldı: {tweet_text[:65]}...", "success")

        tweet_url = res.get("tweet_url")
        if sched.get("auto_boost", True) and helpers and tweet_url:
            try:
                pod_mgr = EngagementPodManager(browser_mgr, ai_gen)
                pod_mgr.boost_tweet(tweet_url, helpers, headless=True, parent_tweet_text=tweet_text)
                log_event(f"🚀 [{source}] {len(helpers)} hesapla karşılıklı kasma tamamlandı!", "success")
            except Exception as bx:
                log_event(f"⚠️ [{source}] Cross-boost hatası: {bx}", "warning")
    else:
        err_msg = res.get("error", "Bilinmeyen hata") if res else "Yanıt alınamadı"
        log_event(f"❌ [{source}] Tweet gönderilemedi: {err_msg}", "error")
        return {"success": False, "error": err_msg}

    watchlist = cfg.get("watchlist", [])
    if watchlist and helpers:
        monitor = get_watchlist_monitor()
        for target in watchlist:
            target_user = target.get("username") if isinstance(target, dict) else str(target)
            monitor.check_and_engage_target(target_user, helpers, headless=True)

    sched["last_run_epoch"] = time.time()
    sched["last_run_str"] = datetime.now(TURKEY_TZ).strftime("%Y-%m-%d %H:%M")
    cfg["scheduler"] = sched
    save_config(cfg)

    return {"success": True, "tweet": tweet_text, "stock": plan["symbol"], "archetype": plan["archetype"], "persona": persona_key}

scheduler_thread = None
scheduler_running = False

def scheduler_worker():
    global scheduler_running
    log_event("⏰ Akıllı Zamanlayıcı (Scheduler) arka plan iş parçacığı aktif.", "success")
    last_executed_minute = ""

    while scheduler_running:
        try:
            now_tr = datetime.now(TURKEY_TZ)
            current_minute_str = now_tr.strftime("%Y-%m-%d %H:%M")
            current_time_str = now_tr.strftime("%H:%M")

            if current_minute_str != last_executed_minute:
                cfg = get_config()
                sched = cfg.get("scheduler", DEFAULT_SCHEDULER)

                if sched.get("enabled", False):
                    mode = sched.get("mode", "times")
                    freq = sched.get("frequency", "every_day")

                    # Check Day qualification
                    is_day_qualified = False
                    if freq == "every_day":
                        is_day_qualified = True
                    elif freq == "weekdays":
                        is_day_qualified = now_tr.weekday() < 5  # Mon-Fri
                    elif freq == "every_x_days":
                        interval_days = max(1, int(sched.get("every_x_days", 2)))
                        is_day_qualified = (now_tr.date().toordinal() % interval_days) == 0

                    if is_day_qualified:
                        if mode == "times":
                            scheduled_times = sched.get("times", ["09:45", "13:00", "18:15"])
                            if current_time_str in scheduled_times:
                                last_executed_minute = current_minute_str
                                log_event(f"⏰ Planlanan Saat Geldi ({current_time_str})! Otomatik tweet ve kasma başlıyor...", "info")
                                execute_scheduled_task(source=f"Zamanlayıcı ({current_time_str})")
                        elif mode == "interval":
                            interval_mins = max(10, int(sched.get("interval_minutes", 60)))
                            last_run = sched.get("last_run_epoch", 0)
                            if (time.time() - last_run) >= (interval_mins * 60):
                                last_executed_minute = current_minute_str
                                log_event(f"⏰ Aralıklı Görev Süresi Doldu ({interval_mins} dk)! Paylaşılıyor...", "info")
                                execute_scheduled_task(source=f"Aralıklı Pilot ({interval_mins} dk)")

            time.sleep(15)  # Check every 15 seconds
        except Exception as e:
            log_event(f"Zamanlayıcı döngü hatası: {e}", "error")
            time.sleep(30)

def start_scheduler_worker():
    global scheduler_thread, scheduler_running
    if not scheduler_running:
        scheduler_running = True
        scheduler_thread = threading.Thread(target=scheduler_worker, daemon=True)
        scheduler_thread.start()

def stop_scheduler_worker():
    global scheduler_running
    scheduler_running = False

# Auto-start scheduler and telegram bridge if enabled on server boot
@app.on_event("startup")
async def startup_event():
    ensure_sessions_restored()
    cfg = get_config()
    if cfg.get("scheduler", {}).get("enabled", False):
        start_scheduler_worker()
    if cfg.get("telegram", {}).get("enabled", False):
        get_telegram_bridge().start()
    # Auto-start growth engine if it was enabled before restart
    ge = get_growth_engine()
    if ge.state.get("auto_growth_enabled", False):
        global growth_worker_running, growth_worker_thread
        if not growth_worker_running:
            growth_worker_running = True
            growth_worker_thread = threading.Thread(target=growth_background_worker, daemon=True)
            growth_worker_thread.start()
            log_event("🌱 Büyüme Motoru otomatik olarak yeniden başlatıldı (restart sonrası)", "success")
    log_event("🚀 Sistem başlatıldı, servisler hazır.", "info")

# ----------------- ROUTES -----------------

@app.get("/", response_class=HTMLResponse)
async def serve_dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/health")
async def health_check():
    return {
        "ok": True,
        "scheduler_running": scheduler_running,
        "growth_running": growth_worker_running,
        "keepalive_running": keepalive_running,
    }


@app.get("/api/settings/ai")
async def get_ai_settings_endpoint():
    cfg = get_config()
    ai_cfg = cfg.get("ai_settings", {})
    return {
        "provider": ai_cfg.get("provider", "auto"),
        "has_gemini_key": bool(ai_cfg.get("gemini_api_key") or os.getenv("GEMINI_API_KEY")),
        "has_groq_key": bool(ai_cfg.get("groq_api_key") or os.getenv("GROQ_API_KEY")),
    }


class AISettingsPayload(BaseModel):
    provider: str = "auto"
    gemini_api_key: Optional[str] = ""
    groq_api_key: Optional[str] = ""


@app.post("/api/settings/ai")
async def save_ai_settings_endpoint(payload: AISettingsPayload):
    cfg = get_config()
    curr = cfg.get("ai_settings", {})
    curr["provider"] = payload.provider or "auto"
    if payload.gemini_api_key is not None and payload.gemini_api_key.strip():
        curr["gemini_api_key"] = payload.gemini_api_key.strip()
    if payload.groq_api_key is not None and payload.groq_api_key.strip():
        curr["groq_api_key"] = payload.groq_api_key.strip()
    cfg["ai_settings"] = curr
    save_config(cfg)
    log_event(f"Yapay Zeka sağlayıcı ayarları güncellendi: {curr['provider']}", "success")
    return {"success": True, "provider": curr["provider"]}

@app.get("/api/status")
async def get_system_status():
    ensure_sessions_restored()
    cfg = get_config()
    accounts = cfg.get("accounts", [])
    account_status = []
    for a in accounts:
        uname = a.get("username", "")
        has_session = browser_mgr.has_session(uname)
        account_status.append({
            "username": uname,
            "role": a.get("role", "helper"),
            "connected": has_session,
            "has_token": bool(a.get("auth_token"))
        })

    now_tr = datetime.now(TURKEY_TZ)
    return {
        "accounts": account_status,
        "autopilot": cfg.get("autopilot", {"enabled": False, "interval_minutes": 60}),
        "scheduler": cfg.get("scheduler", DEFAULT_SCHEDULER),
        "scheduler_running": scheduler_running,
        "current_time_tr": now_tr.strftime("%H:%M"),
        "current_date_tr": now_tr.strftime("%Y-%m-%d"),
        "ai_settings": cfg.get("ai_settings", {}),
        "total_accounts": len(accounts),
        "active_sessions": sum(1 for a in account_status if a["connected"])
    }

@app.get("/api/scheduler")
async def get_scheduler_endpoint():
    cfg = get_config()
    now_tr = datetime.now(TURKEY_TZ)
    return {
        "scheduler": cfg.get("scheduler", DEFAULT_SCHEDULER),
        "scheduler_running": scheduler_running,
        "current_time_tr": now_tr.strftime("%H:%M"),
        "current_date_tr": now_tr.strftime("%Y-%m-%d")
    }

class SchedulerSavePayload(BaseModel):
    enabled: bool
    mode: str = "times"  # "times" or "interval"
    times: List[str] = ["09:45", "13:00", "18:15"]
    frequency: str = "every_day"  # "every_day", "weekdays", "every_x_days"
    every_x_days: int = 2
    interval_minutes: int = 60
    post_style: str = "smart_mix"  # "smart_mix", "always_chart", "text_only"
    attach_chart: bool = True
    auto_boost: bool = True
    persona: str = "rotate"
    stock_symbol: str = "auto_rotate"

@app.post("/api/scheduler/save")
async def save_scheduler_endpoint(payload: SchedulerSavePayload):
    cfg = get_config()
    sched = {
        "enabled": payload.enabled,
        "mode": payload.mode,
        "times": [t.strip() for t in payload.times if t.strip()],
        "frequency": payload.frequency,
        "every_x_days": max(1, payload.every_x_days),
        "interval_minutes": max(10, payload.interval_minutes),
        "post_style": payload.post_style,
        "attach_chart": payload.attach_chart,
        "auto_boost": payload.auto_boost,
        "persona": payload.persona,
        "stock_symbol": payload.stock_symbol,
        "last_run_epoch": cfg.get("scheduler", {}).get("last_run_epoch", 0),
        "last_run_str": cfg.get("scheduler", {}).get("last_run_str", "")
    }
    cfg["scheduler"] = sched
    cfg["autopilot"] = {
        "enabled": payload.enabled,
        "interval_minutes": payload.interval_minutes
    }
    save_config(cfg)

    if payload.enabled:
        start_scheduler_worker()
        log_event(f"⏰ Akıllı Zamanlayıcı AÇILDI ({payload.mode} modu, {payload.frequency}, tarz: {payload.post_style})", "success")
    else:
        stop_scheduler_worker()
        log_event("⏰ Akıllı Zamanlayıcı KAPATILDI", "warning")

    return {"success": True, "scheduler": sched, "scheduler_running": scheduler_running}

@app.post("/api/scheduler/trigger_now")
async def trigger_scheduler_now(background_tasks: BackgroundTasks):
    ensure_sessions_restored()
    log_event("⚡ Manuel tetikleme alındı: Otomatik BIST analizi ve kasma başlatılıyor...", "info")
    background_tasks.add_task(execute_scheduled_task, "Manuel Tetikleme")
    return {"success": True, "message": "Zamanlanmış analiz görevi hemen başlatıldı!"}

# ----------------- TELEGRAM BRIDGE ENDPOINTS -----------------

@app.get("/api/telegram")
async def get_telegram_status():
    tb = get_telegram_bridge()
    tg_cfg = tb.get_telegram_config()
    pending_count = len(tb.current_batch.items) if (tb.current_batch and tb.current_batch.items) else 0
    return {
        "config": tg_cfg,
        "running": tb.running,
        "pending_messages": pending_count,
        "batch_window_minutes": int(tg_cfg.get("batch_window_seconds", 300)) // 60
    }

class TelegramSavePayload(BaseModel):
    enabled: bool
    bot_token: str
    channel_id: str
    batch_window_minutes: int = 5
    auto_boost: bool = True
    account: str = "Borsagenci"

@app.post("/api/telegram/save")
async def save_telegram_endpoint(payload: TelegramSavePayload):
    tb = get_telegram_bridge()
    tg_cfg = {
        "enabled": payload.enabled,
        "bot_token": payload.bot_token.strip(),
        "channel_id": payload.channel_id.strip(),
        "batch_window_seconds": max(60, payload.batch_window_minutes * 60),
        "auto_boost": payload.auto_boost,
        "account": payload.account.strip().lstrip("@"),
        "last_update_id": tb.get_telegram_config().get("last_update_id", 0)
    }
    tb.save_telegram_config(tg_cfg)

    if payload.enabled:
        tb.start()
        log_event(f"📡 Telegram Köprüsü AÇILDI ({payload.batch_window_minutes} dk gruplama penceresi)", "success")
    else:
        tb.stop()
        log_event("📡 Telegram Köprüsü DURDURULDU", "warning")

    return {"success": True, "config": tg_cfg, "running": tb.running}

@app.post("/api/telegram/flush_now")
async def flush_telegram_now(background_tasks: BackgroundTasks):
    tb = get_telegram_bridge()
    background_tasks.add_task(tb.force_flush_now)
    return {"success": True, "message": "Bekleyen Telegram mesaj havuzunu hemen tweetleme görevi başlatıldı!"}

@app.post("/api/telegram/test_check")
async def test_telegram_connection():
    tb = get_telegram_bridge()
    tg_cfg = tb.get_telegram_config()
    token = tg_cfg.get("bot_token", "").strip()
    if not token:
        return JSONResponse({"success": False, "error": "Bot token girilmemiş."}, status_code=400)
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10)
        if r.status_code == 200:
            bot_info = r.json().get("result", {})
            return {"success": True, "bot": bot_info, "message": f"Bağlantı başarılı: @{bot_info.get('username')}"}
        else:
            return JSONResponse({"success": False, "error": f"Telegram API Hatası: {r.text}"}, status_code=400)
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)

class AddAccountPayload(BaseModel):
    username: str
    role: str = "helper"
    auth_token: str
    ct0: Optional[str] = None

@app.post("/api/accounts/add")
async def add_account(payload: AddAccountPayload):
    uname = payload.username.strip().lstrip("@")
    if not uname or not payload.auth_token:
        return JSONResponse({"success": False, "error": "Kullanıcı adı ve auth_token zorunludur"}, status_code=400)

    # Save session cookie
    browser_mgr.create_session_from_cookies(uname, payload.auth_token, payload.ct0)
    
    cfg = get_config()
    accs = cfg.get("accounts", [])
    # Update or append
    existing = next((a for a in accs if a.get("username") == uname), None)
    if existing:
        existing["role"] = payload.role
        existing["auth_token"] = payload.auth_token
        existing["ct0"] = payload.ct0 or ""
    else:
        accs.append({
            "username": uname,
            "role": payload.role,
            "auth_token": payload.auth_token,
            "ct0": payload.ct0 or ""
        })
    cfg["accounts"] = accs
    save_config(cfg)
    log_event(f"@{uname} hesabı oturum çerezleriyle sisteme eklendi.", "success")
    return {"success": True, "message": f"@{uname} başarıyla bağlandı"}

class QuickConnectPayload(BaseModel):
    username: Optional[str] = ""
    auth_token: str
    ct0: Optional[str] = ""
    role: str = "helper"

@app.post("/api/accounts/quick_connect")
async def quick_connect(payload: QuickConnectPayload):
    """
    Called by 1-Click Browser Bookmarklet or external extension.
    Instantly registers session without opening devtools or typing keys.
    """
    token = payload.auth_token.strip()
    if not token:
        return JSONResponse({"success": False, "error": "auth_token bulunamadı"}, status_code=400)

    uname = payload.username.strip().lstrip("@") if payload.username else ""
    if not uname:
        uname = f"x_user_{int(time.time()) % 100000}"

    browser_mgr.create_session_from_cookies(uname, token, payload.ct0)

    cfg = get_config()
    accs = cfg.get("accounts", [])
    existing = next((a for a in accs if a.get("username") == uname), None)
    if existing:
        existing["role"] = payload.role
        existing["auth_token"] = token
        existing["ct0"] = payload.ct0 or ""
    else:
        accs.append({
            "username": uname,
            "role": payload.role,
            "auth_token": token,
            "ct0": payload.ct0 or ""
        })
    cfg["accounts"] = accs
    save_config(cfg)
    log_event(f"⚡ 1-Tıkla Bağlantı: @{uname} hesabı anında sisteme kaydedildi!", "success")
    return {"success": True, "message": f"@{uname} hesabı tek tıkla başarıyla bağlandı!", "username": uname}

class InteractiveLoginPayload(BaseModel):
    username: Optional[str] = ""

@app.post("/api/accounts/interactive_login")
async def interactive_login_endpoint(payload: InteractiveLoginPayload):
    """
    Launches a visible browser window for the user to log in manually.
    Automatically detects success, extracts cookies and saves the session.
    """
    uname = payload.username.strip().lstrip("@") if payload.username else ""
    log_event(f"🖥️ Canlı giriş tarayıcısı açılıyor ({uname or 'Otomatik Algılama'})...", "info")

    result = await asyncio.to_thread(browser_mgr.interactive_login, uname)

    if result.get("success"):
        detected_user = result.get("username")
        auth_token = result.get("auth_token", "")
        ct0 = result.get("ct0", "")

        cfg = get_config()
        accs = cfg.get("accounts", [])
        existing = next((a for a in accs if a.get("username") == detected_user), None)
        if existing:
            existing["auth_token"] = auth_token
            existing["ct0"] = ct0
        else:
            accs.append({
                "username": detected_user,
                "role": "helper",
                "auth_token": auth_token,
                "ct0": ct0
            })
        cfg["accounts"] = accs
        save_config(cfg)
        log_event(f"✅ @{detected_user} canlı tarayıcıdan başarıyla bağlandı ve kaydedildi!", "success")
        return {"success": True, "username": detected_user, "message": f"@{detected_user} başarıyla bağlandı!"}
    else:
        log_event(f"❌ Canlı giriş başarısız: {result.get('error')}", "error")
        return JSONResponse({"success": False, "error": result.get("error", "Giriş başarısız")}, status_code=400)

class AutoLoginPayload(BaseModel):
    username_or_email: str
    password: str
    verify_credential: Optional[str] = None
    role: str = "helper"

@app.post("/api/accounts/auto_login")
async def auto_login_endpoint(payload: AutoLoginPayload):
    """
    Automated credential login (Username/Email + Password + verification challenge).
    """
    user_cred = payload.username_or_email.strip()
    if not user_cred or not payload.password:
        return JSONResponse({"success": False, "error": "Kullanıcı adı ve şifre zorunludur"}, status_code=400)

    log_event(f"🤖 @{user_cred} için otomatik giriş başlatılıyor...", "info")
    result = await asyncio.to_thread(
        browser_mgr.automated_login,
        user_cred,
        payload.password,
        payload.verify_credential,
        False  # Show browser window so user can watch if needed
    )

    if result.get("success"):
        uname = result.get("username")
        auth_token = result.get("auth_token", "")
        ct0 = result.get("ct0", "")

        cfg = get_config()
        accs = cfg.get("accounts", [])
        existing = next((a for a in accs if a.get("username") == uname), None)
        if existing:
            existing["role"] = payload.role
            existing["auth_token"] = auth_token
            existing["ct0"] = ct0
        else:
            accs.append({
                "username": uname,
                "role": payload.role,
                "auth_token": auth_token,
                "ct0": ct0
            })
        cfg["accounts"] = accs
        save_config(cfg)
        log_event(f"✅ @{uname} otomatik şifreli giriş ile bağlandı!", "success")
        return {"success": True, "username": uname, "message": f"@{uname} başarıyla bağlandı!"}
    else:
        log_event(f"❌ Otomatik giriş başarısız: {result.get('error')}", "error")
        return JSONResponse({"success": False, "error": result.get("error")}, status_code=400)

class DeleteAccountPayload(BaseModel):
    username: str

@app.post("/api/accounts/delete")
async def delete_account(payload: DeleteAccountPayload):
    uname = payload.username.strip().lstrip("@")
    cfg = get_config()
    cfg["accounts"] = [a for a in cfg.get("accounts", []) if a.get("username") != uname]
    save_config(cfg)
    session_file = browser_mgr.get_session_file(uname)
    if session_file.exists():
        try:
            session_file.unlink()
        except Exception:
            pass
    log_event(f"@{uname} hesabı silindi.", "info")
    return {"success": True}

class BulkImportPayload(BaseModel):
    raw_data: str  # Format: JSON array (Cookie-Editor), or username:auth_token, or username:password:email
    role: str = "helper"

@app.post("/api/accounts/bulk_import")
async def bulk_import_accounts(payload: BulkImportPayload):
    raw = payload.raw_data.strip()
    if not raw:
        return JSONResponse({"success": False, "error": "İçe aktarılacak veri bulunamadı"}, status_code=400)

    cfg = get_config()
    accs = cfg.get("accounts", [])
    imported_count = 0

    # 1. Check if input is a JSON array exported from Cookie-Editor / EditThisCookie
    if raw.startswith("[") and raw.endswith("]"):
        try:
            cookie_list = json.loads(raw)
            if isinstance(cookie_list, list):
                auth_token = next((c.get("value") for c in cookie_list if c.get("name") == "auth_token"), None)
                ct0 = next((c.get("value") for c in cookie_list if c.get("name") == "ct0"), "")
                twid = next((c.get("value") for c in cookie_list if c.get("name") == "twid"), "")
                
                if auth_token:
                    # Generate or deduce username
                    uname = f"cookie_acc_{int(time.time()) % 100000}"
                    browser_mgr.create_session_from_cookies(uname, auth_token, ct0)
                    accs.append({
                        "username": uname,
                        "role": payload.role,
                        "auth_token": auth_token,
                        "ct0": ct0
                    })
                    imported_count = 1
                    cfg["accounts"] = accs
                    save_config(cfg)
                    log_event(f"🍪 Cookie-Editor JSON formatından @{uname} başarıyla aktarıldı!", "success")
                    return {"success": True, "imported_count": 1, "total_accounts": len(accs)}
        except Exception as e:
            pass

    # 2. Line by line parsing (username:auth_token[:ct0] or plain auth_token)
    lines = raw.splitlines()
    for line in lines:
        clean_line = line.strip()
        if not clean_line or clean_line.startswith("#"):
            continue

        parts = []
        if ":" in clean_line:
            parts = clean_line.split(":")
        elif "," in clean_line:
            parts = clean_line.split(",")
        elif "\t" in clean_line:
            parts = clean_line.split("\t")
        elif len(clean_line) >= 30 and " " not in clean_line:
            # Single plain auth_token pasted directly
            parts = [f"acc_{int(time.time()) % 10000}_{imported_count}", clean_line]

        if len(parts) >= 2:
            uname = parts[0].strip().lstrip("@")
            token_or_pass = parts[1].strip()
            ct0_or_email = parts[2].strip() if len(parts) >= 3 else ""

            # If token_or_pass looks like a 40-char hex auth_token
            if len(token_or_pass) >= 25:
                auth_token = token_or_pass
                ct0 = ct0_or_email
                browser_mgr.create_session_from_cookies(uname, auth_token, ct0)
                
                existing = next((a for a in accs if a.get("username") == uname), None)
                if existing:
                    existing["auth_token"] = auth_token
                    existing["ct0"] = ct0
                else:
                    accs.append({
                        "username": uname,
                        "role": payload.role,
                        "auth_token": auth_token,
                        "ct0": ct0
                    })
                imported_count += 1

    cfg["accounts"] = accs
    save_config(cfg)
    log_event(f"Toplu içe aktarma tamamlandı: {imported_count} yeni hesap sisteme bağlandı!", "success")
    return {"success": True, "imported_count": imported_count, "total_accounts": len(accs)}

@app.get("/api/accounts/render_backup_code")
async def get_render_backup_code():
    """
    Returns the exact environment variable payload for Render.
    Ensures accounts NEVER drop or disappear upon redeploy or sleep.
    """
    cfg = get_config()
    accs = cfg.get("accounts", [])
    clean_accs = []
    for a in accs:
        clean_accs.append({
            "username": a.get("username"),
            "role": a.get("role", "helper"),
            "auth_token": a.get("auth_token", ""),
            "ct0": a.get("ct0", "")
        })
    raw_json = json.dumps(clean_accs, separators=(',', ':'))
    import base64
    b64_val = base64.b64encode(raw_json.encode('utf-8')).decode('utf-8')
    has_env = bool(os.getenv("X_ACCOUNTS_DATA"))
    disk_candidates = [os.getenv("RENDER_DISK_PATH", "")]
    if os.name != "nt":
        disk_candidates = ["/var/data", "/data"] + disk_candidates
    has_disk = any(p and os.path.exists(p) and os.path.isdir(p) for p in disk_candidates)
    return {
        "success": True,
        "env_key": "X_ACCOUNTS_DATA",
        "env_value": raw_json,
        "env_value_base64": b64_val,
        "accounts_count": len(clean_accs),
        "has_env_configured": has_env,
        "persistent_disk_detected": has_disk
    }

class VerifySessionPayload(BaseModel):
    username: str

@app.post("/api/accounts/verify_session")
async def verify_account_session(payload: VerifySessionPayload):
    """
    Actively checks if account session is valid on X, refreshes ct0 token, and repairs session.
    """
    uname = payload.username.strip().lstrip("@")
    cfg = get_config()
    acc = next((a for a in cfg.get("accounts", []) if a.get("username").lower() == uname.lower()), None)
    if not acc:
        return JSONResponse({"success": False, "error": f"@{uname} sistemde kayıtlı değil."}, status_code=404)
    
    # Ensure session state exists on disk
    if not browser_mgr.has_session(uname) and acc.get("auth_token"):
        browser_mgr.create_session_from_cookies(uname, acc.get("auth_token"), acc.get("ct0"))
        
    res = await asyncio.to_thread(browser_mgr.verify_and_refresh_session, uname)
    if res.get("valid"):
        new_ct0 = res.get("ct0")
        if new_ct0 and new_ct0 != acc.get("ct0"):
            acc["ct0"] = new_ct0
            save_config(cfg)
        log_event(f"✅ @{uname} oturumu canlı ve aktif! (ct0 tazelendi)", "success")
        return {"success": True, "valid": True, "message": f"@{uname} oturumu canlı ve doğrulandı!"}
    else:
        log_event(f"⚠️ @{uname} oturumu geçersiz görünüyor: {res.get('error')}", "warning")
        return {"success": False, "valid": False, "error": res.get("error", "Doğrulanamadı")}

# Watchlist Endpoints
@app.get("/api/watchlist")
async def get_watchlist():
    cfg = get_config()
    return {"watchlist": cfg.get("watchlist", [])}

class WatchlistAddPayload(BaseModel):
    username: str

@app.post("/api/watchlist/add")
async def add_watchlist(payload: WatchlistAddPayload):
    uname = payload.username.strip().lstrip("@")
    if not uname:
        return JSONResponse({"success": False, "error": "Kullanıcı adı boş olamaz"}, status_code=400)
    cfg = get_config()
    watchlist = cfg.get("watchlist", [])
    if uname not in watchlist:
        watchlist.append(uname)
        cfg["watchlist"] = watchlist
        save_config(cfg)
        log_event(f"@{uname} sabit izleme listesine (Watchlist) eklendi.", "success")
    return {"success": True, "watchlist": watchlist}

@app.post("/api/watchlist/delete")
async def delete_watchlist(payload: WatchlistAddPayload):
    uname = payload.username.strip().lstrip("@")
    cfg = get_config()
    watchlist = [w for w in cfg.get("watchlist", []) if w != uname]
    cfg["watchlist"] = watchlist
    save_config(cfg)
    log_event(f"@{uname} izleme listesinden çıkarıldı.", "info")
    return {"success": True, "watchlist": watchlist}

@app.post("/api/watchlist/check_now")
async def check_watchlist_now(background_tasks: BackgroundTasks):
    cfg = get_config()
    watchlist = cfg.get("watchlist", [])
    accounts = cfg.get("accounts", [])
    helpers = [a.get("username") for a in accounts if browser_mgr.has_session(a.get("username"))]

    if not watchlist:
        return JSONResponse({"success": False, "error": "İzleme listesinde hesap yok."}, status_code=400)
    if not helpers:
        return JSONResponse({"success": False, "error": "Kasma işlemi yapacak aktif oturumlu hesap yok."}, status_code=400)

    def run_check():
        monitor = get_watchlist_monitor()
        for target in watchlist:
            log_event(f"Anlık hedef kontrolü: @{target}...", "info")
            monitor.check_and_engage_target(target, helpers, headless=True)

    background_tasks.add_task(run_check)
    return {"success": True, "message": f"{len(watchlist)} hedef hesap için anlık kontrol başlatıldı"}

# Comment Studio Settings Endpoints
@app.get("/api/settings/comments")
async def get_comment_settings():
    cfg = get_config()
    return cfg.get("comment_settings", {
        "mode": "hybrid",
        "custom_prompt": "",
        "custom_pool": [
            "Güzel analiz, hacim tarafı da bu hareketi teyit ediyor. Emeğinize sağlık.",
            "Destek seviyesi oldukça sağlam çalışmış görünüyor. Takipteyiz.",
            "BIST100 genel yönü belirlese de hisse bazlı ayrışmalar devam edecektir.",
            "Katılıyorum, özellikle kurumsal alımlar bu seviyeyi destekliyor.",
            "Kısa vadeli düzeltmeler ana trendi bozmadığı sürece fırsat sunabilir."
        ]
    })

class CommentSettingsPayload(BaseModel):
    mode: str = "hybrid"  # 'ai', 'custom_pool', 'hybrid'
    custom_prompt: Optional[str] = None
    custom_pool: List[str] = []

@app.post("/api/settings/comments")
async def save_comment_settings(payload: CommentSettingsPayload):
    cfg = get_config()
    cfg["comment_settings"] = {
        "mode": payload.mode,
        "custom_prompt": payload.custom_prompt or "",
        "custom_pool": [c.strip() for c in payload.custom_pool if c.strip()]
    }
    save_config(cfg)
    log_event("Yorum Stüdyosu ayarları kaydedildi.", "success")
    return {"success": True, "comment_settings": cfg["comment_settings"]}

@app.get("/api/market")
async def get_market():
    return market_data.get_market_overview()

@app.get("/api/news")
async def get_news():
    return news_service.fetch_latest_news(limit=15)

class GenerateNewsTweetPayload(BaseModel):
    title: str
    source: str

@app.post("/api/news/generate")
async def generate_news_tweet(payload: GenerateNewsTweetPayload):
    ai_gen = get_ai_generator()
    tweet_text = ai_gen.generate_news_tweet({"title": payload.title, "source": payload.source})
    return {"success": True, "tweet": tweet_text}

@app.get("/api/chart/{symbol}")
async def get_chart_analysis(symbol: str):
    analysis = chart_service.analyze_symbol(symbol)
    chart_url = chart_service.generate_chart_image(symbol)
    analysis["chart_url"] = chart_url
    return analysis

class GenerateChartTweetPayload(BaseModel):
    symbol: str
    persona: str = "kurumsal_analist"

@app.post("/api/chart/generate")
async def generate_chart_tweet(payload: GenerateChartTweetPayload):
    analysis = chart_service.analyze_symbol(payload.symbol)
    ai_gen = get_ai_generator()
    tweet_text = ai_gen.generate_chart_tweet(analysis, persona_key=payload.persona)
    return {"success": True, "tweet": tweet_text, "analysis": analysis}

class PostTweetPayload(BaseModel):
    account: str
    text: str
    auto_boost: bool = True
    attach_chart: bool = False
    chart_symbol: Optional[str] = "THYAO"

@app.post("/api/tweet/post")
async def post_tweet_endpoint(payload: PostTweetPayload, background_tasks: BackgroundTasks):
    uname = payload.account.strip().lstrip("@")
    # Ensure session exists - restore from token if missing
    if not browser_mgr.has_session(uname):
        cfg = get_config()
        acc = next((a for a in cfg.get("accounts", []) if a.get("username", "").lower() == uname.lower()), None)
        if acc and acc.get("auth_token"):
            browser_mgr.create_session_from_cookies(uname, acc["auth_token"], acc.get("ct0", ""))
            log_event(f"@{uname} oturumu tweet öncesi yeniden oluşturuldu.", "info")
        else:
            return JSONResponse({"success": False, "error": f"@{uname} için aktif oturum yok."}, status_code=400)

    # Prepare chart image if requested
    media_file_path = None
    if payload.attach_chart and payload.chart_symbol:
        chart_url = chart_service.generate_chart_image(payload.chart_symbol)
        if chart_url:
            filename = os.path.basename(chart_url.split("?")[0])
            media_file_path = str(STATIC_DIR / "charts" / filename)

    log_event(f"@{uname} üzerinden tweet gönderimi başlatılıyor{' (Grafikli)' if media_file_path else ''}...", "info")

    def run_post_and_boost():
        try:
            ai_gen = get_ai_generator()
            with browser_mgr.open_standalone_page(uname, headless=True, save_on_exit=True) as page:
                actions = TwitterActions(page)
                res = actions.post_tweet(payload.text, media_path=media_file_path)
                if res.get("success"):
                    ai_gen.record_post("manual", payload.chart_symbol or "MANUAL", payload.text)
                    log_event(f"✅ Tweet başarıyla paylaşıldı: {payload.text[:60]}...", "success")
                    tweet_url = res.get("tweet_url")
                    if payload.auto_boost and tweet_url:
                        cfg = get_config()
                        helpers = [a.get("username") for a in cfg.get("accounts", []) if a.get("username", "").lower() != uname.lower() and browser_mgr.has_session(a.get("username"))]
                        if helpers:
                            EngagementPodManager(browser_mgr, ai_gen).boost_tweet(tweet_url, helpers, headless=True, parent_tweet_text=payload.text)
                            log_event(f"🚀 Tweet {len(helpers)} hesapla kasıldı!", "success")
                else:
                    log_event(f"❌ Tweet gönderilemedi: {res.get('error', 'Bilinmeyen hata')}", "error")
        except Exception as ex:
            log_event(f"❌ Tweet posting HATA: {ex}", "error")

    background_tasks.add_task(run_post_and_boost)
    return {"success": True, "message": "Tweet gönderim ve kasma işlemi arka planda başlatıldı"}

class PersonaSettingsPayload(BaseModel):
    preset: str = "analyst"  # 'analyst', 'trader', 'guru', 'custom'
    custom_prompt: Optional[str] = None

@app.post("/api/settings/persona")
async def save_persona_settings(payload: PersonaSettingsPayload):
    cfg = get_config()
    cfg["persona_settings"] = {
        "preset": payload.preset,
        "custom_prompt": payload.custom_prompt or ""
    }
    save_config(cfg)
    log_event(f"Yapay Zeka karakteri güncellendi: {payload.preset}", "success")
    return {"success": True, "persona_settings": cfg["persona_settings"]}

class BoostTweetPayload(BaseModel):
    tweet_url: str
    exclude_account: Optional[str] = None

@app.post("/api/pod/boost")
async def boost_tweet_endpoint(payload: BoostTweetPayload, background_tasks: BackgroundTasks):
    url = payload.tweet_url.strip()
    if not url or ("x.com" not in url and "twitter.com" not in url):
        return JSONResponse({"success": False, "error": "Geçerli bir X/Twitter URL'si giriniz."}, status_code=400)

    cfg = get_config()
    exclude = (payload.exclude_account or "").strip().lstrip("@").lower()
    helpers = [a.get("username") for a in cfg.get("accounts", []) if a.get("username").lower() != exclude and browser_mgr.has_session(a.get("username"))]

    if not helpers:
        return JSONResponse({"success": False, "error": "Etkileşim yapacak oturumu açık hesap bulunamadı"}, status_code=400)

    log_event(f"{url} için {len(helpers)} hesapla etkileşim havuzu başlatılıyor...", "info")

    def run_boost():
        ai_gen = get_ai_generator()
        pod_mgr = EngagementPodManager(browser_mgr, ai_gen)
        cmt_cfg = cfg.get("comment_settings", {})
        custom_pool = cmt_cfg.get("custom_pool")
        custom_prompt = cmt_cfg.get("custom_prompt")
        pod_mgr.boost_tweet(
            url, 
            helpers, 
            do_like=True, 
            do_retweet=True, 
            do_comment=True, 
            custom_comments=custom_pool,
            custom_prompt=custom_prompt,
            headless=True
        )
        log_event(f"{url} için etkileşim havuzu görevi başarıyla tamamlandı!", "success")

    background_tasks.add_task(run_boost)
    return {"success": True, "message": f"{len(helpers)} hesapla etkileşim başlatıldı"}

@app.post("/api/pod/mutual_ring")
async def mutual_ring_boost(background_tasks: BackgroundTasks):
    cfg = get_config()
    accounts = [a.get("username") for a in cfg.get("accounts", []) if browser_mgr.has_session(a.get("username"))]
    if len(accounts) < 2:
        return JSONResponse({"success": False, "error": "Karşılıklı kasma için en az 2 aktif oturumlu hesap gereklidir"}, status_code=400)

    log_event(f"Karşılıklı Hesap Kasma Çemberi ({len(accounts)} hesap) başlatılıyor...", "info")

    def run_ring():
        ai_gen = get_ai_generator()
        pod_mgr = EngagementPodManager(browser_mgr, ai_gen)
        cmt_cfg = cfg.get("comment_settings", {})
        custom_pool = cmt_cfg.get("custom_pool")
        custom_prompt = cmt_cfg.get("custom_prompt")

        for acc in accounts:
            latest_url = None
            try:
                with browser_mgr.open_standalone_page(acc, headless=True, save_on_exit=False) as page:
                    latest_url = TwitterActions(page).get_latest_tweet_url_of_user(acc)
            except Exception:
                pass

            if latest_url:
                helpers = [h for h in accounts if h.lower() != acc.lower()]
                log_event(f"@{acc} son tweeti diğer {len(helpers)} hesapla kasılıyor: {latest_url}", "info")
                pod_mgr.boost_tweet(
                    latest_url, 
                    helpers, 
                    do_like=True, 
                    do_retweet=True, 
                    do_comment=True, 
                    custom_comments=custom_pool,
                    custom_prompt=custom_prompt,
                    headless=True
                )
                time.sleep(random.uniform(20, 45))

        log_event("Karşılıklı hesap kasma çemberi başarıyla tamamlandı!", "success")

    background_tasks.add_task(run_ring)
    return {"success": True, "message": f"{len(accounts)} hesap için karşılıklı kasma çemberi başlatıldı"}

class AutopilotTogglePayload(BaseModel):
    enabled: bool
    interval_minutes: int = 60

@app.post("/api/autopilot/toggle")
async def toggle_autopilot(payload: AutopilotTogglePayload):
    cfg = get_config()
    cfg["autopilot"] = {
        "enabled": payload.enabled,
        "interval_minutes": payload.interval_minutes
    }
    sched = cfg.get("scheduler", dict(DEFAULT_SCHEDULER))
    sched["enabled"] = payload.enabled
    sched["interval_minutes"] = max(10, payload.interval_minutes)
    cfg["scheduler"] = sched
    save_config(cfg)

    if payload.enabled:
        start_scheduler_worker()
        log_event(f"Otomatik Pilot AÇILDI ({payload.interval_minutes} dakikada bir kontrol)", "success")
    else:
        stop_scheduler_worker()
        log_event("Otomatik Pilot KAPATILDI", "warning")

    return {"success": True, "autopilot": cfg["autopilot"]}

@app.get("/api/logs")
async def get_logs():
    return {"logs": activity_logs}

# ----------------- ORGANIC GROWTH & 1000 FOLLOWER ENGINE -----------------

DEFAULT_BRAND_PROFILE = {
    "display_name": "BorsaGenç | Piyasa & Gündem",
    "bio": "Piyasa gürültüsünü temizliyoruz • BİST 100 • Altın • Makro & Yatırımcı Psikolojisi | Veriye dayalı notlar (Bilgi amaçlıdır).",
    "location": "İstanbul, Türkiye",
    "website": "https://borsagenci.onrender.com/dashboard",
}

def _apply_brand_profile_sync(
    account: str = "Borsagenci",
    display_name: Optional[str] = None,
    bio: Optional[str] = None,
    location: Optional[str] = None,
    website: Optional[str] = None,
) -> Dict[str, Any]:
    avatar_p = STATIC_DIR / "brand" / "avatar.png"
    banner_p = STATIC_DIR / "brand" / "banner_x.png"
    with browser_mgr.open_standalone_page(account, headless=True, save_on_exit=True, block_media=True) as page:
        res = TwitterActions(page).update_profile(
            account_name=account,
            display_name=display_name or DEFAULT_BRAND_PROFILE["display_name"],
            bio=bio or DEFAULT_BRAND_PROFILE["bio"],
            location=location or DEFAULT_BRAND_PROFILE["location"],
            website=website or DEFAULT_BRAND_PROFILE["website"],
            avatar_path=str(avatar_p) if avatar_p.exists() else None,
            banner_path=str(banner_p) if banner_p.exists() else None,
        )
    if res.get("success") and res.get("bio_done"):
        cfg = get_config()
        cfg["brand_profile_v4_applied"] = True
        save_config(cfg)
    return res

growth_engine = None

def get_growth_engine() -> OrganicGrowthEngine:
    global growth_engine
    if not growth_engine:
        growth_engine = OrganicGrowthEngine(browser_mgr, get_ai_generator())
    return growth_engine

growth_worker_running = False
growth_worker_thread = None

def growth_background_worker():
    global growth_worker_running
    log_event("🚀 1000 Organik Takipçi Kasma Motoru (7/24) devrede!", "success")
    # Brief boot pause so HTTP server binds port & stabilizes RAM before Chromium launches
    for _ in range(30):
        if not growth_worker_running:
            return
        time.sleep(1)

    # Mark attempt before opening Chromium so startup never reboot-loops if Render kills heavy modals
    try:
        cfg_init = get_config()
        if not cfg_init.get("brand_profile_v4_attempted"):
            cfg_init["brand_profile_v4_attempted"] = True
            save_config(cfg_init)
            analyst_init = next((a.get("username") for a in cfg_init.get("accounts", []) if a.get("role") == "analyst"), "Borsagenci")
            log_event(f"🎨 @{analyst_init} profil bilgileri düşük bellek modunda kontrol ediliyor...", "info")
            prof_res = _apply_brand_profile_sync(analyst_init)
            if prof_res.get("success"):
                log_event(
                    f"✅ @{analyst_init} profil güncellendi "
                    f"(avatar={prof_res.get('avatar_done')}, kapak={prof_res.get('banner_done')}, bio={prof_res.get('bio_done')})!",
                    "success",
                )
            else:
                log_event(f"⚠️ @{analyst_init} profil güncellemesi denendi: {prof_res.get('error', 'Bilinmeyen')}", "warning")
    except Exception as p_ex:
        log_event(f"⚠️ Otomatik profil kurulum hatası: {p_ex}", "warning")

    while growth_worker_running:
        try:
            cfg = get_config()
            accounts = cfg.get("accounts", [])
            analyst = next((a.get("username") for a in accounts if a.get("role") == "analyst"), "Borsagenci")

            ge = get_growth_engine()
            res = ge.run_full_organic_growth_cycle(analyst)
            err = res.get("follow_error") or res.get("like_error")
            lvl = "warning" if err else "success"
            err_txt = f" | Uyarı: {err}" if err else ""
            log_event(
                f"📈 Organik Büyüme #{res.get('cycles_run', 0)}: @{res.get('target')} takipçilerinden "
                f"{res.get('follows_sent', 0)} takip, {res.get('keyword')} aramasında {res.get('likes_sent', 0)} beğeni, "
                f"{res.get('replies_sent', 0)} yorum (Takipçi: {res.get('current_followers', 0)}){err_txt}",
                lvl,
            )

            # Sleep 90 min on 403 block, otherwise 22-32 min for active organic growth within Render limits
            if err and "403" in str(err):
                sleep_sec = 5400
            else:
                sleep_sec = random.randint(1320, 1920)
            for _ in range(sleep_sec):
                if not growth_worker_running:
                    break
                time.sleep(1)
        except Exception as ex:
            log_event(f"❌ Büyüme Motoru döngü hatası: {ex}", "error")
            time.sleep(180)

class ProfileUpdatePayload(BaseModel):
    account: str = "Borsagenci"
    display_name: Optional[str] = None
    bio: Optional[str] = None
    location: Optional[str] = None
    website: Optional[str] = None

@app.post("/api/profile/update")
async def update_profile_endpoint(payload: Optional[ProfileUpdatePayload] = None):
    payload = payload or ProfileUpdatePayload()
    uname = (payload.account or "Borsagenci").strip().lstrip("@")
    res = await asyncio.to_thread(
        _apply_brand_profile_sync,
        uname, payload.display_name, payload.bio, payload.location, payload.website
    )
    if res.get("success"):
        log_event(f"✅ @{uname} profil fotoğrafı, kapak ve biyografi güncellendi!", "success")
    else:
        log_event(f"❌ @{uname} profil güncellenemedi: {res.get('error')}", "error")
    return res

@app.get("/api/growth/status")
async def get_growth_status():
    ge = get_growth_engine()
    s = ge.state
    return {
        "is_running": growth_worker_running,
        "auto_enabled": s.get("auto_growth_enabled", False),
        "total_followed": s.get("total_followed", 0),
        "total_liked": s.get("total_liked", 0),
        "cycles_run": s.get("cycles_run", 0),
        "current_followers": s.get("current_followers", 0),
        "last_activity": s.get("last_activity", "Henüz aktivite yok."),
        "targets": s.get("targets", []),
        "state": s
    }

class GrowthTriggerPayload(BaseModel):
    account: Optional[str] = "Borsagenci"
    target: Optional[str] = None

@app.post("/api/growth/trigger_now")
async def trigger_growth_now(background_tasks: BackgroundTasks, payload: Optional[GrowthTriggerPayload] = None):
    payload = payload or GrowthTriggerPayload()
    account = (payload.account or "Borsagenci").strip().lstrip("@")
    target = payload.target.strip().lstrip("@") if payload.target else None
    
    def run_sprint():
        try:
            ge = get_growth_engine()
            if target:
                res = ge.follow_target_followers(account, target, max_follows=12)
                log_event(f"🎯 @{target} takipçilerinden {res.get('count', 0)} kişi takip edildi! Hata: {res.get('error','')}", "success" if res.get("success") else "error")
            else:
                res = ge.run_full_organic_growth_cycle(account)
                err_info = f" | Hata: {res.get('follow_error') or res.get('like_error','')}" if (res.get('follow_error') or res.get('like_error')) else ""
                log_event(f"🚀 Büyüme döngüsü #{res.get('cycles_run',0)} tamamlandı: {res.get('follows_sent',0)} takip, {res.get('likes_sent',0)} beğeni.{err_info}", "success")
        except Exception as ex:
            log_event(f"❌ Büyüme döngüsü HATA: {ex}", "error")

    background_tasks.add_task(run_sprint)
    return {"success": True, "message": "Organik takipçi kasma döngüsü arka planda başlatıldı!"}

class GrowthTogglePayload(BaseModel):
    enabled: bool

@app.post("/api/growth/toggle_auto")
async def toggle_growth_auto(payload: GrowthTogglePayload):
    global growth_worker_running, growth_worker_thread
    ge = get_growth_engine()
    ge.state["auto_growth_enabled"] = payload.enabled
    ge._save_state()

    if payload.enabled and not growth_worker_running:
        growth_worker_running = True
        growth_worker_thread = threading.Thread(target=growth_background_worker, daemon=True)
        growth_worker_thread.start()
        log_event("🚀 7/24 Otomatik Organik Takipçi Kasma AÇILDI (Günde ~60-90 Takipçi Hedefi)", "success")
    elif not payload.enabled and growth_worker_running:
        growth_worker_running = False
        log_event("🚀 Otomatik Takipçi Kasma DURDURULDU", "warning")

    return {"success": True, "running": growth_worker_running}

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    print(f"\n[🚀] X BIST Bot Web Paneli Başlatılıyor: http://localhost:{port}\n")
    uvicorn.run("web.app:app", host="0.0.0.0", port=port, reload=False)
