import base64
import json
import os
import re
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
import requests
from playwright.sync_api import sync_playwright

# ================= 监控目标配置区 =================
TARGETS = [
    {
        "name": "越前 - Rubii",
        "platform": "rubii",
        "url": "https://rubii.ai/profile/%E4%B8%8D%E6%B0%94%E4%B8%8D%E6%B0%94__7f720b6f-d689-4b10-bca7-1b5e05871f32",
    },
    {
        "name": "定风波 - Rubii",
        "platform": "rubii",
        "url": "https://rubii.ai/profile/Rubii__f0e61903-d8f7-4e91-8307-8d84079f6f29",
    },
    {
        "name": "Jinx - Rubii",
        "platform": "rubii",
        "url": "https://rubii.ai/profile/Jinx__eb4f9f0b-2f9d-498d-a96a-f03f249e151a",
    },
    {
        "name": "白羊 - Rubii",
        "platform": "rubii",
        "url": "https://rubii.ai/profile/%E4%B8%9C%E9%A3%8E%E7%A0%B4__664a0f94-9e1f-4a5f-86cd-bfdfa602f880",
    },
    {
        "name": "越前 - Lumao",
        "platform": "lumao",
        "url": "https://www.lumao.chat/profile/1786092308217",
    },
        {
        "name": "Jinx - Lumao",
        "platform": "lumao",
        "url": "https://www.lumao.chat/profile/1793943927655",
    },
]
# ================= 下面的代码全都不用动 =================

PLATFORM_SECRETS = {
    "rubii": ("RUBII_COOKIES", "RUBII_LOCALSTORAGE"),
    "lumao": ("LUMAO_COOKIES", "LUMAO_LOCALSTORAGE"),
}
PLATFORM_DOMAINS = {
    "rubii": (".rubii.ai", "rubii.ai"),
    "lumao": (".lumao.chat", "www.lumao.chat"),
}
PLATFORM_LABELS = {
    "rubii": "Rubii",
    "lumao": "Lumao",
}
PLATFORM_RENEW_GUIDES = {
    "rubii": (
        "更新步骤：\n"
        "1. 电脑浏览器登录 Rubii 小号，确认能看到 18+ 时刻\n"
        "2. 按 F12 → Console，输入并回车：\n"
        "   copy(JSON.stringify(localStorage))\n"
        "3. 去 GitHub 仓库 Settings → Secrets → Actions，覆盖更新 RUBII_LOCALSTORAGE"
    ),
    "lumao": (
        "更新步骤：\n"
        "1. 电脑浏览器登录 Lumao 小号并打开作者主页\n"
        "2. 按 F12 → Console，运行 copy(document.cookie) 覆盖更新 LUMAO_COOKIES\n"
        "3. 再运行 copy(JSON.stringify(localStorage)) 覆盖更新 LUMAO_LOCALSTORAGE"
    ),
}

STATE_FILE = "state.json"
META_KEY = "__meta__"
ALERT_COOLDOWN_SECONDS = 12 * 3600       # 同一报警 12 小时内不重复刷屏
PRE_EXPIRE_NOTICE_SECONDS = 24 * 3600    # 提前 24 小时预警
PUSHPLUS_TOKEN = os.environ.get("PUSHPLUS_TOKEN", "").strip()

CARD_ID_KEYS = (
    "id", "characterId", "character_id", "botId", "bot_id",
    "cardId", "card_id", "charId", "char_id", "roleId", "role_id",
    "uuid", "shareCode", "share_code", "shortId", "short_id", "code",
)
CARD_NAME_KEYS = (
    "name", "title", "nickname", "characterName", "character_name",
    "botName", "bot_name", "cardName", "card_name",
    "roleName", "role_name", "charName", "char_name",
)
STRONG_CARD_KEYS = {
    "avatar", "avatarurl", "avatar_url", "cover", "coverurl", "cover_url",
    "image", "imageurl", "image_url", "portrait", "pic", "thumb", "thumbnail",
    "headimg", "head_img", "icon", "greeting", "first_mes",
    "firstmessage", "first_message", "persona", "chatcount", "chat_count",
    "dialogcount", "dialog_count", "playcount", "play_count", "likecount",
    "like_count", "collectcount", "collect_count", "nsfw", "isnsfw", "is_nsfw", "rating",
}
WEAK_CARD_KEYS = {"intro", "introduction", "description", "tagline", "tags", "img", "visibility"}

