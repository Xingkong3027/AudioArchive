"""Persistent audio groups and their actions in the flat backup table."""
from dataclasses import replace
import re
import uuid

from PySide6.QtGui import QColor
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QMenu,
    QMessageBox, QPushButton, QSpinBox,
)

from .i18n import tr


MAX_GROUP_NUMBER = 999_999_999


def numbered_groups(groups):
    """Keep valid numbers and assign any legacy or conflicting ones in input order."""
    if not isinstance(groups, dict):
        return {}
    result = {
        key: dict(group) for key, group in groups.items()
        if key and isinstance(group, dict)
        and isinstance(group.get('name'), str) and group['name']
        and re.fullmatch(r'#[0-9a-fA-F]{6}', str(group.get('color', '')))
    }
    numbers = set()
    missing = []
    for group in result.values():
        number = group.get('number')
        if type(number) is int and 1 <= number <= MAX_GROUP_NUMBER and number not in numbers:
            numbers.add(number)
        else:
            missing.append(group)
    number = 1
    for group in missing:
        while number in numbers:
            number += 1
        group['number'] = number
        number += 1
    return dict(sorted(result.items(), key=lambda item: item[1]['number']))


def audio_groups(store):
    return numbered_groups(store.layout.get('audio_groups', {})) if store else {}


def next_group_number(groups):
    numbers = {group['number'] for group in groups.values()}
    return next(number for number in range(1, len(numbers) + 2) if number not in numbers)


def group_label(group):
    return f"{group['number']}. {group['name']}" if 'number' in group else group['name']


def group_rows(store, rows):
    groups = audio_groups(store)
    if not groups:
        return []
    headers = dict(groups)
    headers[''] = dict(name=tr('未分类'), color=None)
    order = {key: i for i, key in enumerate(headers)}
    counts = dict.fromkeys(headers, 0)
    for row in rows:
        key = row['group_id'] if row.get('group_id') in groups else ''
        row.update(group_id=key, group_order=order[key], group_color=headers[key]['color'])
        counts[key] += 1
    return [
        dict(path='', stable_id=(store.session_id, 'group', key), group_header=True,
             group_id=key, group_order=order[key], group_color=group['color'],
             name=tr('{0} · {1} 个音频', group_label(group), counts[key]))
        for key, group in headers.items()
    ]


class GroupDialog(QDialog):
    def __init__(self, group=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('编辑分组') if group else tr('为分组起名'))
        self.setMinimumWidth(330)
        layout = QFormLayout(self)
        self.name = QLineEdit(group['name'] if group else '')
        self.name.setMaxLength(64)
        self.name.setPlaceholderText(tr('输入分组名称'))
        layout.addRow(tr('名称'), self.name)
        self.number = QSpinBox()
        self.number.setRange(0, MAX_GROUP_NUMBER)
        self.number.setSpecialValueText(tr('自动编号'))
        self.number.setValue(group['number'] if group else 0)
        self.number.setToolTip(tr('1–9 号用对应数字键，10 号用 0。编号越小越靠前。'))
        layout.addRow(tr('分组编号'), self.number)
        self.color = QColor(group['color'] if group else '#65b9a7')
        self.color_button = QPushButton()
        self.color_button.clicked.connect(self.choose_color)
        layout.addRow(tr('颜色'), self.color_button)
        self.update_color()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        accept = buttons.button(QDialogButtonBox.StandardButton.Ok)
        accept.setText(tr('确定'))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def choose_color(self):
        color = QColorDialog.getColor(self.color, self, tr('选择分组颜色'))
        if color.isValid():
            self.color = color
            self.update_color()

    def update_color(self):
        self.color_button.setText(self.color.name().upper())
        text = '#121923' if self.color.lightness() > 140 else '#ffffff'
        self.color_button.setStyleSheet(f'background:{self.color.name()}; color:{text};')


