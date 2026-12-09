"""Shared metadata choices for preferences, export copies and explicit history edits."""
from dataclasses import replace
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QCheckBox,
    QComboBox, QDialog, QTabWidget, QScrollArea, QPushButton, QLineEdit, QFileDialog, QDialogButtonBox, QProgressBar)
from .config import archive_transfer_options
from .i18n import tr, current_language
from .naming import NAMING_MODES, prepared_record, requested_name


def bind_form_fields(form, changed, is_active, *fields):
    """Keep dependent inputs and their form labels in the same enabled state."""
    def update():
        enabled = is_active()
        for field in fields:
            field.setEnabled(enabled)
            label = form.labelForField(field)
            if label is not None:
                label.setEnabled(enabled)

    changed.connect(update)
    update()


class NamingOptions(QWidget):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        layout = QFormLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        self.enabled = QCheckBox(tr('重命名所有导出的音频'))
        self.mode = QComboBox()
        for label, value in NAMING_MODES:
            self.mode.addItem(tr(label), value)
        self.mode.setCurrentIndex(max(0, self.mode.findData(settings.filename_mode)))
        layout.addRow(self.enabled); layout.addRow(tr('命名方式'), self.mode)
        self.preserve_manual = QCheckBox(tr('保留手动命名')); self.preserve_manual.setChecked(True)
        layout.addRow(self.preserve_manual)
        bind_form_fields(layout, self.enabled.toggled, self.enabled.isChecked, self.mode, self.preserve_manual)


class TagOptions(QWidget):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.enabled = QCheckBox(tr('修改备份后音频元数据'))
        self.enabled.setChecked(settings.metadata_enabled)
        form.addRow(self.enabled)
        self.fields, self.comment_boxes = {}, {}
        for key, title in (('album', '专辑 ← 体验名称'), ('title', '歌曲名 ← 体验名称'),
                           ('artist', '歌手 ← 体验名称'), ('date', '日期 ← 首次备份时间'),
                           ('comment', '添加注释'), ('cover', '封面 ← 体验封面')):
            box, mode = QCheckBox(tr(title)), QComboBox()
            box.setChecked(key in settings.metadata_fields)
            mode.addItem(tr('仅补充空缺'), 'fill'); mode.addItem(tr('覆盖'), 'replace')
            if key == 'comment':
                mode.addItem(tr('添加（保留已有注释）'), 'append')
            mode.setCurrentIndex(max(0, mode.findData(settings.metadata_fields.get(key, 'fill'))))
            row = QHBoxLayout(); row.addWidget(box, 1); row.addWidget(mode)
            form.addRow(row)
            self.fields[key] = box, mode
            if key == 'comment':
                nested = QWidget(); layout = QVBoxLayout(nested)
                layout.setContentsMargins(20, 0, 0, 6)
                for part, label in (('name', '添加体验名称'), ('universe_id', '添加 Universe ID'),
                                    ('place_id', '添加 Place ID'), ('server_id', '添加服务器 ID'),
                                    ('description', '添加体验描述')):
                    child = QCheckBox(tr(label)); child.setChecked(part in settings.comment_parts)
                    self.comment_boxes[part] = child; layout.addWidget(child)
                form.addRow(nested)
            box.toggled.connect(self.update_enabled)
        self.enabled.toggled.connect(self.update_enabled)
        self.update_enabled()

    def update_enabled(self):
        for box, mode in self.fields.values():
            box.setEnabled(self.enabled.isChecked())
            mode.setEnabled(self.enabled.isChecked() and box.isChecked())
        for box in self.comment_boxes.values():
            box.setEnabled(self.enabled.isChecked() and self.fields['comment'][0].isChecked())

    def policy(self):
        return dict(mode='date_title', fields={key: mode.currentData() for key, (box, mode) in self.fields.items()
                    if self.enabled.isChecked() and box.isChecked()},
                    comment_parts=[key for key, box in self.comment_boxes.items() if box.isChecked()],
                    comment_language=current_language())


def scroll_page(widget):
    scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(widget)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    scroll.setStyleSheet('QScrollArea, QScrollArea > QWidget > QWidget {background:#111b28;border:0;}')
    widget.setAutoFillBackground(False)
    return scroll


