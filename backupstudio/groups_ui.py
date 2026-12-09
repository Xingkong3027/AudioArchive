"""Per-session playlists, including compatibility with old single-group records."""
from dataclasses import replace
import re
import uuid

from PySide6.QtGui import QColor
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QLineEdit,
    QMessageBox, QPushButton, QSpinBox,
)

from .i18n import tr


MAX_GROUP_NUMBER = 999_999_999
UNASSIGNED_PLAYLIST = '@unassigned'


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


def playlist_ids(record, groups):
    return [key for key in (record.playlist_ids or [record.group_id]) if key in groups]


def with_playlists(record, keys):
    keys = list(dict.fromkeys(keys))
    return replace(record, playlist_ids=keys, group_id=keys[0] if keys else '')


def playlist_colors(record, groups, prioritize_large):
    keys = sorted(playlist_ids(record, groups), key=lambda key: groups[key]['number'], reverse=prioritize_large)
    return [(key, groups[key]['name'], groups[key]['color']) for key in keys]


class GroupDialog(QDialog):
    def __init__(self, group=None, parent=None, *, playlist=False):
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
        self.playlist = playlist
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
        if playlist:
            self.setWindowTitle(tr('编辑歌单' if group else '添加歌单'))
            self.name.setPlaceholderText(tr('输入歌单名称'))
            layout.labelForField(self.number).setText(tr('歌单编号'))
            self.number.setToolTip(tr('数字键 1–9、0 对应歌单 1–10。'))

    def choose_color(self):
        color = QColorDialog.getColor(self.color, self, tr('选择歌单颜色' if self.playlist else '选择分组颜色'))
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

    def run_playlist_save(self, work, apply):
        self.library_busy = True
        def save(cancelled):
            try:
                return work(cancelled), ''
            except Exception as exc:
                return None, str(exc)
        def done(result):
            self.library_busy = False
            value, error = result
            if error:
                self.notify_error(error)
            else:
                apply(value)
                self.status_label.setText(tr('歌单已保存。'))
            self.update_actions()
        self.run_io(save, done, tr('正在保存歌单…'), foreground=False)
        self.update_actions()

    def change_groups(self, view, action, *, membership_only=False):
        if not view or not self.view_store or self.view_store.session_id != view.session_id or self.group_edit_busy():
            self.notify_error(tr('请等待当前文件处理任务结束。'))
            return
        viewed_records = list(view.records)
        def work(_):
            store = self.resolve_transfer_store(view.folder, view.session_id, viewed_records)
            folder = store.folder
            if (any((folder / name).exists() for name in ('.restore/transaction.json', '.delete-transaction.json'))
                    or next(folder.glob('.customize-*.json'), None) or next(folder.glob('.pending-*.json'), None)):
                raise ValueError(tr('有未完成的文件操作，请刷新会话后再编辑歌单。'))
            # Include audio discovered while browsing a legacy session.
            known = {record.filename for record in store.records}
            original = store.records + [record for record in viewed_records if record.filename not in known]
            groups, records = action(audio_groups(store), original)
            changed = [record for old, record in zip(original, records) if record is not old and record != old]
            if membership_only and not changed:
                return store, ()
            before = store.layout, store.records, store.next_sequence
            store.layout = dict(store.layout, audio_groups=groups)
            store.records = records
            store.next_sequence = max(store.next_sequence, max((r.sequence for r in records), default=0) + 1)
            try:
                store.save()
            except Exception:
                store.layout, store.records, store.next_sequence = before
                raise
            return store, changed
        def done(result):
            store, changed = result
            if not self.view_store or store.session_id != self.view_store.session_id:
                return
            if not membership_only or len(self.model.rows) != len(store.records):
                self.display_store(store)
                return
            self.view_store = store
            self.displayed_index_stamp = self.store_index_stamp(store)
            groups = audio_groups(store)
            large_first = self.settings.archive_playlist_color_priority == 'large'
            self.model.set_playlist_rows({
                store.folder / record.filename: dict(playlists=playlist_colors(record, groups, large_first),
                                                     group_id=record.group_id, playlist_ids=record.playlist_ids)
                for record in changed
            })
            self.apply_filter()
        self.run_playlist_save(work, done)

    def create_group(self):
        self.edit_group(assign_selected=True)

    def edit_group(self, key=None, *, assign_selected=False):
        view = self.view_store
        if not view or self.group_edit_busy():
            return
        group = audio_groups(view).get(key)
        if key is not None and not group:
            return
        selected = {record.id for record in self.transfer_records(False)} if assign_selected else set()
        dialog = GroupDialog(group, self, playlist=True)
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
                raise ValueError(tr('歌单已不存在。'))
            assigned = number or next_group_number({k: g for k, g in groups.items() if k != destination})
            occupied = next((g for k, g in groups.items() if k != destination and g['number'] == assigned), None)
            if occupied:
                if not old:
                    raise ValueError(tr('该歌单编号已被使用。'))
                occupied['number'] = old['number']
            names = {g['name'].casefold() for k, g in groups.items() if k != destination}
            label = name
            if not label:
                suffix = assigned
                label = tr('歌单 {0}', suffix)
                while label.casefold() in names:
                    suffix += 1
                    label = tr('歌单 {0}', suffix)
            if label.casefold() in names:
                raise ValueError(tr('已有同名歌单。'))
            groups[destination] = dict(name=label, color=color, number=assigned)
            return groups, [with_playlists(r, playlist_ids(r, groups) + [destination]) if r.id in selected else r for r in records]
        self.change_groups(view, apply)

    def move_to_group(self, key, *, remove=False):
        view = self.view_store
        ids = {r.id for r in self.transfer_records(False)}
        if not ids:
            return
        def apply(groups, records):
            if key and key not in groups:
                raise ValueError(tr('歌单已不存在。'))
            updated = []
            for record in records:
                if record.id in ids:
                    members = playlist_ids(record, groups)
                    record = with_playlists(record, [member for member in members if member != key] if remove else members + [key])
                updated.append(record)
            return groups, updated
        self.change_groups(view, apply, membership_only=True)

    def dissolve_group(self, key):
        view = self.view_store
        group = audio_groups(view).get(key)
        if not group or self.group_edit_busy():
            return
        if QMessageBox.question(self, tr('解散歌单'), tr('解散此歌单？其中的音频仍会保留。')) != QMessageBox.StandardButton.Yes:
            return
        def apply(groups, records):
            groups.pop(key, None)
            return groups, [with_playlists(r, playlist_ids(r, groups)) for r in records]
        self.change_groups(view, apply)

    def add_group_move_menu(self, menu):
        submenu = menu.addMenu(tr('添加到歌单'))
        submenu.addAction(tr('添加歌单'), lambda: self.edit_group(assign_selected=True))
        groups = audio_groups(self.view_store)
        if groups:
            submenu.addSeparator()
            for key, group in groups.items():
                submenu.addAction(group_label(group), lambda _checked=False, k=key: self.move_to_group(k))
            selected = self.transfer_records(False)
            current = [key for key in groups if any(key in playlist_ids(r, groups) for r in selected)]
            if current:
                remove = menu.addMenu(tr('从歌单移除'))
                for key in current:
                    remove.addAction(group_label(groups[key]), lambda _checked=False, k=key: self.move_to_group(k, remove=True))
                remove.setEnabled(not self.group_edit_busy())
        submenu.setEnabled(not self.group_edit_busy())

    def copy_group(self, *, group_id):
        if self.group_edit_busy():
            return
        if self.settings.advanced_copy:
            return self.archive_transfer(group_id is None, group_id=group_id, clipboard=True)
        records = self.transfer_records(group_id is None, group_id=group_id)
        if records:
            self.copy_archive_files(self.view_store.folder / record.filename for record in records)

    def archive_playlist_id(self):
        key = self.shared_playlist.currentData()
        return '' if key == UNASSIGNED_PLAYLIST else key or None

    def refresh_playlist_menu(self):
        key = self.shared_playlist.currentData() or ''
        shared = self.is_shared_view()
        groups = self.view_store.playlists if shared else audio_groups(self.view_store)
        real_playlist = key in groups
        available = False
        if self.view_store and not self.group_edit_busy():
            if shared:
                available = bool(self.shared_playlist_records(key))
            elif not key:
                available = bool(self.view_store.records)
            else:
                available = any((key in playlist_ids(record, groups) if real_playlist else not playlist_ids(record, groups))
                                for record in self.view_store.records)
        self.playlist_edit.setVisible(real_playlist)
        self.playlist_dissolve.setVisible(real_playlist)
        self.playlist_batch_menu.setEnabled(available)
        self.playlist_copy.setEnabled(available)
        self.playlist_quick_export.setVisible(not shared)
        self.playlist_restore.setVisible(not shared)
        self.playlist_export.setText(tr('导出共享库音频' if shared else '详细另存为…'))
        self.playlist_delete.setText(tr('从此体验移除' if shared and self.view_store.key else
                                        '从共享库删除' if shared else '删除音频…'))

    def copy_current_playlist(self):
        if self.is_shared_view():
            return self.shared_transfer(True, True, playlist=self.shared_playlist.currentData())
        self.copy_group(group_id=self.archive_playlist_id())

    def quick_export_playlist(self):
        key = self.archive_playlist_id()
        self.export_files(key is None, group_id=key)

    def export_playlist(self):
        if self.is_shared_view():
            return self.shared_transfer(True, False, playlist=self.shared_playlist.currentData())
        key = self.archive_playlist_id()
        self.export_detailed(key is None, group_id=key)

    def restore_playlist(self):
        self.restore_metadata(True, group_id=self.archive_playlist_id())

    def delete_playlist_audio(self):
        if self.is_shared_view():
            return self.shared_delete(globally=not bool(self.view_store.key), playlist=self.shared_playlist.currentData() or '')
        key = self.archive_playlist_id()
        self.delete_selected(group_id=key, all_files=key is None)

    def edit_current_playlist(self):
        key = self.shared_playlist.currentData()
        if key and key != UNASSIGNED_PLAYLIST:
            (self.edit_shared_playlist if self.is_shared_view() else self.edit_group)(key)

    def dissolve_current_playlist(self):
        key = self.shared_playlist.currentData()
        if key and key != UNASSIGNED_PLAYLIST:
            (self.dissolve_shared_playlist if self.is_shared_view() else self.dissolve_group)(key)
