"""Local-first audio and video workspace. Import has no external side effects."""

from ..core import child

APP_ID = "media-transcriber"
LEGACY_ID = "tingyu"


def storage_dir(root):
    """Use the established directory on upgrade, without copying private files."""
    current = child(root, "." + APP_ID)
    legacy = "." + LEGACY_ID
    if current.exists() or not (root / legacy).is_dir():
        return current
    return child(root, legacy)