class ConversionOptions:
    def __init__(self, form, options):
        self.mode = QComboBox()
        for name, value in (('不转换格式', 'keep'), ('仅转换其他格式', 'different'), ('全部重新转换', 'always')):
            self.mode.addItem(tr(name), value)
        self.mode.setCurrentIndex(self.mode.findData(options['conversion_mode']))
        self.mode.setToolTip(tr('仅转换其他格式时，已经是目标编码的文件保留原音频数据。') + '\n' +
                             tr('全部重新转换会再次编码已有的 MP3 或 Ogg Vorbis。'))
        form.addRow(tr('格式转换'), self.mode)
        self.target = QComboBox()
        for label, value in (('Ogg Vorbis (.ogg)', 'ogg'), ('WAV (.wav)', 'wav'), ('MP3 (.mp3)', 'mp3'), ('FLAC (.flac)', 'flac')):
            self.target.addItem(label, value)
        self.target.setCurrentIndex(self.target.findData(options['target_format']))
        form.addRow(tr('目标格式'), self.target)
        self.preserve = QCheckBox(tr('保留原有元数据与封面'))
        self.preserve.setChecked(options['preserve_source_tags'])
        form.addRow(self.preserve)

        bind_form_fields(form, self.mode.currentIndexChanged, lambda: self.mode.currentData() != 'keep',
                         self.target, self.preserve)

    def options(self):
        return dict(conversion_mode=self.mode.currentData(), target_format=self.target.currentData(),
                    preserve_source_tags=self.preserve.isChecked())


class ArchiveTransferPreferences(QWidget):
    def __init__(self, settings, *, clipboard, parent=None):
        super().__init__(parent)
        self.clipboard = clipboard
        saved = settings.archive_copy_options if clipboard else settings.archive_export_options
        options = archive_transfer_options(saved, settings.filename_mode, clipboard=clipboard)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        files = QWidget()
        form = QFormLayout(files)
        self.sidecars = {}
        if not clipboard:
            self.destination = QLineEdit(options['directory'])
            self.destination.setPlaceholderText(tr('留空时选择导出目录'))
            browse = QPushButton(tr('选择…'))
            browse.clicked.connect(self.choose)
            row = QHBoxLayout()
            row.addWidget(self.destination, 1)
            row.addWidget(browse)
            form.addRow(tr('导出目录'), row)
            for key, label in (('json', '保留 JSON（仅包含此次导出的音频）'),
                               ('png', '保留 PNG 体验封面'), ('icon', '保留 ICO 与 INI 文件夹图标')):
                box = QCheckBox(tr(label))
                box.setChecked(options[key])
                self.sidecars[key] = box
                form.addRow(box)
        self.conversion = ConversionOptions(form, options)
        self.naming = NamingOptions(replace(settings, filename_mode=options['rename_mode']))
        if clipboard:
            self.naming.enabled.setText(tr('重命名复制的音频'))
        self.naming.enabled.setChecked(options['rename'])
        self.naming.preserve_manual.setChecked(options['preserve_manual'])
        form.addRow(self.naming)
        tabs.addTab(scroll_page(files), tr('文件'))

        self.tags = TagOptions(replace(settings, metadata_enabled=options['metadata_enabled'],
                                       metadata_fields=options['fields'], comment_parts=options['comment_parts']))
        self.tags.enabled.setText(tr('修改副本元数据') if clipboard else tr('修改导出副本的元数据'))
        tabs.addTab(scroll_page(self.tags), tr('元数据'))
        self.skip = QCheckBox(tr('不再弹出此窗口'))
        self.skip.setChecked(options['skip_dialog'])
        self.skip.setToolTip(tr('可在设置中的复制与导出重新显示此窗口。'))
        layout.addWidget(self.skip)

    def choose(self):
        path = QFileDialog.getExistingDirectory(self, tr('选择导出目录'), self.destination.text())
        if path:
            self.destination.setText(path)

    def options(self):
        return archive_transfer_options(dict(
            **self.conversion.options(),
            directory='' if self.clipboard else self.destination.text().strip(),
            skip_dialog=self.skip.isChecked(),
            rename=self.naming.enabled.isChecked(), rename_mode=self.naming.mode.currentData(),
            preserve_manual=self.naming.preserve_manual.isChecked(),
            metadata_enabled=self.tags.enabled.isChecked(),
            fields={key: mode.currentData() for key, (box, mode) in self.tags.fields.items() if box.isChecked()},
            comment_parts=[key for key, box in self.tags.comment_boxes.items() if box.isChecked()],
            **{key: box.isChecked() for key, box in self.sidecars.items()},
        ), self.naming.mode.currentData(), clipboard=self.clipboard)


