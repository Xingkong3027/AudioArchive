"""History controls for experience collections; disk work stays in the I/O queue."""
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QCheckBox, QDialogButtonBox, QComboBox
from .storage import SessionStore, atomic_json
from .experience import read_experience
from .library import identity_key
from .restore import RestorePoints, checkpoint
from .library_updates import apply_updates
from .i18n import tr


class UpdateDialog(QDialog):
    def __init__(self, info, parent):
        super().__init__(parent)
        self.setWindowTitle(tr('应用体验资料更新')); self.resize(560, 340)
        layout = QVBoxLayout(self)
        text = QLabel(tr('已应用名称：{0}\n最新名称：{1}\n\n选择要更新的项目；修改前建立还原点。',
                        info.get('applied_info', {}).get('name') or '—', info.get('name') or '—'))
        text.setWordWrap(True); layout.addWidget(text)
        self.choices = {}
        for key, label in (('folder', '文件夹名称'), ('filenames', '包含体验名称的音频文件名'),
                           ('metadata', '音频中已配置的体验元数据'), ('icon', '文件夹图标')):
            box = QCheckBox(tr(label)); self.choices[key] = box; layout.addWidget(box)
        hint = QLabel(tr('元数据使用各音频已配置的字段；未配置时使用当前元数据设置。\n只更新本体验库，不修改 Roblox 源缓存。'))
        hint.setWordWrap(True); layout.addWidget(hint); layout.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        apply = buttons.button(QDialogButtonBox.StandardButton.Apply); apply.setText(tr('应用更新')); apply.setEnabled(False)
        for box in self.choices.values():
            box.toggled.connect(lambda: apply.setEnabled(any(b.isChecked() for b in self.choices.values())))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)


class RestoreDialog(QDialog):
    def __init__(self, previews, parent):
        super().__init__(parent)
        self.setWindowTitle(tr('体验库还原点')); self.resize(580, 370)
        layout = QVBoxLayout(self)
        self.points = QComboBox()
        for item in previews:
            point = item['point']
            self.points.addItem(point['created_at'].replace('T', ' ')[:19] + ' · ' + point['reason'], item)
        layout.addWidget(self.points)
        self.details = QLabel(); self.details.setWordWrap(True); layout.addWidget(self.details)
        hint = QLabel(tr('回退包含音频内容、标签和索引。当前状态会先保存，便于撤销回退。\n被移除的声音在本次进入期间暂不重新收录；下次进入或选择“恢复收录”后可再次备份。\n不会修改 Roblox 源缓存，也不会移除未收录的用户文件。'))
        hint.setWordWrap(True); layout.addWidget(hint); layout.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Apply).setText(tr('回退到此版本'))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)
        def preview():
            item = self.points.currentData()
            self.details.setText(tr('此版本有 {0} 个音频\n将恢复 {1} 个、移除 {2} 个、替换 {3} 个。',
                item['point']['count'], item['added'], item['removed'], item['changed']))
        self.points.currentIndexChanged.connect(preview); preview()


