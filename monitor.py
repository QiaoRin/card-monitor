import json
import os
from urllib.parse import urljoin
import requests
from playwright.sync_api import sync_playwright

# 把下面双引号里的内容替换成作者真实的主页链接
URLS = [
    "https://rubii.ai/profile/%E4%B8%8D%E6%B0%94%E4%B8%8D%E6%B0%94__7f720b6f-d689-4b10-bca7-1b5e05871f32",
    "https://www.lumao.chat/profile/1786092308217",
]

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


def load_rubii_cookies() -> list:
    """将 Cookie-Editor 导出的 JSON 转换为 Playwright 标准格式"""
    raw = os.environ.get("RUBII_COOKIES", "").strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except Exception as e:
        print(f"RUBII_COOKIES 解析失败，请检查是否完整复制了 JSON: {e}")
        return []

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


def load_rubii_localstorage() -> dict:
    """可选：读取 Rubii 的 LocalStorage 登录态或 18+ 偏好"""
    raw = os.environ.get("RUBII_LOCALSTORAGE", "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        print(f"RUBII_LOCALSTORAGE 解析失败: {e}")
        return {}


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
    valid_urls = [u.strip() for u in URLS if u.strip().startswith("http")]
    if not valid_urls:
        print("错误：请先在 monitor.py 的 URLS 里填入真实网址")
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

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )

        cookies = load_rubii_cookies()
        if cookies:
            context.add_cookies(cookies)
            print(f"已加载 {len(cookies)} 条 Rubii Cookie")

        ls_data = load_rubii_localstorage()
        if ls_data:
            ls_json = json.dumps(ls_data, ensure_ascii=False)
            context.add_init_script(f"""
                if (window.location.hostname.includes("rubii")) {{
                    const lsData = {ls_json};
                    for (const [k, v] of Object.entries(lsData)) {{
                        window.localStorage.setItem(k, String(v));
                    }}
                }}
            """)
            print(f"已配置 {len(ls_data)} 条 Rubii LocalStorage")

        page = context.new_page()

        for url in valid_urls:
            try:
                current_links = fetch_links(page, url)
            except Exception as e:
                print(f"抓取失败 {url}: {e}")
                continue

            print(f"抓取成功 {url}，共发现 {len(current_links)} 个链接")
            sample_titles = list(current_links.values())[:6]
            print("部分抓取标题预览:", sample_titles)
            startup_summary.append(
                f"• {url}\n  共 {len(current_links)} 个链接\n  示例：{', '.join(sample_titles[:4])}"
            )

            if first_run or url not in old_state:
                new_state[url] = current_links
                changed = True
                continue

            prev_links = old_state.get(url, {})
            added = {k: v for k, v in current_links.items() if k not in prev_links}

            if added:
                lines = [f"【{title}】\n{link}" for link, title in added.items()]
                msg = f"监测主页：{url}\n\n发现 {len(added)} 条新内容：\n\n" + "\n\n".join(lines)
                send_wechat("作者疑似发新角色卡了！", msg)
                merged = dict(prev_links)
                merged.update(current_links)
                new_state[url] = merged
                changed = True

        browser.close()

    if first_run and startup_summary:
        send_wechat("角色卡监控已启动（已载入登录态）", "\n\n".join(startup_summary))

    if changed:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(new_state, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
