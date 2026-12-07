"""Per-file shared-library migration failure records and a copyable report."""
import csv
from io import StringIO

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHeaderView, QHBoxLayout,
                               QLabel, QPlainTextEdit, QPushButton, QTableView, QVBoxLayout)

from .i18n import tr


COLUMNS = (
    ('filename', '音频文件'), ('folder', '所在目录'), ('reason', '未迁移原因'),
    ('path', '完整路径'), ('original_name', '原始文件名'),
    ('source_sha256', '源音频 SHA-256'), ('current_sha256', '旧归档 SHA-256'),
)
REASONS = {
    'missing_hash': '缺少源哈希',
    'missing_original_tags': '缺少可验证的原始标签',
    'snapshot_mismatch': '原始标签还原后哈希不匹配',
    'archive_unverified': '归档缺失或校验失败',
}


def field_value(row, key):
    value = row.get(key, '')
    return tr(REASONS.get(value, '未知')) if key == 'reason' else str(value or '')


def report_text(rows):
    output = StringIO(newline='')
    writer = csv.writer(output, dialect='excel-tab', lineterminator='\n')
    writer.writerow([tr(label) for _, label in COLUMNS])
    for row in rows:
        writer.writerow([field_value(row, key) for key, _ in COLUMNS])
    return output.getvalue()


class FailureModel(QAbstractTableModel):
    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.rows = rows

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return tr(COLUMNS[section][1])
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return field_value(self.rows[index.row()], COLUMNS[index.column()][0])
        return None


class ImportFailuresDialog(QDialog):
    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('共享库迁移失败明细'))
        self.resize(900, 540)
        self.setMinimumSize(580, 400)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr('{0} 条音频未迁移', len(rows))))
        self.table = QTableView()
        self.model = FailureModel(rows, self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(29)
        self.table.setColumnWidth(0, 245)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(2, 205)
        layout.addWidget(self.table, 3)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        layout.addWidget(self.detail, 2)
        actions = QHBoxLayout()
        copy_all = QPushButton(tr('复制完整明细'))
        copy_all.clicked.connect(lambda: self.copy_rows(rows))
        actions.addWidget(copy_all)
        self.copy_selected = QPushButton(tr('复制选中明细'))
        self.copy_selected.clicked.connect(lambda: self.copy_rows(
            [rows[i.row()] for i in self.table.selectionModel().selectedRows()]))
        actions.addWidget(self.copy_selected)
        self.status = QLabel()
        actions.addWidget(self.status, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr('关闭'))
        buttons.rejected.connect(self.close)
        actions.addWidget(buttons)
        layout.addLayout(actions)
        self.table.selectionModel().currentRowChanged.connect(self.update_detail)
        self.table.selectionModel().selectionChanged.connect(
            lambda *_: self.copy_selected.setEnabled(self.table.selectionModel().hasSelection()))
        if rows:
            self.table.selectRow(0)
        else:
            copy_all.setEnabled(False)
            self.copy_selected.setEnabled(False)

    def update_detail(self, index, _):
        row = self.model.rows[index.row()] if index.isValid() else None
        self.detail.setPlainText('\n'.join(f'{tr(label)}  {field_value(row, key)}'
                                           for key, label in COLUMNS) if row else '')

    def copy_rows(self, rows):
        if rows:
            QApplication.clipboard().setText(report_text(rows))
            self.status.setText(tr('已复制 {0} 条明细', len(rows)))

