"""Rebuilds the auto-projects section of README.md from the GitHub API.

Shows:
  1. Your own public repos (non-fork)
  2. Forks, but only where you made a real commit that is not in upstream
  3. Open-source contributions: upstream repos where your PRs were merged
"""
import os
import re
import sys
import requests

USER = os.environ.get("GH_USER", "Nainshi81")
TOKEN = os.environ.get("GITHUB_TOKEN")
README = os.environ.get("README_PATH", "README.md")
MAX_CARDS = int(os.environ.get("MAX_CARDS", "12"))
COLUMNS = 3

# Repos never shown (profile repo is always skipped). Comma separated env var.
EXCLUDE = {USER.lower()} | {
    x.strip().lower() for x in os.environ.get("EXCLUDE_REPOS", "").split(",") if x.strip()
}
HIDE_TOPIC = "no-showcase"  # add this topic on a repo to hide it

API = "https://api.github.com"
session = requests.Session()
session.headers["Accept"] = "application/vnd.github+json"
if TOKEN:
    session.headers["Authorization"] = f"Bearer {TOKEN}"


def get(path, **params):
    r = session.get(f"{API}{path}", params=params, timeout=30)
    if r.status_code == 409:  # empty repository
        return []
    r.raise_for_status()
    return r.json()


def my_repos():
    page, out = 1, []
    while True:
        batch = get(f"/users/{USER}/repos", type="owner", per_page=100, page=page, sort="pushed")
        out += batch
        if len(batch) < 100:
            return out
        page += 1


_full_cache = {}


def full_repo(repo):
    if repo["full_name"] not in _full_cache:
        _full_cache[repo["full_name"]] = get(f"/repos/{repo['full_name']}")
    return _full_cache[repo["full_name"]]


def i_committed(repo):
    """True only for a REAL contribution on a fork.

    Compares the fork against its upstream and keeps commits that are
      - not already in upstream (so plain syncing never counts),
      - authored by USER,
      - not merge commits (so 'Sync fork' merges never count).
    """
    full = full_repo(repo)
    parent = full.get("parent")
    if not parent:
        return False
    head = f"{USER}:{full['default_branch']}"
    base = f"{parent['full_name']}/compare/{parent['default_branch']}...{head}"
    try:
        cmp_ = get(f"/repos/{base}")
    except requests.HTTPError:
        return False
    for c in cmp_.get("commits", []):
        author = (c.get("author") or {}).get("login", "")
        if author.lower() == USER.lower() and len(c.get("parents", [])) == 1:
            return True
    return False


FEATURED = [x.strip() for x in os.environ.get(
    "FEATURED_REPOS", "Currency-converter,Midnight,Bank-Management-System").split(",") if x.strip()]


def featured_repos():
    """Repos you always want shown (your previous projects), fork rules ignored."""
    out = []
    for name in FEATURED:
        full = name if "/" in name else f"{USER}/{name}"
        try:
            out.append(get(f"/repos/{full}"))
            print(f"[featured] added {full}")
        except requests.HTTPError:
            print(f"[featured] NOT FOUND (check spelling / private?): {full}")
    return out


def pick_projects():
    picked, seen = [], set()

    def add(repo, why):
        if repo["full_name"].lower() not in seen:
            seen.add(repo["full_name"].lower())
            picked.append(repo)
            print(f"[add] {repo['full_name']} ({why})")

    for repo in featured_repos():
        add(repo, "featured")
    auto = []
    for repo in my_repos():
        name = repo["name"].lower()
        if name in EXCLUDE or repo["archived"] or repo["private"]:
            print(f"[skip] {repo['name']} (excluded/archived/private)")
            continue
        if HIDE_TOPIC in repo.get("topics", []):
            print(f"[skip] {repo['name']} (no-showcase topic)")
            continue
        if repo["fork"] and not i_committed(repo):
            print(f"[skip] {repo['name']} (fork without my real commit)")
            continue
        auto.append(repo)
    auto.sort(key=lambda r: r["pushed_at"], reverse=True)
    for repo in auto:
        add(repo, "auto")
    return picked[:MAX_CARDS]


def card(repo):
    lines = [f"### 🔹 {repo['name']}"]
    tags = [repo["language"]] if repo.get("language") else []
    tags += repo.get("topics", [])[:3]
    if tags:
        lines.append(" ".join(f"`{t}`" for t in tags))
        lines.append("")
    if repo["fork"]:
        parent = (full_repo(repo).get("parent") or {}).get("full_name")
        if parent:
            lines.append(f"🍴 Fork of `{parent}`")
            lines.append("")
    desc = repo.get("description") or "Work in progress."
    lines.append(f"- {desc}")
    lines.append("")
    lines.append(f"[🔗 View Project]({repo['html_url']})")
    return "\n".join(lines)


def projects_table(repos):
    if not repos:
        return "_No projects yet._"
    width = f"{100 // COLUMNS}%"
    rows = []
    for i in range(0, len(repos), COLUMNS):
        cells = []
        for repo in repos[i:i + COLUMNS]:
            cells.append(f'<td width="{width}" valign="top">\n\n{card(repo)}\n\n</td>')
        rows.append("<tr>\n" + "\n".join(cells) + "\n</tr>")
    return "<table>\n" + "\n".join(rows) + "\n</table>"


def contributions():
    data = get("/search/issues", q=f"type:pr author:{USER} is:merged -user:{USER}", per_page=100)
    counts = {}
    for item in data.get("items", []):
        repo = item["repository_url"].replace(f"{API}/repos/", "")
        counts[repo] = counts.get(repo, 0) + 1
    if not counts:
        return ""
    lines = ["", "#### 🤝 Open Source Contributions", ""]
    for repo, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        lines.append(f"- [{repo}](https://github.com/{repo}) — {n} merged PR{'s' if n > 1 else ''}")
    return "\n".join(lines)


def replace_block(text, marker, body):
    pattern = re.compile(
        rf"(<!--\s*{marker}:START\s*-->)(.*?)(<!--\s*{marker}:END\s*-->)", re.S)
    if not pattern.search(text):
        sys.exit(f"Markers for {marker} not found in {README}")
    return pattern.sub(lambda m: f"{m.group(1)}\n{body}\n{m.group(3)}", text)


def main():
    repos = pick_projects()
    body = projects_table(repos) + "\n" + contributions()
    with open(README, encoding="utf-8") as f:
        text = f.read()
    new_text = replace_block(text, "AUTO-PROJECTS", body.strip())
    if new_text != text:
        with open(README, "w", encoding="utf-8") as f:
            f.write(new_text)
        print(f"README updated with {len(repos)} projects.")
    else:
        print("No changes.")


if __name__ == "__main__":
    main()
