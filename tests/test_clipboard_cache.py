import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from backupstudio.clipboard_cache import ClipboardExports, batch_name


class ClipboardCacheTests(unittest.TestCase):
    def test_keeps_active_batch_and_gives_replaced_batch_full_grace(self):
        with TemporaryDirectory() as directory:
            cache = ClipboardExports(directory)
            root = cache.destination()
            old, new = root / batch_name(), root / batch_name()
            old.mkdir()
            new.mkdir()
            old_file, new_file = old / '以前的 音频.ogg', new / '新的 音频.ogg'
            old_file.write_bytes(b'old')
            new_file.write_bytes(b'new')
            formal = Path(directory) / 'archive' / old.name
            formal.mkdir(parents=True)
            unrelated = root / 'user-files'
            unrelated.mkdir()
            expired = time.time() - cache.grace_seconds - 5
            os.utime(old, (expired, expired))
            cache.update([old_file])
            cache.prune()
            self.assertTrue(old.is_dir())
            cache.update([new_file])
            cache.prune()
            self.assertTrue(old.is_dir())
            os.utime(old, (expired, expired))
            os.utime(formal, (expired, expired))
            os.utime(unrelated, (expired, expired))
            cache.prune()
            self.assertFalse(old.exists())
            self.assertTrue(new_file.exists() and formal.exists() and unrelated.exists())