class GroupActions:
    def group_key_pressed(self, event):
        if (event.type() != QEvent.Type.KeyPress
                or event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
                or not Qt.Key.Key_0 <= event.key() <= Qt.Key.Key_9):
            return False
        number = event.key() - Qt.Key.Key_0 or 10
        key = next((key for key, group in audio_groups(self.view_store).items()
                    if group['number'] == number), None)
        if key is None or not self.table.selectionModel().hasSelection():
            return False
        if not event.isAutoRepeat() and not self.group_edit_busy():
            self.move_to_group(key)
        event.accept()
        return True

    def group_edit_busy(self):
        return any((self.close_pending, self.browse_task, self.metadata_job,
                    self.export_task, self.export_pending, getattr(self, 'library_busy', False)))

    def toggle_group(self, key):
        self.proxy.toggle_group(key)
        self.apply_filter()
        self.update_actions()
        self.schedule_covers()

    def change_groups(self, view, action):
        if not view or not self.view_store or self.view_store.session_id != view.session_id or self.group_edit_busy():
            self.notify_error(tr('请等待当前文件处理任务结束。'))
            return
        viewed_records = list(view.records)
        def work(store, _):
            # Preserve the IDs assigned while browsing a legacy session.
            known = {record.filename for record in store.records}
            records = store.records + [record for record in viewed_records if record.filename not in known]
            groups, records = action(audio_groups(store), records)
            before = store.layout, store.records, store.next_sequence
            store.layout = dict(store.layout, audio_groups=groups)
            store.records = records
            store.next_sequence = max(store.next_sequence, max((r.sequence for r in records), default=0) + 1)
            try:
                store.save()
            except Exception:
                store.layout, store.records, store.next_sequence = before
                raise
            return store
        def done(store):
            if self.view_store and store.session_id == self.view_store.session_id:
                self.display_store(store)
            self.status_label.setText(tr('分组已保存。'))
        self.run_library(view.folder, view.session_id, work, done, tr('正在保存分组…'))
        self.update_actions()

    def create_group(self):
        self.edit_group()

    def edit_group(self, key=None, *, assign_selected=False):
        view = self.view_store
        if not view or self.group_edit_busy():
            return
        group = audio_groups(view).get(key)
        if key is not None and not group:
            return
        selected = {record.id for record in self.transfer_records(False)} if assign_selected else set()
        dialog = GroupDialog(group, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater()
            return
        name = dialog.name.text().strip()
        number = dialog.number.value()
        color = dialog.color.name()
        dialog.deleteLater()
        destination = key or uuid.uuid4().hex
        def apply(groups, records):
            old = groups.get(destination)
            if key and not old:
                raise ValueError(tr('分组已不存在。'))
            assigned = number or next_group_number({k: g for k, g in groups.items() if k != destination})
            occupied = next((g for k, g in groups.items() if k != destination and g['number'] == assigned), None)
            if occupied:
                if not old:
                    raise ValueError(tr('该分组编号已被使用。'))
                occupied['number'] = old['number']
            names = {g['name'].casefold() for k, g in groups.items() if k != destination}
            label = name
            if not label:
                suffix = assigned
                label = tr('分组{0}', suffix)
                while label.casefold() in names:
                    suffix += 1
                    label = tr('分组{0}', suffix)
            if label.casefold() in names:
                raise ValueError(tr('已有同名分组。'))
            groups[destination] = dict(name=label, color=color, number=assigned)
            return groups, [replace(r, group_id=destination) if r.id in selected else r for r in records]
        self.change_groups(view, apply)

    def move_to_group(self, key):
        view = self.view_store
        ids = {r.id for r in self.transfer_records(False)}
        if not ids:
            return
        def apply(groups, records):
            if key and key not in groups:
                raise ValueError(tr('分组已不存在。'))
            return groups, [replace(r, group_id=key) if r.id in ids else r for r in records]
        self.change_groups(view, apply)

    def dissolve_group(self, key):
        view = self.view_store
        group = audio_groups(view).get(key)
        if not group or self.group_edit_busy():
            return
        if QMessageBox.question(self, tr('解散分组'), tr('解散「{0}」并将其中音频移回未分类？', group['name'])) != QMessageBox.StandardButton.Yes:
            return
        def apply(groups, records):
            groups.pop(key, None)
            return groups, [replace(r, group_id='') if r.group_id == key else r for r in records]
        self.change_groups(view, apply)

    def add_group_move_menu(self, menu):
        submenu = menu.addMenu(tr('移到分组'))
        submenu.addAction(tr('新建分组…'), lambda: self.edit_group(assign_selected=True))
        groups = audio_groups(self.view_store)
        if groups:
            submenu.addSeparator()
            for key, group in groups.items():
                submenu.addAction(group_label(group), lambda _checked=False, k=key: self.move_to_group(k))
            submenu.addAction(tr('未分类'), lambda: self.move_to_group(''))
        submenu.setEnabled(not self.group_edit_busy())

    def copy_group(self, *, group_id):
        if self.group_edit_busy():
            return
        records = self.transfer_records(False, group_id=group_id)
        if records:
            self.copy_archive_files(self.view_store.folder / record.filename for record in records)

    def group_context_menu(self, row, point):
        key = row['group_id']
        menu = QMenu(self)
        label = '展开分组' if self.proxy.group_collapsed(key) else '收起分组'
        menu.addAction(tr(label), lambda: self.toggle_group(key))
        if key:
            menu.addAction(tr('编辑分组'), lambda: self.edit_group(key)).setEnabled(not self.group_edit_busy())
            menu.addAction(tr('解散分组'), lambda: self.dissolve_group(key)).setEnabled(not self.group_edit_busy())
        menu.addSeparator()
        available = not self.group_edit_busy() and bool(self.transfer_records(False, group_id=key))
        for label, operation in (
            ('复制分组内文件', self.copy_group),
            ('快速另存为分组音频…', self.export_files),
            ('详细另存为分组音频…', self.export_detailed),
            ('还原分组音频的元数据…', self.restore_metadata),
            ('删除分组音频…', self.delete_selected),
        ):
            menu.addAction(tr(label), lambda _checked=False, action=operation: action(group_id=key)).setEnabled(available)
        menu.exec(self.table.viewport().mapToGlobal(point))
