"""抓取 SkylineWebcams 在线摄像头直播，生成 skyline.m3u。

SkylineWebcams 的 HLS 地址 hd-auth.skylinewebcams.com/live.m3u8?a=<token>
中 token 由详情页动态下发且闲置约 1 分钟即失效，无法静态写进 m3u。
因此 m3u 里保存的是动态中转 Worker（skyline_worker.js）的固定地址：
    https://<SKYLINE_WORKER>/?p=<url编码的摄像头详情页路径>
播放器请求时由 Worker 实时抓取详情页、换新 token 并 302 跳转到真实流；
若摄像头已下线，Worker 返回 404，播放器跳过即可。

只需设置环境变量 SKYLINE_WORKER 为已部署的 Worker 地址；未设置时输出空列表。
摄像头清单直接取自官网在线列表页（约 4 个请求），不逐个访问详情页，
避免在 GitHub Actions 海外 runner 上因大量并发请求被限流导致频道数偏少。
"""

import json
import os
import re
import sys
from urllib.parse import quote

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUTPUT = "skyline.m3u"
BASE = "https://www.skylinewebcams.com"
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


def _get(url, timeout=15):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        if r.status_code == 200:
            return r.text
    except Exception:
        pass
    return ""


def _get_via_apipost(url):
    """直连列表页失败时的兜底（与 skyline_worker.js 同款 apipost 代理）。"""
    hp = [{"description": "", "field_type": "string", "is_checked": 1,
           "key": k, "value": v, "not_None": 1, "schema": {"type": "string"}, "param_id": "h_" + k}
          for k, v in HEADERS.items()]
    body = {
        "option": {
            "scene": "http_request", "lang": "zh-cn", "globals": {},
            "project": {"request": {"header": {"parameter": hp}, "query": {"parameter": []},
                        "body": {"parameter": []}, "cookie": {"parameter": []},
                        "auth": {"type": "noauth"}, "pre_tasks": [], "post_tasks": []}},
            "collection": [{"target_id": "3c5fd6a9786002", "target_type": "api", "parent_id": "0",
                            "name": "M", "method": "GET", "protocol": "http/1.1", "url": url,
                            "request": {"header": {"parameter": hp},
                            "query": {"parameter": [], "query_add_equal": 1},
                            "body": {"mode": "None", "parameter": []},
                            "cookie": {"parameter": []}, "restful": {"parameter": []},
                            "auth": {"type": "inherit"}, "pre_tasks": [], "post_tasks": []},
                            "parents": []}],
        },
        "test_events": [{"type": "api", "data": {"target_id": "3c5fd6a9786002",
                        "project_id": "57a21612a051000", "parent_id": "0", "target_type": "api"}}],
    }
    ah = {"content-type": "application/json", "Referer": "https://workspace.apipost.net/guest/apis"}
    for _ in range(3):
        try:
            resp = requests.post("https://workspace.apipost.net/proxy/v2/http", headers=ah,
                                 data=json.dumps(body, separators=(",", ":")), timeout=25).json()
            r = resp["data"]["data"].get("response")
            if r and r.get("status") == "OK":
                return r.get("body", "")
        except Exception:
            pass
    return ""


def _get_list(path):
    text = _get(BASE + path)
    return text if '<div class="cam">' in text else _get_via_apipost(BASE + path)


def collect_candidates():
    """从各在线列表页提取 {详情页路径: (频道名, 中文国家名)}。"""
    found = {}
    for path in LIST_PATHS:
        html = _get_list(path)
        for card in html.split('<div class="cam">')[1:]:
            m = re.search(r'class="cam-title" href="([^"]+)"[^>]*>([^<]+)</a>', card)
            if not m:
                continue
            href, name = m.group(1), m.group(2).strip()
            if not href.startswith("/") or href.count("/") < 6 or href in found:
                continue
            country = re.search(r'class="meta">\s*<a[^>]*>([^<]+)</a>', card)
            found[href] = (name, country.group(1).strip() if country else "")
        print(f"  {path}: 累计 {len(found)} 个", flush=True)
    return found


def main():
    if not WORKER:
        with open(OUTPUT, "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
        print("SkylineWebcams：未设置 SKYLINE_WORKER，跳过（需先部署 skyline_worker.js）")
        return
    candidates = collect_candidates()
    channels = []
    for path, (name, country) in candidates.items():
        title = f"{country}｜{name}" if country else name
        channels.append({
            "name": title,
            "url": f"{WORKER}/?p={quote(path, safe='')}",
            "tvg_id": "skyline-" + re.sub(r"\W+", "", path),
        })
    channels.sort(key=lambda c: c["name"])
    lines = ["#EXTM3U", ""]
    for ch in channels:
        lines.append(
            f'#EXTINF:-1 tvg-id="{ch["tvg_id"]}" tvg-name="{ch["name"]}" '
            f'group-title="{GROUP}",{ch["name"]}'
        )
        lines.append(ch["url"])
        lines.append("")
    with open(OUTPUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"SkylineWebcams：生成 {len(channels)} 路 -> {OUTPUT}")


if __name__ == "__main__":
    main()
