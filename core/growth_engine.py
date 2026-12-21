"""
X (Twitter) Organic Growth & Follower Engine
Drives 1000+ organic Turkish finance & crypto followers to target account
via niche follower targeting, smart auto-engagement (likes + contextual replies),
and live follower tracking.

THREADING NOTE: Uses TwitterBrowserManager.open_standalone_page() so every
operation runs cleanly inside its own sync_playwright() context on any thread.
"""

import os
import json
import time
import random
import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional

from core.browser import TwitterBrowserManager, get_persistent_base_dir
from core.twitter_actions import TwitterActions, safe_print, human_delay

ROOT_DIR = Path(__file__).resolve().parent.parent


def _get_growth_state_file() -> Path:
    base = get_persistent_base_dir() / "config"
    base.mkdir(parents=True, exist_ok=True)
    return base / "growth_state.json"


GROWTH_STATE_FILE = _get_growth_state_file()

DEFAULT_FINANCE_TARGETS = [
    "e507",
    "mert_basaran",
    "TuncayTurssucu",
    "ali_persembe",
    "kriptoemre",
    "uzmancoin",
    "AhmetMergen",
    "stratejist_dr",
    "mahfiegilmez",
    "AtillaYesilada1",
    "senolsaygin",
    "borsagundemcom",
    "halukcanberk",
    "perihan_tantug",
    "barissoydan",
    "emrealkin1969",
]

NICHE_KEYWORDS = [
    "#BIST100",
    "#THYAO",
    "#ASELS",
    "#borsa",
    "#altın",
    "#BTC",
    "#XU100",
    "Borsa İstanbul",
    "hisse analizi",
]


