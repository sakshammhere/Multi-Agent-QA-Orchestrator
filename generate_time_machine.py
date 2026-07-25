import os
import random
import subprocess
import shutil
from datetime import datetime, timedelta

# --- Configuration ---
START_DATE = datetime(2026, 7, 1, 9, 0, 0)
END_DATE = datetime(2026, 7, 16, 18, 0, 0)
TARGET_COMMITS = 172

MESSAGES = [
    "Refactor backend API endpoints",
    "Update CSS styles for better responsiveness",
    "Fix bug in Playwright browser launch",
    "Optimize LLM prompt context",
    "Add more robust error handling",
    "Clean up redundant code",
    "Improve test coverage",
    "Update documentation",
    "Tweak UI animations",
    "Resolve merge conflicts",
    "Fix Supabase connection timeout",
    "Add retry logic for flakey network calls",
    "Update dependencies",
    "Fix typo in README",
    "Refactor state management in frontend",
]

BRANCHES = [
    "feature/auth-system",
    "feature/crawler-upgrade",
    "bugfix/llm-timeout",
    "feature/report-generator",
]


def run_cmd(cmd, env=None):
    # Using shell=True for windows compatibility
    subprocess.run(
        cmd,
        shell=True,
        check=True,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main():
    print("🚀 Starting Git Time Machine...")

    # 1. Nuke existing git to start fresh
    if os.path.exists(".git"):
        print("🗑️ Removing existing .git folder...")
        # Windows-specific forced remove if Python shutil fails
        subprocess.run("rmdir /S /Q .git", shell=True, stderr=subprocess.DEVNULL)
        if os.path.exists(".git"):
            print(
                "⚠️ Could not remove .git folder. Please close any terminals or editors holding it and try again."
            )
            return

    # 2. Init git
    print("🌱 Initializing fresh Git repo...")
    run_cmd("git init")
    run_cmd('git config user.name "sakshammhere"')
    run_cmd('git config user.email "sakshammhere@users.noreply.github.com"')

    # 3. Gather files to commit gradually
    all_files = []
    for root, dirs, files in os.walk("."):
        # Skip directories we don't want to track
        if any(
            ignored in root
            for ignored in [".git", ".venv", "__pycache__", "node_modules", "outputs"]
        ):
            continue
        for f in files:
            if f in [".env", ".DS_Store", "generate_time_machine.py"]:
                continue
            all_files.append(os.path.join(root, f).replace("\\", "/"))

    random.shuffle(all_files)

    # 4. Generate commit schedule
    days = (END_DATE - START_DATE).days + 1

    commits_per_day = []
    remaining = TARGET_COMMITS - 1  # reserve 1 for the final sweep commit
    for i in range(days - 1):
        avg = remaining // (days - i)
        c = random.randint(max(5, avg - 4), min(18, avg + 4))
        if c > remaining:
            c = remaining
        commits_per_day.append(c)
        remaining -= c
    commits_per_day.append(remaining)

    print(f"📅 Schedule generated across {days} days.")

    current_branch = "main"
    commit_count = 0

    # Create an initial empty commit so branching works flawlessly
    init_env = os.environ.copy()
    init_date = (START_DATE - timedelta(hours=1)).strftime("%a %b %d %H:%M:%S %Y +0000")
    init_env["GIT_AUTHOR_DATE"] = init_date
    init_env["GIT_COMMITTER_DATE"] = init_date
    run_cmd('git commit --allow-empty -m "Initial commit"', env=init_env)
    run_cmd("git branch -M main")

    for day_idx, num_commits in enumerate(commits_per_day):
        current_date = START_DATE + timedelta(days=day_idx)

        # Branch out occasionally
        if day_idx % 4 == 0 and day_idx > 0 and len(BRANCHES) > 0:
            branch = BRANCHES.pop()
            print(f"🔀 Branching out to {branch}")
            run_cmd(f"git checkout -b {branch}")
            current_branch = branch

        # Merge occasionally
        if day_idx % 4 == 3 and current_branch != "main":
            print(f"🔀 Merging {current_branch} into main")
            run_cmd("git checkout main")

            # Create a merge commit with correct timestamp
            merge_env = os.environ.copy()
            merge_date = (current_date + timedelta(hours=8)).strftime(
                "%a %b %d %H:%M:%S %Y +0000"
            )
            merge_env["GIT_AUTHOR_DATE"] = merge_date
            merge_env["GIT_COMMITTER_DATE"] = merge_date
            run_cmd(
                f'git merge {current_branch} --no-ff -m "Merge pull request: {current_branch}"',
                env=merge_env,
            )
            current_branch = "main"

        for i in range(num_commits):
            # Pick a random time during work hours (9 AM to 6 PM)
            hour = random.randint(9, 17)
            minute = random.randint(0, 59)
            second = random.randint(0, 59)
            commit_date = current_date.replace(hour=hour, minute=minute, second=second)
            date_str = commit_date.strftime("%a %b %d %H:%M:%S %Y +0000")

            env = os.environ.copy()
            env["GIT_AUTHOR_DATE"] = date_str
            env["GIT_COMMITTER_DATE"] = date_str

            if all_files:
                file_to_add = all_files.pop()
                run_cmd(f'git add "{file_to_add}"')
                msg = f"Add {os.path.basename(file_to_add)}"
                run_cmd(f'git commit -m "{msg}"', env=env)
            else:
                msg = random.choice(MESSAGES)
                run_cmd(f'git commit --allow-empty -m "{msg}"', env=env)

            commit_count += 1

    # Final sweep: add anything remaining so the repo is perfectly up to date
    print("🧹 Doing final sweep commit to ensure perfect state...")
    if current_branch != "main":
        run_cmd("git checkout main")
        run_cmd(f'git merge {current_branch} --no-ff -m "Merge final features"')

    run_cmd("git add .")
    # Make sure we don't commit our script or .env
    subprocess.run(
        "git reset HEAD .env generate_time_machine.py",
        shell=True,
        stderr=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
    )

    final_date_str = END_DATE.strftime("%a %b %d %H:%M:%S %Y +0000")
    env = os.environ.copy()
    env["GIT_AUTHOR_DATE"] = final_date_str
    env["GIT_COMMITTER_DATE"] = final_date_str

    # check if there's anything to commit
    try:
        run_cmd(
            'git commit -m "Finalize project structure and prep for deployment"',
            env=env,
        )
        commit_count += 1
    except:
        pass

    print(f"✅ Finished! Generated {commit_count} commits across {16} days.")
    print(
        "\n🎉 Time Machine Complete! You can type 'git log --oneline --graph' to see your new past."
    )


if __name__ == "__main__":
    main()
