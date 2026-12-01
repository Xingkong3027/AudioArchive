from pathlib import Path
import tempfile
import time
import unittest
from PySide6.QtCore import QCoreApplication
from backupstudio.playback_checks import check_playback_paths


class PlaybackPathTests(unittest.TestCase):
    def test_unicode_vorbis_and_related_playback_states(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        def wait(predicate, seconds=10):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                app.processEvents()
                if predicate():
                    return
                time.sleep(.005)
            self.fail("Playback transition timed out")
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(len(check_playback_paths(app, wait, Path(folder))), 7)
