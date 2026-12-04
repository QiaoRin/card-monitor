import json
import os
from urllib.parse import urljoin
import requests
from playwright.sync_api import sync_playwright

# 把下面两行双引号里的内容，替换成作者真实的主页链接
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


def fetch_links(page, target_url: str) -> dict:
    """用无头浏览器打开页面，等待动态内容渲染后提取所有有效链接"""
    page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(8000)  # 等待 8 秒让 Rubii 等动态页面把角色卡加载出来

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
        print("错误：请先在 monitor.py 的 URLS 里填入以 http/https 开头的真实网址")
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
        page = context.new_page()

        for url in valid_urls:
            try:
                current_links = fetch_links(page, url)
            except Exception as e:
                print(f"抓取失败 {url}: {e}")
                continue

            print(f"抓取成功 {url}，共发现 {len(current_links)} 个链接")
            startup_summary.append(f"• {url}\n  检测到 {len(current_links)} 个页面链接")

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
        send_wechat("角色卡监控已启动", "首次巡检完成：\n\n" + "\n".join(startup_summary))

    if changed:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(new_state, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
