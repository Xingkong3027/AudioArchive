"""History size, deletion and shared-library diagnostic actions."""
from pathlib import Path
from threading import Event
import time
from PySide6.QtCore import Qt, QThread, QTimer

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QVBoxLayout)

from .history_maintenance import retire_session, purge_session, delete_shared_experience, storage_usage
from .shared_diagnostics import inspect_library, repair_library
from .i18n import tr
from .metadata_ui import JobDialog


class DeleteExperienceDialog(QDialog):
    def __init__(self, label, parent):
        super().__init__(parent)
        self.setWindowTitle(tr('删除体验备份'))
        self.resize(520, 230)
        layout = QVBoxLayout(self)
        name = QLabel(label)
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setWordWrap(True)
        layout.addWidget(name)
        self.mode = QComboBox()
        options = (
            ('art', '仅删除体验封面与体验歌单', '删除这个体验的封面、文件夹图标和体验歌单。音频、进入记录和全局歌单均保留。'),
            ('exclusive', '删除体验独有音频', '永久删除只属于这个体验的音频。其他体验也收录过的音频及其关联保留。'),
            ('all', '删除体验所有音频', '永久删除这个体验收录的所有音频文件。其他体验和全局歌单也会失去这些共用音频。'),
        )
        self.descriptions = {}
        for value, title, description in options:
            self.mode.addItem(tr(title), value)
            self.descriptions[value] = tr(description)
        layout.addWidget(self.mode)
        self.description = QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.mode.currentIndexChanged.connect(self.show_description)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr('继续'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.show_description()

    def show_description(self, *_):
        self.description.setText(self.descriptions[self.mode.currentData()])


class HistoryMaintenanceActions:
    def init_history_usage(self):
        self.history_usage_task = None
        self.history_usage_pending = None
        self.history_usage_cache = None
        self.history_usage_allowed = Event()
        self.history_usage_timer = QTimer(self)
        self.history_usage_timer.setSingleShot(True)
        self.history_usage_timer.timeout.connect(self.resume_history_usage)

    def request_history_usage(self, dialog, force=False, *, manual=False):
        root = self.engine.root
        saved = self.history_usage_cache
        cached = saved[2] if saved and saved[0] == root else None
        dialog.storage_auto = self.settings.history_storage_auto
        if not manual and not dialog.storage_auto:
            pending = self.history_usage_pending
            task = self.history_usage_task
            manual_pending = pending and pending == (root, True)
            manual_running = task and task.property('manual') and task.property('root') == str(root)
            if pending and not pending[1]:
                self.history_usage_pending = None
            if task and not manual_running:
                task.requestInterruption()
            dialog.set_storage(cached, pending=bool(not cached and (manual_pending or manual_running)))
            return
        if cached and not force and not manual and time.monotonic() - saved[1] < 60:
            dialog.set_storage(cached)
            return
        if manual or dialog.isVisible():
            task = self.history_usage_task
            if task and task.property('root') == str(root) and not task.isInterruptionRequested():
                if manual:
                    task.setProperty('manual', True)
            else:
                if task:
                    task.requestInterruption()
                self.history_usage_pending = root, manual or self.history_usage_pending == (root, True)
            self.defer_history_usage()
        dialog.set_storage(cached, pending=cached is None)

    def defer_history_usage(self):
        if self.history_usage_task or self.history_usage_pending:
            self.history_usage_allowed.clear()
            self.history_usage_timer.start(240)

    def resume_history_usage(self):
        if self.close_pending:
            return
        if (self.history_task or self.browse_task or self.play_prepare_task or self.wave_task
                or self.preview_waiting or self.io_task):
            self.history_usage_timer.start(180)
            return
        self.history_usage_allowed.set()
        if self.history_usage_task or not self.history_usage_pending:
            return
        root, manual = self.history_usage_pending
        self.history_usage_pending = None
        if root != self.engine.root or not (manual or self.settings.history_storage_auto):
            return
        if not any(picker and picker.isVisible() for picker in (self.history_dialog, self.shared_history_dialog)):
            return
        from .app import Task

        def measure(stop):
            def cancelled():
                while not self.history_usage_allowed.wait(.05):
                    if stop():
                        return True
                return stop()
            return storage_usage(root, cancelled)

        task = self.history_usage_task = Task(measure, self)
        task.operation_label = 'History storage usage'
        task.setProperty('root', str(root))
        task.setProperty('manual', manual)

        def display(result):
            if root != self.engine.root or self.close_pending or task.isInterruptionRequested():
                return
            if result is not None:
                self.history_usage_cache = root, time.monotonic(), result
            for picker in (self.history_dialog, self.shared_history_dialog):
                if picker:
                    picker.set_storage(result, failed=result is None)

        def finished():
            self.history_usage_task = None
            task.deleteLater()
            if self.close_pending:
                self.try_finish_close()
            elif self.history_usage_pending:
                self.history_usage_timer.start(0)

        task.result.connect(display)
        task.error.connect(lambda _: display(None))
        task.finished.connect(finished)
        task.start(QThread.Priority.LowPriority)

    def delete_history_entry(self, item):
        if self.group_edit_busy():
            self.notify_error(tr('请等待当前文件处理任务结束。'))
            return
        root, engine = self.engine.root, self.engine
        scope = item.get('shared_scope')
        folder = None if scope else Path(self.path_aliases.get(item['folder'], item['folder']))
        key = scope[0] if scope else ''
        active = (engine.shared and engine.shared.key == key if scope else
                  engine.store and engine.store.folder == folder)
        if active and self.monitor_button.isChecked():
            QMessageBox.information(self, tr('删除会话'), tr('删除会影响正在备份的会话。请先暂停备份。'))
            return
        if scope:
            if not key:
                return
            dialog = DeleteExperienceDialog(item.get('name', key), self)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            mode = dialog.mode.currentData()
            explanation = dialog.descriptions[mode]
            dialog.deleteLater()
            if not accepted:
                return
            text = tr('确认对「{0}」的整个体验执行此操作？\n\n{1}\n\n此操作无法撤销。', item['name'], explanation)
        else:
            text = tr('永久删除整个会话？其中的音频、索引和还原点都会删除。\n\n{0}', folder)
        if QMessageBox.question(self, tr('确认永久删除'), text,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        library = self.shared_catalogue() if scope else None
        current_key = engine.shared.key if engine.shared and self.monitor_button.isChecked() else ''
        current_folder = engine.store.folder if engine.store and self.monitor_button.isChecked() else None
        self.library_busy = True
        self.monitor_button.setEnabled(False)
        def action(cancelled):
            try:
                if scope:
                    ids, warnings = delete_shared_experience(library, key, mode, cancelled, active_key=current_key)
                    if engine.shared is library:
                        library.blocked_visit.update(('', digest) for digest in ids)
                        engine.committed = {k: value for k, value in engine.committed.items() if value[1].stem not in ids}
                    if mode == 'art':
                        engine.experience.entries.pop('shared-experience:' + key, None)
                    return ids, warnings, ''
                if folder == current_folder:
                    raise ValueError(tr('删除会影响正在备份的会话。请先暂停备份。'))
                if folder in self.audio_cache.pending_folders():
                    raise ValueError(tr('此会话仍有待恢复的备份。请先恢复后再删除。'))
                retired = retire_session(root, folder, item.get('session_id'), cancelled)
                if engine.store and engine.store.folder == folder:
                    engine.excluded.update({k: pair[0] for k, pair in engine.committed.items()})
                    engine.committed.clear()
                    engine.store = None
                for sid, entry in list(engine.experience.entries.items()):
                    if entry['store'].folder == folder:
                        engine.experience.entries.pop(sid)
                if engine.library:
                    manager = engine.library
                    for k, store in list(manager.stores.items()):
                        if store.folder == folder:
                            manager.stores.pop(k)
                            for cache in (manager.visits, manager.dirty, manager.last_added):
                                cache.pop(store.session_id, None)
                warning = purge_session(retired)
                return set(), [warning] if warning else [], ''
            except InterruptedError:
                return set(), [], tr('操作已取消')
            except (OSError, ValueError, TypeError, KeyError) as exc:
                return set(), [], str(exc)
        def done(result):
            ids, warnings, error = result
            self.library_busy = False
            self.monitor_button.setEnabled(True)
            if error:
                self.notify_error(error)
                return
            if scope:
                if ((self.current_path and Path(self.current_path).stem in ids) or
                        (self.is_shared_view() and self.view_store.key == key and mode != 'art')):
                    self.release_player()
                if self.shared_history is not None and self.shared_history[0] == key and mode != 'art':
                    self.select_session(None)
                elif self.is_shared_view():
                    self.refresh_shared_view()
            elif self.history_folder == folder:
                self.release_player()
                self.select_session(None)
            elif self.current_path and Path(self.current_path).parent == folder:
                self.release_player()
            if not scope and self.view_store and self.view_store.folder == folder:
                self.display_store(engine.store)
            self.rebuild_source_links()
            self.history_usage_cache = None
            if self.history_usage_task:
                picker = self.shared_history_dialog if scope else self.history_dialog
                if picker:
                    self.request_history_usage(picker, True)
            if scope and self.shared_history_dialog:
                self.load_shared_history(force=True)
            elif self.history_dialog:
                self.load_history_picker(force=True)
            self.log(tr('已处理会话：{0}', item['name']))
            for warning in warnings:
                self.notify_error(warning)
            self.update_actions()
        self.run_io(action, done, tr('正在删除会话…'))

    def diagnose_shared_library(self):
        if not self.engine.shared or self.group_edit_busy():
            return
        self.run_shared_diagnostics(False)

    def run_shared_diagnostics(self, repair):
        library = self.engine.shared
        if not library or self.group_edit_busy():
            return
        from threading import Event
        stop = Event()
        self.library_busy = True
        job = JobDialog(tr('诊断和修复共享音频库'), 0, stop.set, self)
        job.show()
        def work(cancelled, progress):
            paused = lambda: cancelled() or stop.is_set()
            try:
                restored = repair_library(library, paused, progress) if repair else 0
                return inspect_library(library, paused, progress), restored, ''
            except InterruptedError:
                return None, 0, tr('操作已取消')
            except Exception as exc:
                return None, 0, str(exc)
        def done(result):
            self.library_busy = False
            report, restored, error = result
            job.finish(error)
            job.close()
            self.update_actions()
            if self.close_pending:
                return
            if error:
                self.notify_error(error)
                return
            if repair:
                self.log(tr('已恢复 {0} 个音频索引项。', restored))
                if self.is_shared_view():
                    self.refresh_shared_view()
            self.show_shared_diagnostics(report)
        self.run_io(work, done, tr('正在检查共享库…'), True, job.progress)

    def show_shared_diagnostics(self, report):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr('共享库诊断报告'))
        dialog.resize(720, 440)
        layout = QVBoxLayout(dialog)
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText('\n'.join(report['issues']) or tr('没有发现共享库索引与音频文件不一致。'))
        layout.addWidget(details, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        repair = QPushButton(tr('尝试修复'))
        repair.setEnabled(not report['unusable'] and bool(report['recoverable'] or report['cleanup']))
        buttons.addButton(repair, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(dialog.close)
        def confirm():
            if QMessageBox.question(dialog, tr('尝试修复'), tr('将备份现有索引，收录通过哈希验证的未索引文件，并清理无效引用。音频文件会保留。')) == QMessageBox.StandardButton.Yes:
                dialog.accept()
                self.run_shared_diagnostics(True)
        repair.clicked.connect(confirm)
        layout.addWidget(buttons)
        dialog.exec()
