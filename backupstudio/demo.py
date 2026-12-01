from pathlib import Path
import wave
import math
import struct
from .config import Settings


def add_demo_cover(path):
    """Embed artwork only in newly generated demonstration audio, never user files."""
    from PySide6.QtCore import Qt, QBuffer, QIODevice, QRectF
    from PySide6.QtGui import QImage, QPainter, QColor, QLinearGradient
    from mutagen.wave import WAVE
    from mutagen.id3 import APIC
    image = QImage(128, 128, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QLinearGradient(0, 0, 128, 128)
    gradient.setColorAt(0, QColor("#186f77"))
    gradient.setColorAt(1, QColor("#122841"))
    painter.fillRect(image.rect(), gradient)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#91e7ce"))
    painter.drawEllipse(QRectF(21, 21, 86, 86))
    painter.setBrush(QColor("#285869"))
    painter.drawEllipse(QRectF(43, 43, 42, 42))
    painter.setBrush(QColor("#def8eb"))
    painter.drawEllipse(QRectF(58, 58, 12, 12))
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    audio = WAVE(path)
    if audio.tags is None:
        audio.add_tags()
    audio.tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Generated demo cover", data=bytes(buffer.data())))
    audio.save()


def create_demo(root, artwork=False):
    root = Path(root)
    source, backup = root / "source", root / "backups"
    source.mkdir(parents=True, exist_ok=True)
    for name, frequency, seconds in [("glass_theme", 261.6256, 5), ("soft_chord", 329.6276, 4), ("night_signal", 440, 3)]:
        path = source / name  # Cache files deliberately have no extension.
        if not path.exists():
            rate = 22050
            with wave.open(str(path), "wb") as audio:
                audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                values = bytearray()
                for i in range(rate * seconds):
                    t = i / rate
                    envelope = min(1, t * 12, (seconds - t) * 8) * (.65 + .25 * math.sin(2 * math.pi * .6 * t))
                    tone = math.sin(2 * math.pi * frequency * t) + .2 * math.sin(2 * math.pi * frequency * 2 * t)
                    values.extend(struct.pack("<h", int(tone * envelope * 5000)))
                audio.writeframes(values)
            if artwork and name == "glass_theme":
                add_demo_cover(path)
    return Settings(str(source), str(backup), scan_ms=1500, experience_enabled=False)