TRANSIENT_QUERY_KEYS = {
    "expires", "signature", "sign", "token", "t", "timestamp", "auth_key",
    "ossaccesskeyid", "x-amz-signature", "x-amz-credential", "x-amz-date",
    "x-amz-expires", "x-amz-security-token", "x-amz-algorithm",
    "x-amz-signedheaders", "q-signature", "q-sign-time", "q-key-time",
}
SENSITIVE_QUERY_WORDS = ("token", "auth", "secret", "key", "sign", "cookie", "pass", "jwt")


def send_wechat(title: str, content: str):
    if not PUSHPLUS_TOKEN:
        print("未检测到 PUSHPLUS_TOKEN，跳过推送")
        return
    resp = requests.post(
        "https://www.pushplus.plus/send",
        json={
            "token": PUSHPLUS_TOKEN,
            "title": title,
            "content": content,
            "template": "txt",
        },
        timeout=15,
    )
    print("PushPlus 响应:", resp.text)


def sanitize_url_for_log(url: str) -> str:
    parts = urlsplit(url)
    safe_q = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        kl = k.lower()
        if any(w in kl for w in SENSITIVE_QUERY_WORDS):
            safe_q.append((k, "***"))
        else:
            safe_q.append((k, v[:40]))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(safe_q), ""))


def get_jwt_remaining_seconds(token: str):
    """解析标准 JWT 的过期时间，返回剩余秒数（负数代表已过期）"""
    try:
        t = str(token).strip().strip('"')
        parts = t.split(".")
        if len(parts) != 3:
            return None
        payload_b64 = parts[1]
        padding = "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8"))
        exp = payload.get("exp")
        if isinstance(exp, (int, float)):
            return float(exp) - time.time()
    except Exception:
        pass
    return None


def get_rubii_token_remaining():
    _, ls_data = parse_auth_secret("RUBII_LOCALSTORAGE")
    token = ls_data.get("accessToken")
    if not token:
        return None
    return get_jwt_remaining_seconds(token)


def clean_cookies(items: list) -> list:
    same_site_map = {
        "strict": "Strict",
        "lax": "Lax",
        "none": "None",
        "no_restriction": "None",
    }
    cleaned = []
    for c in items:
        if not isinstance(c, dict) or not c.get("name") or not c.get("domain"):
            continue
        name = str(c["name"])
        domain = str(c["domain"])
        path = str(c.get("path", "/"))
        secure = bool(c.get("secure", False))
        if name.startswith("__Host-"):
            domain = domain.lstrip(".")
            path = "/"
            secure = True
        cookie = {
            "name": name,
            "value": str(c.get("value", "")),
            "domain": domain,
            "path": path,
            "httpOnly": bool(c.get("httpOnly", False)),
            "secure": secure,
        }
        exp = c.get("expirationDate", c.get("expires"))
        if isinstance(exp, (int, float)) and exp > 0:
            cookie["expires"] = float(exp)
        raw_ss = str(c.get("sameSite", "")).lower()
        if raw_ss in same_site_map:
            cookie["sameSite"] = same_site_map[raw_ss]
        if cookie.get("sameSite") == "None":
            cookie["secure"] = True
        cleaned.append(cookie)
    return cleaned


def parse_auth_secret(env_name: str, default_domain: str = "", default_host: str = ""):
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return [], {}
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return clean_cookies(data), {}
        if isinstance(data, dict):
            return [], data
        return [], {}
    except Exception:
        if "=" in raw and default_domain:
            text = raw.strip()
            if text.lower().startswith("cookie:"):
                text = text.split(":", 1)[1].strip()
            parsed = []
            for part in text.split(";"):
                if "=" not in part:
                    continue
                k, v = part.split("=", 1)
                k, v = k.strip(), v.strip()
                if not k:
                    continue
                domain = default_host if (k.startswith("__Host-") and default_host) else default_domain
                parsed.append({
                    "name": k,
                    "value": v,
                    "domain": domain,
                    "path": "/",
                    "secure": True,
                })
            if parsed:
                return parsed, {}
        print(f"{env_name} 解析失败，请检查是否完整复制")
        return [], {}


