"""
Twitter Actions Executor via Playwright (No API required)
Supports Tweet, Like, Retweet, Reply, and Feed Interaction.
Updated for Dec 2026 X DOM (semantic textarea/aria-label buttons + legacy data-testid fallbacks).
"""

import os
import re
import time
import random
from typing import Optional, Dict, Any
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError


def safe_print(msg: str):
    """Safely prints message avoiding unicode terminal crashes."""
    try:
        print(msg)
    except Exception:
        try:
            print(msg.encode("ascii", errors="replace").decode("ascii"))
        except Exception:
            pass


def human_delay(min_sec: float = 2.0, max_sec: float = 5.0):
    """Sleep with random jitter to simulate human interaction."""
    time.sleep(random.uniform(min_sec, max_sec))


def _fit_tweet_length(text: str, limit: int = 278) -> str:
    clean = re.sub(r"[ \t]+", " ", text).strip()
    if len(clean) <= limit:
        return clean
    truncated = clean[: limit - 1].rsplit(" ", 1)[0]
    return f"{truncated}…"


def human_type(page: Page, locator, text: str):
    """Types multiline text naturally with micro-pauses to avoid bot detection."""
    locator.click()
    human_delay(0.4, 0.8)

    lines = text.splitlines()
    for line_idx, line in enumerate(lines):
        words = line.split(" ")
        for idx, word in enumerate(words):
            if not word:
                continue
            suffix = " " if idx < len(words) - 1 else ""
            locator.press_sequentially(word + suffix, delay=random.randint(20, 55))
            if idx % random.randint(4, 7) == 0:
                time.sleep(random.uniform(0.12, 0.30))
        if line_idx < len(lines) - 1:
            locator.press("Enter")
            time.sleep(random.uniform(0.15, 0.35))


