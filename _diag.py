import requests

for branch in ["main", "master"]:
    for f in [".github/workflows/update_migu.yml", "skyline_live.py"]:
        u = f"https://raw.githubusercontent.com/williseng/migu/{branch}/{f}"
        r = requests.get(u, timeout=15)
        print(branch, f, r.status_code, len(r.content))

# GitHub API 查默认分支
r = requests.get("https://api.github.com/repos/williseng/migu", timeout=15)
print("API:", r.status_code, r.text[:400])
