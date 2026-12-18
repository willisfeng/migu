"""抓取 iPanda 与央视「直播中国」景观直播，生成 extra.m3u。

iPanda：官网 22 路公开直播（成都/都江堰 2 个总频道 + 18 个固定机位 +
江苏大丰麋鹿、云南白马雪山 2 路珍稀动物），统一归入 iPanda 分组。
镜头使用可直连的 Ali 镜像，无需登录。

直播中国：从央视网公开目录读取当前在线信号，逐路通过 VDN 接口解析 HLS，
再挑选可直连的 CDN 线路；下线信号自动跳过，数量随平台状态变化。
"""

import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUTPUT = "extra.m3u"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

IPANDA_GROUP = "iPanda"
IPANDA_LOGO = ("https://p2.img.cctvpic.com/photoAlbum/templet/common/"
               "TPTEjtwxdE0E0hk2XE4yFM3D230723/top_H5_logo.png")
CAMERA_HOST = "gcwbndali.v.myalicdn.com"

LANDSCAPE_GROUP = "景观直播"
CATALOG_URL = "https://api.cntv.cn/newList/getMicroLiveChinaList"
CATALOG_HEADERS = {
    "User-Agent": UA,
    "Referer": "https://livechina.cctv.com/",
    "Origin": "https://livechina.cctv.com",
}
VDN_API = "https://vdn.live.cntv.cn/api2/live.do"
PLAY_CDN_HOSTS = [
    "gctxyc.liveplay.myqcloud.com",
    "gcalic.v.myalicdn.com",
    "gccncc.v.wscdns.com",
]
MAX_WORKERS = 8

# 18 个固定机位 + 2 个总频道 + 2 路珍稀动物 = 22 路
IPANDA_CHANNELS = [
    ("成都基地 24小时", "ipanda"),
    ("成都·成年园A", "xiongmao01"),
    ("成都·成年园B", "xiongmao02"),
    ("成都·六号别墅A", "xiongmao03"),
    ("成都·六号别墅B", "xiongmao04"),
    ("成都·幼儿园A", "xiongmao05"),
    ("成都·幼儿园B", "xiongmao06"),
    ("成都·母子园A", "xiongmao07"),
    ("成都·母子园B", "xiongmao08"),
    ("成都·一号别墅A", "xiongmao09"),
    ("成都·一号别墅B", "xiongmao10"),
    ("都江堰 24小时", "ipanda1000"),
    ("都江堰·吉福A", "xiongmao11"),
    ("都江堰·瑞喜、乔怡A", "xiongmao12"),
    ("都江堰·新乔", "xiongmao13"),
    ("都江堰·青灵", "xiongmao14"),
    ("都江堰·优悠", "xiongmao15"),
    ("都江堰·瑞喜、乔怡B", "xiongmao16"),
    ("都江堰·吉福B", "xiongmao18"),
    ("都江堰·春野、秋野", "xiongmao20"),
    ("江苏大丰麋鹿国家级自然保护区", "xiongmao23"),
    ("云南白马雪山自然保护区", "xiongmao24"),
]


def ipanda_url(channel):
    return f"https://{CAMERA_HOST}/gcwbnd/{channel}_2/index.m3u8"


def build_ipanda():
    channels = []
    for name, channel in IPANDA_CHANNELS:
        channels.append({
            "name": name,
            "url": ipanda_url(channel),
            "tvg_id": f"ipanda-{channel}",
            "group": IPANDA_GROUP,
            "logo": IPANDA_LOGO,
        })
    return channels


