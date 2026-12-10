"""Safe, machine-readable Git inspection for target repositories."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess


class GitError(RuntimeError):
    """Raised when a Git repository cannot be inspected safely."""


@dataclass(frozen=True)
class ChangedFile:
    status: str
    path: str
    previous_path: str | None = None

    @property
    def checked_paths(self) -> tuple[str, ...]:
        if self.status.startswith("R") and self.previous_path is not None:
            return self.previous_path, self.path
        return (self.path,)


@dataclass(frozen=True)
class MergeAnalysis:
    base: str
    head: str
    merge_base: str
    changes: tuple[ChangedFile, ...]
    conflict_state: str
    conflicts: tuple[str, ...]


class GitRepository:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    @classmethod
    def discover(cls, path: str | Path | None = None) -> "GitRepository":
        start = Path(path or Path.cwd()).expanduser().resolve()
        if start.is_file():
            start = start.parent
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--show-toplevel"],
                cwd=start,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                timeout=10,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise GitError(f"could not run Git in {start}: {error}") from error
        if result.returncode:
            detail = _decode_output(result.stderr).strip()
            suffix = f": {detail}" if detail else ""
            raise GitError(f"{start} is not inside a Git repository{suffix}")
        root_text = _decode_path(result.stdout.rstrip(b"\r\n"))
        return cls(Path(root_text))

    def _run(
        self,
        arguments: list[str],
        *,
        check: bool = True,
        timeout: int = 20,
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            result = subprocess.run(
                ["git", *arguments],
                cwd=self.root,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                timeout=timeout,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise GitError(f"Git command failed: {error}") from error
        if check and result.returncode:
            detail = _decode_output(result.stderr).strip()
            raise GitError(detail or f"git {' '.join(arguments)} failed")
        return result

    @property
    def branch(self) -> str | None:
        result = self._run(["symbolic-ref", "--quiet", "--short", "HEAD"], check=False)
        if result.returncode == 0:
            return _decode_path(result.stdout.rstrip(b"\r\n"))
        if result.returncode != 1:
            detail = _decode_output(result.stderr).strip()
            raise GitError(detail or "could not determine the current branch")
        return None

    @property
    def head(self) -> str | None:
        result = self._run(
            ["rev-parse", "--verify", "--quiet", "--end-of-options", "HEAD^{commit}"],
            check=False,
        )
        if result.returncode == 1:
            return None
        if result.returncode:
            detail = _decode_output(result.stderr).strip()
            raise GitError(detail or "could not determine the current commit")
        return self._decode_single_line(result.stdout)

    def resolve_commit(self, revision: str) -> str:
        if not revision or revision.startswith("-"):
            raise GitError("Git revision must be a non-empty revision name")
        result = self._run(
            ["rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"]
        )
        return self._decode_single_line(result.stdout)

    def validate_branch(self, branch: str) -> str:
        if not branch or branch.startswith("-"):
            raise GitError("branch must be a non-empty Git branch name")
        result = self._run(["check-ref-format", "--branch", branch], check=False)
        if result.returncode:
            raise GitError(f"invalid Git branch name: {branch!r}")
        return branch

    def hooks_directory(self) -> Path:
        hooks_value = self._decode_single_line(self._run(["rev-parse", "--git-path", "hooks"]).stdout)
        hooks_path = Path(hooks_value)
        if not hooks_path.is_absolute():
            hooks_path = self.root / hooks_path
        hooks_path = hooks_path.resolve()
        common_value = self._decode_single_line(self._run(["rev-parse", "--git-common-dir"]).stdout)
        common_path = Path(common_value)
        if not common_path.is_absolute():
            common_path = self.root / common_path
        allowed_roots = (self.root.resolve(), common_path.resolve())
        if not any(hooks_path == root or root in hooks_path.parents for root in allowed_roots):
            raise GitError("configured Git hooks path is outside this repository; refusing to modify it")
        return hooks_path

    def changed_files(
        self,
        mode: str = "all",
        *,
        base: str | None = None,
        head: str | None = None,
    ) -> list[ChangedFile]:
        if base is not None or head is not None:
            if base is None or head is None:
                raise GitError("both base and head revisions are required")
            return self.diff_files(base, head)
        if mode not in {"staged", "worktree", "all"}:
            raise GitError("change mode must be staged, worktree, or all")

        changes: dict[tuple[str, str | None], ChangedFile] = {}
        if mode in {"staged", "all"}:
            for change in self._parse_name_status(
                self._run(
                    [
                        "diff",
                        "--cached",
                        "--name-status",
                        "-z",
                        "--find-renames",
                        "--find-copies",
                        "--",
                    ]
                ).stdout
            ):
                self._merge_change(changes, change)
        if mode in {"worktree", "all"}:
            for change in self._parse_name_status(
                self._run(
                    [
                        "diff",
                        "--name-status",
                        "-z",
                        "--find-renames",
                        "--find-copies",
                        "--",
                    ]
                ).stdout
            ):
                self._merge_change(changes, change)
            for path in self._untracked_paths():
                self._merge_change(changes, ChangedFile("A", path))
        return sorted(changes.values(), key=lambda change: (change.path, change.previous_path or ""))

    def diff_files(self, base: str, head: str) -> list[ChangedFile]:
        base_commit = self.resolve_commit(base)
        head_commit = self.resolve_commit(head)
        output = self._run(
            [
                "diff",
                "--name-status",
                "-z",
                "--find-renames",
                "--find-copies",
                base_commit,
                head_commit,
                "--",
            ]
        ).stdout
        return self._parse_name_status(output)

    def changed_line_ranges(self, base: str, head: str, path: str) -> list[dict[str, int]]:
        base_commit = self.resolve_commit(base)
        head_commit = self.resolve_commit(head)
        output = _decode_output(
            self._run(
                [
                    "--literal-pathspecs",
                    "diff",
                    "--no-ext-diff",
                    "--no-renames",
                    "--unified=0",
                    base_commit,
                    head_commit,
                    "--",
                    path,
                ]
            ).stdout
        )
        ranges = []
        for match in re.finditer(
            r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@",
            output,
            re.MULTILINE,
        ):
            ranges.append(
                {
                    "base_start": int(match.group(1)),
                    "base_count": int(match.group(2) or 1),
                    "branch_start": int(match.group(3)),
                    "branch_count": int(match.group(4) or 1),
                }
            )
        return ranges

    def reconcile(self, base: str, head: str = "HEAD") -> MergeAnalysis:
        base_commit = self.resolve_commit(base)
        head_commit = self.resolve_commit(head)
        merge_base = self._decode_single_line(
            self._run(["merge-base", base_commit, head_commit]).stdout
        )
        changes = tuple(self.diff_files(merge_base, head_commit))
        merge_result = self._run(
            ["merge-tree", "--write-tree", base_commit, head_commit],
            check=False,
            timeout=60,
        )
        if merge_result.returncode in (0, 1):
            output = _decode_output(merge_result.stdout)
            conflict_paths = tuple(sorted(set(_merge_conflict_paths(output))))
            state = "conflicts" if merge_result.returncode == 1 else "clean"
            return MergeAnalysis(
                base=base_commit,
                head=head_commit,
                merge_base=merge_base,
                changes=changes,
                conflict_state=state,
                conflicts=conflict_paths,
            )
        detail = _decode_output(merge_result.stderr).strip()
        if "unknown option" in detail.lower() or "usage: git merge-tree" in detail.lower():
            return MergeAnalysis(
                base=base_commit,
                head=head_commit,
                merge_base=merge_base,
                changes=changes,
                conflict_state="unavailable",
                conflicts=(),
            )
        raise GitError(detail or "git merge-tree failed during reconciliation")

    def _untracked_paths(self) -> list[str]:
        output = self._run(["ls-files", "--others", "--exclude-standard", "-z"]).stdout
        return [_decode_path(raw_path) for raw_path in output.split(b"\0") if raw_path]

    @classmethod
    def _parse_name_status(cls, output: bytes) -> list[ChangedFile]:
        fields = output.split(b"\0")
        changes: list[ChangedFile] = []
        index = 0
        while index < len(fields) and fields[index]:
            status = fields[index].decode("ascii", errors="strict")
            index += 1
            if status.startswith(("R", "C")):
                if index + 1 >= len(fields) or not fields[index] or not fields[index + 1]:
                    raise GitError("Git returned an incomplete rename/copy record")
                previous_path = _decode_path(fields[index])
                path = _decode_path(fields[index + 1])
                index += 2
                changes.append(ChangedFile(status, path, previous_path))
            else:
                if index >= len(fields) or not fields[index]:
                    raise GitError("Git returned an incomplete change record")
                changes.append(ChangedFile(status, _decode_path(fields[index])))
                index += 1
        return changes

    @staticmethod
    def _merge_change(
        changes: dict[tuple[str, str | None], ChangedFile],
        change: ChangedFile,
    ) -> None:
        key = (change.path, change.previous_path)
        existing = changes.get(key)
        if existing is None:
            changes[key] = change
            return
        status = "".join(sorted(set(existing.status + change.status)))
        changes[key] = ChangedFile(status, change.path, change.previous_path)

    @staticmethod
    def _decode_single_line(output: bytes) -> str:
        return _decode_path(output.rstrip(b"\r\n"))


def _decode_output(value: bytes) -> str:
    return value.decode("utf-8", errors="replace")


def _decode_path(value: bytes) -> str:
    path = os.fsdecode(value)
    if any(0xDC80 <= ord(character) <= 0xDCFF for character in path):
        raise GitError("a Git path cannot be represented as UTF-8 for AgentVCS verification")
    return path


def _merge_conflict_paths(output: str) -> list[str]:
    patterns = (
        r"^CONFLICT .*?: Merge conflict in (.+)$",
        r"^CONFLICT \((?:modify/delete|modify/add|rename/rename|rename/delete|file/directory)\): "
        r"(.+?)(?: deleted in | renamed to | added in | is a directory|$)",
    )
    paths = []
    for pattern in patterns:
        paths.extend(re.findall(pattern, output, re.MULTILINE))
    return [path.strip() for path in paths if path.strip()]
