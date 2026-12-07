"""Hold copied audio on disk while Windows refers to it by path."""
from pathlib import Path
import os
import re
import shutil
from threading import Lock
import time
import uuid


def batch_name():
    return 'AudioArchive-' + uuid.uuid4().hex[:12]


class ClipboardExports:
    grace_seconds = 10 * 60

    def __init__(self, profile):
        self.root = Path(profile).resolve() / 'clipboard-exports'
        self.active = set()
        self.lock = Lock()

    def owns_path(self, path):
        path = Path(path).resolve()
        return path == self.root or self.root in path.parents

    def destination(self):
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.is_junction():
            raise OSError('Clipboard cache cannot be a link')
        return self.root

    def batch(self, path):
        return (path.parent == self.root and re.fullmatch(r'AudioArchive-[0-9a-f]{12}', path.name)
                and path.is_dir() and not path.is_symlink() and not path.is_junction())

    def update(self, paths):
        if not self.root.is_dir() or self.root.is_symlink() or self.root.is_junction():
            return
        folders = {Path(path).parent for path in paths}
        references = {folder for folder in folders if folder.parent == self.root}
        with self.lock:
            for folder in self.active - references:
                if self.batch(folder):
                    try:
                        os.utime(folder, None)
                    except OSError:
                        # Keep the entire grace period even if a reader locked the directory.
                        references.add(folder)
            self.active = references

    def prune(self, cancelled=lambda: False):
        if not self.root.is_dir() or self.root.is_symlink() or self.root.is_junction():
            return
        try:
            entries = list(self.root.iterdir())
        except OSError:
            return
        cutoff = time.time() - self.grace_seconds
        for entry in entries:
            if cancelled():
                return
            try:
                if re.fullmatch(r'\.expired-AudioArchive-[0-9a-f]{12}', entry.name):
                    retired = entry
                else:
                    with self.lock:
                        if entry in self.active or not self.batch(entry) or entry.stat().st_mtime > cutoff:
                            continue
                        retired = entry.with_name('.expired-' + entry.name)
                        entry.rename(retired)
                if retired.is_dir() and not retired.is_symlink() and not retired.is_junction():
                    shutil.rmtree(retired)
            except OSError:
                continue  # Explorer may still be finishing a paste. Try again later.
