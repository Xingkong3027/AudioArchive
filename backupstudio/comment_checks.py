"""Native/frozen UI checks for localized comments and quiet startup."""
from dataclasses import replace
from pathlib import Path
import shutil
import sys
import time
from unittest.mock import patch
from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QTabWidget
from .app import MainWindow, SettingsDialog
from .catalog import metadata
from .comments import PARTS, compose_comment
from .customization import customize_record
from .demo import create_demo
from .i18n import configure_language
from .storage import SessionStore


def check_comments(app, wait, root, report):
    settings = replace(create_demo(root / 'comment-data'), backup_auto_start=False,
                       ui_language='en', experience_enabled=False)
    native = MainWindow(root / 'comment-profile', settings)
    dialog = None
    try:
        native.show()
        with patch.object(native.engine, 'scan', side_effect=AssertionError('automatic source scan')):
            until = time.monotonic() + .2
            while time.monotonic() < until:
                app.processEvents()
                time.sleep(.01)
            native.start_scan(); native.start_scan(log_only=True)
            assert not native.monitor_button.isChecked()
            assert not native.timer.isActive() and not native.experience_timer.isActive()
            assert native.engine.store is None and not native.io_task
        native.engine.stable_seconds = 0
        native.monitor_button.setChecked(True)
        wait(lambda: not native.io_task)
        native.start_scan(); wait(lambda: not native.io_task)
        wait(lambda: len(native.model.rows) == 3)
        native.monitor_button.setChecked(False); wait(lambda: not native.io_task)
        # Applying the next-launch preference must not toggle the current state.
        native.apply_settings(replace(native.settings, backup_auto_start=True))
        wait(lambda: not native.io_task)
        assert not native.monitor_button.isChecked() and not native.timer.isActive()
        for language in ('en', 'zh-CN'):
            configure_language(language)
            dialog = SettingsDialog(replace(native.settings, metadata_enabled=True,
                        metadata_fields={'comment': 'replace'}, comment_parts=list(PARTS)), native)
            dialog.show()
            tabs = dialog.findChild(QTabWidget)
            tabs.setCurrentIndex(5)
            app.processEvents()
            screen = dialog.screen().availableGeometry()
            assert dialog.width() <= screen.width() and dialog.height() <= screen.height()
            assert all(box.isChecked() and box.isEnabled() for box in dialog.comment_boxes.values())
            assert dialog.tag_fields['comment'][1].isEnabled()
            if language == 'en':
                assert dialog.tag_fields['comment'][0].text() == 'Write comment'
                assert dialog.comment_boxes['description'].text() == 'Include experience description'
            dialog.grab().save(str(Path(report).parent / f'AudioArchive-comment-settings-{language}.png'))
            dialog.tag_fields['comment'][0].setChecked(False)
            assert all(not box.isEnabled() and box.isChecked() for box in dialog.comment_boxes.values())
            dialog.tag_fields['comment'][0].setChecked(True)
            dialog.metadata_enabled.setChecked(False)
            assert all(not box.isEnabled() for box in dialog.comment_boxes.values())
            dialog.close(); dialog = None
        configure_language('en')
        assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
        source = root / 'full-comment.ogg'
        shutil.copyfile(assets / 'test-tone.ogg', source)
        store = SessionStore.create(root / 'comment-history')
        with native.audio_cache.acquire(source) as lease:
            record, _ = store.copy_source(lease.path, dict(metadata(lease.path), _policy=dict(
                fields={'comment': 'replace'}, comment_parts=list(PARTS), comment_language='en')))
        info = dict(name='中文体验 🌟', universe_id='200', place_id='100', server_id='bound-server',
                    description=('完整第一行\nComplete second line 🙂\n' * 140) + 'END OF DESCRIPTION', details_status='ready')
        customize_record(store, record, info)
        expected, _ = compose_comment(record.options, info)
        formal = store.folder / record.filename
        native.show_full_comment(formal)
        wait(lambda: len(native.comment_dialogs) == 1 and not native.io_task)
        viewer = native.comment_dialogs[0]
        assert viewer.findChild(QPlainTextEdit).toPlainText() == expected
        assert viewer.windowTitle() == 'Full comment'
        copy = next(button for button in viewer.findChildren(QPushButton) if button.text() == 'Copy full comment')
        copy.click()
        assert app.clipboard().text() == expected
        viewer.grab().save(str(Path(report).parent / 'AudioArchive-full-comment-en.png'))
        viewer.close()
        assert not native.comment_dialogs
        # A queued request still resolves a decorated/moved session directory.
        moved = store.folder.with_name(store.folder.name + ' - Game')
        store.folder.rename(moved)
        native.path_aliases[str(store.folder)] = str(moved)
        native.show_full_comment(formal)
        wait(lambda: len(native.comment_dialogs) == 1 and not native.io_task)
        assert native.comment_dialogs[0].findChild(QPlainTextEdit).toPlainText() == expected
        # Empty comments use a localized placeholder and disable Copy.
        native.comment_dialogs[0].close()
        native.show_full_comment(source)
        wait(lambda: len(native.comment_dialogs) == 1 and not native.io_task)
        viewer = native.comment_dialogs[0]
        assert not viewer.findChild(QPlainTextEdit).toPlainText()
        assert viewer.findChild(QPlainTextEdit).placeholderText() == 'This audio has no comments.'
        assert not next(button for button in viewer.findChildren(QPushButton) if button.text() == 'Copy full comment').isEnabled()
        native.close()
        wait(lambda: not native.isVisible())
        assert not native.comment_dialogs and not any(native.audio_cache.pins.values())
    finally:
        if dialog:
            dialog.close()
        native.close()
        wait(lambda: not native.isVisible())
        native.deleteLater()
        configure_language('zh-CN')
    # Default-on startup still performs the first backup automatically.
    enabled = MainWindow(root / 'comment-enabled-profile', replace(settings, backup_auto_start=True))
    try:
        enabled.engine.stable_seconds = 0
        enabled.show()
        wait(lambda: len(enabled.model.rows) == 3)
        assert enabled.monitor_button.isChecked() and enabled.timer.isActive()
    finally:
        enabled.close()
        wait(lambda: not enabled.isVisible())
        enabled.deleteLater()
        configure_language('zh-CN')
    return ['startup disabled: no source/log scan; manual resume works',
            'next-launch preference does not toggle current backup',
            'Chinese/English nested comment settings fit 640x500',
            'full-comment viewer reads formal tags and copies complete multiline text',
            'comment viewer follows directory rename and handles empty comments',
            'startup enabled: initial automatic backup and clean close']
