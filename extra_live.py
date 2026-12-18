"""抓取 iPanda 与央视「直播中国」景观直播，生成 extra.m3u。

iPanda：官网 22 路公开直播（成都/都江堰 2 个总频道 + 18 个固定机位 +
江苏大丰麋鹿、云南白马雪山 2 路珍稀动物），统一归入 iPanda 分组。
镜头使用可直连的 Ali 镜像，无需登录。

直播中国：从央视网公开目录读取当前在线信号，逐路通过 VDN 接口解析 HLS，
再挑选可直连的 CDN 线路；下线信号自动跳过，数量随平台状态变化。
"""

import re
import sys
import time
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
DRAMA_GROUP = "电视剧轮播"
MOVIE_GROUP = "影视"

# 影视轮播：来自公开 vbskycn/iptv4 列表的虎牙影视「一起看」轮播。
# 剧集归入「电视剧轮播」，电影归入「影视」；动态抓取、按房间号去重，
# 不可用的自动跳过。
ROTATION_SOURCES = [
    "https://gh-proxy.com/https://raw.githubusercontent.com/vbskycn/iptv/master/tv/iptv4.m3u",
    "https://raw.githubusercontent.com/vbskycn/iptv/master/tv/iptv4.m3u",
    "https://cdn.jsdelivr.net/gh/vbskycn/iptv@master/tv/iptv4.m3u",
]
# YY 轮播源：补充 vbskycn 列表里没有的三国演义 94 版（YY 源只有 540p）
YY_ROTATION_SOURCES = [
    "https://gh-proxy.com/https://raw.githubusercontent.com/peterHchina/iptv/master/yylunbo.m3u",
    "https://raw.githubusercontent.com/peterHchina/iptv/master/yylunbo.m3u",
    "https://cdn.jsdelivr.net/gh/peterHchina/iptv@master/yylunbo.m3u",
]
# 固定高清源：暂无「高清 + 纯画面」的新三国源。
# 虎牙 1080p 房间带主播出镜，YY 纯轮播只有 540p，均不符合要求，故不写入。
# 如找到合适源，按 {"name":..., "url":..., "group": DRAMA_GROUP} 格式加入即可。
FIXED_HD_SOURCES = []
DRAMA_KEYWORDS = [
    "倚天屠龙记", "刑事侦缉", "创世纪", "大唐双龙传", "大时代", "妙手仁心",
    "寻秦记", "封神榜", "射雕英雄传", "扫黄先锋", "无心法师", "楚汉骄雄",
    "法政先锋", "法证先锋", "洗冤录", "西游记2", "金枝欲孽", "鉴证实录",
    "陀枪师姐", "鹿鼎记", "金庸武侠", "笑看风云", "野蛮亲家", "寻秦",
    "三国演义",
]
# YY 源里非完整剧集的同名内容，不纳入电视剧轮播
ROTATION_NAME_EXCLUDES = ["易中天", "吕布"]

