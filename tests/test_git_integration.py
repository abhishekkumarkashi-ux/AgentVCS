import subprocess

import pytest

from server.integrations.git import GitError, GitRepository


def git(repository, *arguments):
    return subprocess.run(
        ["git", *arguments],
        cwd=repository,
        check=True,
        capture_output=True,
    )


def initialize_repository(path):
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "AgentVCS Tests")
    git(path, "config", "user.email", "agentvcs-tests@example.invalid")
    return path


def commit_all(repository, message):
    git(repository, "add", "-A")
    git(repository, "commit", "-m", message)


def test_discovers_repository_with_spaces_and_changed_paths(tmp_path):
    repository_path = initialize_repository(tmp_path / "repo with spaces")
    (repository_path / "nested").mkdir()
    (repository_path / "nested" / "new file ü.py").write_text("value = 1\n", encoding="utf-8")

    repository = GitRepository.discover(repository_path / "nested")

    assert repository.root == repository_path.resolve()
    assert repository.branch == "main"
    assert repository.head is None
    assert [(change.status, change.path) for change in repository.changed_files("worktree")] == [
        ("A", "nested/new file ü.py")
    ]


def test_detects_staged_unstaged_untracked_and_newline_paths(tmp_path):
    repository_path = initialize_repository(tmp_path / "repo")
    (repository_path / "staged.py").write_text("staged = 1\n", encoding="utf-8")
    git(repository_path, "add", "staged.py")
    (repository_path / "staged.py").write_text("staged = 2\n", encoding="utf-8")
    (repository_path / "untracked file.py").write_text("new = True\n", encoding="utf-8")
    repository = GitRepository.discover(repository_path)

    staged = repository.changed_files("staged")
    worktree = repository.changed_files("worktree")
    all_changes = repository.changed_files("all")

    assert {change.path for change in staged} == {"staged.py"}
    assert {change.path for change in worktree} == {"staged.py", "untracked file.py"}
    assert {change.path for change in all_changes} == {
        "staged.py",
        "untracked file.py",
    }
    assert GitRepository._parse_name_status(b"M\0line\nbreak.py\0")[0].path == "line\nbreak.py"


def test_detects_deleted_and_renamed_paths(tmp_path):
    repository_path = initialize_repository(tmp_path / "repo")
    (repository_path / "old file.py").write_text("value = 1\n", encoding="utf-8")
    (repository_path / "delete.py").write_text("delete = True\n", encoding="utf-8")
    commit_all(repository_path, "initial files")

    git(repository_path, "mv", "old file.py", "new file.py")
    (repository_path / "delete.py").unlink()
    git(repository_path, "add", "-u")
    changes = GitRepository.discover(repository_path).changed_files("staged")

    rename = next(change for change in changes if change.status.startswith("R"))
    deleted = next(change for change in changes if change.status == "D")
    assert (rename.previous_path, rename.path) == ("old file.py", "new file.py")
    assert rename.checked_paths == ("old file.py", "new file.py")
    assert deleted.path == "delete.py"


def test_detects_copy_destinations_when_git_can_identify_them(tmp_path):
    repository_path = initialize_repository(tmp_path / "repo")
    source = repository_path / "source.py"
    original = "\n".join(f"value_{index} = {index}" for index in range(20)) + "\n"
    source.write_text(original, encoding="utf-8")
    commit_all(repository_path, "initial source")
    source.write_text(original.replace("value_0 = 0", "value_0 = 100"), encoding="utf-8")
    (repository_path / "copy.py").write_text(original, encoding="utf-8")
    git(repository_path, "add", "source.py", "copy.py")

    changes = GitRepository.discover(repository_path).changed_files("staged")

    assert any(change.status.startswith("C") and change.path == "copy.py" for change in changes)


def test_diff_and_reconcile_report_branch_changes_and_merge_conflicts(tmp_path):
    repository_path = initialize_repository(tmp_path / "repo")
    source = repository_path / "shared.py"
    source.write_text("value = 1\n", encoding="utf-8")
    commit_all(repository_path, "base")
    base = GitRepository.discover(repository_path).head

    git(repository_path, "checkout", "-b", "feature")
    source.write_text("value = 2\n", encoding="utf-8")
    commit_all(repository_path, "feature change")
    feature = GitRepository.discover(repository_path).head

    git(repository_path, "checkout", "main")
    source.write_text("value = 3\n", encoding="utf-8")
    commit_all(repository_path, "main change")
    repository = GitRepository.discover(repository_path)

    changes = repository.diff_files(base, feature)
    analysis = repository.reconcile("main", "feature")

    assert [(change.status, change.path) for change in changes] == [("M", "shared.py")]
    assert analysis.conflict_state == "conflicts"
    assert analysis.conflicts == ("shared.py",)


def test_rejects_non_repository_and_incomplete_revision_pair(tmp_path):
    with pytest.raises(GitError, match="not inside a Git repository"):
        GitRepository.discover(tmp_path)

    repository_path = initialize_repository(tmp_path / "repo")
    with pytest.raises(GitError, match="both base and head"):
        GitRepository.discover(repository_path).changed_files("all", base="HEAD")
