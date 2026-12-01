"""User filenames with the same recoverable commit and index identity as batch names."""
from dataclasses import replace
from pathlib import Path
import re
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QLineEdit, QDialogButtonBox
from .storage import safe_name, timestamp
from .i18n import tr


def manual_filename(text, extension):
    # Extension is fixed separately. Reject invalid input instead of silently
    # turning a user-supplied path into another filename.
    if (not text or text != text.strip(' .') or not safe_name(text)
            or any(c in '\\/:*?"<>|' or ord(c) < 32 for c in text)
            or re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?', text, re.I)
            or len((text + extension).encode('utf-16-le')) > 510):
        raise ValueError(tr('请输入有效的 Windows 文件名，不能包含路径或保留名称。'))
    return text + extension


def manual_plan(store, record, text):
    name = manual_filename(text, Path(record.filename).suffix)
    if name.casefold() == record.filename.casefold():
        name = record.filename
    if any(p.name.casefold() == name.casefold() and p.name != record.filename for p in store.folder.iterdir()):
        raise ValueError(tr('同名文件已存在，请使用其他名称。'))
    original = record
    if not record.name_stamp:
        from .naming import prepared_record
        try:
            original = prepared_record(record, record.options.get('mode', 'date_title'), record.sequence)
        except ValueError:
            pass
    return {record.id: replace(original, filename=name, manual_name=True, manual_named_at=timestamp(),
                               options=dict(record.options), customized=list(record.customized),
                               comment_state=dict(record.comment_state))}


class ManualRenameDialog(QDialog):
    def __init__(self, record, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('手动重命名')); self.resize(480, 190)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr('文件名（扩展名保持不变）')))
        self.extension = Path(record.filename).suffix
        self.name = QLineEdit(Path(record.filename).stem)
        self.name.selectAll(); layout.addWidget(self.name)
        self.preview = QLabel(); self.preview.setWordWrap(True); layout.addWidget(self.preview)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save.setText(tr('手动重命名'))
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)
        def validate():
            try:
                self.preview.setText(manual_filename(self.name.text(), self.extension))
                self.save.setEnabled(True)
            except ValueError as exc:
                self.preview.setText(str(exc)); self.save.setEnabled(False)
        self.name.textChanged.connect(validate); validate()


class ManualNamingActions:
    def rename_selected_manual(self):
        if not self.view_store or self.browse_task or self.metadata_job or self.export_task or self.export_pending or getattr(self, 'library_busy', False):
            self.notify_error(tr('请等待当前文件处理任务结束。')); return
        records = self.transfer_records(False)
        if len(records) != 1:
            return
        record = records[0]
        folder, sid = self.view_store.folder, self.view_store.session_id
        dialog = ManualRenameDialog(record, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater(); return
        text = dialog.name.text(); dialog.deleteLater()
        def work(store, cancelled):
            from .renaming import rename_batch, save_names_before
            from .restore import checkpoint
            current = next((r for r in store.records if r.id == record.id), None)
            if current is None:
                raise ValueError(tr('音频记录已变化，已跳过。'))
            plan = manual_plan(store, current, text)
            checkpoint(store, self.settings, tr('手动重命名之前'), cancelled)
            save_names_before(store)
            result = rename_batch(store, [current.id], plan, cancelled)
            if result.get('error') or result['warnings']:
                raise ValueError(result.get('error') or '\n'.join(result['warnings']))
            for _, path, updated in result['changes']:
                self.audio_cache.remember(Path(path), updated.sha256)
            try:
                if not cancelled():
                    checkpoint(store, self.settings, tr('手动重命名之后'), cancelled)
            except InterruptedError:
                pass  # The rename already committed; still update the UI paths.
            if self.engine.library and store.layout.get('mode') == 'experience':
                self.engine.library.summary(store)
            return result
        def done(result):
            self.apply_file_changes(result['changes'])
            if self.view_store and self.view_store.session_id == sid and not self.browse_task:
                self.display_store(self.view_store)
            if result['changes']:
                self.log(tr('音频已手动重命名：{0}', result['changes'][0][2].filename))
            self.update_live_history()
        self.run_library(folder, sid, work, done, tr('正在重命名音频…'))
