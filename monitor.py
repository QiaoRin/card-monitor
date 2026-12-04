import json
import os
from urllib.parse import urljoin
import requests
from playwright.sync_api import sync_playwright

# ================= 你只需要改下面这一块 =================
# 把双引号里的中文替换成你自己的备注名和作者真实主页链接
# platform 填 "rubii" 或 "lumao"（其他不用登录的网站填 "none"）
TARGETS = [
    {
        "name": "越前 - Rubii",
        "platform": "rubii",
        "url": "https://rubii.ai/profile/%E4%B8%8D%E6%B0%94%E4%B8%8D%E6%B0%94__7f720b6f-d689-4b10-bca7-1b5e05871f32",
    },
    {
        "name": "越前 - Lumao",
        "platform": "lumao",
        "url": "https://www.lumao.chat/profile/1786092308217",
    },
]
# ================= 下面的代码全都不用动 =================

PLATFORM_SECRETS = {
    "rubii": ("RUBII_COOKIES", "RUBII_LOCALSTORAGE"),
    "lumao": ("LUMAO_COOKIES", "LUMAO_LOCALSTORAGE"),
}

STATE_FILE = "state.json"
PUSHPLUS_TOKEN = os.environ.get("PUSHPLUS_TOKEN", "").strip()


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
        cookie = {
            "name": str(c["name"]),
            "value": str(c.get("value", "")),
            "domain": str(c["domain"]),
            "path": str(c.get("path", "/")),
            "httpOnly": bool(c.get("httpOnly", False)),
            "secure": bool(c.get("secure", False)),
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


def parse_auth_secret(env_name: str):
    """自动识别密钥格式：[...] 当作 Cookie，{...} 当作 LocalStorage"""
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return [], {}
    try:
        data = json.loads(raw)
    except Exception as e:
        print(f"{env_name} 解析失败，请检查是否完整复制了 JSON: {e}")
        return [], {}

    if isinstance(data, list):
        return clean_cookies(data), {}
    if isinstance(data, dict):
        return [], data
    return [], {}


def create_platform_context(browser, platform: str):
    context = browser.new_context(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    if platform in PLATFORM_SECRETS:
        all_cookies = []
        all_ls = {}
        for env_name in PLATFORM_SECRETS[platform]:
            cookies, ls_data = parse_auth_secret(env_name)
            all_cookies.extend(cookies)
            all_ls.update(ls_data)

        if all_cookies:
            context.add_cookies(all_cookies)
            print(f"[{platform}] 已加载 {len(all_cookies)} 条 Cookie")

        if all_ls:
            ls_json = json.dumps(all_ls, ensure_ascii=False)
            context.add_init_script(f"""
                try {{
                    if (window === window.top && window.location.protocol.startsWith("http")) {{
                        const lsData = {ls_json};
                        for (const [k, v] of Object.entries(lsData)) {{
                            window.localStorage.setItem(k, String(v));
                        }}
                    }}
                }} catch (e) {{}}
            """)
            print(f"[{platform}] 已配置 {len(all_ls)} 条 LocalStorage")
    return context


def fetch_links(page, target_url: str) -> dict:
    page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(8000)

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


def main():
    valid_targets = [
        t for t in TARGETS if isinstance(t, dict) and str(t.get("url", "")).strip().startswith("http")
    ]
    if not valid_targets:
        print("错误：请先在 monitor.py 顶部的 TARGETS 中填入以 http/https 开头的真实网址")
        return

    first_run = not os.path.exists(STATE_FILE)
    if first_run:
        old_state = {}
    else:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            old_state = json.load(f)

    new_state = dict(old_state)
    changed = False
    startup_summary = []
    newly_added_summary = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        contexts = {}

        for target in valid_targets:
            name = str(target.get("name") or target["url"]).strip()
            platform = str(target.get("platform", "none")).strip().lower()
            url = str(target["url"]).strip()

            if platform not in contexts:
                contexts[platform] = create_platform_context(browser, platform)

            page = contexts[platform].new_page()
            try:
                current_links = fetch_links(page, url)
            except Exception as e:
                print(f"抓取失败 [{name}] {url}: {e}")
                page.close()
                continue
            page.close()

            sample_titles = list(current_links.values())[:5]
            print(f"抓取成功 [{name}]，共 {len(current_links)} 个链接，示例：{sample_titles}")
            info_line = f"• {name}\n  共 {len(current_links)} 个链接（示例：{', '.join(sample_titles[:3])}）"
            startup_summary.append(info_line)

            if first_run:
                new_state[url] = current_links
                changed = True
                continue

            if url not in old_state:
                new_state[url] = current_links
                newly_added_summary.append(info_line)
                changed = True
                continue

            prev_links = old_state.get(url, {})
            added = {k: v for k, v in current_links.items() if k not in prev_links}

            if added:
                lines = [f"【{title}】\n{link}" for link, title in added.items()]
                msg = f"作者：{name}\n主页：{url}\n\n发现 {len(added)} 条新内容：\n\n" + "\n\n".join(lines)
                send_wechat(f"【{name}】发新角色卡了！", msg)
                merged = dict(prev_links)
                merged.update(current_links)
                new_state[url] = merged
                changed = True

        for ctx in contexts.values():
            ctx.close()
        browser.close()

    if first_run and startup_summary:
        send_wechat("角色卡监控已启动", "\n\n".join(startup_summary))
    elif newly_added_summary:
        send_wechat("已新增监控目标", "以下新加入的作者已完成首次巡检：\n\n" + "\n\n".join(newly_added_summary))

    if changed:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(new_state, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
