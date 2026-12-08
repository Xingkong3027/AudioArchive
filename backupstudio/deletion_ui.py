"""Archive edit dialogs and serialized delete/blacklist actions."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout, QLabel, QCheckBox, QDialogButtonBox, QListWidget, QListWidgetItem
from .storage import timestamp
from .deletion import delete_audio, read_rules, remove_blacklist, NUMBER_MODES
from .experience import read_experience
from .restore import checkpoint
from .i18n import tr


class DeleteDialog(QDialog):
    def __init__(self, count, experience=False, numbered=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('删除选中的音频')); self.resize(490, 290)
        layout = QVBoxLayout(self)
        label = QLabel(tr('删除 {0} 个备份音频，并更新 JSON 索引。\n不会删除 Roblox 源缓存；删除标记可防止立即重新备份。', count))
        label.setWordWrap(True); layout.addWidget(label)
        self.blacklist = QCheckBox(tr('将音频加入黑名单')); self.blacklist.setVisible(experience)
        layout.addWidget(self.blacklist)
        self.renumber = QCheckBox(tr('重新排序编号')); self.renumber.setVisible(numbered)
        layout.addWidget(self.renumber)
        hint = QLabel(tr('普通删除仅在此会话／本次进入期间阻止收录。\n黑名单持续生效，可在此体验库的历史菜单中移除。\n编号重排按原备份顺序进行；首次备份时间和音频内容保留。'))
        hint.setWordWrap(True); layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr('删除'))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)


class BlacklistDialog(QDialog):
    def __init__(self, entries, parent=None, *, shared_scope=''):
        super().__init__(parent)
        self.setWindowTitle(tr('音频黑名单')); self.resize(620, 430)
        layout = QVBoxLayout(self)
        if shared_scope:
            self.setWindowTitle(tr('全局黑名单' if shared_scope == 'global' else '体验黑名单'))
        hint = QLabel(tr('全局黑名单对共享库内的所有体验生效。' if shared_scope == 'global' else
                         '按原始音频内容识别，仅在此体验库生效。') + '\n' +
                      tr('选中条目后移除，可再次备份源缓存中的相同音频。'))
        hint.setWordWrap(True); layout.addWidget(hint)
        self.list = QListWidget(); self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        for digest, item in entries.items():
            name = item.get('filename') or item.get('title') or tr('未知')
            row = QListWidgetItem(f'{name}\nSHA-256  {digest}')
            row.setData(Qt.ItemDataRole.UserRole, digest)
            row.setToolTip(digest + '\n' + str(item.get('deleted_at', ''))); self.list.addItem(row)
        self.list.setWordWrap(True)
        layout.addWidget(self.list)
        if not entries:
            layout.addWidget(QLabel(tr('黑名单为空。')))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        apply = buttons.button(QDialogButtonBox.StandardButton.Apply); apply.setText(tr('移除选中项')); apply.setEnabled(False)
        self.list.itemSelectionChanged.connect(lambda: apply.setEnabled(bool(self.list.selectedItems())))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('关闭'))
        apply.clicked.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)


class DeleteActions:
    def delete_selected(self, *, group_id=None, all_files=False):
        if self.is_shared_view():
            return self.shared_delete(globally=not bool(self.view_store.key))
        if (not self.view_store or self.browse_task or self.metadata_job or self.export_task or self.export_pending
                or getattr(self, 'library_busy', False)):
            self.notify_error(tr('请等待当前文件处理任务结束。')); return
        selected = self.transfer_records(all_files, group_id=group_id)
        if not selected:
            return
        sid, folder = self.view_store.session_id, self.view_store.folder
        dialog = DeleteDialog(len(selected), self.view_store.layout.get('mode') == 'experience',
            any(r.options.get('mode') in NUMBER_MODES for r in self.view_store.records), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater(); return
        blacklist, renumber = dialog.blacklist.isChecked(), dialog.renumber.isChecked(); dialog.deleteLater()
        ids = {r.id for r in selected}
        def work(store, cancelled):
            checkpoint(store, self.settings, tr('删除音频之前'), cancelled)
            identity = read_experience(store)
            if self.engine.store and self.engine.store.session_id == sid:
                identity = self.engine.experience.tracker.identity or identity
            changes, removed = delete_audio(store, ids, identity, blacklist, renumber, cancelled)
            from .file_options import hide_auxiliary
            hide_auxiliary(store.folder, self.settings.hide_sidecars)
            if self.engine.store and self.engine.store.session_id == sid:
                self.engine.committed = {k: v for k, v in self.engine.committed.items()
                    if str(v[1]) not in {str(store.folder / r.filename) for r in removed}}
                self.engine.denied.clear()
            if self.engine.library and store.layout.get('mode') == 'experience':
                self.engine.library.stores[store.layout.get('key')] = store
                self.engine.library.summary(store)
            self.engine.customizations.add(store, force=True)
            try:
                checkpoint(store, self.settings, tr('删除音频之后'))
            except (OSError, ValueError) as exc:
                store.warning = tr('还原点暂未保存：{0}', exc)
            return store, changes, removed
        def done(result):
            store, changes, removed = result
            deleted_paths = {str(store.folder / r.filename) for r in removed}
            # A deleted name may be reused by renumbering. A clipboard entry
            # must not silently start pointing at a different audio record.
            mime = QApplication.clipboard().mimeData()
            urls = tuple(url.toLocalFile() for url in mime.urls()) if mime else ()
            if self.copied_paths and tuple(map(Path, urls)) == tuple(map(Path, self.copied_paths)):
                deleted_files = set(map(Path, deleted_paths))
                remaining = tuple(p for p in urls if Path(p) not in deleted_files)
                if remaining != urls:
                    if remaining:
                        from .platforms import copy_files
                        copy_files(remaining)
                    else:
                        QApplication.clipboard().clear()
                    self.copied_paths = remaining
            if self.current_path in deleted_paths:
                self.release_player()
            for key in list(self.path_aliases):
                if key in deleted_paths or self.path_aliases[key] in deleted_paths:
                    self.path_aliases.pop(key)
            self.apply_file_changes(changes)
            self.view_store = store; self.display_store(store)
            self.status_label.setText(tr('已删除 {0} 个音频。', len(removed)))
            self.update_live_history(); self.log(tr('已删除 {0} 个音频。', len(removed)))
        self.run_library(folder, sid, work, done, tr('正在删除音频…'))

    def manage_blacklist(self):
        try:
            folder, sid = self.library_target()
        except ValueError as exc:
            self.notify_error(str(exc)); return
        def choose(entries):
            dialog = BlacklistDialog(entries, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                dialog.deleteLater(); return
            hashes = [i.data(Qt.ItemDataRole.UserRole) for i in dialog.list.selectedItems()]; dialog.deleteLater()
            def work(store, cancelled):
                remove_blacklist(store, hashes)
                if self.engine.store and self.engine.store.session_id == sid:
                    self.engine.denied.clear(); self.engine.excluded.clear()
            def done(_):
                self.status_label.setText(tr('黑名单已更新。')); self.log(tr('黑名单已更新。'))
            self.run_library(folder, sid, work, done, tr('更新黑名单…'))
        self.run_library(folder, sid, lambda store, _: read_rules(store)['blacklist'], choose, tr('读取黑名单…'))