class TwitterActions:
    def __init__(self, page: Page):
        self.page = page

    def warmup_browse(self):
        """Simulates light human timeline scrolling."""
        try:
            for _ in range(random.randint(1, 3)):
                self.page.mouse.wheel(0, random.randint(250, 550))
                time.sleep(random.uniform(0.9, 1.8))
        except Exception:
            pass

    def _has_logged_in_dom(self) -> bool:
        try:
            return (
                self.page.locator("button[aria-label='Account menu'], button[aria-label='Hesap menüsü']").count() > 0
                or self.page.locator("a[href='/compose/post']").count() > 0
                or self.page.locator("a[data-testid='AppTabBar_Home_Link'], a[data-testid='AppTabBar_Profile_Link']").count() > 0
                or self.page.locator("div[data-testid='tweetTextarea_0'], textarea[placeholder*='happening'], textarea[placeholder*='Neler oluyor']").count() > 0
            )
        except Exception:
            return False

    def is_logged_in(self) -> bool:
        """Check if current page is logged into X and not blocked (403)."""
        try:
            resp = self.page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=25000)
            if resp and resp.status >= 400:
                return False
            human_delay(2.5, 4.0)
            if "login" in self.page.url or "i/flow" in self.page.url:
                return False
            return self._has_logged_in_dom()
        except Exception:
            return False

    def _find_compose_elements(self):
        """Finds active compose textarea, file input, and Post button (dialog-scoped first)."""
        in_dialog = self.page.locator("[role='dialog']").count() > 0
        scope = self.page.locator("[role='dialog']").last if in_dialog else self.page

        ta_selectors = [
            "textarea[placeholder*='happening']:visible",
            "textarea[placeholder*='Neler oluyor']:visible",
            "div[data-testid='tweetTextarea_0']:visible",
            "textarea:visible",
            "div[role='textbox']:visible",
        ]
        textarea = None
        for sel in ta_selectors:
            loc = scope.locator(sel)
            if loc.count() > 0:
                textarea = loc.first
                break

        btn_selectors = [
            "button:text-is('Post'):visible",
            "button:text-is('Gönder'):visible",
            "button:text-is('Yayınla'):visible",
            "button[data-testid='tweetButton']:visible",
            "button[data-testid='tweetButtonInline']:visible",
        ]
        post_btn = None
        for sel in btn_selectors:
            loc = scope.locator(sel)
            if loc.count() > 0:
                post_btn = loc.first
                break

        file_input = scope.locator("input[data-testid='fileInput'], input[type='file']").first
        return textarea, post_btn, file_input

    def post_tweet(self, text: str, media_path: Optional[str] = None) -> Dict[str, Any]:
        """Posts a tweet with optional image attachment using live X DOM selectors."""
        tweet_body = _fit_tweet_length(text, 278)
        if not tweet_body:
            return {"success": False, "error": "Boş tweet metni"}

        try:
            safe_print(f"[+] Tweet hazırlanıyor: {tweet_body[:60]}...")
            resp = self.page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=30000)
            if resp and resp.status >= 400:
                return {"success": False, "error": f"X HTTP {resp.status} hatası (Cloudflare veya oturum engeli)"}
            human_delay(2.0, 3.5)

            if "login" in self.page.url or "i/flow" in self.page.url:
                return {"success": False, "error": "Oturum düşmüş (login sayfasına yönlendirildi)"}

            self.warmup_browse()

            # Navigate directly to compose dialog for clean, isolated textarea + media + Post button
            resp_c = self.page.goto("https://x.com/compose/post", wait_until="domcontentloaded", timeout=30000)
            if resp_c and resp_c.status >= 400:
                return {"success": False, "error": f"X compose sayfası HTTP {resp_c.status} döndürdü"}
            human_delay(2.5, 4.0)

            textarea, post_button, file_input = self._find_compose_elements()
            if textarea is None:
                return {"success": False, "error": "Tweet metin yazma alanı bulunamadı"}

            human_type(self.page, textarea, tweet_body)
            human_delay(1.0, 2.0)

            if media_path and os.path.exists(media_path):
                safe_print(f"[+] Fotoğraf/Grafik ekleniyor: {media_path}")
                if file_input.count() > 0:
                    file_input.set_input_files(media_path)
                    safe_print("[+] Fotoğraf yüklendi, önizleme bekleniyor...")
                    human_delay(3.5, 5.5)
                else:
                    safe_print("[!] Dosya yükleme inputu bulunamadı, metin olarak devam ediliyor.")

            # Re-resolve Post button cleanly after typing/media attach
            _, post_button, _ = self._find_compose_elements()
            if post_button is None:
                return {"success": False, "error": "Tweet gönder (Post) butonu bulunamadı"}

            post_button.wait_for(state="visible", timeout=10000)
            if post_button.is_disabled():
                return {"success": False, "error": "Tweet gönder butonu devre dışı (karakter sınırı veya boş metin)"}

            post_button.click()
            safe_print("[OK] Gönder butonuna tıklandı, paylaşım teyit ediliyor...")
            human_delay(4.0, 6.0)

            # Capture published tweet URL if visible in toast or profile
            tweet_url = None
            try:
                view_link = self.page.locator("a[href*='/status/']:has-text('View'), a[href*='/status/']:has-text('Görüntüle')").first
                if view_link.count() > 0:
                    href = view_link.get_attribute("href")
                    if href:
                        tweet_url = f"https://x.com{href}" if href.startswith("/") else href
            except Exception:
                pass

            return {"success": True, "text": tweet_body, "has_media": bool(media_path), "tweet_url": tweet_url}
        except PlaywrightTimeoutError:
            return {"success": False, "error": "Zaman aşımı: Tweet alanı veya butonu bulunamadı"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def like_tweet(self, tweet_url: str) -> Dict[str, Any]:
        """Likes a tweet given its URL."""
        try:
            safe_print(f"[+] Beğeniliyor: {tweet_url}")
            resp = self.page.goto(tweet_url, wait_until="domcontentloaded", timeout=30000)
            if resp and resp.status >= 400:
                return {"success": False, "error": f"HTTP {resp.status}"}
            human_delay(2.5, 4.0)

            if self.page.locator("button[data-testid='unlike'], button[aria-label*='Unlike']:visible, button[aria-label*='Liked']:visible, button[aria-label*='Beğeniyi']:visible").count() > 0:
                safe_print("[i] Tweet zaten beğenilmiş.")
                return {"success": True, "already_liked": True}

            like_btn = self.page.locator(
                "button[data-testid='like']:visible, button[aria-label$='. Like']:visible, button[aria-label$=' Like']:visible, button[aria-label='Like']:visible, button[aria-label$='Beğen']:visible, button[aria-label='Beğen']:visible"
            ).first
            like_btn.wait_for(state="visible", timeout=12000)
            like_btn.click()
            human_delay(1.5, 3.0)
            safe_print("[OK] Tweet başarıyla beğenildi!")
            return {"success": True, "already_liked": False}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def retweet(self, tweet_url: str) -> Dict[str, Any]:
        """Reposts (retweets) a tweet given its URL."""
        try:
            safe_print(f"[+] Retweet yapılıyor: {tweet_url}")
            resp = self.page.goto(tweet_url, wait_until="domcontentloaded", timeout=30000)
            if resp and resp.status >= 400:
                return {"success": False, "error": f"HTTP {resp.status}"}
            human_delay(2.5, 4.0)

            if self.page.locator("button[data-testid='unretweet'], button[aria-label*='Undo repost']:visible, button[aria-label*='Reposted']:visible").count() > 0:
                safe_print("[i] Tweet zaten retweet edilmiş.")
                return {"success": True, "already_retweeted": True}

            rt_btn = self.page.locator(
                "button[data-testid='retweet']:visible, button[aria-label$='. Repost']:visible, button[aria-label$=' Repost']:visible, button[aria-label='Repost']:visible, button[aria-label*='Yeniden gönder']:visible"
            ).first
            rt_btn.wait_for(state="visible", timeout=12000)
            rt_btn.click()
            human_delay(1.0, 2.0)

            confirm_btn = self.page.locator(
                "div[data-testid='retweetConfirm']:visible, [role='menuitem']:has-text('Repost'):visible, [role='menuitem']:has-text('Yeniden'):visible"
            ).first
            confirm_btn.wait_for(state="visible", timeout=6000)
            confirm_btn.click()
            human_delay(1.5, 3.0)
            safe_print("[OK] Tweet başarıyla retweet edildi!")
            return {"success": True, "already_retweeted": False}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def reply_tweet(self, tweet_url: str, reply_text: str) -> Dict[str, Any]:
        """Replies (comments) to a tweet given its URL."""
        reply_body = _fit_tweet_length(reply_text, 270)
        try:
            safe_print(f"[+] Yorum yazılıyor: {tweet_url} -> '{reply_body[:40]}...'")
            resp = self.page.goto(tweet_url, wait_until="domcontentloaded", timeout=30000)
            if resp and resp.status >= 400:
                return {"success": False, "error": f"HTTP {resp.status}"}
            human_delay(2.5, 4.0)

            box_sel = (
                "textarea[placeholder*='reply']:visible, textarea[placeholder*='Yanıt']:visible, "
                "div[data-testid='tweetTextarea_0']:visible, div[role='textbox']:visible"
            )
            reply_box = self.page.locator(box_sel).first
            if reply_box.count() == 0:
                reply_icon = self.page.locator(
                    "button[data-testid='reply']:visible, button[aria-label*='Reply']:visible, button[aria-label*='Yanıtla']:visible"
                ).first
                if reply_icon.count() > 0:
                    reply_icon.click()
                    human_delay(1.2, 2.0)
                    reply_box = self.page.locator(box_sel).first

            reply_box.wait_for(state="visible", timeout=12000)
            human_type(self.page, reply_box, reply_body)
            human_delay(1.0, 2.0)

            send_btn = self.page.locator(
                "button:text-is('Reply'):visible, button:text-is('Yanıtla'):visible, "
                "button[data-testid='tweetButtonInline']:visible, button[data-testid='tweetButton']:visible"
            ).first
            send_btn.wait_for(state="visible", timeout=6000)
            send_btn.click()
            human_delay(2.5, 4.0)
            safe_print("[OK] Yorum başarıyla gönderildi!")
            return {"success": True, "reply_text": reply_body}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def post_comment(self, tweet_url: str, reply_text: str) -> Dict[str, Any]:
        """Backwards-compatible alias for reply_tweet."""
        return self.reply_tweet(tweet_url, reply_text)

    def get_latest_tweet_url_of_user(self, username: str) -> Optional[str]:
        """Navigates to user profile and grabs the URL of their most recent post."""
        clean_user = username.strip().lstrip("@")
        profile_url = f"https://x.com/{clean_user}"
        try:
            resp = self.page.goto(profile_url, wait_until="domcontentloaded", timeout=30000)
            if resp and resp.status >= 400:
                return None
            human_delay(3.0, 4.5)

            tweet_links = self.page.locator("article a[href*='/status/']").all()
            target_prefix = f"/{clean_user.lower()}/status/"
            for link in tweet_links:
                href = link.get_attribute("href")
                if not href:
                    continue
                low = href.lower()
                if target_prefix in low and "/analytics" not in low and "/photo/" not in low:
                    clean_href = href.split("/photo/")[0].split("/analytics")[0]
                    return f"https://x.com{clean_href}" if clean_href.startswith("/") else clean_href
        except Exception:
            pass
        return None

    def get_profile_follower_count(self, username: str) -> Optional[int]:
        """Reads live follower count from user profile header (e.g. '32 Followers')."""
        clean_user = username.strip().lstrip("@")
        try:
            resp = self.page.goto(f"https://x.com/{clean_user}", wait_until="domcontentloaded", timeout=30000)
            if resp and resp.status >= 400:
                return None
            human_delay(2.5, 4.0)
            links = self.page.locator("a[href*='followers']").all()
            for el in links:
                txt = (el.inner_text() or "").strip()
                m = re.search(r"([\d.,]+)\s*([KMB]?)", txt, re.IGNORECASE)
                if m:
                    num = float(m.group(1).replace(",", ""))
                    suffix = m.group(2).upper()
                    mult = {"K": 1000, "M": 1_000_000, "B": 1_000_000_000}.get(suffix, 1)
                    return int(num * mult)
        except Exception:
            pass
        return None

    def update_profile(
        self,
        account_name: str = "Borsagenci",
        display_name: Optional[str] = None,
        bio: Optional[str] = None,
        location: Optional[str] = None,
        website: Optional[str] = None,
        avatar_path: Optional[str] = None,
        banner_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Opens x.com/{account_name} -> Edit Profile modal (or /settings/profile) and updates avatar, banner & bio."""
        clean_user = account_name.strip().lstrip("@")
        try:
            safe_print(f"[+] @{clean_user} profil sayfası açılıyor...")
            resp = self.page.goto(f"https://x.com/{clean_user}", wait_until="domcontentloaded", timeout=35000)
            if resp and resp.status >= 400:
                return {"success": False, "error": f"X HTTP {resp.status} engeli"}
            human_delay(3.0, 4.5)

            if "login" in self.page.url or "i/flow" in self.page.url:
                return {"success": False, "error": "Oturum geçersiz (login yönlendirmesi)"}

            edit_btn = self.page.locator(
                "a[data-testid='editProfileButton']:visible, "
                "a[href='/settings/profile']:visible, "
                "button:has-text('Edit profile'):visible, "
                "button:has-text('Profili düzenle'):visible"
            ).first
            if edit_btn.count() > 0:
                edit_btn.click()
                human_delay(2.5, 4.0)
            else:
                self.page.goto("https://x.com/settings/profile", wait_until="domcontentloaded", timeout=35000)
                human_delay(3.0, 4.5)

            scope = self.page.locator("[role='dialog']").last if self.page.locator("[role='dialog']").count() > 0 else self.page

            # Locate Name / Bio / Location / Website flexibly
            text_inputs = scope.locator("input:not([type='file']):not([type='hidden'])")
            name_input = scope.locator("input[name='displayName'], input[autocomplete='name']").first
            if name_input.count() == 0 and text_inputs.count() > 0:
                name_input = text_inputs.nth(0)

            try:
                name_input.wait_for(state="visible", timeout=12000)
            except Exception as wex:
                diag_url = self.page.url
                diag_inputs = []
                try:
                    for i in range(min(6, self.page.locator("input, textarea").count())):
                        el = self.page.locator("input, textarea").nth(i)
                        diag_inputs.append(f"{el.get_attribute('name') or ''}/{el.get_attribute('type') or ''}/{el.get_attribute('placeholder') or ''}")
                except Exception:
                    pass
                return {"success": False, "error": f"{wex} | URL={diag_url} | inputs={diag_inputs}"}

            def _click_apply_crop():
                time.sleep(1.5)
                apply_sel = (
                    "button[data-testid='applyButton']:visible, "
                    "button:text-is('Apply'):visible, "
                    "button:text-is('Uygula'):visible"
                )
                btn = self.page.locator(apply_sel).first
                if btn.count() > 0:
                    btn.click()
                    time.sleep(1.8)

            # Upload banner & avatar cleanly before filling text fields
            file_inputs = scope.locator("input[type='file']")
            if file_inputs.count() == 0:
                file_inputs = self.page.locator("input[type='file']")
            input_count = file_inputs.count()
            if banner_path and os.path.exists(banner_path) and input_count >= 2:
                try:
                    file_inputs.nth(0).set_input_files(banner_path)
                    _click_apply_crop()
                    safe_print("[OK] Kapak fotoğrafı yüklendi.")
                except Exception as ex:
                    safe_print(f"[!] Kapak yükleme uyarısı: {ex}")

            file_inputs = scope.locator("input[type='file']")
            if file_inputs.count() == 0:
                file_inputs = self.page.locator("input[type='file']")
            input_count = file_inputs.count()
            if avatar_path and os.path.exists(avatar_path) and input_count >= 1:
                try:
                    idx = 1 if input_count >= 2 else 0
                    file_inputs.nth(idx).set_input_files(avatar_path)
                    _click_apply_crop()
                    safe_print("[OK] Profil fotoğrafı yüklendi.")
                except Exception as ex:
                    safe_print(f"[!] Profil foto yükleme uyarısı: {ex}")

            if display_name is not None:
                name_input.click()
                name_input.fill(display_name[:50])
                time.sleep(0.4)

            if bio is not None:
                bio_el = scope.locator("textarea[name='description'], textarea").first
                if bio_el.count() > 0:
                    bio_el.click()
                    bio_el.fill(bio[:160])
                    time.sleep(0.4)

            if location is not None:
                loc_el = scope.locator("input[name='location']").first
                if loc_el.count() == 0 and text_inputs.count() > 1:
                    loc_el = text_inputs.nth(1)
                if loc_el.count() > 0:
                    loc_el.click()
                    loc_el.fill(location[:30])
                    time.sleep(0.4)

            if website is not None:
                url_el = scope.locator("input[name='url']").first
                if url_el.count() == 0 and text_inputs.count() > 2:
                    url_el = text_inputs.nth(2)
                if url_el.count() > 0:
                    url_el.click()
                    url_el.fill(website[:100])
                    time.sleep(0.4)

            save_btn = scope.locator(
                "button[data-testid='Profile_Save_Button']:visible, "
                "button:text-is('Save'):visible, "
                "button:text-is('Kaydet'):visible"
            ).first
            if save_btn.count() == 0:
                save_btn = self.page.locator(
                    "button[data-testid='Profile_Save_Button']:visible, "
                    "button:text-is('Save'):visible, "
                    "button:text-is('Kaydet'):visible"
                ).first
            save_btn.wait_for(state="visible", timeout=8000)
            save_btn.click()
            human_delay(3.5, 5.0)
            safe_print("[OK] X profil bilgileri kaydedildi!")
            return {"success": True, "url": self.page.url}
        except Exception as e:
            return {"success": False, "error": str(e)}