class DetailedExportDialog(QDialog):
    def __init__(self, settings, count, destination, parent=None, *, clipboard=False):
        super().__init__(parent)
        self.setWindowTitle(tr('高级复制音频' if clipboard else '详细另存为'))
        self.resize(640, 510)
        layout = QVBoxLayout(self)
        label = QLabel(tr('复制 {0} 个音频；名称与标签设置只用于副本。', count) if clipboard else
                       tr('另存为 {0} 个音频；在目标位置新建独立目录。', count))
        label.setWordWrap(True)
        layout.addWidget(label)
        self.preferences = ArchiveTransferPreferences(settings, clipboard=clipboard)
        self.naming = self.preferences.naming
        self.tags = self.preferences.tags
        if not clipboard:
            self.destination = self.preferences.destination
            if not self.destination.text():
                self.destination.setText(destination)
            self.keep_json = self.preferences.sidecars['json']
            self.keep_png = self.preferences.sidecars['png']
            self.keep_icon = self.preferences.sidecars['icon']
        layout.addWidget(self.preferences, 1)
        role = QDialogButtonBox.StandardButton.Ok if clipboard else QDialogButtonBox.StandardButton.Save
        buttons = QDialogButtonBox(role | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(role).setText(tr('复制' if clipboard else '另存为'))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def options(self):
        return self.preferences.options()


class HistoryRenameDialog(QDialog):
    def __init__(self, settings, store, info, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('重命名所有文件')); self.resize(620, 410)
        layout = QVBoxLayout(self)
        hint = QLabel(tr('重新命名此历史会话的 {0} 个音频，并更新 JSON 索引。\n不改音频内容、元数据和原始歌名；编号与首次备份时间保留。\n重名自动加后缀，取消时已完成的改名保留。', len(store.records)))
        hint.setWordWrap(True); layout.addWidget(hint)
        self.mode = QComboBox()
        for label, value in NAMING_MODES:
            self.mode.addItem(tr(label), value)
        self.mode.setCurrentIndex(max(0, self.mode.findData(settings.filename_mode)))
        layout.addWidget(self.mode)
        self.preserve_manual = QCheckBox(tr('保留手动命名')); self.preserve_manual.setChecked(True)
        layout.addWidget(self.preserve_manual)
        self.preview = QLabel(); self.preview.setWordWrap(True)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(scroll_page(self.preview), 1)
        def update_preview():
            lines = []
            for index, record in enumerate(store.records[:3]):
                try:
                    if self.preserve_manual.isChecked() and record.manual_name:
                        lines.append(record.filename + '\n→ ' + tr('保留手动命名')); continue
                    draft = prepared_record(record, self.mode.currentData(), record.sequence or index + 1, store.created_at)
                    lines.append(record.filename + '\n→ ' + requested_name(draft, info))
                except ValueError as exc:
                    lines.append(str(exc))
            self.preview.setText(tr('命名预览（实际重名会加后缀）：') + '\n\n' + '\n\n'.join(lines))
        self.mode.currentIndexChanged.connect(update_preview); self.preserve_manual.toggled.connect(update_preview); update_preview()
        missing = QLabel(tr('仅使用此会话保存的体验资料。缺少名称时使用 Place ID 或“未识别体验”；可先重新获取体验资料。'))
        missing.setWordWrap(True); layout.addWidget(missing)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        button = buttons.button(QDialogButtonBox.StandardButton.Apply); button.setText(tr('开始重命名'))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        button.clicked.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)


