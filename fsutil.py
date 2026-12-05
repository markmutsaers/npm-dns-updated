"""Small filesystem helpers shared across modules."""
import os
import tempfile


def atomic_write(path, content, encoding="utf-8", mode=0o644):
    """Writes content to path atomically: writes to a temp file in the same directory, then renames it into place.

    Readers (Pi-hole, nginx) never observe a partially-written file, even if the
    process is killed mid-write.
    """
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".tmp-")
    try:
        # mkstemp() always creates the file mode 0600, unlike open()'s umask-based
        # default (~0644) - reset it so other containers reading this file (e.g.
        # Pi-hole reading custom.list over a bind mount) aren't locked out.
        os.chmod(tmp_path, mode)
        is_bytes = isinstance(content, (bytes, bytearray))
        with os.fdopen(fd, "wb" if is_bytes else "w", encoding=None if is_bytes else encoding) as f:
            f.write(content)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
