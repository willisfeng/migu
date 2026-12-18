# -*- coding: utf-8 -*-
import re

# ====================== 配置 ======================
input_file = "mig.m3u"           # 你的原始文件
extra_file = "extra.m3u"         # iPanda / 景观直播
output_full = "migu.m3u"         # 完整排序文件（频道名不动）
output_cctv = "cctv.migu.m3u"    # 只包含央视的文件（频道名简化）

# 「其它」细化分类：按顺序匹配频道名，命中即归类；都不命中归入「地方」
OTHER_GROUP_RULES = [
    ("教育", ["CETV", "教育", "教科", "科教"]),
    ("少儿", ["卡通", "动画", "少儿", "儿童"]),
    ("体育", ["体育", "赛事", "体坛", "联赛", "钓鱼", "垂钓", "武术"]),
    ("影视", ["电影", "影视", "影迷", "放映厅", "剧场", "电视剧"]),
    ("新闻", ["新闻", "资讯"]),
    ("纪实", ["纪录", "纪实", "探索", "旅游", "书画", "梨园", "戏曲", "秦腔", "特产", "乡途"]),
    ("财经", ["财经", "财富"]),
]

GROUP_PRIORITY = {
    "央视": 0, "卫视": 1,
    "新闻": 2, "体育": 3, "影视": 4, "少儿": 5,
    "教育": 6, "纪实": 7, "财经": 8, "地方": 9,
    "iPanda": 10, "景观直播": 11, "其它": 12,
}
# =================================================


def classify_other(name):
    """按频道名关键词给原「其它」分组细分，无匹配则归入「地方」。"""
    upper = name.upper()
    for group, keywords in OTHER_GROUP_RULES:
        for keyword in keywords:
            if (keyword.upper() if keyword.isascii() else keyword) in (upper if keyword.isascii() else name):
                return group
    return "地方"

def parse_m3u(content):
    channels = []
    lines = content.strip().splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXTINF:"):
            extinf = line
            url = ""
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("#EXTINF:"):
                if lines[i].strip() and not lines[i].strip().startswith("#"):
                    url = lines[i].strip()
                i += 1
            if url:
                channels.append((extinf, url))
            continue
        i += 1
    return channels


def force_https(url):
    """播放地址强制 https。

    咪咕 gslbmgsplive 是 GSLB 调度域名：http 会被 302 到 :8080 明文端口，
    播放器按原域名解析子列表会拿到 661 → ExoPlayer error_code_io_bad_status 2004。
    https 才会被调度到 :443 标准端口。
    """
    if url.startswith("http://"):
        return "https://" + url[len("http://"):]
    return url


def get_group_priority_and_key(extinf):
    name_match = re.search(r',(.+?)$', extinf)
    name = name_match.group(1).strip() if name_match else ""
    group_match = re.search(r'group-title="([^"]+)"', extinf)
    original_group = group_match.group(1).strip() if group_match else ""

    if original_group in ("iPanda", "景观直播"):
        group = original_group
    elif "央视" in extinf or any(c in name.upper() for c in ["CCTV", "CGTN"]):
        group = "央视"
    elif "卫视" in extinf or "卫视" in name:
        group = "卫视"
    elif original_group in GROUP_PRIORITY and original_group not in ("其它",):
        # 已经分好的细分分组（重复运行时保持不回退）
        group = original_group
    else:
        group = classify_other(name)

    priority = GROUP_PRIORITY.get(group, 99)

    if group == "央视":
        num_match = re.search(r'CCTV(\d+)', name)
        if num_match:
            num = int(num_match.group(1))
            sort_key = (0, num, name)
        elif "CGTN" in name:
            sort_key = (1, 0, name)
        elif any(x in name for x in ["欧洲", "美洲"]):
            sort_key = (2, 0, name)
        else:
            sort_key = (3, 0, name)
    else:
        sort_key = (0, 0, name)

    return (priority, *sort_key), group


def is_cctv_channel(extinf):
    """严格只保留 CCTV1 ~ CCTV17"""
    name_match = re.search(r',(.+?)$', extinf)
    name = name_match.group(1).strip() if name_match else ""
    
    exclude_keywords = ["美洲", "欧洲", "CGTN", "老故事", "发现之旅", "中学生"]
    
    if any(kw in name for kw in exclude_keywords):
        return False
    
    # 只保留带数字的 CCTV 频道
    return bool(re.search(r'CCTV\d+', name))


def update_group_title(extinf, new_group):
    """正确插入 group-title"""
    extinf = re.sub(r'\s*group-title="[^"]*"', '', extinf)
    if ',' in extinf:
        parts = extinf.rsplit(',', 1)
        if len(parts) == 2:
            extinf = f'{parts[0].strip()},group-title="{new_group}",{parts[1].strip()}'
    return extinf.strip()


