"""抓取 SkylineWebcams 在线摄像头直播，生成 skyline.m3u。

SkylineWebcams 的 HLS 地址 hd-auth.skylinewebcams.com/live.m3u8?a=<token>
中 token 由详情页动态下发且闲置约 1 分钟即失效，无法静态写进 m3u。
因此 m3u 里保存的是动态中转 Worker（skyline_worker.js）的固定地址：
    https://<SKYLINE_WORKER>/?p=<url编码的摄像头详情页路径>
播放器请求时由 Worker 实时抓取详情页、换新 token 并 302 跳转到真实流。

需设置环境变量 SKYLINE_WORKER 为已部署的 Worker 地址；未设置时输出空列表，
避免把短时效死链写进最终 m3u。抓取阶段仍逐个验证 m3u8 含分片以剔除离线摄像头。
"""

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUTPUT = "skyline.m3u"
BASE = "https://www.skylinewebcams.com"
STREAM_BASE = "https://hd-auth.skylinewebcams.com/"
WORKER = os.environ.get("SKYLINE_WORKER", "").strip().rstrip("/")
GROUP = "SkylineWebcams"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0")
HEADERS = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9", "Referer": BASE + "/"}

# 在线摄像头列表页（首页、全部、顶级、最新），合并去重
LIST_PATHS = [
    "/zh.html",
    "/zh/webcam.html",
    "/zh/top-live-cams.html",
    "/zh/new-livecams.html",
]
MAX_WORKERS = 10


def _get(url, timeout=12):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        if r.status_code == 200:
            return r.text
    except Exception:
        pass
    return ""


def collect_candidates():
    """从各在线列表页提取 (详情页路径, (频道名, 中文国家名))。"""
    found = {}
    for path in LIST_PATHS:
        html = _get(BASE + path, timeout=20)
        for card in html.split('<div class="cam">')[1:]:
            m = re.search(r'class="cam-title" href="([^"]+)"[^>]*>([^<]+)</a>', card)
            if not m:
                continue
            href, name = m.group(1), m.group(2).strip()
            if not href.startswith("/") or href.count("/") < 6 or href in found:
                continue
            country = re.search(r'class="meta">\s*<a[^>]*>([^<]+)</a>', card)
            found[href] = (name, country.group(1).strip() if country else "")
    print(f"SkylineWebcams：收集到 {len(found)} 个候选摄像头")
    return found


def resolve_candidate(item):
    path, (name, country) = item
    detail = _get(BASE + path)
    m = re.search(r'source:\s*"(livee\.m3u8\?a=[^"]+)"', detail)
    if not m:
        return None, f"{name} 无直播源（可能已下线）"
    stream_url = STREAM_BASE + m.group(1).replace("livee.", "live.")
    playlist = _get(stream_url)
    if "#EXTM3U" not in playlist[:100] or "#EXTINF" not in playlist:
        return None, f"{name} 播放列表不可用"
    title = f"{country}｜{name}" if country else name
    return {
        "name": title,
        "url": f"{WORKER}/?p={quote(path, safe='')}",
        "tvg_id": "skyline-" + re.sub(r"\W+", "", path),
        "group": GROUP,
        "logo": "",
    }, None


def main():
    if not WORKER:
        with open(OUTPUT, "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
        print("SkylineWebcams：未设置 SKYLINE_WORKER，跳过（需先部署 skyline_worker.js）")
        return
    candidates = collect_candidates()
    channels, failures = [], []
    with ThreadPoolExecutor(MAX_WORKERS) as pool:
        futures = [pool.submit(resolve_candidate, item) for item in candidates.items()]
        for future in as_completed(futures):
            channel, error = future.result()
            if channel:
                channels.append(channel)
            elif error:
                failures.append(error)
    channels.sort(key=lambda c: c["name"])
    lines = ["#EXTM3U", ""]
    for ch in channels:
        lines.append(
            f'#EXTINF:-1 tvg-id="{ch["tvg_id"]}" tvg-name="{ch["name"]}" '
            f'group-title="{ch["group"]}",{ch["name"]}'
        )
        lines.append(ch["url"])
        lines.append("")
    with open(OUTPUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"SkylineWebcams：成功 {len(channels)} 路，跳过 {len(failures)} 路 -> {OUTPUT}")
    for message in failures[:10]:
        print("  -", message)


if __name__ == "__main__":
    main()