def create_platform_context(browser, platform: str):
    context = browser.new_context(
        locale="zh-CN",
        viewport={"width": 1440, "height": 900},
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    )
    context.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
    )

    if platform in PLATFORM_SECRETS:
        default_domain, default_host = PLATFORM_DOMAINS.get(platform, ("", ""))
        all_cookies = []
        all_ls = {}
        for env_name in PLATFORM_SECRETS[platform]:
            cookies, ls_data = parse_auth_secret(env_name, default_domain, default_host)
            all_cookies.extend(cookies)
            all_ls.update(ls_data)

        if platform == "lumao" and not all_cookies and "jwt" in all_ls:
            raw_jwt = str(all_ls["jwt"]).strip()
            try:
                unquoted = json.loads(raw_jwt)
                if isinstance(unquoted, str) and unquoted.strip():
                    raw_jwt = unquoted.strip()
            except Exception:
                raw_jwt = raw_jwt.strip('"')
            if raw_jwt:
                for cname in ("jwt", "token"):
                    all_cookies.append({
                        "name": cname,
                        "value": raw_jwt,
                        "domain": ".lumao.chat",
                        "path": "/",
                        "secure": True,
                    })

        if all_cookies:
            context.add_cookies(all_cookies)
            cookie_names = [f"{c['name']}({c['domain']})" for c in all_cookies]
            print(f"[{platform}] 已加载 {len(all_cookies)} 条 Cookie，键名: {cookie_names}")

        if all_ls:
            ls_json = json.dumps(all_ls, ensure_ascii=False)
            script = (
                "try {\n"
                "  if (window === window.top && window.location.protocol.startsWith('http')) {\n"
                "    if (!window.sessionStorage.getItem('__monitor_ls_injected')) {\n"
                "      const lsData = " + ls_json + ";\n"
                "      for (const [k, v] of Object.entries(lsData)) {\n"
                "        window.localStorage.setItem(k, String(v));\n"
                "      }\n"
                "      window.sessionStorage.setItem('__monitor_ls_injected', '1');\n"
                "    }\n"
                "  }\n"
                "} catch (e) {}\n"
            )
            context.add_init_script(script)
            print(f"[{platform}] 已配置 {len(all_ls)} 条 LocalStorage，键名: {list(all_ls.keys())}")
    return context


def scroll_page(page, times: int = 2):
    for _ in range(times):
        page.evaluate("window.scrollBy(0, window.innerHeight)")
        page.wait_for_timeout(1200)


def extract_page_links(page, target_url: str) -> dict:
    raw_links = page.evaluate("""
        () => Array.from(document.querySelectorAll('a[href]')).map(a => ({
            href: a.getAttribute('href') || '',
            text: (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ')
        }))
    """)

    links = {}
    for item in raw_links:
        href = item["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        full_url = urljoin(target_url, href)
        title = item["text"][:60] if item["text"] else full_url
        if full_url not in links or (links[full_url] == full_url and title != full_url):
            links[full_url] = title
    return links


def clean_image_key(url: str) -> str:
    parts = urlsplit(url)
    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in TRANSIENT_QUERY_KEYS
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))


def has_login_button(page) -> bool:
    return page.evaluate("""
        () => {
            const els = Array.from(document.querySelectorAll('button, a'));
            return els.some(el => {
                const rect = el.getBoundingClientRect();
                if (rect.width <= 0 || rect.height <= 0) return false;
                const txt = (el.innerText || '').trim();
                return /^(登录|登入|登录\\/注册|Sign in|Log in|Login)$/i.test(txt);
            });
        }
    """)


def open_rubii_rating_menu(page) -> bool:
    already_open = page.evaluate("""
        () => {
            const txt = document.body.innerText || '';
            return txt.includes('内容设定') || (txt.includes('PG13') && txt.includes('R+'));
        }
    """)
    if already_open:
        return True

    found = page.evaluate("""
        () => {
            document.querySelectorAll('[data-monitor-eye-btn]').forEach(el => el.removeAttribute('data-monitor-eye-btn'));
            const isVisible = (el) => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            };

            let anchorLeft = null;
            const navItems = Array.from(document.querySelectorAll('a, button, span, div'));
            for (const el of navItems) {
                if (el.children.length > 0 || !isVisible(el)) continue;
                const r = el.getBoundingClientRect();
                if (r.top > 100 || r.left > 500) continue;
                const t = (el.innerText || '').trim();
                if (/^(关注|發現|发现|Following|Explore)$/i.test(t)) {
                    anchorLeft = anchorLeft === null ? r.left : Math.min(anchorLeft, r.left);
                }
            }

            const iconBtns = Array.from(document.querySelectorAll('button, [role="button"], div, span'))
                .filter(el => {
                    if (!isVisible(el)) return false;
                    const r = el.getBoundingClientRect();
                    if (r.top > 100 || r.left < 60 || r.left > 360) return false;
                    if (r.width < 18 || r.width > 64 || r.height < 18 || r.height > 64) return false;
                    if (!el.querySelector('svg')) return false;
                    if ((el.innerText || '').trim().length > 0) return false;
                    if (anchorLeft !== null && r.left >= anchorLeft) return false;
                    return true;
                });

            if (iconBtns.length === 0) return false;

            iconBtns.sort((a, b) => {
                const aBtn = a.tagName === 'BUTTON' ? 0 : 1;
                const bBtn = b.tagName === 'BUTTON' ? 0 : 1;
                if (aBtn !== bBtn) return aBtn - bBtn;
                return b.getBoundingClientRect().left - a.getBoundingClientRect().left;
            });
            iconBtns[0].setAttribute('data-monitor-eye-btn', '1');
            return true;
        }
    """)

    if not found:
        return False

    page.locator('[data-monitor-eye-btn="1"]').first.click(timeout=10000)
    page.wait_for_timeout(1800)
    return True


