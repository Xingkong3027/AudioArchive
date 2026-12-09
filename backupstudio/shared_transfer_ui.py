"""Shared copy/export preferences reused by the settings and action dialogs."""
from dataclasses import replace

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLineEdit, QPushButton, QWidget)

from .config import shared_transfer_options
from .i18n import current_language, tr
from .metadata_ui import ConversionOptions, TagOptions


class SharedTransferPreferences(QWidget):
    def __init__(self, settings, clipboard, *, experience=False, parent=None):
        super().__init__(parent)
        self.clipboard = clipboard
        choice = settings.shared_copy_options if clipboard else settings.shared_export_options
        options = shared_transfer_options(choice)
        form = QFormLayout(self)
        self.names = QComboBox()
        for label, value in (('使用显示名称', 'display'), ('使用源文件名', 'original'), ('使用文件哈希', 'hash')):
            self.names.addItem(tr(label), value)
        self.names.setCurrentIndex(self.names.findData(options['names']))
        form.addRow(tr('副本文件名'), self.names)
        self.source = QComboBox()
        for label, value in (('跟随所有音频显示方式', 'appearance'), ('各音频首次备份体验', 'first'),
                             ('各音频最近发现体验', 'last'), ('不使用体验资料', 'hash')):
            self.source.addItem(tr(label), value)
        self.source.setCurrentIndex(self.source.findData(options['source']))
        form.addRow(tr('所有音频的体验资料来源'), self.source)
        if experience:
            form.setRowVisible(self.source, False)
        if not clipboard:
            self.directory = QLineEdit(options['directory'], self)
            line = QHBoxLayout()
            self.directory.setPlaceholderText(tr('留空时选择导出目录'))
            line.addWidget(self.directory, 1)
            browse = QPushButton(tr('选择…'))
            browse.clicked.connect(self.choose_directory)
            line.addWidget(browse)
            form.addRow(tr('导出目录'), line)
        self.conversion = ConversionOptions(form, options)
        self.skip = QCheckBox(tr('不再弹出此窗口'))
        self.skip.setChecked(options['skip_dialog'])
        self.skip.setToolTip(tr('可在设置中的共享库复制与导出重新修改。'))
        form.addRow(self.skip)
        self.tags = TagOptions(replace(settings, metadata_enabled=options['metadata_enabled'],
                                       metadata_fields=options['fields'], comment_parts=options['comment_parts']))
        self.tags.enabled.setText(tr('修改副本元数据'))
        form.addRow(self.tags)

    def choose_directory(self):
        value = QFileDialog.getExistingDirectory(self, tr('选择导出目录'), self.directory.text())
        if value:
            self.directory.setText(value)

    def options(self):
        return shared_transfer_options(dict(
            **self.conversion.options(),
            names=self.names.currentData(), source=self.source.currentData(),
            directory='' if self.clipboard else self.directory.text().strip(),
            skip_dialog=self.skip.isChecked(), metadata_enabled=self.tags.enabled.isChecked(),
            fields={key: mode.currentData() for key, (box, mode) in self.tags.fields.items() if box.isChecked()},
            comment_parts=[key for key, box in self.tags.comment_boxes.items() if box.isChecked()],
        ))


def metadata_policy(options):
    return dict(fields=options['fields'] if options['metadata_enabled'] else {},
                comment_parts=options['comment_parts'], comment_language=current_language())