class LibraryActions:
    def library_target(self):
        if not self.history_folder or not self.view_store or self.browse_task:
            raise ValueError(tr('请先加载一个历史会话。'))
        if self.view_store.layout.get('mode') != 'experience':
            raise ValueError(tr('请先打开一个按体验分类的音频库。'))
        if self.metadata_job or self.export_task or self.export_pending or getattr(self, 'library_busy', False):
            raise ValueError(tr('请等待当前文件处理任务结束。'))
        return self.view_store.folder, self.view_store.session_id

    def collection_store(self, folder, sid, snapshots=None):
        source = self.resolve_transfer_store(folder, sid, snapshots if snapshots is not None else self.view_store.records if self.view_store else [])
        self.audio_cache.recover_backups(self.engine.root, source)
        if source.folder in self.audio_cache.pending_folders():
            raise ValueError(tr('此体验库有待提交的缓存，请先恢复备份后再操作。'))
        source.recover()
        return source

    def run_library(self, folder, sid, action, completed, label):
        from .transfer_ui import clone_record
        snapshots = [clone_record(r) for r in self.view_store.records] if self.view_store else []
        self.library_busy = True
        if self.memory_task:
            self.memory_task.requestInterruption()
        if self.list_wave_task:
            self.list_wave_task.requestInterruption()
        if self.cover_task:
            self.cover_task.requestInterruption()
        def start():
            if self.close_pending:
                self.library_busy = False; return
            if any((self.io_task, self.io_queue, self.cover_task, self.list_wave_task, self.browse_task,
                    self.play_prepare_task, self.memory_task, self.export_task, self.metadata_job)):
                QTimer.singleShot(70, self, start); return
            self.files_mutating = True
            def work(cancelled):
                try:
                    store = self.collection_store(folder, sid, snapshots)
                    return action(store, cancelled), ''
                except Exception as exc:
                    return None, str(exc)
            def accept(result):
                self.library_busy = False
                value, error = result
                if error:
                    self.notify_error(error)
                    self.refresh_history()
                else:
                    completed(value)
                self.update_actions()
            self.run_io(work, accept, label)
        start()

    def update_library(self):
        try:
            folder, sid = self.library_target()
        except ValueError as exc:
            self.notify_error(str(exc)); return
        dialog = UpdateDialog(read_experience(self.view_store), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater(); return
        choices = {k: b.isChecked() for k, b in dialog.choices.items()}; dialog.deleteLater()
        def work(store, cancelled):
            return apply_updates(store, self.engine, choices, cancelled)
        def done(result):
            self.apply_file_changes(result['changes'])
            for old, new, _ in result['renames']:
                self.audio_cache.relocate(old, new)
                self.engine.customizations.relocate(old, new)
                self.engine.residual.relocate(old, new)
            self.apply_renames(result['renames'])
            if self.engine.store and self.engine.store.session_id == sid:
                self.engine.store = result['store']
            self.view_store = result['store']; self.history_folder = result['store'].folder
            self.display_store(result['store']); self.log(tr('体验资料已应用。'))
            self.update_live_history()
        self.run_library(folder, sid, work, done, tr('应用体验资料更新…'))

    def restore_library(self):
        try:
            folder, sid = self.library_target()
        except ValueError as exc:
            self.notify_error(str(exc)); return
        def list_points(store, cancelled):
            points = RestorePoints(store, self.settings.restore_count)
            result = []
            for item in points.list():
                if cancelled():
                    raise InterruptedError(tr('操作已取消'))
                result.append(dict(points.preview(item['point_id']), point_id=item['point_id']))
            return result
        def choose(previews):
            if not previews:
                self.notify_error(tr('此体验库尚无还原点。')); return
            dialog = RestoreDialog(previews, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                dialog.deleteLater(); return
            point_id = dialog.points.currentData()['point_id']; dialog.deleteLater()
            def rollback(store, cancelled):
                old_folder = store.folder
                old = {r.id: str(store.folder / r.filename) for r in store.records}
                identity = read_experience(store)
                if self.engine.store and self.engine.store.session_id == sid:
                    identity = self.engine.experience.tracker.identity or identity
                points = RestorePoints(store, self.settings.restore_count)
                before = points.restore(point_id, identity_key(identity), cancelled)
                from .experience import repair_folder_icon
                from .file_options import hide_auxiliary
                if (store.folder / 'folder.ico').is_file():
                    repair_folder_icon(store.folder)
                hide_auxiliary(store.folder, self.settings.hide_sidecars)
                changes = [(old[r.id], str(store.folder / r.filename), r) for r in store.records if r.id in old]
                if self.engine.store and self.engine.store.session_id == sid:
                    self.engine.store = store
                    self.engine.committed.clear()
                    self.engine.excluded.clear()
                self.engine.customizations.entries.pop(str(store.folder), None)
                self.engine.customizations.entries.pop(str(old_folder), None)
                self.engine.customizations.save()
                entry = self.engine.experience.entries.get(sid)
                if entry:
                    entry.update(store=store, data=read_experience(store), inflight=False, token='rollback')
                if self.engine.library:
                    self.engine.library.stores[store.layout['key']] = store
                    manager = self.engine.library
                    manager.visits.pop(sid, None)
                    if self.engine.store and self.engine.store.session_id == sid and manager.visit:
                        import json
                        ids = {r.id for r in store.records}
                        manager.visit['audio_ids'] = [i for i in manager.visit['audio_ids'] if i in ids]
                        manager.visit['aliases'] = {i: v for i, v in manager.visit['aliases'].items() if i in ids}
                        path = store.folder / 'visits.json'
                        visits = json.loads(path.read_text('utf-8')) if path.exists() else dict(version=1, session_id=sid, visits=[])
                        if not any(v['id'] == manager.visit['id'] for v in visits['visits']):
                            visits['visits'].append(dict(manager.visit))
                        manager.visits[sid] = store, visits
                        manager.visit_dirty = True
                    self.engine.library.dirty.pop(sid, None)
                    self.engine.library.last_added.pop(sid, None)
                    self.engine.library.summary(store)
                renames = [(old_folder, store.folder, sid)] if old_folder != store.folder else []
                for old_path, new_path, _ in renames:
                    self.audio_cache.relocate(old_path, new_path)
                    self.engine.residual.relocate(old_path, new_path)
                return store, changes, before, renames
            def restored(result):
                store, changes, _, renames = result
                self.apply_file_changes(changes)
                self.apply_renames(renames)
                # Cache playback can continue, but remove a source link if the
                # corresponding archive record no longer exists after rollback.
                if self.current_path and Path(self.current_path).parent == store.folder and not Path(self.current_path).is_file():
                    self.external_button.setEnabled(False)
                self.view_store = store; self.display_store(store)
                if self.history_dialog:
                    self.history_dialog.cover_cache.pop(str(store.folder), None)
                    self.history_dialog.cover_timer.start()
                self.update_live_history(); self.log(tr('体验库已回退；回退前状态已保存。'))
            self.run_library(folder, sid, rollback, restored, tr('正在回退体验库…'))
        self.run_library(folder, sid, list_points, choose, tr('读取还原点…'))

    def checkpoint_library(self):
        try:
            folder, sid = self.library_target()
        except ValueError as exc:
            self.notify_error(str(exc)); return
        def work(store, cancelled):
            return RestorePoints(store, self.settings.restore_count).create(tr('手动还原点'), cancelled, force=True)
        self.run_library(folder, sid, work, lambda _: self.log(tr('已建立手动还原点。')), tr('建立还原点…'))

    def resume_library(self):
        try:
            folder, sid = self.library_target()
        except ValueError as exc:
            self.notify_error(str(exc)); return
        def work(store, cancelled):
            (store.folder / '.rollback-block.json').unlink(missing_ok=True)
            from .deletion import read_rules, RULES
            rules = read_rules(store)
            atomic_json(store.folder / RULES, dict(rules, removed={}))
            if self.engine.store and self.engine.store.session_id == sid:
                self.engine.excluded.clear(); self.engine.committed.clear(); self.engine.denied.clear()
        self.run_library(folder, sid, work, lambda _: self.log(tr('已恢复收录当前源缓存中的音频。')), tr('恢复收录…'))

    def visits_library(self):
        try:
            folder, sid = self.library_target()
        except ValueError as exc:
            self.notify_error(str(exc)); return
        import json
        def work(store, cancelled):
            path = store.folder / 'visits.json'
            data = json.loads(path.read_text('utf-8')) if path.exists() else {'visits': []}
            lines = []
            for visit in reversed(data['visits']):
                info = visit['identity']
                lines.append(tr('{0} · {1} 个音频\nPlace ID: {2}\n服务器 ID: {3}', visit['started_at'], len(visit['audio_ids']),
                                info.get('place_id') or '—', info.get('server_id') or '—'))
            return '\n\n'.join(lines)
        def done(text):
            from PySide6.QtWidgets import QTextBrowser
            dialog = QDialog(self); dialog.setWindowTitle(tr('体验进入记录')); dialog.resize(600, 440)
            layout = QVBoxLayout(dialog); view = QTextBrowser(); view.setPlainText(text); layout.addWidget(view)
            dialog.setAttribute(__import__('PySide6.QtCore', fromlist=['Qt']).Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.show()
        self.run_library(folder, sid, work, done, tr('读取进入记录…'))
