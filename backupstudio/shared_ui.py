"""Shared library browsing, playlists, and operations on immutable originals."""
from collections import defaultdict
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from threading import Event
import uuid

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
                               QLabel, QMenu, QMessageBox, QPushButton, QVBoxLayout)

from .config import shared_transfer_options
from .deletion_ui import BlacklistDialog
from .groups_ui import GroupDialog, UNASSIGNED_PLAYLIST, audio_groups, next_group_number
from .history import HistoryDialog, SharedSessionFilter
from .i18n import tr
from .manual_naming import ManualRenameDialog, manual_filename
from .metadata_ui import JobDialog, scroll_page
from .shared_transfer_ui import SharedTransferPreferences, metadata_policy
from .shared_import import import_libraries
from .shared_import_report import ImportFailuresDialog, REASONS
from .shared import SharedLibrary
from .storage import atomic_json


class SharedHistory(HistoryDialog):
    session_filter = SharedSessionFilter

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(tr('共享音频库历史'))
        self.set_library('shared')
        self.kind.setCurrentIndex(self.kind.findData('experience'))

    def entry_count(self):
        return sum(row['kind'] in (self.proxy.kind, 'shared-all') for row in self.entries)

    def choose(self, folder):
        if folder is None:
            self.chosen.emit(None)
            self.close()
            return
        data = self.selected()
        if data and data['folder'] == folder:
            self.chosen.emit(data['shared_scope'])
            self.close()


