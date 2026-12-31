#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 DFD (dfdx047)

"""Automated PR validator, auto-merger, cache publisher, and cleaner for dfdx047/Fractal_Shaders."""
import json
import os
import subprocess
import sys


def run(cmd, cwd=None, check=True):
    return subprocess.run(cmd, cwd=cwd, check=check, capture_output=True, text=True)


def main():
    repo = os.environ["GH_REPO"]
    pr = os.environ["PR_NUMBER"]
    base_sha = os.environ["BASE_SHA"]
    runner_temp = os.environ.get("RUNNER_TEMP", "/tmp")
    base_dir = os.path.abspath("base")
    pr_dir = os.path.abspath("pr")

    # 1. Inspect changed files in PR: ONLY auto-merge pure submissions/ PRs!
    pr_info = json.loads(run(["gh", "pr", "view", pr, "-R", repo, "--json", "files,headRefName,isCrossRepository,state"]).stdout)
    if pr_info.get("state") != "OPEN":
        print(f"PR #{pr} is already {pr_info.get('state')}; exiting cleanly.")
        return 0

    files = [f["path"] for f in pr_info.get("files", [])]
    if not files or not all(p.startswith("submissions/") for p in files):
        print(f"PR #{pr} touches non-submission files ({files}); skipping auto-merge.")
        return 0

    # 2. Validate submission using trusted base/tools/validate_submission.py
    val = run([
        "python3", os.path.join(base_dir, "tools", "validate_submission.py"),
        "--root", pr_dir, "--diff", base_sha, "HEAD",
        "--repo", repo, "--work-dir", os.path.join(runner_temp, "assets"),
    ], check=False)
    print(val.stdout)
    if val.stderr:
        print(val.stderr, file=sys.stderr)

    if val.returncode != 0:
        reason = (val.stdout + "\n" + val.stderr).strip()
        msg = (
            "Automatic validation failed; closing this submission pull request.\n\n"
            "```\n" + reason[-3500:] + "\n```"
        )
        run(["gh", "pr", "comment", pr, "-R", repo, "--body", msg], check=False)
        run(["gh", "pr", "close", pr, "-R", repo], check=False)
        head_ref = pr_info.get("headRefName", "")
        if not pr_info.get("isCrossRepository") and head_ref.startswith("submission/"):
            run(["gh", "api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/{head_ref}"], check=False)
        return 1

    # 3. Auto-merge valid submission PR
    m = run(["gh", "pr", "merge", pr, "-R", repo, "--squash", "--delete-branch"], check=False)
    if m.returncode != 0:
        m = run(["gh", "pr", "merge", pr, "-R", repo, "--merge", "--delete-branch"], check=False)
    if m.returncode != 0:
        print(f"ERROR merging PR #{pr}: {m.stderr}", file=sys.stderr)
        return 1
    print(f"Merged PR #{pr} successfully.")

    # 4. Process merged submission into 'caches' release and update index.json in the SAME job
    run(["git", "fetch", "origin", "main"], cwd=base_dir)
    run(["git", "reset", "--hard", "origin/main"], cwd=base_dir)

    used_assets = os.path.join(runner_temp, "used_assets.txt")
    proc = run([
        "python3", os.path.join(base_dir, "tools", "process_submissions.py"),
        "--root", base_dir, "--tag", "caches", "--repo", repo,
        "--work-dir", os.path.join(runner_temp, "caches"),
        "--used-assets", used_assets,
    ], check=False)
    print(proc.stdout)
    if proc.stderr:
        print(proc.stderr, file=sys.stderr)
    if proc.returncode != 0:
        return proc.returncode

    run(["git", "config", "user.name", "github-actions[bot]"], cwd=base_dir)
    run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"], cwd=base_dir)
    run(["git", "add", "-A"], cwd=base_dir)
    if run(["git", "diff", "--cached", "--quiet"], cwd=base_dir, check=False).returncode != 0:
        run(["git", "commit", "-m", f"Merge community shader submission (PR #{pr})"], cwd=base_dir)
        for _ in range(4):
            p = run(["git", "push", "origin", "HEAD:main"], cwd=base_dir, check=False)
            if p.returncode == 0:
                break
            run(["git", "pull", "--rebase", "origin", "main"], cwd=base_dir)
        else:
            print("ERROR: failed to push updated index.json", file=sys.stderr)
            return 1

    if os.path.isfile(used_assets) and os.path.getsize(used_assets) > 0:
        d = run([
            "python3", os.path.join(base_dir, "tools", "process_submissions.py"),
            "--repo", repo, "--delete-assets", used_assets,
        ], check=False)
        print(d.stdout)

    run([
        "gh", "pr", "comment", pr, "-R", repo, "--body",
        "Automatically validated, merged into the `caches` release, and indexed in `index.json`."
    ], check=False)
    print(f"PR #{pr} fully processed!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
