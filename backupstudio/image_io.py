"""Coordinate Qt image codecs across the GUI and thumbnail workers."""
from threading import RLock


# A codec can enter a Python Qt binding while another thread is using the
# image plugin registry. Acquire this lock before either thread enters Qt.
image_codec_lock = RLock()
