import os
import shutil

from packaging.version import Version

from .path import get_installed_app_versions_dir_path


def is_version(name: str) -> bool:
    # Installed app versions are plain 1.2.3 directories, every other entry is skipped
    parts = name.split('.')
    return len(parts) == 3 and all(part.isdigit() for part in parts)


def get_rollback_versions(app_name: str, current_version: str) -> list[str]:
    rollback_versions = []
    with os.scandir(get_installed_app_versions_dir_path(app_name)) as scan:
        for entry in filter(
            lambda e: e.name != current_version and e.is_dir() and is_version(e.name) and (
                Version(e.name) < Version(current_version)
            ), scan
        ):
            rollback_versions.append(entry.name)

    return sorted(rollback_versions, key=Version)


def clean_newer_versions(app_name: str, current_version: str) -> None:
    """
    Any versions above current_version will be removed from app's config
    """
    with os.scandir(get_installed_app_versions_dir_path(app_name)) as scan:
        for entry in filter(
            lambda e: e.name != current_version and e.is_dir() and is_version(e.name) and (
                Version(e.name) > Version(current_version)
            ), scan
        ):
            shutil.rmtree(entry.path, ignore_errors=True)
