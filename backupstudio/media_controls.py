"""Windows System Media Transport Controls for the miniaudio player."""
import logging
import os

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication


def thumbnail_reference(png):
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream, RandomAccessStreamReference

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    try:
        writer.write_bytes(png)
        # InMemoryRandomAccessStream completes writes inline. GetResults raises
        # if no result is available, so this never waits on the GUI thread.
        written = stream.write_async(writer.detach_buffer()).get_results()
    finally:
        writer.detach_stream()
        writer.close()
    if written != len(png):
        raise OSError('Incomplete SMTC thumbnail')
    stream.seek(0)
    return RandomAccessStreamReference.create_from_stream(stream)


class MediaControls(QObject):
    button_pressed = Signal(int)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.controls = None
        self.token = None
        self.last = None
        self.artwork = b''
        self.failed = False
        self.uninit = None
        self.button_pressed.connect(self.handle_button, Qt.ConnectionType.QueuedConnection)

    def register(self):
        from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
        from winrt.windows.media.interop import get_for_window

        try:
            init_apartment(ApartmentType.SINGLE_THREADED)
        except OSError as exc:
            # Qt or another component can already own the thread apartment.
            if getattr(exc, 'winerror', None) not in (-2147417850, 0x80010106):
                raise
        else:
            self.uninit = uninit_apartment
        self.controls = get_for_window(int(self.window.winId()))
        self.token = self.controls.add_button_pressed(self.on_button)

    def on_button(self, _, args):
        self.button_pressed.emit(int(args.button))

    def set_artwork(self, pixmap):
        from .image_io import image_codec_lock

        data = QByteArray()
        if pixmap is not None and not pixmap.isNull():
            buffer = QBuffer(data)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            scaled = pixmap.scaled(QSize(192, 192), Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            with image_codec_lock:
                scaled.save(buffer, 'PNG')
            buffer.close()
        self.artwork = bytes(data)
        self.update()

    def update(self, state=None):
        window = self.window
        if (os.name != 'nt' or QGuiApplication.platformName() != 'windows'
                or not window.settings.register_smtc or window.close_pending or not window.current_path):
            self.close()
            return
        if self.failed:
            return
        state = window.player.state if state is None else state
        if self.controls is None and state not in ('playing', 'paused'):
            return
        title = window.now_playing.text()
        has_neighbors = window.next_button.isEnabled()
        metadata = (window.current_path, title, self.artwork)
        current = (state, metadata, has_neighbors)
        if current == self.last:
            return
        try:
            from winrt.windows.media import MediaPlaybackStatus, MediaPlaybackType

            if self.controls is None:
                self.register()
            controls = self.controls
            if self.last is None or metadata != self.last[1]:
                display = controls.display_updater
                display.clear_all()
                display.type = MediaPlaybackType.MUSIC
                display.music_properties.title = title
                if self.artwork:
                    try:
                        display.thumbnail = thumbnail_reference(self.artwork)
                    except (OSError, TypeError, ValueError):
                        logging.debug('Windows SMTC could not publish the thumbnail', exc_info=True)
                display.update()
            controls.is_play_enabled = True
            controls.is_pause_enabled = True
            controls.is_stop_enabled = True
            controls.is_next_enabled = controls.is_previous_enabled = has_neighbors
            controls.playback_status = {
                'playing': MediaPlaybackStatus.PLAYING,
                'paused': MediaPlaybackStatus.PAUSED,
                'loading': MediaPlaybackStatus.CHANGING,
            }.get(state, MediaPlaybackStatus.STOPPED)
            controls.is_enabled = True
            self.last = current
        except Exception:
            logging.exception('Windows SMTC registration or update failed')
            self.close()
            self.failed = True

    def handle_button(self, value):
        window = self.window
        if self.controls is None or window.close_pending or not window.settings.register_smtc:
            return
        from winrt.windows.media import SystemMediaTransportControlsButton as Button

        if value == Button.PLAY:
            if window.current_cache_path:
                window.player.command('resume')
            elif window.current_path:
                window.play_path(window.current_path)
        elif value == Button.PAUSE:
            window.player.command('pause')
        elif value == Button.STOP:
            window.player.stop()
        elif value == Button.NEXT:
            window.play_neighbor(1)
        elif value == Button.PREVIOUS:
            window.play_neighbor(-1)

    def close(self):
        controls, self.controls = self.controls, None
        if controls is not None:
            try:
                if self.token is not None:
                    controls.remove_button_pressed(self.token)
                controls.is_enabled = False
            except OSError:
                logging.debug('Windows SMTC was already disconnected', exc_info=True)
            finally:
                self.token = None
                del controls
        self.last = None
        if self.uninit:
            self.uninit()
            self.uninit = None
