#!/usr/bin/env python3
"""Pull public LeetCode activity and commit it, one commit per day you solved something.

Runs in GitHub Actions. Uses only LeetCode's public profile data (no login needed).
Each commit is dated to the day of your accepted submissions, so your GitHub
contribution graph lines up with the days you actually practised.
"""
import json
import os
import subprocess
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

USERNAME = os.environ["LEETCODE_USERNAME"]
TZ = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Kolkata"))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
LOGS = os.path.join(ROOT, "logs")
GQL = "https://leetcode.com/graphql"

PROFILE_Q = """
query($u: String!, $n: Int!) {
  matchedUser(username: $u) {
    username
    profile { ranking }
    submitStatsGlobal { acSubmissionNum { difficulty count } }
    userCalendar { totalActiveDays submissionCalendar }
  }
  allQuestionsCount { difficulty count }
  recentAcSubmissionList(username: $u, limit: $n) { id title titleSlug timestamp }
}"""

QUESTION_Q = """
query($s: String!) {
  question(titleSlug: $s) { questionFrontendId difficulty topicTags { name } }
}"""


def gql(query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode()
    req = urllib.request.Request(GQL, data=body, headers={
        "Content-Type": "application/json",
        "Referer": f"https://leetcode.com/u/{USERNAME}/",
        "User-Agent": "Mozilla/5.0 (leetcode-activity sync)",
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.load(r)
    if out.get("errors"):
        raise RuntimeError(out["errors"])
    return out["data"]


def load(name, default):
    path = os.path.join(DATA, name)
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return default


def save(name, obj):
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, name), "w") as f:
        json.dump(obj, f, indent=2, sort_keys=True)
        f.write("\n")


def current_streak(calendar):
    days = {datetime.fromtimestamp(int(k), timezone.utc).date() for k, v in calendar.items() if v}
    today = datetime.now(timezone.utc).date()
    day = today if today in days else today - timedelta(days=1)
    streak = 0
    while day in days:
        streak += 1
        day -= timedelta(days=1)
    return streak


def render_readme(profile, solved, submissions):
    stats = {s["difficulty"]: s["count"] for s in profile["matchedUser"]["submitStatsGlobal"]["acSubmissionNum"]}
    totals = {s["difficulty"]: s["count"] for s in profile["allQuestionsCount"]}
    cal = json.loads(profile["matchedUser"]["userCalendar"]["submissionCalendar"] or "{}")
    ranking = profile["matchedUser"]["profile"]["ranking"]
    active = profile["matchedUser"]["userCalendar"]["totalActiveDays"]
    now = datetime.now(TZ).strftime("%d %b %Y, %H:%M %Z")

    lines = [
        f"# LeetCode activity — [{USERNAME}](https://leetcode.com/u/{USERNAME}/)",
        "",
        "Synced daily by GitHub Actions. A commit lands on each day I solve something,",
        "so my contribution graph shows my LeetCode practice days.",
        "",
        "| Solved | Easy | Medium | Hard | Global rank | Current streak | Active days (past year) |",
        "|---|---|---|---|---|---|---|",
        f"| **{stats.get('All', 0)}** / {totals.get('All', 0)} | {stats.get('Easy', 0)} | {stats.get('Medium', 0)} "
        f"| {stats.get('Hard', 0)} | {f'{ranking:,}' if ranking and ranking < 5_000_000 else '—'} | {current_streak(cal)} days | {active} |",
        "",
        "## Recent accepted submissions",
        "",
        "| Date | # | Problem | Difficulty |",
        "|---|---|---|---|",
    ]
    for sub in sorted(submissions.values(), key=lambda s: -s["timestamp"])[:20]:
        q = solved.get(sub["titleSlug"], {})
        date = datetime.fromtimestamp(sub["timestamp"], TZ).strftime("%Y-%m-%d")
        lines.append(f"| {date} | {q.get('id', '')} | [{sub['title']}](https://leetcode.com/problems/{sub['titleSlug']}/) "
                     f"| {q.get('difficulty', '')} |")
    lines += ["", f"Full history by month is in [`logs/`](logs/). Last synced: {now}.", ""]
    with open(os.path.join(ROOT, "README.md"), "w") as f:
        f.write("\n".join(lines))


def git(*args, env=None):
    subprocess.run(["git", *args], cwd=ROOT, check=True, env={**os.environ, **(env or {})})


def main():
    profile = gql(PROFILE_Q, {"u": USERNAME, "n": 20})
    if not profile.get("matchedUser"):
        sys.exit(f"LeetCode user '{USERNAME}' not found")

    solved = load("solved.json", {})
    submissions = load("submissions.json", {})

    new = [s for s in profile["recentAcSubmissionList"] if s["id"] not in submissions]
    if not new:
        print("No new accepted submissions; nothing to commit.")
        return

    by_day = defaultdict(list)
    for s in new:
        s = {**s, "timestamp": int(s["timestamp"])}
        by_day[datetime.fromtimestamp(s["timestamp"], TZ).date()].append(s)

    for day in sorted(by_day):
        subs = sorted(by_day[day], key=lambda s: s["timestamp"])
        log_lines = []
        for s in subs:
            slug = s["titleSlug"]
            if slug not in solved:
                q = gql(QUESTION_Q, {"s": slug})["question"] or {}
                solved[slug] = {
                    "title": s["title"],
                    "id": q.get("questionFrontendId", ""),
                    "difficulty": q.get("difficulty", ""),
                    "tags": [t["name"] for t in q.get("topicTags") or []],
                    "first_solved": day.isoformat(),
                }
            submissions[s["id"]] = s
            q = solved[slug]
            t = datetime.fromtimestamp(s["timestamp"], TZ).strftime("%H:%M")
            log_lines.append(f"- {t} — [{q['id']}. {s['title']}](https://leetcode.com/problems/{slug}/) "
                             f"({q['difficulty']}) {', '.join(q['tags'])}")

        log_path = os.path.join(LOGS, f"{day:%Y}", f"{day:%m}.md")
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        existing = open(log_path).read() if os.path.exists(log_path) else f"# {day:%B %Y}\n"
        header = f"## {day:%a %d %b}"
        if header not in existing:  # later runs on the same day add to that day's section
            existing += f"\n{header}\n\n"
        with open(log_path, "w") as f:
            f.write(existing + "\n".join(log_lines) + "\n")

        save("solved.json", solved)
        save("submissions.json", submissions)
        render_readme(profile, solved, submissions)

        stamp = datetime.fromtimestamp(subs[-1]["timestamp"], TZ).isoformat()
        git("add", "-A")
        titles = list(dict.fromkeys(s["title"] for s in subs))
        git("commit", "-m", f"LeetCode {day}: {len(subs)} accepted — " + ", ".join(titles[:3])
            + (" …" if len(titles) > 3 else ""),
            env={"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})
        print(f"Committed {len(subs)} submission(s) for {day}")


if __name__ == "__main__":
    main()
