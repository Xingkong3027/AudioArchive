"""Progress and exportable results for clipboard and export jobs."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFileDialog, QLabel, QMessageBox, QPlainTextEdit, QVBoxLayout

from .i18n import tr
from .metadata_ui import JobDialog


class TransferProgressDialog(JobDialog):
    def __init__(self, title, count, cancel, parent):
        super().__init__(title, count, cancel, parent)
        self.status.setTextFormat(Qt.TextFormat.PlainText)

    def progress(self, value):
        super().progress(value)
        if self.running and self.button.isEnabled():
            current, total, *details = value
            fraction = details[1] if len(details) > 1 else 0
            self.bar.setRange(0, total * 1000)
            self.bar.setValue(int((current + fraction) * 1000))

    def reject(self):
        if self.running:
            self.stop()
        else:
            super().reject()

    def closeEvent(self, event):
        if self.running:
            self.stop()
            event.ignore()
        else:
            event.accept()

    def complete(self):
        self.running = False
        self.accept()
        self.deleteLater()


def issue_text(issue):
    return '\n'.join(part for part in (
        '[' + tr('失败' if issue['failed'] else '提示') + '] ' + issue['reason'],
        tr('源：{0}', issue['source']) if issue['source'] else '',
        tr('输出：{0}', issue['name']) if issue['name'] else '',
    ) if part)


class TransferIssuesDialog(QDialog):
    def __init__(self, summary, issues, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr('音频处理明细'))
        self.resize(670, 420)
        layout = QVBoxLayout(self)
        headline = QLabel(summary)
        headline.setTextFormat(Qt.TextFormat.PlainText)
        headline.setWordWrap(True)
        layout.addWidget(headline)
        self.text = '\n\n'.join(issue_text(item) for item in issues)
        detail = QPlainTextEdit()
        detail.setReadOnly(True)
        shown = '\n\n'.join(issue_text(item) for item in issues[:300])
        if len(issues) > 300:
            shown += '\n\n' + tr('此处显示前 300 项，可导出完整明细。')
        detail.setPlainText(shown)
        layout.addWidget(detail, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr('关闭'))
        buttons.rejected.connect(self.close)
        buttons.addButton(tr('导出明细…'), QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(
            lambda: self.save_report(summary))
        layout.addWidget(buttons)

    def save_report(self, summary):
        name, _ = QFileDialog.getSaveFileName(self, tr('导出明细'), 'AudioArchive-transfer-report.txt', tr('文本 (*.txt)'))
        if not name:
            return
        try:
            Path(name).write_text(summary + '\n\n' + self.text + '\n', encoding='utf-8-sig')
        except OSError as exc:
            QMessageBox.warning(self, tr('无法保存明细'), str(exc))