def inspect_rubii_ratings(page) -> dict:
    return page.evaluate("""
        () => {
            document.querySelectorAll('[data-monitor-rating-item]').forEach(el => el.removeAttribute('data-monitor-rating-item'));
            const labels = ['PG', 'PG13', 'R', 'R+'];
            const result = {};
            const all = Array.from(document.querySelectorAll('button, [role="menuitem"], [role="option"], [role="menuitemcheckbox"], li, div, span'));

            const isVisible = (el) => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            };

            for (const label of labels) {
                const leaf = all.find(el =>
                    el.children.length === 0 &&
                    isVisible(el) &&
                    (el.innerText || '').trim() === label &&
                    el.getBoundingClientRect().left < 400 &&
                    el.getBoundingClientRect().top < 500
                );
                if (!leaf) continue;

                let row = leaf.closest('button, [role="menuitem"], [role="option"], [role="menuitemcheckbox"], li');
                if (!row) {
                    let p = leaf.parentElement;
                    for (let i = 0; i < 3 && p; i++, p = p.parentElement) {
                        const r = p.getBoundingClientRect();
                        if (r.width >= 80 && r.width <= 320 && r.height >= 24 && r.height <= 68) {
                            row = p;
                            break;
                        }
                    }
                }
                row = row || leaf;
                row.setAttribute('data-monitor-rating-item', label);

                const svgs = Array.from(row.querySelectorAll('svg')).filter(s => {
                    const sr = s.getBoundingClientRect();
                    const st = window.getComputedStyle(s);
                    return sr.width > 0 && sr.height > 0 && st.opacity !== '0' && st.visibility !== 'hidden' && st.display !== 'none';
                });
                const ariaChecked = row.getAttribute('aria-checked');
                const dataState = row.getAttribute('data-state');
                let checked = false;
                if (ariaChecked === 'true' || dataState === 'checked') {
                    checked = true;
                } else if (ariaChecked === 'false' || dataState === 'unchecked') {
                    checked = false;
                } else {
                    checked = svgs.length > 0 || /[✓✔]/.test(row.innerText || '');
                }
                result[label] = { checked, svgCount: svgs.length };
            }
            return result;
        }
    """)


def enable_rubii_r_plus(page):
    try:
        page.goto("https://rubii.ai/zh/explore", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)

        for attempt in range(3):
            opened = open_rubii_rating_menu(page)
            if not opened:
                print("[rubii] 未在发现页找到眼睛图标（内容设定入口）")
                break

            statuses = inspect_rubii_ratings(page)
            print(f"[rubii] 第 {attempt + 1} 次检查内容设定状态: {statuses}")
            if not statuses:
                break

            to_click = None
            for target_rating in ("R+", "R"):
                info = statuses.get(target_rating)
                if info and not info.get("checked"):
                    to_click = target_rating
                    break

            if not to_click:
                print("[rubii] R 与 R+ 分级已全部勾选")
                break

            print(f"[rubii] 正在点击开启分级: {to_click}")
            page.locator(f'[data-monitor-rating-item="{to_click}"]').first.click(timeout=10000)
            page.wait_for_timeout(3500)

            clicked_confirm = page.evaluate("""
                () => {
                    const dialogs = Array.from(document.querySelectorAll('[role="dialog"], [class*="modal"], [class*="dialog"]'));
                    const pool = dialogs.length ? dialogs.flatMap(d => Array.from(d.querySelectorAll('button'))) : [];
                    for (const btn of pool) {
                        const r = btn.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0) continue;
                        const t = (btn.innerText || '').trim();
                        if (/^(确认|确定|我已满18岁|继续|开启|Confirm|Yes|Continue|I am 18\\+)$/i.test(t)) {
                            btn.click();
                            return t;
                        }
                    }
                    return '';
                }
            """)
            if clicked_confirm:
                print(f"[rubii] 已自动确认年龄弹窗: {clicked_confirm}")
                page.wait_for_timeout(3500)
    except Exception as e:
        print(f"[rubii] 自动开启 R+ 分级时出现异常: {e}")


