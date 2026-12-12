"""Bounded private settings readers; never surface bytes in errors."""
import os
from pathlib import Path
import stat

from .config import ConfigurationError


def read_protected_bytes(path, maximum, *, uid=None):
    """Open a strict owner-only directory and a regular 0600 file without symlinks."""
    path = Path(path).expanduser().absolute()
    owner = os.getuid() if uid is None else uid
    directory = file = -1
    try:
        # Reject indirect path replacement as well as a symlink at the final path.
        if path.parent.resolve(strict=True) != path.parent:
            raise ValueError()
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        parent = os.fstat(directory)
        if parent.st_uid != owner or (stat.S_IMODE(parent.st_mode) != 0o700 and uid is None):
            raise ValueError()
        file = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        info = os.fstat(file)
        if (info.st_uid != owner or not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or not 1 <= info.st_size <= maximum):
            raise ValueError()
        with os.fdopen(file, 'rb') as stream:
            file = -1
            data = stream.read(maximum + 1)
        if not 1 <= len(data) <= maximum:
            raise ValueError()
        return data
    except (OSError, RuntimeError, ValueError):
        raise ConfigurationError('private_configuration_unavailable') from None
    finally:
        if file >= 0:
            os.close(file)
        if directory >= 0:
            os.close(directory)