CATALOG_URL = "https://api.cntv.cn/newList/getMicroLiveChinaList"
CATALOG_HEADERS = {
    "User-Agent": UA,
    "Referer": "https://livechina.cctv.com/",
    "Origin": "https://livechina.cctv.com",
}
# VDN v3 下发的实际播放域名：/livechina/<频道ID>/index.m3u8 直接就是 media playlist，
# 分片同域名，无需 auth-key。api2/live.do 返回的是旧 CDN，二级清单会连接重置（播不了）。
HLSLIVE_HOSTS = [
    "hlslive1-txy-21.live.cntv.cn",
    "hlslive1-bd-21.a.bdydns.com",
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


# iPanda 备用 CDN 主机：主清单 + 单变体清单按此顺序尝试
IPANDA_HOSTS = [
    CAMERA_HOST,
    "gcwbndtxy.liveplay.myqcloud.com",
    "gcwbndbd.a.bdydns.com",
    "gcwbndcnc.v.wscdns.com",
    "gcwbndks.v.kcdnvip.com",
]
IPANDA_HEADERS = {"User-Agent": UA, "Referer": "https://live.ipanda.com/"}


def _get(url, tries=2):
    for _ in range(tries):
        try:
            response = requests.get(url, headers=IPANDA_HEADERS, timeout=6)
            if response.status_code == 200:
                return response
        except Exception:
            pass
        time.sleep(0.2)
    return None


def ipanda_url(channel):
    """把每个频道解析成【单一】直连媒体清单。

    两个「24小时」总频道的主清单含 4 个画质变体，很多播放器会把每个变体
    当成独立「源」列出，表现为重复频道。这里在生成时选出最高的 720p 变体，
    只写一条直链；解析失败时回退到主清单（仍只有一条）。
    """
    from urllib.parse import urljoin

    for host in IPANDA_HOSTS:
        master = f"https://{host}/gcwbnd/{channel}_2/index.m3u8"
        resp = _get(master)
        if not resp or "#EXTM3U" not in resp.text:
            continue
        if "#EXT-X-STREAM-INF" not in resp.text:
            if "#EXTINF" in resp.text:
                return master  # 本身就是单变体媒体清单
            continue
        # 选分辨率最高的变体
        lines = resp.text.replace("\r", "").split("\n")
        best_uri, best_px = None, -1
        for i, line in enumerate(lines):
            if not line.startswith("#EXT-X-STREAM-INF"):
                continue
            res = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
            px = int(res.group(1)) * int(res.group(2)) if res else 0
            uri = next(
                (lines[j].strip() for j in range(i + 1, len(lines))
                 if lines[j].strip() and not lines[j].startswith("#")),
                None,
            )
            if uri and px > best_px:
                best_uri, best_px = uri, px
        if best_uri:
            variant = urljoin(master, best_uri)
            vresp = _get(variant)
            if vresp and "#EXTINF" in vresp.text and "#EXT-X-STREAM-INF" not in vresp.text:
                return variant
    # 全部解析失败：回退到默认主机主清单（仍只写一条，不会重复）
    return f"https://{CAMERA_HOST}/gcwbnd/{channel}_2/index.m3u8"


def build_ipanda():
    # 每个频道要试多个 CDN 主机，串行会很慢；并发解析后再按原顺序输出
    with ThreadPoolExecutor(MAX_WORKERS) as pool:
        futures = {pool.submit(ipanda_url, channel): (name, channel)
                   for name, channel in IPANDA_CHANNELS}
        resolved = {}
        for future in as_completed(futures):
            channel = futures[future][1]
            resolved[channel] = future.result()
    channels = []
    for name, channel in IPANDA_CHANNELS:
        channels.append({
            "name": name,
            "url": resolved[channel],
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
    """用 VDN v3 的 hlslive 直链：/<频道ID>/index.m3u8 即完整媒体清单，无需鉴权。"""
    cid = row["id"]
    for host in HLSLIVE_HOSTS:
        candidate = f"https://{host}/livechina/{cid}/index.m3u8"
        try:
            resp = requests.get(candidate, headers=CATALOG_HEADERS, timeout=10)
            # 必须是带分片的 media playlist（含 #EXTINF），纯主清单/占位不算可用
            if (resp.status_code == 200 and "#EXTM3U" in resp.text[:100]
                    and "#EXTINF" in resp.text):
                return {
                    "name": row["name"],
                    "url": candidate,
                    "tvg_id": f"livechina-{cid}",
                    "group": LANDSCAPE_GROUP,
                    "logo": row["logo"],
                }, None
        except Exception:
            continue
    return None, f"{row['name']} 所有 hlslive 线路均不可用"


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


def fetch_rotation_rows():
    """从公开源抓取影视轮播频道，按名称分为剧集/电影两类。

    剧集 -> 电视剧轮播；电影 -> 影视。按「来源+房间号」去重，
    避免同一直播重复出现。虎牙源覆盖常规剧集，YY 源补充三国演义。
    """
    rows = []
    seen_rooms = set()

    def add_row(name, url, source):
        room = re.search(r"/(?:huya|yy)/(\d+)", url)
        room_id = f"{source}-{room.group(1) if room else url}"
        if room_id in seen_rooms:
            return
        if any(ex in name for ex in ROTATION_NAME_EXCLUDES):
            return
        if any(kw in name for kw in DRAMA_KEYWORDS):
            group = DRAMA_GROUP
        elif "电影" in name or "影" in name:
            group = MOVIE_GROUP
        else:
            return
        seen_rooms.add(room_id)
        rows.append({"name": name, "url": url, "group": group})

    def read_source(urls, marker):
        text = None
        for url in urls:
            try:
                resp = requests.get(url, headers={"User-Agent": UA}, timeout=30)
                if resp.status_code == 200 and len(resp.content) > 10000:
                    text = resp.text
                    break
            except Exception as exc:
                print(f"[提示] 影视轮播源 {url.split('/')[2]} 不可用：{exc}")
        if not text:
            return
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if not line.startswith("#EXTINF"):
                continue
            name_match = re.search(r",([^,]+)$", line)
            name = name_match.group(1).strip() if name_match else ""
            url = lines[i + 1].strip() if i + 1 < len(lines) else ""
            if not url.startswith("http") or marker not in url:
                continue
            add_row(name, url, "huya" if marker == "metshop.top/huya" else "yy")

    read_source(ROTATION_SOURCES, "metshop.top/huya")
    read_source(YY_ROTATION_SOURCES, "ottiptv.cc/yy")

    # 固定高清源优先：按房间号去重后插到最前，确保稳定的 1080p 版本
    room_ids = {r["url"] for r in rows}
    for row in FIXED_HD_SOURCES:
        if row["url"] not in room_ids:
            rows.insert(0, dict(row))
    return rows


def resolve_rotation(row):
    """验证轮播源当前可播放（返回 video/* 即视为可用）。

    第三方代理对高频请求会临时返回 403，加退避重试避免误判为下线。
    """
    last = ""
    for attempt in range(2):
        try:
            resp = requests.get(
                row["url"], headers={"User-Agent": UA}, timeout=10, stream=True
            )
            content_type = resp.headers.get("Content-Type", "")
            ok = resp.status_code == 200 and (
                "video" in content_type or "flv" in content_type or "octet" in content_type
            )
            resp.close()
            if ok:
                prefix = "movie" if row["group"] == MOVIE_GROUP else "drama"
                return {
                    "name": row["name"],
                    "url": row["url"],
                    "tvg_id": prefix + "-" + re.sub(r"\W+", "", row["name"]),
                    "group": row["group"],
                    "logo": "",
                }, None
            last = f"{resp.status_code} {content_type[:20]}"
        except Exception as exc:
            last = str(exc)[:40]
        time.sleep(0.3 * (attempt + 1))
    return None, f"{row['name']} 当前不可用（{last}）"


def build_rotation():
    rows = fetch_rotation_rows()
    drama_rows = [r for r in rows if r["group"] == DRAMA_GROUP]
    movie_rows = [r for r in rows if r["group"] == MOVIE_GROUP]
    if not rows:
        print("影视轮播：未获取到频道")
        return []
    print(f"影视轮播：剧集 {len(drama_rows)} + 电影 {len(movie_rows)} 个候选，开始验证...")
    channels = []
    failures = []
    with ThreadPoolExecutor(8) as pool:
        futures = [pool.submit(resolve_rotation, row) for row in rows]
        for future in as_completed(futures):
            channel, error = future.result()
            if channel:
                channels.append(channel)
            elif error:
                failures.append(error)
    channels.sort(key=lambda c: (c["group"], c["name"]))
    ok_drama = sum(1 for c in channels if c["group"] == DRAMA_GROUP)
    ok_movie = sum(1 for c in channels if c["group"] == MOVIE_GROUP)
    print(f"影视轮播：剧集 {ok_drama} 路、电影 {ok_movie} 路成功，跳过 {len(failures)} 路")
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
    try:
        channels.extend(build_rotation())
    except Exception as exc:
        print(f"[警告] 影视轮播抓取失败，不影响其它分组：{exc}")
    write_m3u(channels)


if __name__ == "__main__":
    main()