class OrganicGrowthEngine:
    def __init__(self, browser_mgr: Optional[TwitterBrowserManager] = None, ai_gen=None):
        self.browser_mgr = browser_mgr or TwitterBrowserManager()
        self.ai_gen = ai_gen
        self.running = False
        self._load_state()

    def _load_state(self):
        if GROWTH_STATE_FILE.exists():
            try:
                with open(GROWTH_STATE_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    self.state = {**self._default_state(), **loaded}
                    return
            except Exception:
                pass
        self.state = self._default_state()

    def _default_state(self) -> dict:
        auto_default = os.getenv("AUTO_GROWTH_DEFAULT", "true").lower() in ("1", "true", "yes")
        return {
            "total_followed": 0,
            "total_liked": 0,
            "total_replied": 0,
            "cycles_run": 0,
            "current_followers": 0,
            "last_activity": "Henüz aktivite yok.",
            "followed_users": [],
            "replied_urls": [],
            "daily_history": {},
            "targets": DEFAULT_FINANCE_TARGETS,
            "auto_growth_enabled": auto_default,
        }

    def _save_state(self):
        GROWTH_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Keep lists bounded so JSON never bloats unboundedly
            if len(self.state.get("followed_users", [])) > 3000:
                self.state["followed_users"] = self.state["followed_users"][-3000:]
            if len(self.state.get("replied_urls", [])) > 1000:
                self.state["replied_urls"] = self.state["replied_urls"][-1000:]
            with open(GROWTH_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=2, ensure_ascii=False)
        except Exception as e:
            safe_print(f"[!] Growth state kayit hatasi: {e}")

    def _follow_on_page(self, page, account_name: str, target_profile: str, max_follows: int = 10) -> Dict[str, Any]:
        """Executes target-follower following using an existing lightweight Page."""
        clean_target = target_profile.lstrip("@")
        safe_print(f"[+] @{clean_target} takipcileri taranıyor (Hesap: @{account_name})...")
        followed_now: List[str] = []

        follow_sel = (
            "button[aria-label^='Follow @']:visible, "
            "button[aria-label^='Takip et @']:visible, "
            "button[data-testid*='-follow']:not([data-testid*='unfollow']):visible"
        )

        found_list = False
        for followers_url in [
            f"https://x.com/{clean_target}/followers",
            f"https://x.com/{clean_target}/verified_followers",
        ]:
            resp = page.goto(followers_url, wait_until="domcontentloaded", timeout=45000)
            if resp and resp.status >= 400:
                return {"success": False, "error": f"X HTTP {resp.status} engeli", "count": 0, "followed": []}
            human_delay(3.0, 4.5)

            if "login" in page.url or "i/flow" in page.url:
                return {"success": False, "error": "Oturum gecersiz, login sayfasina yonlendirildi", "count": 0, "followed": []}

            if page.locator(follow_sel).count() > 0:
                found_list = True
                break

        if not found_list:
            return {"success": False, "error": f"@{clean_target} takipci listesinde takip butonu bulunamadi", "count": 0, "followed": []}

        attempted_handles = set()
        for _scroll in range(6):
            count_btns = page.locator(follow_sel).count()
            for idx in range(count_btns):
                if len(followed_now) >= max_follows:
                    break
                try:
                    btn = page.locator(follow_sel).nth(idx)
                    if not btn.is_visible():
                        continue

                    aria = (btn.get_attribute("aria-label") or "").strip()
                    low_aria = aria.lower()
                    if any(skip in low_aria for skip in ("following", "takip ediliyor", "pending", "istek")):
                        continue

                    uname = aria
                    for prefix in ("Follow @", "Takip et @", "Follow ", "Takip et "):
                        if uname.startswith(prefix):
                            uname = uname[len(prefix):]
                    uname = uname.strip().lstrip("@")

                    if not uname or uname.lower() == account_name.lower() or uname in attempted_handles:
                        continue
                    if uname in self.state.get("followed_users", []):
                        continue

                    attempted_handles.add(uname)
                    btn.scroll_into_view_if_needed()
                    btn.click()
                    followed_now.append(uname)
                    self.state.setdefault("followed_users", []).append(uname)
                    self.state["total_followed"] = self.state.get("total_followed", 0) + 1
                    self._save_state()
                    safe_print(f"[OK] @{uname} takip edildi!")
                    human_delay(6, 11)
                except Exception:
                    continue

            if len(followed_now) >= max_follows:
                break
            page.mouse.wheel(0, 850)
            human_delay(2.0, 3.2)

        return {"success": True, "count": len(followed_now), "followed": followed_now}

    def follow_target_followers(self, account_name: str, target_profile: str, max_follows: int = 10) -> Dict[str, Any]:
        try:
            with self.browser_mgr.open_standalone_page(account_name, headless=True, save_on_exit=True, block_media=True) as page:
                return self._follow_on_page(page, account_name, target_profile, max_follows=max_follows)
        except Exception as e:
            safe_print(f"[!] follow_target_followers hatasi: {e}")
            return {"success": False, "error": str(e), "count": 0, "followed": []}

    def _engage_on_page(
        self,
        page,
        account_name: str,
        keyword: str = "#BIST100",
        max_likes: int = 8,
        max_replies: int = 2,
    ) -> Dict[str, Any]:
        """Searches live niche finance keywords on an existing Page, likes tweets & drops contextual replies."""
        safe_print(f"[+] '{keyword}' aramasinda aktif yatirimci tweetleri ile etkilesim kuruluyor...")
        liked_count = 0
        replied_count = 0

        like_sel = (
            "button[data-testid='like']:visible, "
            "button[aria-label$='. Like']:visible, "
            "button[aria-label$=' Like']:visible, "
            "button[aria-label='Like']:visible, "
            "button[aria-label$='Beğen']:visible, "
            "button[aria-label='Beğen']:visible"
        )

        candidates_for_reply = []
        encoded = keyword.replace("#", "%23").replace(" ", "%20")
        search_url = f"https://x.com/search?q={encoded}&f=live"
        resp = page.goto(search_url, wait_until="domcontentloaded", timeout=45000)
        if resp and resp.status >= 400:
            return {"success": False, "error": f"X HTTP {resp.status} engeli", "liked_count": 0, "replied_count": 0}
        human_delay(3.0, 4.5)

        if "login" in page.url or "i/flow" in page.url:
            return {"success": False, "error": "Oturum gecersiz", "liked_count": 0, "replied_count": 0}

        if max_replies > 0 and self.ai_gen is not None:
            try:
                articles = page.locator("article").all()
                for art in articles[:10]:
                    if len(candidates_for_reply) >= max_replies:
                        break
                    links = art.locator("a[href*='/status/']").all()
                    t_url = None
                    for lk in links:
                        href = lk.get_attribute("href") or ""
                        low_h = href.lower()
                        if "/status/" in low_h and "/photo/" not in low_h and "/analytics" not in low_h and f"/{account_name.lower()}/" not in low_h:
                            t_url = f"https://x.com{href}" if href.startswith("/") else href
                            break
                    txt = (art.inner_text() or "").strip()
                    if t_url and t_url not in self.state.get("replied_urls", []) and len(txt) > 35:
                        candidates_for_reply.append((t_url, txt[:280]))
            except Exception:
                pass

        for _scroll in range(4):
            total_visible = page.locator(like_sel).count()
            for idx in range(total_visible):
                if liked_count >= max_likes:
                    break
                try:
                    btn = page.locator(like_sel).nth(idx)
                    if not btn.is_visible():
                        continue
                    aria = (btn.get_attribute("aria-label") or "").lower()
                    if any(bad in aria for bad in ("unlike", "liked", "beğeniyi", "beğenildi")):
                        continue
                    btn.scroll_into_view_if_needed()
                    btn.click()
                    liked_count += 1
                    self.state["total_liked"] = self.state.get("total_liked", 0) + 1
                    self._save_state()
                    safe_print(f"[OK] Finans tweeti begenildi ({liked_count}/{max_likes})")
                    human_delay(3, 6)
                except Exception:
                    continue

            if liked_count >= max_likes:
                break
            page.mouse.wheel(0, 750)
            human_delay(1.8, 3.0)

        for t_url, t_text in candidates_for_reply[:max_replies]:
            try:
                reply_text = self.ai_gen.generate_reply(t_text)
                r_res = TwitterActions(page).reply_tweet(t_url, reply_text)
                if r_res.get("success"):
                    replied_count += 1
                    self.state["total_replied"] = self.state.get("total_replied", 0) + 1
                    self.state.setdefault("replied_urls", []).append(t_url)
                    self._save_state()
                    safe_print(f"[OK] Organik yorum gonderildi: {t_url}")
            except Exception:
                pass

        return {"success": True, "liked_count": liked_count, "replied_count": replied_count}

    def engage_niche_search(
        self,
        account_name: str,
        keyword: str = "#BIST100",
        max_likes: int = 8,
        max_replies: int = 2,
    ) -> Dict[str, Any]:
        try:
            with self.browser_mgr.open_standalone_page(account_name, headless=True, save_on_exit=True, block_media=True) as page:
                return self._engage_on_page(page, account_name, keyword=keyword, max_likes=max_likes, max_replies=max_replies)
        except Exception as e:
            safe_print(f"[!] engage_niche_search hatasi: {e}")
            return {"success": False, "error": str(e), "liked_count": 0, "replied_count": 0}

    def refresh_follower_count(self, account_name: str) -> Optional[int]:
        """Scrapes live follower count on profile so dashboard reflects real progress toward 1000."""
        try:
            with self.browser_mgr.open_standalone_page(account_name, headless=True, save_on_exit=False, block_media=True) as page:
                count = TwitterActions(page).get_profile_follower_count(account_name)
                if count is not None:
                    self.state["current_followers"] = count
                    self._save_state()
                    return count
        except Exception:
            pass
        return None

    def run_full_organic_growth_cycle(self, account_name: str) -> Dict[str, Any]:
        """
        Single-browser low-RAM organic growth sprint (safe for Render 512MB tier):
        1. Follow 8-14 active finance followers across up to 2 target influencers.
        2. Like 6-10 fresh #BIST100/#BTC/#ALTIN tweets & drop 1-2 contextual replies.
        3. Refresh live profile follower count & persist stats.
        """
        safe_print(f"\n=======================================================")
        safe_print(f">>> @{account_name} ICIN ORGANIK TAKIPCI KASMA BASLADI")
        safe_print(f"=======================================================\n")

        targets = list(self.state.get("targets", DEFAULT_FINANCE_TARGETS))
        random.shuffle(targets)
        chosen_target = targets[0]
        chosen_kw = random.choice(NICHE_KEYWORDS)

        follows_sent = 0
        likes_sent = 0
        replies_sent = 0
        follow_error = None
        like_error = None
        live_followers = None

        try:
            with self.browser_mgr.open_standalone_page(account_name, headless=True, save_on_exit=True, block_media=True) as page:
                desired_follows = random.randint(8, 12)
                for tgt in targets[:2]:
                    chosen_target = tgt
                    res_follow = self._follow_on_page(page, account_name, tgt, max_follows=desired_follows - follows_sent)
                    follows_sent += res_follow.get("count", 0)
                    if res_follow.get("error") and "403" in str(res_follow.get("error")):
                        follow_error = res_follow.get("error")
                        break
                    if not res_follow.get("success") and not follow_error:
                        follow_error = res_follow.get("error")
                    if follows_sent >= 6:
                        break
                safe_print(f"[STEP1] Takip sonucu: {follows_sent} kisi | Hata: {follow_error or 'Yok'}")

                if not (follow_error and "403" in str(follow_error)):
                    human_delay(6, 12)
                    res_like = self._engage_on_page(page, account_name, chosen_kw, max_likes=random.randint(6, 9), max_replies=2)
                    likes_sent = res_like.get("liked_count", 0)
                    replies_sent = res_like.get("replied_count", 0)
                    like_error = res_like.get("error")
                    safe_print(f"[STEP2] Begeni: {likes_sent}, Yorum: {replies_sent} | Hata: {like_error or 'Yok'}")

                    live_followers = TwitterActions(page).get_profile_follower_count(account_name)
                    if live_followers is not None:
                        self.state["current_followers"] = live_followers
        except Exception as exc:
            follow_error = follow_error or str(exc)

        follower_txt = f" | Takipci: {live_followers}" if live_followers is not None else ""
        self.state["cycles_run"] = self.state.get("cycles_run", 0) + 1
        self.state["last_activity"] = (
            f"[{datetime.datetime.now().strftime('%H:%M')}] "
            f"@{chosen_target} takipcilerinden {follows_sent} takip, "
            f"{chosen_kw}: {likes_sent} begeni, {replies_sent} yorum"
            f"{follower_txt}"
        )
        self._save_state()

        summary = {
            "target": chosen_target,
            "keyword": chosen_kw,
            "follows_sent": follows_sent,
            "likes_sent": likes_sent,
            "replies_sent": replies_sent,
            "current_followers": self.state.get("current_followers", 0),
            "total_followed_all_time": self.state.get("total_followed", 0),
            "total_liked_all_time": self.state.get("total_liked", 0),
            "total_replied_all_time": self.state.get("total_replied", 0),
            "cycles_run": self.state.get("cycles_run", 0),
            "follow_error": follow_error,
            "like_error": like_error,
        }
        safe_print(f"[DONE] Buyume dongusu #{summary['cycles_run']} tamamlandi!\n")
        return summary