class HistoryMetadataDialog(QDialog):
    def __init__(self, settings, count, selected, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('补充历史音频元数据'))
        self.resize(640, 510)
        layout = QVBoxLayout(self)
        hint = QLabel(tr('修改当前历史会话的备份音频，文件名保持原样。\n仅使用该会话保存的体验资料；修改前保留恢复副本，缺少的字段会跳过。'))
        hint.setWordWrap(True); layout.addWidget(hint)
        self.scope = QComboBox(); self.scope.addItem(tr('全部 {0} 个音频', count), 'all')
        if selected:
            self.scope.addItem(tr('选中的 {0} 个音频', selected), 'selected')
        layout.addWidget(self.scope)
        self.tags = TagOptions(replace(settings, metadata_enabled=True))
        layout.addWidget(scroll_page(self.tags), 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.setText(tr('补充元数据'))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        self.apply_button.clicked.connect(self.accept); buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        def enabled():
            self.apply_button.setEnabled(bool(self.tags.policy()['fields']))
        self.tags.enabled.toggled.connect(enabled)
        for box, _ in self.tags.fields.values():
            box.toggled.connect(enabled)
        enabled()


class MetadataRestoreDialog(QDialog):
    def __init__(self, count, selected, all_files=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('还原音频元数据')); self.resize(540, 300)
        layout = QVBoxLayout(self)
        hint = QLabel(tr('恢复已保存的修改前元数据，包括原有标题、专辑、歌手、日期、注释和封面。\n文件名、编号、首次备份时间和音频内容保持不变，并更新 JSON 索引。'))
        hint.setWordWrap(True); layout.addWidget(hint)
        self.scope = QComboBox()
        self.scope.addItem(tr('全部 {0} 个音频', count), 'all')
        if selected:
            self.scope.addItem(tr('选中的 {0} 个音频', selected), 'selected')
        self.scope.setCurrentIndex(0 if all_files or not selected else 1)
        layout.addWidget(self.scope)
        note = QLabel(tr('没有恢复记录的音频会跳过，不会清空未知的原有信息。\n旧版使用最早可用的恢复副本，可能包含更早写入的元数据。\n还原前保留当前副本；还原后停止对此音频自动写入体验元数据，仍可手动补充。'))
        note.setObjectName('muted'); note.setWordWrap(True); layout.addWidget(note, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Apply).setText(tr('开始还原'))
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        buttons.rejected.connect(self.reject); layout.addWidget(buttons)


class JobDialog(QDialog):
    def __init__(self, title, count, cancel, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title); self.resize(470, 180)
        self.running, self.cancel_action = True, cancel
        layout = QVBoxLayout(self)
        self.status = QLabel(tr('已处理 {0} / {1}', 0, count) if count else tr('正在查找原始音频…'))
        self.status.setWordWrap(True)
        layout.addWidget(self.status, 1)
        self.bar = QProgressBar()
        self.bar.setRange(0, count)
        self.bar.setValue(0)
        layout.addWidget(self.bar)
        self.button = QPushButton(tr('取消'))
        self.button.clicked.connect(self.stop)
        layout.addWidget(self.button)

    def progress(self, value):
        if not self.running or not self.button.isEnabled():
            return
        current, total, *context = value
        self.bar.setRange(0, total)
        self.bar.setValue(current)
        if total:
            text = tr('已处理 {0} / {1}', current, total)
            if context and context[0]:
                text += '\n' + context[0]
        else:
            text = tr('正在查找原始音频…')
        self.status.setText(text)

    def stop(self):
        if self.running:
            self.cancel_action(); self.button.setEnabled(False)
            self.status.setText(tr('正在安全结束当前操作…'))
        else:
            self.accept(); self.deleteLater()

    def finish(self, message):
        self.running = False; self.status.setText(message)
        self.bar.hide()
        self.button.setEnabled(True); self.button.setText(tr('关闭'))
        if not self.isVisible():
            self.deleteLater()

    def closeEvent(self, event):
        if self.running:
            self.cancel_action()
        else:
            self.deleteLater()
        super().closeEvent(event)