def click_rubii_moments_tab(page) -> str:
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)

    found_label = page.evaluate("""
        () => {
            const pairs = [
                ["角色", "时刻"],
                ["角色", "時刻"],
                ["Characters", "Moments"],
                ["Character", "Moment"],
                ["Characters", "Scenes"]
            ];
            const candidates = Array.from(
                document.querySelectorAll('button, [role="tab"], div, span, a, li')
            );
            const getText = (el) => (el.innerText || el.textContent || '').trim();
            const isVisible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };

            for (const [roleTxt, momentTxt] of pairs) {
                const matches = candidates.filter(el =>
                    el.children.length === 0 &&
                    getText(el) === momentTxt &&
                    isVisible(el)
                );
                for (const el of matches) {
                    let p = el.parentElement;
                    for (let i = 0; i < 3 && p; i++, p = p.parentElement) {
                        if (getText(p).includes(roleTxt)) {
                            const clickable = el.closest('button, [role="tab"], a') || el;
                            clickable.setAttribute('data-monitor-moment-tab', '1');
                            return momentTxt;
                        }
                    }
                }
            }

            for (const [, momentTxt] of pairs) {
                const target = candidates.find(el =>
                    el.children.length === 0 &&
                    getText(el) === momentTxt &&
                    isVisible(el)
                );
                if (target) {
                    const clickable = target.closest('button, [role="tab"], a') || target;
                    clickable.setAttribute('data-monitor-moment-tab', '1');
                    return momentTxt;
                }
            }
            return "";
        }
    """)

    if not found_label:
        return ""

    page.locator('[data-monitor-moment-tab="1"]').first.click(timeout=10000)
    page.wait_for_timeout(6000)
    return found_label


def fetch_rubii_items(page, target_url: str, need_enable_r_plus: bool):
    if need_enable_r_plus:
        enable_rubii_r_plus(page)

    page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(8000)
    scroll_page(page, 2)

    not_logged_in = has_login_button(page)
    raw_role_links = extract_page_links(page, target_url)
    role_links = {
        k: f"[角色] {v}"
        for k, v in raw_role_links.items()
        if "/character/" in k
    }

    moment_links = {}
    tab_status = ""
    try:
        clicked_tab = click_rubii_moments_tab(page)
        if clicked_tab:
            scroll_page(page, 2)
            raw_moment_links = extract_page_links(page, target_url)
            for k, v in raw_moment_links.items():
                if ("/chat/" in k or "/moment/" in k) and k not in role_links:
                    moment_links[k] = f"[时刻] {v}"
            tab_status = f"角色 {len(role_links)} + 时刻 {len(moment_links)}"
        else:
            tab_status = f"角色 {len(role_links)}，未找到【时刻】标签"
    except Exception as e:
        print(f"切换 Rubii【时刻】标签失败: {e}")
        tab_status = f"角色 {len(role_links)}，切换【时刻】失败"

    items = dict(role_links)
    items.update(moment_links)

    if not items:
        items = raw_role_links
        tab_status = "未匹配到角色链接，已回退全量链接"

    auth_failed_reason = "页面检测到未登录状态（18+ 时刻将无法抓取）" if not_logged_in else ""
    login_hint = "；⚠️页面显示未登录" if not_logged_in else ""
    return items, f"（{tab_status}{login_hint}）", auth_failed_reason


def extract_cards_from_json(obj, depth: int = 0) -> dict:
    if depth > 6:
        return {}
    found = {}

    if isinstance(obj, list):
        for elem in obj:
            if not isinstance(elem, dict):
                continue
            card_id = None
            for k in CARD_ID_KEYS:
                val = elem.get(k)
                if isinstance(val, (str, int)) and str(val).strip():
                    card_id = str(val).strip()
                    break
            card_name = None
            for k in CARD_NAME_KEYS:
                val = elem.get(k)
                if isinstance(val, str) and val.strip():
                    card_name = val.strip().replace("\n", " ")[:60]
                    break
            if card_id and card_name:
                lower_keys = {str(k).lower() for k in elem.keys()}
                has_strong = bool(lower_keys & STRONG_CARD_KEYS)
                weak_hits = len(lower_keys & WEAK_CARD_KEYS)
                if has_strong or weak_hits >= 2:
                    found[f"lumao:card:{card_id}"] = card_name

        if not found:
            for elem in obj:
                if isinstance(elem, (dict, list)):
                    found.update(extract_cards_from_json(elem, depth + 1))
        return found

    if isinstance(obj, dict):
        for v in obj.values():
            if isinstance(v, (dict, list)):
                found.update(extract_cards_from_json(v, depth + 1))
    return found