def simplify_cctv_name(extinf):
    """在央视专用文件中，同时简化 tvg-id、tvg-name 和显示名称"""
    # 提取原始名称
    name_match = re.search(r',(.+?)$', extinf)
    if not name_match:
        return extinf
    
    old_name = name_match.group(1).strip()
    
    # 提取 CCTV + 数字 + 可选的 +
    match = re.search(r'(CCTV\d+\+?)', old_name)
    if not match:
        return extinf
    
    new_name = match.group(1)   # 例如: CCTV5 或 CCTV5+
    
    # 同时修改 tvg-id、tvg-name 和显示名称
    extinf = re.sub(r'tvg-id="[^"]*"', f'tvg-id="{new_name}"', extinf)
    extinf = re.sub(r'tvg-name="[^"]*"', f'tvg-name="{new_name}"', extinf)
    
    # 修改显示名称（逗号后面的部分）
    extinf = re.sub(r',.+?$', f',{new_name}', extinf)
    
    return extinf


def read_input():
    """合并咪咕原始输出与 extra.m3u（iPanda / 景观直播）。"""
    import os
    if os.path.exists(input_file):
        with open(input_file, "r", encoding="utf-8") as f:
            content = f.read()
    elif os.path.exists(output_full):
        print(f"[提示] 未找到 {input_file}，改用 {output_full} 就地修复")
        with open(output_full, "r", encoding="utf-8") as f:
            content = f.read()
    else:
        raise FileNotFoundError(f"{input_file} 和 {output_full} 都不存在")

    if os.path.exists(extra_file):
        with open(extra_file, "r", encoding="utf-8") as f:
            extra = f.read()
        extra_channels = parse_m3u(extra)
        # 防止 extra 里混进历史输出时重复叠加
        existing_ids = set(re.findall(r'tvg-id="([^"]+)"', content))
        extra_channels = [c for c in extra_channels
                          if not re.search(r'tvg-id="([^"]+)"', c[0])
                          or re.search(r'tvg-id="([^"]+)"', c[0]).group(1) not in existing_ids]
        if extra_channels:
            content += "\n" + "\n".join(
                line for extinf, url in extra_channels for line in (extinf, url)
            ) + "\n"
        print(f"[提示] 已合并 {extra_file}，新增 {len(extra_channels)} 个频道")
    return content


def main():
    content = read_input()

    # 只取第一行 #EXTM3U，避免把上次运行遗留的分组分隔注释也当成头部累积
    header = next(
        (line.strip() for line in content.splitlines()
         if line.strip().upper().startswith("#EXTM3U")),
        "#EXTM3U",
    )

    channels = parse_m3u(content)

    if not channels:
        print("[警告] 输入中没有可解析的频道，跳过写文件以保留原有输出。")
        return

    # 去重
    seen = {}
    unique_channels = []
    for extinf, url in channels:
        url = force_https(url)
        tvg_id = re.search(r'tvg-id="([^"]+)"', extinf)
        tvg_name = re.search(r'tvg-name="([^"]+)"', extinf)
        key = (tvg_id.group(1) if tvg_id else "") or (tvg_name.group(1) if tvg_name else "") or extinf
        if key not in seen:
            seen[key] = True
            unique_channels.append((extinf, url))

    # ==================== 生成完整版（频道名不动） ====================
    sorted_channels = sorted(unique_channels, key=lambda x: get_group_priority_and_key(x[0])[0])

    with open(output_full, "w", encoding="utf-8") as f:
        f.write(header + "\n\n")
        current_group = None
        for extinf, url in sorted_channels:
            _, group = get_group_priority_and_key(extinf)
            if group != current_group:
                f.write(f"# ================================== {group} ==================================\n\n")
                current_group = group
            new_extinf = update_group_title(extinf, group)
            f.write(new_extinf + "\n")
            f.write(url + "\n\n")

    # ==================== 生成只包含央视的文件（简化频道名） ====================
    cctv_channels = [ch for ch in unique_channels if is_cctv_channel(ch[0])]
    cctv_sorted = sorted(cctv_channels, key=lambda x: get_group_priority_and_key(x[0])[0][1:])

    with open(output_cctv, "w", encoding="utf-8") as f:
        f.write(header + "\n\n")
        f.write("# ================================== 央视 CCTV 频道 ==================================\n\n")
        for extinf, url in cctv_sorted:
            new_extinf = update_group_title(extinf, "央视")
            new_extinf = simplify_cctv_name(new_extinf)   # ← 关键：简化名称
            f.write(new_extinf + "\n")
            f.write(url + "\n\n")

    print("处理完成！")
    print(f" 输入频道数：{len(channels)}")
    print(f" 去重后频道数：{len(unique_channels)}")
    print(f" 央视 CCTV 频道数：{len(cctv_channels)}")
    print(f" 输出文件1（完整版）：{output_full}")
    print(f" 输出文件2（仅央视，已简化名称）：{output_cctv}")


if __name__ == "__main__":
    main()
