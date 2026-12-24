"""Safe GitHub repository URL normalization and shallow checkout sync."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
from typing import Any
from urllib.parse import urlsplit

from server.config import resolved_repositories_root

_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)[A-Za-z0-9._/-]{1,200}$")
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,200}$")

_SAFE_GIT_CONFIG = (
    "-c", "protocol.ext.allow=never",
    "-c", f"core.hooksPath={os.devnull}",
    "-c", "core.fsmonitor=false",
)


@dataclass(frozen=True)
class GitHubRepoRef:
    owner: str
    repo: str
    slug: str
    canonical_url: str
    web_url: str
    branch_hint: str | None = None


def parse_github_repo_input(raw: str) -> GitHubRepoRef:
    """Validate and normalize a GitHub repository URL or ``owner/repo`` reference.

    Only public ``github.com`` HTTPS targets (and ``owner/repo`` shorthand) are
    accepted to prevent SSRF, local-file cloning, embedded credential leakage,
    and Git option/protocol injection.
    """
    value = (raw or "").strip()
    if not value:
        raise ValueError("GitHub repository URL or owner/repo is required")
    if len(value) > 2048 or any(ord(ch) < 32 or ch.isspace() for ch in value):
        raise ValueError("GitHub repository reference contains invalid characters")
    if value.startswith("-"):
        raise ValueError("GitHub repository reference must not start with '-'")

    if value.startswith("git@") or value.startswith("file:") or value.startswith("ext:"):
        raise ValueError("Only HTTPS github.com URLs or owner/repo shorthand are supported")

    candidate = value
    if "://" not in candidate:
        if candidate.lower().startswith("github.com/"):
            candidate = f"https://{candidate}"
        elif candidate.count("/") == 1 and ":" not in candidate:
            candidate = f"https://github.com/{candidate}"
        else:
            raise ValueError("Enter a GitHub URL like https://github.com/owner/repo or owner/repo")

    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"https", "http"}:
        raise ValueError("Only HTTPS github.com URLs or owner/repo shorthand are supported")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Repository URL must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("Repository URL must not contain query parameters or fragments")
    if (parsed.hostname or "").lower() not in {"github.com", "www.github.com"}:
        raise ValueError("Only github.com repositories are supported")
    if parsed.port is not None:
        raise ValueError("Repository URL must not specify a custom port")

    parts = [part for part in parsed.path.split("/") if part]
    branch_hint: str | None = None
    if len(parts) == 2:
        owner, repo = parts
    elif len(parts) >= 4 and parts[2] == "tree":
        owner, repo = parts[0], parts[1]
        branch_candidate = "/".join(parts[3:])
        if not _BRANCH_RE.match(branch_candidate) or branch_candidate.endswith((".lock", "/")):
            raise ValueError("Invalid branch name in GitHub repository URL")
        branch_hint = branch_candidate
    else:
        raise ValueError("GitHub URL must point to a repository (https://github.com/owner/repo)")

    if repo.endswith(".git"):
        repo = repo[:-4]
    if (
        not _OWNER_RE.match(owner)
        or not _REPO_RE.match(repo)
        or repo in {".", ".."}
        or ".." in repo
        or repo.endswith(".lock")
    ):
        raise ValueError("Invalid GitHub owner or repository name")

    slug = f"{owner}/{repo}".casefold()
    web_url = f"https://github.com/{owner}/{repo}"
    canonical_url = f"{web_url}.git"
    return GitHubRepoRef(
        owner=owner,
        repo=repo,
        slug=slug,
        canonical_url=canonical_url,
        web_url=web_url,
        branch_hint=branch_hint,
    )


def _safe_git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = ""
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    return env


def _run_git(args: list[str], *, cwd: Path, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *_SAFE_GIT_CONFIG, *args],
        cwd=cwd,
        env=_safe_git_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _sanitize_git_error(stderr: str, repo_root: Path) -> str:
    text = (stderr or "").strip()
    if not text:
        return "Git operation failed"
    text = text.replace(str(repo_root), "<repo>")
    text = re.sub(r"https?://[^\s/@]+:[^\s/@]+@", "https://", text)
    first_lines = " ".join(line.strip() for line in text.splitlines() if line.strip())
    return first_lines[:240] or "Git operation failed"


def sync_project_checkout(
    project_id: str,
    repo_url: str,
    *,
    default_branch: str | None = None,
    repositories_root: Path | None = None,
    depth: int = 50,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Safely shallow-clone or update a project's server-managed checkout.

    Returns a structured status dictionary without leaking filesystem paths or
    credentials. Never executes repository hooks or source code.
    """
    if not _PROJECT_ID_RE.match(project_id):
        raise ValueError("invalid project identifier")
    if default_branch is not None:
        cleaned_branch = default_branch.strip()
        if not cleaned_branch or not _BRANCH_RE.match(cleaned_branch) or cleaned_branch.endswith((".lock", "/")):
            raise ValueError("invalid default branch name")
    else:
        cleaned_branch = None

    root = (repositories_root or resolved_repositories_root(create=True)).resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = root / project_id
    if target.is_symlink():
        raise ValueError("project checkout must not be a symbolic link")
    resolved_target = target.resolve()
    if resolved_target.parent != root:
        raise ValueError("project checkout is outside the configured repository root")

    safe_depth = max(1, min(int(depth), 200))
    git_dir = resolved_target / ".git"
    try:
        if not git_dir.exists():
            if resolved_target.exists() and any(resolved_target.iterdir()):
                return {
                    "ok": False,
                    "status": "failed",
                    "branch": cleaned_branch,
                    "error": "existing checkout directory is not a Git repository",
                }
            clone_args = [
                "clone",
                "--quiet",
                "--depth",
                str(safe_depth),
                "--no-tags",
                "--single-branch",
            ]
            if cleaned_branch:
                clone_args.extend(["--branch", cleaned_branch])
            clone_args.extend(["--", repo_url, str(resolved_target)])
            proc = _run_git(clone_args, cwd=root, timeout=timeout)
            if proc.returncode != 0:
                return {
                    "ok": False,
                    "status": "failed",
                    "branch": cleaned_branch,
                    "error": _sanitize_git_error(proc.stderr, root),
                }
            status = "cloned"
        else:
            # Ensure origin points to the canonical URL before fetching.
            set_url = _run_git(["remote", "set-url", "--", "origin", repo_url], cwd=resolved_target, timeout=15.0)
            if set_url.returncode != 0:
                added = _run_git(["remote", "add", "--", "origin", repo_url], cwd=resolved_target, timeout=15.0)
                if added.returncode != 0:
                    return {
                        "ok": False, "status": "failed", "branch": cleaned_branch,
                        "error": "could not configure the GitHub remote",
                    }

            fetch_args = ["fetch", "--quiet", "--depth", str(safe_depth), "--prune", "origin"]
            if cleaned_branch:
                fetch_args.append(cleaned_branch)
            fetch_proc = _run_git(fetch_args, cwd=resolved_target, timeout=timeout)
            if fetch_proc.returncode != 0:
                return {
                    "ok": False,
                    "status": "failed",
                    "branch": cleaned_branch,
                    "error": _sanitize_git_error(fetch_proc.stderr, root),
                }

            if cleaned_branch:
                reset_proc = _run_git(
                    ["checkout", "-q", "-B", cleaned_branch, "FETCH_HEAD"],
                    cwd=resolved_target,
                    timeout=30.0,
                )
            else:
                reset_proc = _run_git(["reset", "--hard", "FETCH_HEAD"], cwd=resolved_target, timeout=30.0)
            if reset_proc.returncode != 0:
                return {
                    "ok": False,
                    "status": "failed",
                    "branch": cleaned_branch,
                    "error": _sanitize_git_error(reset_proc.stderr, root),
                }
            status = "updated"

        branch_proc = _run_git(["symbolic-ref", "--quiet", "--short", "HEAD"], cwd=resolved_target, timeout=10.0)
        detected_branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else None
        if not detected_branch:
            origin_head = _run_git(
                ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"],
                cwd=resolved_target,
                timeout=10.0,
            )
            if origin_head.returncode == 0:
                raw_ref = origin_head.stdout.strip()
                detected_branch = raw_ref.removeprefix("origin/") or None
        return {
            "ok": True,
            "status": status,
            "branch": detected_branch or cleaned_branch or "main",
            "error": None,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "status": "failed",
            "branch": cleaned_branch,
            "error": "Git sync timed out",
        }
    except OSError:
        return {
            "ok": False,
            "status": "failed",
            "branch": cleaned_branch,
            "error": "Git executable or repository directory is unavailable",
        }