def extract_lumao_dom_cards(page, target_url: str) -> dict:
    raw_cards = page.evaluate("""
        () => {
            const results = [];
            const seen = new Set();
            const vw = window.innerWidth || 1440;
            const imgs = Array.from(document.querySelectorAll('img'));

            for (const img of imgs) {
                const src = img.currentSrc || img.getAttribute('src') || '';
                if (!src || src.startsWith('data:') || src.endsWith('.svg')) continue;
                if (img.closest('header, nav, footer, aside')) continue;

                const rect = img.getBoundingClientRect();
                if (rect.width < 70 || rect.height < 70) continue;

                let card = img.parentElement;
                for (let i = 0; i < 4 && card; i++) {
                    const cr = card.getBoundingClientRect();
                    const text = (card.innerText || '').trim();
                    if (text.length >= 2 && cr.width < vw * 0.65 && cr.height < 700) {
                        break;
                    }
                    card = card.parentElement;
                }
                if (!card) continue;

                const cr = card.getBoundingClientRect();
                if (cr.width >= vw * 0.7) continue;

                const heading = card.querySelector('h1, h2, h3, h4, h5');
                let title = heading ? (heading.innerText || '').trim() : '';
                if (!title) {
                    const lines = (card.innerText || '')
                        .split('\\n')
                        .map(s => s.trim())
                        .filter(s => s.length >= 2 && s.length <= 45 && !/^[\\d.,kKwW万亿]+$/.test(s));
                    title = lines[0] || img.getAttribute('alt') || '未命名角色';
                }
                if (!seen.has(src)) {
                    seen.add(src);
                    results.push({ src, title: title.slice(0, 60) });
                }
            }
            return results;
        }
    """)

    cards = {}
    for item in raw_cards:
        full_src = urljoin(target_url, item["src"])
        stable_key = f"lumao:img:{clean_image_key(full_src)}"
        cards[stable_key] = item["title"]
    return cards


def fetch_lumao_items(page, target_url: str):
    api_items = {}
    all_lumao_apis = []

    def handle_response(response):
        try:
            url = response.url
            lower_url = url.lower()
            if not any(d in lower_url for d in ("lumao", "lm.fan")):
                return
            if any(lower_url.endswith(ext) for ext in (
                ".js", ".css", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".woff", ".woff2", ".ico", ".mp4"
            )):
                return

            ctype = (response.headers.get("content-type") or "").lower()
            summary = f"{response.status} {sanitize_url_for_log(url)}"

            if "json" in ctype:
                try:
                    data = response.json()
                    if isinstance(data, dict):
                        code = data.get("code", data.get("status", ""))
                        msg = data.get("msg", data.get("message", ""))
                        summary += f" -> code={code}, msg={str(msg)[:40]}, keys={list(data.keys())[:6]}"
                    if response.status == 200 and not any(bad in lower_url for bad in (
                        "notification", "notice", "message", "announcement", "banner",
                        "config", "setting", "agreement", "login", "analytics",
                        "worldbook", "recommend", "trending", "discover", "explore",
                        "tags", "version.json",
                    )):
                        found = extract_cards_from_json(data)
                        for k, v in found.items():
                            if k not in api_items:
                                api_items[k] = v
                except Exception:
                    pass

            all_lumao_apis.append(summary)
        except Exception:
            pass

    page.on("response", handle_response)
    page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(6000)

    if "/profile/" in target_url and "/profile/" not in page.url:
        print(f"[lumao] 首次落地页为 {page.url.split('?')[0]}，尝试二次进入作者主页...")
        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            page.wait_for_timeout(5000)
        except Exception as e:
            print(f"[lumao] 二次进入超时/失败: {e}")

    scroll_page(page, 2)

    final_url = page.url.split("?")[0]
    not_logged_in = has_login_button(page)
    kicked_to_home = ("/profile/" in target_url) and ("/profile/" not in final_url)
    print(f"[lumao] 当前落地页: {final_url}，登录按钮: {not_logged_in}")

    auth_failed_reason = ""
    if kicked_to_home:
        auth_failed_reason = f"访问作者主页被跳转至 {final_url}（登录凭证已失效）"
    elif not_logged_in:
        auth_failed_reason = "页面检测到未登录状态（登录凭证已失效）"

    login_hint = "；⚠️页面显示未登录" if auth_failed_reason else ""

    if api_items and not kicked_to_home:
        return api_items, f"（接口抓取{login_hint}）", auth_failed_reason

    all_links = extract_page_links(page, final_url)
    char_links = {
        k: v for k, v in all_links.items()
        if any(p in k for p in ("/character/", "/char/", "/bot/", "/chat/", "/card/", "/role/", "/detail/", "/c/"))
    }
    if char_links and not kicked_to_home:
        return char_links, f"（链接抓取{login_hint}）", auth_failed_reason

    dom_cards = extract_lumao_dom_cards(page, final_url)
    if dom_cards and not kicked_to_home:
        return dom_cards, f"（页面卡片抓取{login_hint}）", auth_failed_reason

    print("[lumao] 未抓到角色卡，接口日志预览:")
    for line in list(dict.fromkeys(all_lumao_apis))[:15]:
        print("  ", line)

    return {}, f"（未抓到角色卡，落地页：{final_url}{login_hint}）", auth_failed_reason