def fetch_catalog():
    """读取央视直播中国目录，只保留当前有在线信号的频道。"""
    rows = []
    seen = set()
    for page in (1, 2):
        url = (f"{CATALOG_URL}?region=&serviceId=livechina"
               f"&p={page}&n=100&t=json")
        try:
            payload = requests.get(url, headers=CATALOG_HEADERS, timeout=20).json()
        except Exception as exc:
            print(f"[警告] 直播中国目录第 {page} 页读取失败：{exc}")
            continue
        if int(payload.get("code") or 0) != 200 or not isinstance(payload.get("data"), list):
            print(f"[警告] 直播中国目录第 {page} 页返回异常")
            continue
        for item in payload["data"]:
            region = str(item.get("region") or "").strip()
            for signal in item.get("signalList") or []:
                cid = str(signal.get("channelId") or "").strip()
                name = str(signal.get("name") or item.get("title") or "").strip()
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cid) or not name or cid in seen:
                    continue
                seen.add(cid)
                logo = str(signal.get("showImage") or "").strip()
                if logo.startswith("http://"):
                    logo = "https://" + logo[len("http://"):]
                rows.append({"id": cid, "name": f"{region}｜{name}", "logo": logo})
    return rows


def resolve_landscape(row):
    """通过 VDN 接口取 HLS，并挑选一条当前可直连的 CDN 线路。"""
    cid = row["id"]
    try:
        url = f"{VDN_API}?channel=pa://cctv_p2p_hd{cid}&client=html5"
        data = requests.get(url, headers=CATALOG_HEADERS, timeout=12).json()
    except Exception as exc:
        return None, f"{row['name']} VDN 请求失败：{exc}"

    if str(data.get("ack")) != "yes":
        return None, f"{row['name']} 当前不在线（{data.get('tip_msg') or '无信号'}）"

    hls_url = (data.get("hls_url") or {}).get("hls1") or ""
    if not hls_url.startswith("http"):
        return None, f"{row['name']} 接口未返回 HLS"

    for host in PLAY_CDN_HOSTS:
        candidate = re.sub(r"^https?://[^/]+/", f"https://{host}/", hls_url)
        try:
            resp = requests.get(candidate, headers=CATALOG_HEADERS, timeout=10)
            if resp.status_code == 200 and "#EXTM3U" in resp.text[:200]:
                return {
                    "name": row["name"],
                    "url": candidate,
                    "tvg_id": f"livechina-{cid}",
                    "group": LANDSCAPE_GROUP,
                    "logo": row["logo"],
                }, None
        except Exception:
            continue
    return None, f"{row['name']} 所有 CDN 线路均不可用"


def build_landscape():
    rows = fetch_catalog()
    print(f"直播中国目录：{len(rows)} 个当前在线信号，开始解析播放地址...")
    channels = []
    failures = []
    with ThreadPoolExecutor(MAX_WORKERS) as pool:
        futures = [pool.submit(resolve_landscape, row) for row in rows]
        for future in as_completed(futures):
            channel, error = future.result()
            if channel:
                channels.append(channel)
            elif error:
                failures.append(error)
    channels.sort(key=lambda c: c["name"])
    print(f"直播中国：成功 {len(channels)} 路，跳过 {len(failures)} 路")
    for message in failures[:10]:
        print(f"  - {message}")
    return channels


def write_m3u(channels):
    lines = ["#EXTM3U", ""]
    for channel in channels:
        logo = ' tvg-logo="{}"'.format(channel["logo"]) if channel["logo"] else ""
        lines.append(
            f'#EXTINF:-1 tvg-id="{channel["tvg_id"]}" '
            f'tvg-name="{channel["name"]}"{logo} '
            f'group-title="{channel["group"]}",{channel["name"]}'
        )
        lines.append(channel["url"])
        lines.append("")
    with open(OUTPUT, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    print(f"已生成 {OUTPUT}，共 {len(channels)} 个频道")


def main():
    channels = build_ipanda()
    print(f"iPanda：{len(channels)} 路")
    try:
        channels.extend(build_landscape())
    except Exception as exc:
        print(f"[警告] 景观直播抓取失败，不影响 iPanda：{exc}")
    write_m3u(channels)


if __name__ == "__main__":
    main()