class SharedActions:
    def shared_catalogue(self):
        if self.engine.shared:
            return self.engine.shared
        cached = getattr(self, 'offline_shared_catalogue', None)
        if cached is None or cached.root != self.engine.root / 'All':
            cached = self.offline_shared_catalogue = SharedLibrary(self.engine.root, self.settings.shared_appearance)
        cached.appearance = self.settings.shared_appearance
        return cached

    def is_shared_view(self):
        return self.view_store is not None and self.view_store.layout.get('mode') == 'shared'

    def refresh_shared_view(self, *_):
        if not self.engine.shared and self.shared_history is None:
            return
        library = self.shared_catalogue()
        scope = self.shared_history
        def read(_):
            key, visit = scope if scope is not None else (library.key, '')
            return library.view(key, visit) if scope is not None or key else None
        def show(store):
            if self.shared_catalogue() is library and self.shared_history == scope and not self.history_folder:
                if scope is None:
                    self.engine.store = store
                self.display_store(store)
        self.run_io(read, show, tr('读取共享音频库…'), foreground=False)

    def shared_playlist_colors(self, store, wanted=None):
        priority = -1 if self.settings.shared_playlist_color_priority == 'large' else 1
        playlists = [(pid, p, False) for pid, p in store.playlists.items()]
        playlists.extend((pid, p, True) for pid, p in store.global_playlists.items())
        result = defaultdict(list)
        for pid, playlist, global_scope in sorted(playlists, key=lambda item: (priority * item[1]['number'], item[2], item[0])):
            label = tr('全局歌单 · {0}', playlist['name']) if global_scope else playlist['name']
            members = playlist['members'] if wanted is None else wanted.intersection(playlist['members'])
            for digest in members:
                result[digest].append((None if global_scope else pid, label, playlist['color']))
        return result

    def sync_shared_playlists(self, view):
        shared = self.is_shared_view()
        groups = view.playlists if shared else audio_groups(view)
        self.shared_playlist.setVisible(bool(shared or groups))
        scope = view.session_id if view else None
        chosen = (self.shared_playlist.currentData() or '') if scope == self.shared_playlist_scope else ''
        playlists = sorted(groups.items(), key=lambda item: item[1]['number'])
        entries = [(tr('所有音频'), '', '')] + [(f"{p['number']} · {p['name']}", key, p['color']) for key, p in playlists]
        if shared or playlists:
            entries.append((tr('未分类'), UNASSIGNED_PLAYLIST, ''))
        color_role = Qt.ItemDataRole.UserRole + 1
        with QSignalBlocker(self.shared_playlist):
            existing = [(self.shared_playlist.itemText(i), self.shared_playlist.itemData(i),
                         self.shared_playlist.itemData(i, color_role))
                        for i in range(self.shared_playlist.count())]
            if entries != existing:
                self.shared_playlist.clear()
                for title, value, color in entries:
                    icon = QIcon()
                    if color:
                        swatch = QPixmap(12, 12)
                        swatch.fill(QColor(color))
                        icon = QIcon(swatch)
                    self.shared_playlist.addItem(icon, title, value)
                    self.shared_playlist.setItemData(self.shared_playlist.count() - 1, color, color_role)
            self.shared_playlist.setCurrentIndex(max(0, self.shared_playlist.findData(chosen)))
        self.shared_playlist_scope = scope

    def shared_playlist_changed(self, *_):
        self.apply_filter()
        self.sync_play_modes()
        self.update_actions()

    def shared_playback_entries(self, mode):
        selected = self.shared_playlist.currentData() or ''
        if mode not in ('all', 'list'):
            return [(self.proxy.mapToSource(self.proxy.index(i, 0)).row(), selected)
                    for i in range(self.proxy.rowCount()) if self.proxy_row(i)['path']]

        # Each track occupies its earliest numbered playlist, with unassigned tracks last.
        shared = self.is_shared_view()
        playlists = self.view_store.playlists if shared else audio_groups(self.view_store)
        numbers = {key: playlist['number'] for key, playlist in playlists.items()}
        tail = (1 + max(numbers.values(), default=0), UNASSIGNED_PLAYLIST)
        def owner(i):
            return min(((numbers[pid], pid) for pid, _, _ in self.model.rows[i].get('playlists', ()) if pid in numbers),
                       default=tail)
        rows = [i for i, row in enumerate(self.model.rows) if row['path'] and self.proxy.matches_audio(row)]
        rows.sort(key=self.playback_sort_value, reverse=self.proxy.sortOrder() == Qt.SortOrder.DescendingOrder)
        owned = sorted(((owner(i), i) for i in rows), key=lambda entry: entry[0])
        return [(i, placement[1]) for placement, i in owned]

    def follow_shared_playback_playlist(self, playlist, row):
        current = self.shared_playlist.currentData() or ''
        if playlist != current and not any(pid == current for pid, _, _ in self.model.rows[row].get('playlists', ())):
            self.shared_playlist.setCurrentIndex(max(0, self.shared_playlist.findData(playlist)))

    def shared_context_menu(self, menu, point, paths):
        view = self.view_store
        if view.key:
            menu.addAction(tr('从此体验移除'), lambda: self.shared_delete(False))
        menu.addAction(tr('从共享库删除'), lambda: self.shared_delete(True))
        if view.playlists:
            sub = menu.addMenu(tr('加入歌单'))
            for key, p in sorted(view.playlists.items(), key=lambda item: item[1]['number']):
                sub.addAction(f"{p['number']} · {p['name']}", lambda checked=False, pid=key: self.edit_shared_members(pid))
        selected_playlist = self.shared_playlist.currentData()
        if selected_playlist in view.playlists:
            menu.addAction(tr('从当前歌单移除'), lambda: self.edit_shared_members(selected_playlist, True))
        menu.addSeparator()
        menu.addAction(tr('复制文件'), lambda: self.shared_transfer(False, True))
        menu.addAction(tr('复制路径文本'), self.copy_paths)
        menu.addAction(tr('导出共享库音频'), lambda: self.shared_transfer(False, False))
        if len(paths) == 1:
            menu.addSeparator()
            menu.addAction(tr('编辑显示名称'), self.shared_rename)
            menu.addAction(tr('查看音频信息…'), lambda: self.show_audio_information(paths[0]))
            menu.addAction(tr('查看完整注释…'), lambda: self.show_full_comment(paths[0]))
            menu.addAction(tr('使用系统播放器打开'), lambda: self.open_external_path(paths[0]))
            menu.addAction(tr('打开文件所在位置'), lambda: self.reveal(paths[0]))
        menu.exec(self.table.viewport().mapToGlobal(point))

    def open_shared_history(self):
        dialog = self.shared_history_dialog
        if dialog is None:
            dialog = self.shared_history_dialog = SharedHistory(self)
            dialog.chosen.connect(self.choose_shared_history)
            dialog.refresh_requested.connect(lambda: self.load_shared_history(force=True))
            dialog.all_requested.connect(lambda: self.load_shared_history(True))
            dialog.stop_requested.connect(self.stop_shared_history)
            dialog.finished.connect(self.stop_shared_history)
            dialog.library_changed.connect(self.change_history_library)
            dialog.delete_requested.connect(self.delete_history_entry)
            dialog.usage_requested.connect(lambda: self.request_history_usage(dialog, force=True, manual=True))
        dialog.set_library('shared')
        dialog.show()
        dialog.raise_()
        self.load_shared_history()

    def choose_shared_history(self, scope):
        if scope is None:
            self.select_session(None)
            return
        self.history_folder = None
        self.browse_token += 1
        self.browse_next = None
        if self.browse_task:
            self.browse_task.requestInterruption()
        self.shared_history = tuple(scope)
        self.defer_history_usage()
        self.update_session_label()
        self.refresh_shared_view()

    def stop_shared_history(self):
        self.shared_history_request += 1
        self.shared_history_dialog.set_loading(False)

    def load_shared_history(self, all_days=None, force=False):
        library = self.shared_catalogue()
        dialog = self.shared_history_dialog
        self.shared_history_request += 1
        request = self.shared_history_request
        dialog.set_limits(self.settings.history_days, self.settings.history_experiences)
        if all_days is not None:
            dialog.all_days = all_days
        dialog.set_loading(True)
        self.defer_history_usage()
        self.request_history_usage(dialog, force)
        days = dialog.limit_for('time')
        experience_limit = dialog.limit_for('experience')
        def read(cancelled):
            if cancelled():
                return [], ''
            try:
                return library.history_entries(days, experience_limit=experience_limit), ''
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                return [], str(exc)
        def show(result):
            if self.shared_catalogue() is library and self.shared_history_request == request and not self.close_pending:
                dialog.cover_cache.clear()
                dialog.set_entries(*result)
                dialog.set_loading(False)
        self.run_io(read, show, tr('读取共享音频库…'), foreground=False)

    def mutate_shared(self, callback, label):
        library = self.shared_catalogue()
        view = self.view_store
        if not self.is_shared_view() or self.group_edit_busy():
            return
        key, visit = view.key, view.visit_id
        self.library_busy = True
        def work(cancelled):
            try:
                callback(library, key, cancelled)
                current = library.view(key, visit)
                return current, library.view(library.key) if library.key else None, ''
            except Exception as exc:
                return None, None, str(exc)
        def done(result):
            self.library_busy = False
            edited, live, error = result
            if error:
                self.notify_error(error)
            elif self.shared_catalogue() is library:
                if self.engine.shared is library and live is not None and self.engine.store is not None:
                    self.engine.store = live
                if self.view_store and self.view_store.session_id == view.session_id:
                    self.display_store(edited)
            self.update_actions()
        self.run_io(work, done, tr(label))
        self.update_actions()

    def shared_import_report_path(self, library):
        key = hashlib.sha256(str(library.root.resolve()).casefold().encode()).hexdigest()[:24]
        return self.profile / 'migration-reports' / f'{key}.json'

    def show_shared_failures(self, rows):
        if self.close_pending:
            return
        if not rows:
            QMessageBox.information(self, tr('共享库迁移失败明细'), tr('上次迁移没有失败记录。'))
            return
        details = ImportFailuresDialog(rows, self)
        self.comment_dialogs.append(details)

        def closed():
            self.comment_dialogs.remove(details)
            details.deleteLater()

        details.finished.connect(closed)
        details.show()

    def show_last_shared_failures(self):
        library = self.engine.shared
        if not library:
            return
        path = self.shared_import_report_path(library)

        def read(_):
            try:
                data = json.loads(path.read_text('utf-8'))
            except FileNotFoundError:
                return None
            if not isinstance(data, dict) or not isinstance(data.get('failures'), list):
                raise ValueError(tr('迁移报告无法读取。'))
            return data['failures']

        def show(rows):
            if self.engine.shared is not library or self.close_pending:
                return
            if rows is None:
                QMessageBox.information(self, tr('共享库迁移失败明细'), tr('此共享库还没有迁移报告。'))
            else:
                self.show_shared_failures(rows)

        self.run_io(read, show, tr('正在读取迁移报告…'), foreground=False)

    def import_shared(self):
        if not self.engine.shared or self.group_edit_busy():
            return
        library = self.engine.shared
        root = QFileDialog.getExistingDirectory(self, tr('选择包含 Experiences 的备份根目录'), str(self.engine.root))
        if not root:
            return
        if not (Path(root) / 'Experiences').is_dir():
            self.notify_error(tr('选中的目录没有 Experiences 文件夹。'))
            return
        if QMessageBox.question(self, tr('导入到共享音频库'),
                tr('导入可验证的原始音频和体验歌单。导入失败会跳过，原体验库全部保留。继续吗？')) != QMessageBox.StandardButton.Yes:
            return
        requested = Event()
        dialog = JobDialog(tr('导入到共享音频库'), 0, requested.set, self)
        self.library_busy = True
        dialog.show()
        self.update_actions()

        def work(cancelled, progress):
            try:
                counts = import_libraries(library, root, self.audio_cache, lambda: cancelled() or requested.is_set(),
                                          progress)
                try:
                    atomic_json(self.shared_import_report_path(library), {'failures': counts['failures']})
                except OSError as exc:
                    counts['report_error'] = str(exc)
                return counts, ''
            except InterruptedError:
                return None, tr('迁移已取消。已提交的体验会保留，可以重新运行导入。')
            except Exception as exc:
                return None, str(exc)

        def done(result):
            counts, message = result
            self.library_busy = False
            if counts:
                if counts['cover_warnings']:
                    self.log(tr('有 {0} 个体验封面未能迁移。', counts['cover_warnings']))
                for reason, count in counts['reasons'].items():
                    self.log(tr('未迁移 {0} 条 · {1}', count, tr(REASONS[reason])))
                if counts.get('report_error'):
                    self.log(tr('迁移报告保存失败：{0}', counts['report_error']))
                if counts['failures'] and dialog.isVisible() and not self.close_pending:
                    button = QPushButton(tr('查看失败明细'))
                    button.clicked.connect(lambda: self.show_shared_failures(counts['failures']))
                    dialog.layout().insertWidget(dialog.layout().count() - 1, button)
                methods = counts['methods']
                message = (tr('新增实体 {0}；合并记录 {1}；无法验证原件 {2}；黑名单跳过 {3}。',
                              counts['imported'], counts['merged'], counts['skipped'], counts['blocked'])
                           + '\n' + tr('从按时间归档找回 {0} 条；还原标签并通过源哈希校验 {1} 条。',
                                       methods.get('time', 0), methods.get('snapshot', 0) + methods.get('recognized', 0)))
            dialog.finish(message)
            if not self.close_pending:
                self.log(message)
                if self.engine.shared is library:
                    self.refresh_shared_view()
                self.update_actions()

        self.run_io(work, done, tr('正在导入体验库…'), False, dialog.progress)

    def shared_ids(self):
        return [r.id for r in self.transfer_records(False)] if self.is_shared_view() else []

    def group_key_pressed(self, event):
        if not self.is_shared_view():
            return super().group_key_pressed(event)
        if (event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
                or not Qt.Key.Key_0 <= event.key() <= Qt.Key.Key_9):
            return False
        number = event.key() - Qt.Key.Key_0 or 10
        for key, p in self.view_store.playlists.items():
            if p['number'] == number and self.table.selectionModel().hasSelection():
                if not event.isAutoRepeat():
                    self.edit_shared_members(key)
                return True
        return False

    @staticmethod
    def shared_playlists(library, data, key):
        return library.experience(data, key)['playlists'] if key else data['playlists']

    def shared_playlist_records(self, key):
        view = self.view_store
        if not key:
            return view.records
        if key == UNASSIGNED_PLAYLIST:
            classified = {digest for playlist in view.playlists.values() for digest in playlist['members']}
            return [record for record in view.records if record.id not in classified]
        playlist = view.playlists.get(key)
        if not playlist:
            return []
        members = set(playlist['members'])
        return [record for record in view.records if record.id in members]

    def edit_shared_playlist(self, key=None):
        view = self.view_store
        if not self.is_shared_view() or self.group_edit_busy():
            return
        current = view.playlists.get(key)
        dialog = GroupDialog(current, self, playlist=True)
        selected = self.shared_ids() if key is None else []
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater()
            return
        number, name, color = dialog.number.value(), dialog.name.text().strip(), dialog.color.name()
        dialog.deleteLater()
        pid = key or uuid.uuid4().hex
        def save(library, scope, _):
            with library.transaction() as data:
                playlists = self.shared_playlists(library, data, scope)
                siblings = {k: p for k, p in playlists.items() if k != pid}
                serial = number or next_group_number(siblings)
                old = playlists.get(pid)
                collision = next((p for p in siblings.values() if p['number'] == serial), None)
                if collision:
                    if not old:
                        raise ValueError(tr('该歌单编号已被使用。'))
                    collision['number'] = old['number']
                title = name or tr('歌单 {0}', serial)
                if any(p['name'].casefold() == title.casefold() for p in siblings.values()):
                    raise ValueError(tr('已有同名歌单。'))
                valid = data['experiences'][scope]['links'] if scope else data['audio']
                members = old['members'] if old else [i for i in selected if i in valid]
                playlists[pid] = dict(number=serial, name=title, color=color, members=members)
        self.mutate_shared(save, '正在保存歌单…')

    def edit_shared_members(self, key, remove=False):
        if not self.is_shared_view() or self.group_edit_busy():
            return
        ids = set(self.shared_ids())
        if not ids:
            return
        scope, library = self.view_store.key, self.shared_catalogue()

        def save(_):
            with library.transaction() as data:
                playlist = self.shared_playlists(library, data, scope)[key]
                present = set(playlist['members'])
                valid = data['experiences'][scope]['links'] if scope else data['audio']
                changed = ids & present if remove else (ids & valid.keys()) - present
                if changed:
                    playlist['members'] = ([i for i in playlist['members'] if i not in changed] if remove
                                           else playlist['members'] + sorted(changed))
                result = dict(playlist, members=list(playlist['members']))
                paths = {digest: library.audio / data['audio'][digest]['filename']
                         for digest in changed if digest in data['audio']}
            return result, paths

        def done(result):
            playlist, paths = result
            changed = paths.keys()
            if not changed or self.shared_catalogue() is not library:
                return
            live = self.engine.store if self.engine.shared is library else None
            current = self.view_store if self.is_shared_view() else None
            for store in (live, current):
                if store is None:
                    continue
                if store.key == scope:
                    store.playlists[key] = playlist
                elif not scope:
                    visible = {record.id for record in store.records}
                    store.global_playlists[key] = dict(playlist, members=[i for i in playlist['members'] if i in visible])
            if current is not None and (current.key == scope or not scope):
                colors = self.shared_playlist_colors(current, set(changed))
                self.model.set_playlist_rows({
                    path: dict(playlists=colors[digest]) for digest, path in paths.items()
                })
                self.apply_filter()

        self.run_playlist_save(save, done)

    def dissolve_shared_playlist(self, key):
        if QMessageBox.question(self, tr('解散歌单'), tr('解散此歌单？音频和体验关联仍会保留。')) != QMessageBox.StandardButton.Yes:
            return
        def save(library, scope, _):
            with library.transaction() as data:
                self.shared_playlists(library, data, scope).pop(key, None)
        self.mutate_shared(save, '正在保存歌单…')

    def shared_rename(self):
        ids = self.shared_ids()
        if len(ids) != 1:
            return
        rid = ids[0]
        record = next(r for r in self.view_store.records if r.id == rid)
        dialog = ManualRenameDialog(replace(record, filename=self.view_store.display_names[rid]), self)
        dialog.setWindowTitle(tr('编辑显示名称'))
        dialog.save.setText(tr('保存'))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater()
            return
        title = manual_filename(dialog.name.text(), Path(record.filename).suffix)
        dialog.deleteLater()
        def save(library, key, _):
            with library.transaction() as data:
                if key:
                    data['experiences'][key]['links'][rid]['alias'] = title
                else:
                    data['audio'][rid]['options']['shared_alias'] = title
        self.mutate_shared(save, '正在保存显示名称…')

    def shared_delete(self, globally, *, playlist=None):
        if not self.is_shared_view() or self.group_edit_busy():
            return
        ids = self.shared_ids() if playlist is None else [record.id for record in self.shared_playlist_records(playlist)]
        if not ids:
            return
        key = self.view_store.key
        if not key and not globally:
            return
        if globally:
            message = tr('将 {0} 个音频移入共享库隔离区，并从所有关联体验及歌单移除。', len(ids))
        else:
            message = tr('从当前体验移除 {0} 个音频，其他体验仍可使用。', len(ids))
        dialog = QDialog(self)
        dialog.setWindowTitle(tr('从共享库删除' if globally else '从此体验移除'))
        layout = QVBoxLayout(dialog)
        label = QLabel(message)
        label.setWordWrap(True)
        layout.addWidget(label)
        blacklist = QCheckBox(tr('同时加入全局黑名单' if globally else '同时加入体验黑名单'))
        layout.addWidget(blacklist)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            block = blacklist.isChecked()
            if globally and self.current_path and Path(self.current_path).stem in ids:
                self.release_player()
            def remove(library, scope, cancelled):
                library.remove(scope, ids, globally=globally, blacklist=block, cancelled=cancelled)
                if self.engine.shared is library:
                    self.engine.committed = {name: item for name, item in self.engine.committed.items()
                                             if item[1].stem not in ids or (not globally and scope != library.key)}
                    self.engine.denied.clear()
            self.mutate_shared(remove, '正在更新共享库音频…')
        dialog.deleteLater()

    def shared_blacklist(self, globally):
        entries = self.view_store.blacklists[0 if globally else 1]
        dialog = BlacklistDialog({digest: {'filename': label} for digest, label in entries.items()}, self,
                                 shared_scope='global' if globally else 'experience')
        if dialog.exec() == QDialog.DialogCode.Accepted:
            ids = {i.data(Qt.ItemDataRole.UserRole) for i in dialog.list.selectedItems()}
            def save(library, key, _):
                with library.transaction() as data:
                    blocked = data['blacklist'] if globally else data['experiences'][key]['blacklist']
                    for digest in ids:
                        blocked.pop(digest, None)
                library.blocked_visit.difference_update({('' if globally else key, digest) for digest in ids})
                self.engine.denied.clear()
            self.mutate_shared(save, '正在更新共享库音频…')
        dialog.deleteLater()

    def shared_transfer(self, all_files, clipboard, *, playlist=None):
        if not self.is_shared_view() or self.group_edit_busy():
            return
        view, library = self.view_store, self.shared_catalogue()
        if playlist is not None:
            records = self.shared_playlist_records(playlist)
        else:
            records = self.transfer_records(all_files)
        if not records:
            return
        field = 'shared_copy_options' if clipboard else 'shared_export_options'
        options = shared_transfer_options(getattr(self.settings, field))
        if not options['skip_dialog']:
            dialog = QDialog(self)
            dialog.setWindowTitle(tr('复制共享库音频' if clipboard else '导出共享库音频'))
            dialog.resize(590, 480)
            layout = QVBoxLayout(dialog)
            layout.addWidget(QLabel(tr('{0} 个音频 · 名称与标签选项仅应用于副本。', len(records))))
            choices = SharedTransferPreferences(self.settings, clipboard, experience=bool(view.key))
            layout.addWidget(scroll_page(choices), 1)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            if accepted:
                options = choices.options()
            dialog.deleteLater()
            if not accepted:
                return

        if not clipboard:
            target = self.transfer_destination(options['directory'])
            if not target:
                return
            options['directory'] = str(target)
        if getattr(self.settings, field) != options:
            setattr(self.settings, field, options)
            self.save_preferences()

        policy = metadata_policy(options)
        style = options['names']
        metadata_source = self.settings.shared_appearance if options['source'] == 'appearance' else options['source']
        destination = self.clipboard_exports.root if clipboard else target

        def work(_, cancelled, progress, issues):
            output = self.clipboard_exports.destination() if clipboard else destination
            context = view
            if not view.key and policy['fields']:
                context = type(library)(library.root.parent, metadata_source).view()
                # Naming and the source of experience metadata are independent.
                context.display_names = view.display_names
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
            paths, warnings = library.export(context, records, output, style, policy, cancelled,
                                             options=options, progress=progress, issues=issues)
            return dict(paths=paths, count=len(paths), warnings=warnings,
                        folder=str(Path(paths[0]).parent if paths else output))

        title = '复制共享库音频' if clipboard else '导出共享库音频'
        self.start_transfer_job(title, len(records), work, clipboard=clipboard, destination=destination)