def format_added_lines(added: dict) -> str:
    lines = []
    for key, title in added.items():
        if key.startswith("http"):
            lines.append(f"【{title}】\n{key}")
        else:
            lines.append(f"【{title}】")
    return "\n\n".join(lines)


def handle_auth_alerts(
    platforms_checked: set,
    platform_auth_failed: dict,
    platform_auth_ok: set,
    rubii_remaining,
    alerts: dict,
    fail_counts: dict,
):
    """统一处理登录过期预警、掉线报警（带 12 小时防刷屏）和恢复通知"""
    now = time.time()

    for platform in sorted(platforms_checked):
        if platform not in PLATFORM_SECRETS:
            continue
        label = PLATFORM_LABELS.get(platform, platform)
        guide = PLATFORM_RENEW_GUIDES.get(platform, "请重新导出登录凭证并更新 GitHub Secrets。")
        expired_key = f"{platform}_expired"
        expiring_key = f"{platform}_expiring"

        # 确定性判断：Rubii JWT 时间本身已经彻底过期
        token_hard_expired = (platform == "rubii" and rubii_remaining is not None and rubii_remaining <= 0)
        reason = platform_auth_failed.get(platform, "")
        if token_hard_expired and not reason:
            reason = "Rubii 登录凭证（accessToken）有效期已结束"

        if reason:
            fail_counts[platform] = fail_counts.get(platform, 0) + 1
            print(f"[{platform}] 登录异常（连续第 {fail_counts[platform]} 次）：{reason}")
            # JWT 明确过期立刻报警；页面检测异常需连续 2 次确认，防止网络波动误报
            if token_hard_expired or fail_counts[platform] >= 2:
                last_alert = float(alerts.get(expired_key, 0))
                if now - last_alert >= ALERT_COOLDOWN_SECONDS:
                    send_wechat(
                        f"⚠️ {label} 登录已失效，请更新凭证",
                        f"监测到 {label} 登录状态失效，当前无法正常抓全角色卡。\n\n"
                        f"异常原因：{reason}\n\n{guide}",
                    )
                    alerts[expired_key] = now
                    alerts.pop(expiring_key, None)
        elif platform in platform_auth_ok:
            if fail_counts.get(platform, 0) > 0:
                fail_counts.pop(platform, None)
            if expired_key in alerts:
                alerts.pop(expired_key, None)
                send_wechat(
                    f"✅ {label} 登录状态已恢复正常",
                    f"{label} 已重新恢复正常登录并继续全天候盯梢。",
                )

    # Rubii 提前 24 小时到期预警
    if "rubii" in platforms_checked and rubii_remaining is not None:
        if 0 < rubii_remaining <= PRE_EXPIRE_NOTICE_SECONDS:
            hours_left = max(1, int(round(rubii_remaining / 3600)))
            last_notice = float(alerts.get("rubii_expiring", 0))
            if "rubii_expired" not in alerts and (now - last_notice >= ALERT_COOLDOWN_SECONDS):
                send_wechat(
                    f"⏰ Rubii 登录将在约 {hours_left} 小时后过期",
                    f"你的 Rubii 小号登录凭证（accessToken）即将在约 {hours_left} 小时后失效，"
                    f"建议提前更新以免漏抓 18+ 时刻。\n\n{PLATFORM_RENEW_GUIDES['rubii']}",
                )
                alerts["rubii_expiring"] = now
        elif rubii_remaining > PRE_EXPIRE_NOTICE_SECONDS and "rubii_expiring" in alerts:
            alerts.pop("rubii_expiring", None)
            send_wechat(
                "✅ Rubii 登录凭证续期成功",
                f"检测到新的 Rubii 登录凭证，距离下次过期还有约 {rubii_remaining / 86400:.1f} 天。",
            )


