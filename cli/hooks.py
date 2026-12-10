"""Safe installation of the AgentVCS pre-commit hook."""

from pathlib import Path
import os
import shutil
import stat
import tempfile

from server.integrations.git import GitRepository


HOOK_NAME = "pre-commit"
USER_BACKUP_NAME = "pre-commit.agentvcs-user"
_MANAGED_HOOK = """#!/bin/sh
# AgentVCS managed pre-commit hook v1
hook_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
user_hook="$hook_dir/pre-commit.agentvcs-user"
if [ -x "$user_hook" ]; then
    "$user_hook" "$@"
    user_status=$?
    if [ "$user_status" -ne 0 ]; then
        exit "$user_status"
    fi
fi
avcs verify --mode staged
verify_status=$?
if [ "$verify_status" -eq 3 ]; then
    echo "avcs: ledger unavailable; allowing this local commit per fail-soft policy" >&2
    exit 0
fi
exit "$verify_status"
"""


def install_precommit(repository: GitRepository) -> bool:
    hooks_directory = repository.hooks_directory()
    hooks_directory.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_directory / HOOK_NAME
    backup_path = hooks_directory / USER_BACKUP_NAME
    if hook_path.is_symlink() or backup_path.is_symlink():
        raise ValueError("refusing to replace or follow a symlink in the Git hooks directory")
    if hook_path.exists():
        existing = hook_path.read_bytes()
        if existing == _MANAGED_HOOK.encode("utf-8"):
            if backup_path.exists() and not backup_path.is_file():
                raise ValueError(f"{backup_path} is not a regular hook backup file")
            return False
        if backup_path.exists():
            raise ValueError(
                f"both a custom {HOOK_NAME} hook and {USER_BACKUP_NAME} exist; "
                "preserve them manually before installing AgentVCS"
            )
        if not hook_path.is_file():
            raise ValueError(f"existing {hook_path} is not a regular file")
        shutil.copy2(hook_path, backup_path)
        try:
            _atomic_write_hook(hook_path)
        except Exception:
            backup_path.unlink(missing_ok=True)
            raise
        return True
    if backup_path.exists():
        raise ValueError(
            f"{USER_BACKUP_NAME} exists without a managed pre-commit hook; "
            "inspect it before continuing"
        )
    _atomic_write_hook(hook_path)
    return True


def uninstall_precommit(repository: GitRepository) -> bool:
    hooks_directory = repository.hooks_directory()
    hook_path = hooks_directory / HOOK_NAME
    backup_path = hooks_directory / USER_BACKUP_NAME
    if hook_path.is_symlink() or backup_path.is_symlink():
        raise ValueError("refusing to follow a symlink in the Git hooks directory")
    if not hook_path.exists():
        if backup_path.exists():
            raise ValueError(
                f"{USER_BACKUP_NAME} exists without a managed pre-commit hook; "
                "restore it manually after inspection"
            )
        return False
    if not hook_path.is_file():
        return False
    hook_content = hook_path.read_bytes()
    if hook_content != _MANAGED_HOOK.encode("utf-8"):
        if not backup_path.exists() and b"AgentVCS managed pre-commit hook v1" not in hook_content:
            return False
        raise ValueError(
            "pre-commit is not the unchanged AgentVCS-managed hook; "
            "it was preserved and must be inspected manually"
        )
    if backup_path.exists():
        if not backup_path.is_file():
            raise ValueError(f"{backup_path} is not a regular hook backup file")
        _atomic_restore(hook_path, backup_path)
        backup_path.unlink()
    else:
        hook_path.unlink()
    return True


def _atomic_write_hook(path: Path) -> None:
    _atomic_write(path, _MANAGED_HOOK.encode("utf-8"), executable=True)


def _atomic_restore(destination: Path, source: Path) -> None:
    _atomic_write(destination, source.read_bytes(), mode=stat.S_IMODE(source.stat().st_mode))


def _atomic_write(
    path: Path,
    content: bytes,
    *,
    executable: bool = False,
    mode: int | None = None,
) -> None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.agentvcs-",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
        if mode is not None:
            os.chmod(temporary_path, mode)
        elif executable:
            os.chmod(temporary_path, 0o755)
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