def main():
    valid_targets = [
        t for t in TARGETS if isinstance(t, dict) and str(t.get("url", "")).strip().startswith("http")
    ]
    if not valid_targets:
        print("错误：请先在 monitor.py 顶部的 TARGETS 中填入真实网址")
        return

    first_run = not os.path.exists(STATE_FILE)
    if first_run:
        old_state = {}
    else:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            old_state = json.load(f)

    old_meta = old_state.get(META_KEY) if isinstance(old_state.get(META_KEY), dict) else {}
    old_alerts = dict(old_meta.get("alerts") or {})
    old_fail_counts = dict(old_meta.get("fail_counts") or {})
    alerts = dict(old_alerts)
    fail_counts = dict(old_fail_counts)

    new_state = dict(old_state)
    changed = False
    startup_summary = []
    newly_added_summary = []
    rubii_r_plus_done = False

    platforms_checked = set()
    platform_auth_failed = {}
    platform_auth_ok = set()

    rubii_remaining = get_rubii_token_remaining()
    if rubii_remaining is not None:
        if rubii_remaining > 0:
            print(f"[rubii] 当前 accessToken 距离过期还有约 {rubii_remaining / 86400:.1f} 天（{rubii_remaining / 3600:.1f} 小时）")
        else:
            print("[rubii] ⚠️ 当前 accessToken 已过期")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        contexts = {}

        for target in valid_targets:
            name = str(target.get("name") or target["url"]).strip()
            platform = str(target.get("platform", "none")).strip().lower()
            url = str(target["url"]).strip()
            platforms_checked.add(platform)

            if platform not in contexts:
                contexts[platform] = create_platform_context(browser, platform)

            page = contexts[platform].new_page()
            auth_failed_reason = ""
            try:
                if platform == "rubii":
                    current_items, extra_note, auth_failed_reason = fetch_rubii_items(
                        page, url, not rubii_r_plus_done
                    )
                    rubii_r_plus_done = True
                elif platform == "lumao":
                    current_items, extra_note, auth_failed_reason = fetch_lumao_items(page, url)
                else:
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(8000)
                    current_items, extra_note = extract_page_links(page, url), ""
            except Exception as e:
                print(f"抓取失败 [{name}] {url}: {e}")
                page.close()
                continue
            page.close()

            if auth_failed_reason:
                platform_auth_failed[platform] = auth_failed_reason
            elif current_items:
                platform_auth_ok.add(platform)

            sample_titles = list(current_items.values())[:5]
            print(f"抓取成功 [{name}]，共 {len(current_items)} 项{extra_note}，示例：{sample_titles}")
            info_line = f"• {name}\n  共 {len(current_items)} 个作品{extra_note}\n  示例：{', '.join(sample_titles[:3]) or '无'}"
            startup_summary.append(info_line)

            # 登录已失效时跳过新卡比对，防止误报或污染基线
            if auth_failed_reason:
                continue

            if first_run:
                new_state[url] = current_items
                changed = True
                continue

            if url not in old_state:
                new_state[url] = current_items
                newly_added_summary.append(info_line)
                changed = True
                continue

            prev_items = old_state.get(url, {})
            added = {k: v for k, v in current_items.items() if k not in prev_items}

            if added:
                msg = f"作者：{name}\n主页：{url}\n\n发现 {len(added)} 条新内容：\n\n" + format_added_lines(added)
                send_wechat(f"【{name}】疑似发新角色卡了！", msg)
                merged = dict(prev_items)
                merged.update(current_items)
                new_state[url] = merged
                changed = True

        for ctx in contexts.values():
            ctx.close()
        browser.close()

    if first_run and startup_summary:
        send_wechat("角色卡监控已启动", "\n\n".join(startup_summary))
    elif newly_added_summary:
        send_wechat("已新增监控目标", "以下新加入的作者已完成首次巡检：\n\n" + "\n\n".join(newly_added_summary))

    handle_auth_alerts(
        platforms_checked,
        platform_auth_failed,
        platform_auth_ok,
        rubii_remaining,
        alerts,
        fail_counts,
    )

    if alerts != old_alerts or fail_counts != old_fail_counts:
        if alerts or fail_counts:
            new_state[META_KEY] = {"alerts": alerts, "fail_counts": fail_counts}
        else:
            new_state.pop(META_KEY, None)
        changed = True

    if changed:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(new_state, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
