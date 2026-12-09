"""Export and history metadata controllers, separate from the main window layout."""
from dataclasses import replace
from pathlib import Path
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QFileDialog
from .config import archive_transfer_options
from .i18n import tr
from .storage import SessionStore
from .metadata_ui import DetailedExportDialog, HistoryMetadataDialog, HistoryRenameDialog, MetadataRestoreDialog, JobDialog
from .exporting import add_transfer_issue, export_bundle, export_quick, create_metadata_backup, supplement_batch
from .naming import naming_plan
from .renaming import rename_batch, save_names_before
from .experience import read_experience
from .shared_transfer_ui import metadata_policy
from .transfer_progress import TransferIssuesDialog, TransferProgressDialog


def clone_record(record):
    return replace(record, options=dict(record.options), customized=list(record.customized), comment_state=dict(record.comment_state))


class TransferActions:
    def resolve_transfer_path(self, path):
        value, seen = str(path), set()
        while value not in seen:
            seen.add(value)
            if value in self.path_aliases:
                value = self.path_aliases[value]
            else:
                break
        return Path(value)

    def transfer_records(self, all_files, *, group_id=None):
        if not self.view_store or (all_files and self.browse_task):
            self.notify_error(tr('请等待历史会话加载完成，或仅导出已选中的音频。'))
            return []
        if group_id is not None:
            from .groups_ui import audio_groups, playlist_ids
            groups = audio_groups(self.view_store)
            return [clone_record(record) for record in self.view_store.records
                    if (group_id in playlist_ids(record, groups) if group_id else not playlist_ids(record, groups))]
        selected = {self.proxy_row(index.row()).get('id') for index in self.table.selectionModel().selectedRows()}
        return [clone_record(record) for record in self.view_store.records if all_files or record.id in selected]

    def resolve_transfer_store(self, folder, sid, snapshots):
        folder = self.resolve_transfer_path(folder)
        if self.engine.store and self.engine.store.session_id == sid and self.engine.store.folder.resolve() == folder.resolve():
            return self.engine.store
        store = SessionStore(folder).load()
        if store.path.exists():
            if store.session_id != sid:
                raise ValueError(tr('会话身份不一致，已保留恢复文件。'))
        else:
            # Legacy history has no persistent index; retain the loaded identities.
            store.session_id = sid
            store.records = [clone_record(record) for record in snapshots]
        return store

    def export_detailed(self, all_files=False, *, group_id=None):
        if self.is_shared_view():
            return self.shared_transfer(all_files, False)
        self.archive_transfer(all_files, group_id=group_id)

    def archive_transfer(self, all_files=False, *, group_id=None, clipboard=False):
        if self.export_task or getattr(self, 'export_pending', False) or self.metadata_job:
            self.notify_error(tr('请等待当前另存为或元数据任务结束。')); return
        records = self.transfer_records(all_files, group_id=group_id)
        if not records:
            self.notify_error(tr('请先选择要复制的音频。' if clipboard else '请先选择要另存为的音频。')); return
        folder, sid = self.view_store.folder, self.view_store.session_id
        snapshots = [clone_record(record) for record in self.view_store.records]
        field = 'archive_copy_options' if clipboard else 'archive_export_options'
        options = archive_transfer_options(getattr(self.settings, field), self.settings.filename_mode, clipboard=clipboard)
        if not options['skip_dialog']:
            args = self.settings, len(records), self.documents, self
            dialog = DetailedExportDialog(*args, clipboard=True) if clipboard else DetailedExportDialog(*args)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            if accepted:
                options = dialog.options()
            dialog.deleteLater()
            if not accepted:
                return
        if clipboard:
            destination = self.clipboard_exports.root
        else:
            destination = self.transfer_destination(options['directory'])
            if not destination:
                return
            options['directory'] = str(destination)
        if getattr(self.settings, field) != options:
            setattr(self.settings, field, options)
            self.save_preferences()
        self.begin_export(folder, sid, snapshots, records, destination, options | {'tags': metadata_policy(options)},
                          clipboard=clipboard)

    def transfer_destination(self, preferred):
        if not preferred or not Path(preferred).is_dir() or self.clipboard_exports.owns_path(preferred):
            preferred = QFileDialog.getExistingDirectory(self, tr('选择导出目录'), self.documents)
            if not preferred:
                return None
        if self.clipboard_exports.owns_path(preferred):
            self.notify_error(tr('请选择复制缓存之外的导出目录。'))
            return None
        return Path(preferred)

    def export_files(self, all_files=False, *, group_id=None):
        if self.is_shared_view():
            return self.shared_transfer(all_files, False)
        if self.export_task or getattr(self, 'export_pending', False) or self.metadata_job:
            self.notify_error(tr('请等待当前另存为或元数据任务结束。')); return
        records = self.transfer_records(all_files, group_id=group_id)
        if not records:
            self.notify_error(tr('请先选择要另存为的音频。')); return
        folder, sid = self.view_store.folder, self.view_store.session_id
        snapshots = [clone_record(record) for record in self.view_store.records]
        single = None
        if len(records) == 1 and not all_files:
            target, _ = QFileDialog.getSaveFileName(self, tr('音频另存为'), str(Path(self.documents) / records[0].filename), tr('所有文件 (*)'))
            if not target:
                return
            single = str(Path(target).resolve()); destination = str(Path(single).parent)
        else:
            destination = QFileDialog.getExistingDirectory(self, tr('选择导出目录'), self.documents)
            if not destination:
                return
        if self.clipboard_exports.owns_path(destination):
            self.notify_error(tr('请选择复制缓存之外的导出目录。'))
            return
        self.begin_export(folder, sid, snapshots, records, destination, None, single)

    def start_transfer_job(self, title, count, work, *, clipboard, destination, prepare=None):
        self.export_pending = True
        issues = []
        stopped = False

        def cancel():
            nonlocal stopped
            stopped = True
            if self.export_task:
                self.export_task.requestInterruption()

        progress = TransferProgressDialog(tr(title), count, cancel, self)
        self.export_progress = progress
        progress.show()
        self.update_actions()

        def complete(result=None, *, error='', cancelled=False):
            progress.complete()
            self.export_progress = None
            if self.close_pending:
                return
            if cancelled or stopped:
                self.log(tr('操作已取消'))
                return
            if error:
                add_transfer_issue(issues, '', destination, error, failed=True)
            count_done = result['count'] if result else 0
            if clipboard and count_done:
                if not self.copy_archive_files(result['paths']):
                    add_transfer_issue(issues, tr('剪贴板'), result['folder'], self.last_error, failed=True)
                else:
                    self.log(tr('已复制 {0} 个文件', count_done))
            elif count_done:
                self.status_label.setText(tr('已另存为 {0} 个音频到：{1}', count_done, result['folder']))
                self.log(self.status_label.text())
            if issues:
                summary = tr('生成 {0} / {1} 个文件 · {2} 项提示或错误', count_done, count, len(issues))
                self.status_label.setText(summary)
                self.log(summary)
                location = result['folder'] if result else destination
                report_summary = summary + '\n' + tr('输出目录：{0}', location)
                dialog = TransferIssuesDialog(report_summary, issues, self)
                dialog.show()
                dialog.raise_()

        def launch(prepared):
            self.export_pending = False
            value, error, cancelled = prepared
            if self.close_pending or stopped or error or cancelled:
                complete(error=error, cancelled=cancelled)
                self.update_actions()
                return
            from .app import Task

            def execute(task_cancelled):
                last_update = 0

                def publish(update):
                    nonlocal last_update
                    now = time.monotonic()
                    if update[0] >= update[1] or now - last_update >= .09:
                        last_update = now
                        task.progress.emit(update)

                try:
                    result = work(value, lambda: stopped or task_cancelled(), publish, issues)
                    return result, '', False
                except InterruptedError:
                    return None, '', True
                except Exception as exc:
                    return None, str(exc), False

            task = Task(execute, self)
            task.operation_label = title
            self.export_task = task
            task.progress.connect(progress.progress)
            task.result.connect(lambda result: complete(result[0], error=result[1], cancelled=result[2]))
            task.error.connect(lambda message: complete(error=message))

            def finished():
                self.export_task = None
                task.deleteLater()
                self.update_actions()
                self.schedule_covers()
                if self.close_pending:
                    self.try_finish_close()

            task.finished.connect(finished)
            task.start()

        if prepare is None:
            launch((None, '', False))
        else:
            def scheduled(stop):
                if stopped or stop():
                    return None, '', True
                try:
                    return prepare(), '', False
                except InterruptedError:
                    return None, '', True
                except Exception as exc:
                    return None, str(exc), False

            self.run_io(scheduled, launch, tr(title), foreground=False)

    def begin_export(self, folder, sid, snapshots, records, destination, options=None, single=None, *, clipboard=False):
        title = '高级复制音频' if clipboard else '详细另存为' if options is not None else '快速另存为'

        def prepare():
            source = self.resolve_transfer_store(folder, sid, snapshots)
            by_id = {record.id: record for record in source.records}
            chosen = [clone_record(by_id.get(record.id, record)) for record in records]
            detached = SessionStore(source.folder)
            detached.session_id, detached.created_at, detached.note = source.session_id, source.created_at, source.note
            detached.next_sequence = source.next_sequence
            detached.layout = dict(source.layout)
            detached.records = [clone_record(record) for record in source.records]
            existing = {record.id for record in detached.records}
            detached.records.extend(clone_record(record) for record in snapshots if record.id not in existing)
            return detached, chosen

        def work(prepared, cancelled, progress, issues):
            source, chosen = prepared
            if options is None:
                return export_quick(source, chosen, destination, single, cancelled, progress, issues=issues)
            target = self.clipboard_exports.destination() if clipboard else destination
            return export_bundle(source, chosen, target, options, cancelled, progress, clipboard=clipboard, issues=issues)

        # Serialize the small snapshot step with the writer, then copy independently.
        self.start_transfer_job(title, len(records), work, clipboard=clipboard, destination=destination, prepare=prepare)

    def supplement_history(self):
        if not self.history_folder or not self.view_store or self.browse_task:
            self.notify_error(tr('请先加载一个历史会话。')); return
        if self.metadata_job or self.export_task or getattr(self, 'export_pending', False) or getattr(self, 'library_busy', False):
            self.notify_error(tr('请等待当前另存为或元数据任务结束。')); return
        selected = self.transfer_records(False)
        records = self.transfer_records(True)
        dialog = HistoryMetadataDialog(self.settings, len(records), len(selected), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater(); return
        chosen = records if dialog.scope.currentData() == 'all' else selected
        policy = dialog.tags.policy(); dialog.deleteLater()
        if not chosen or not policy['fields']:
            return
        job = dict(folder=self.view_store.folder, sid=self.view_store.session_id, snapshots=records,
                   ids=[record.id for record in chosen], pos=0, changed=0, skipped=0, warnings=[],
                   policy=policy, cancelled=False, backup=None, last_scan=0)
        self.metadata_job = job
        progress = JobDialog(tr('补充历史音频元数据'), len(chosen), lambda: job.update(cancelled=True), self)
        job['dialog'] = progress; progress.show(); self.update_actions()
        def prepare(cancelled):
            try:
                if job['cancelled'] or cancelled():
                    return tr('操作已取消')
                source = self.resolve_transfer_store(job['folder'], job['sid'], job['snapshots'])
                source.recover()
                job['folder'] = source.folder
                from .restore import checkpoint
                checkpoint(source, self.settings, tr('补充元数据之前'), cancelled)
                job['backup'] = create_metadata_backup(source)
                if not source.path.exists():
                    source.save()
                return ''
            except Exception as exc:
                return str(exc)
        def prepared(error):
            if error or self.close_pending or job['cancelled']:
                self.finish_metadata(job, error or tr('操作已取消'))
            else:
                QTimer.singleShot(0, self, self.metadata_next_batch)
        self.run_io(prepare, prepared, tr('准备历史元数据恢复副本…'), foreground=False)

    def rename_history(self):
        if not self.history_folder or not self.view_store or self.browse_task:
            self.notify_error(tr('请先加载一个历史会话。')); return
        if self.metadata_job or self.export_task or self.export_pending or getattr(self, 'library_busy', False):
            self.notify_error(tr('请等待当前文件处理任务结束。')); return
        store = self.view_store
        records = self.transfer_records(True)
        if not records:
            return
        dialog = HistoryRenameDialog(self.settings, store, read_experience(store), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater(); return
        mode = dialog.mode.currentData(); preserve_manual = dialog.preserve_manual.isChecked(); dialog.deleteLater()
        job = dict(kind='rename', folder=store.folder, sid=store.session_id, snapshots=records,
                   ids=[record.id for record in records], pos=0, changed=0, skipped=0, warnings=[],
                   policy={}, mode=mode, preserve_manual=preserve_manual, plan={}, cancelled=False, backup=None, last_scan=0)
        self.metadata_job = job
        progress = JobDialog(tr('重命名所有文件'), len(records), lambda: job.update(cancelled=True), self)
        job['dialog'] = progress; progress.show(); self.update_actions()
        def prepare(cancelled):
            try:
                if job['cancelled'] or cancelled():
                    return tr('操作已取消')
                source = self.resolve_transfer_store(job['folder'], job['sid'], records)
                source.recover()
                # Legacy history can contain unindexed audio; retain the loaded
                # records instead of silently excluding those files from the job.
                indexed = {record.id for record in source.records}
                source.records.extend(clone_record(r) for r in records if r.id not in indexed)
                chosen = [r for r in source.records if r.id in set(job['ids'])]
                job['folder'] = source.folder
                job['plan'] = naming_plan(source, chosen, mode, read_experience(source),
                                          (path.name for path in source.folder.iterdir()), preserve_manual=job['preserve_manual'])
                from .restore import checkpoint
                checkpoint(source, self.settings, tr('重命名之前'), cancelled)
                job['backup'] = save_names_before(source)
                previous_sequence = source.next_sequence
                source.next_sequence = max(source.next_sequence, max((r.sequence for r in job['plan'].values()), default=0) + 1)
                if not source.path.exists() or len(source.records) != len(indexed) or source.next_sequence != previous_sequence:
                    source.save()
                return ''
            except Exception as exc:
                return str(exc)
        def prepared(error):
            if error or self.close_pending or job['cancelled']:
                self.finish_metadata(job, error or tr('操作已取消'))
            else:
                QTimer.singleShot(0, self, self.metadata_next_batch)
        self.run_io(prepare, prepared, tr('准备历史音频改名…'), foreground=False)

    def restore_metadata(self, all_files=False, *, group_id=None):
        if (not self.view_store or self.browse_task or self.metadata_job or self.export_task
                or self.export_pending or getattr(self, 'library_busy', False)):
            self.notify_error(tr('请等待当前文件处理任务结束。')); return
        records, selected = self.transfer_records(True, group_id=group_id), self.transfer_records(False, group_id=group_id)
        if not records or (not all_files and not selected):
            return
        dialog = MetadataRestoreDialog(len(records), 0 if group_id is not None else len(selected), all_files, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater(); return
        chosen = records if dialog.scope.currentData() == 'all' else selected
        dialog.deleteLater()
        if not chosen:
            return
        job = dict(kind='restore_metadata', folder=self.view_store.folder, sid=self.view_store.session_id,
                   snapshots=records, ids=[r.id for r in chosen], pos=0, changed=0, skipped=0, warnings=[],
                   cancelled=False, backup=None, legacy={}, last_scan=0)
        self.metadata_job = job
        progress = JobDialog(tr('还原音频元数据'), len(chosen), lambda: job.update(cancelled=True), self)
        job['dialog'] = progress; progress.show(); self.update_actions()
        def prepare(cancelled):
            stop = lambda: job['cancelled'] or cancelled()
            try:
                if stop():
                    return tr('操作已取消')
                source = self.resolve_transfer_store(job['folder'], job['sid'], records)
                source.recover(); job['folder'] = source.folder
                indexed = {r.id for r in source.records}
                source.records.extend(clone_record(r) for r in records if r.id not in indexed)
                from .restore import checkpoint
                checkpoint(source, self.settings, tr('还原元数据之前'), stop)
                from .metadata_restore import legacy_candidates
                job['legacy'] = legacy_candidates(source, job['ids'], stop)
                job['backup'] = create_metadata_backup(source)
                if not source.path.exists():
                    source.save()
                return ''
            except Exception as exc:
                return str(exc)
        def prepared(error):
            if error or self.close_pending or job['cancelled']:
                self.finish_metadata(job, error or tr('操作已取消'))
            else:
                QTimer.singleShot(0, self, self.metadata_next_batch)
        self.run_io(prepare, prepared, tr('准备元数据还原…'), foreground=False)

    def metadata_next_batch(self):
        job = self.metadata_job
        if not job:
            return
        if self.close_pending or job['cancelled']:
            self.finish_metadata(job, tr('操作已取消')); return
        if self.io_task or self.io_queue or self.cover_task or self.list_wave_task or self.memory_task or self.browse_task or self.play_prepare_task:
            QTimer.singleShot(60, self, self.metadata_next_batch); return
        ids = job['ids'][job['pos']:job['pos'] + 4]
        if not ids:
            self.finish_metadata(job); return
        self.files_mutating = True
        def action(cancelled):
            try:
                store = self.resolve_transfer_store(job['folder'], job['sid'], job['snapshots'])
                if job.get('kind') == 'rename':
                    result = rename_batch(store, ids, job['plan'], lambda: job['cancelled'] or cancelled())
                elif job.get('kind') == 'restore_metadata':
                    from .metadata_restore import restore_batch
                    result = restore_batch(store, ids, job['backup'], job['legacy'], lambda: job['cancelled'] or cancelled(), self.audio_cache)
                else:
                    result = supplement_batch(store, ids, job['policy'], job['backup'], lambda: job['cancelled'] or cancelled())
                for _, path, record in result['changes']:
                    self.audio_cache.remember(Path(path), record.sha256)
                return result, result.get('error', '')
            except Exception as exc:
                return None, str(exc)
        def accept(value):
            result, error = value
            if result:
                if job.get('kind') == 'rename':
                    job['changed'] += sum(old != new for old, new, _ in result['changes'])
                else:
                    job['changed'] += len(result['changes'])
                job['skipped'] += result['skipped']; job['warnings'].extend(result['warnings'])
                self.apply_file_changes(result['changes'])
                if job.get('kind') == 'restore_metadata' and result['changes'] and not self.history_folder and self.view_store:
                    self.display_store(self.view_store)
            if error:
                self.finish_metadata(job, error)
                if not self.close_pending and self.history_folder == job['folder']:
                    self.refresh_history()
                return
            job['pos'] += len(ids)
            job['dialog'].progress((job['pos'], len(job['ids'])))
            # Yield between commits. Normal source scans may run here, while
            # automatic metadata/renaming remains deferred until this job ends.
            QTimer.singleShot(40, self, self.metadata_yield)
        label = {'rename': '重命名历史音频…', 'restore_metadata': '正在还原音频元数据…'}.get(job.get('kind'), '补充历史音频元数据…')
        self.run_io(action, accept, tr(label), foreground=False)

    def metadata_yield(self):
        if not self.metadata_job:
            return
        import time
        now = time.monotonic()
        if self.monitor_button.isChecked() and now - self.metadata_job['last_scan'] >= self.settings.scan_ms / 1000:
            self.metadata_job['last_scan'] = now
            self.start_scan()
        QTimer.singleShot(60, self, self.metadata_next_batch)

    def finish_metadata(self, job, error=''):
        if self.metadata_job is not job:
            return
        self.metadata_job = None
        message = error or (tr('已重命名 {0} 个音频，保持原名或跳过 {1} 个。', job['changed'], job['skipped'])
                           if job.get('kind') == 'rename' else tr('已还原 {0} 个音频的元数据，跳过 {1} 个。', job['changed'], job['skipped'])
                           if job.get('kind') == 'restore_metadata' else tr('已修改 {0} 个音频，跳过 {1} 个。', job['changed'], job['skipped']))
        if job['backup']:
            message += '\n' + (tr('改名前的名称记录：{0}', job['backup']) if job.get('kind') == 'rename' else tr('恢复副本：{0}', job['backup']))
        if job['warnings']:
            message += '\n' + tr('有 {0} 项提示，详情已写入程序日志。', len(job['warnings']))
        job['dialog'].finish(message); self.log(message)
        for warning in job['warnings'][:20]:
            self.log(warning)
        self.update_actions(); self.schedule_covers()
        if job.get('folder'):
            def after(cancelled):
                store = self.resolve_transfer_store(job['folder'], job['sid'], job['snapshots'])
                from .restore import checkpoint
                checkpoint(store, self.settings, tr('历史文件处理之后'), cancelled)
                if self.engine.library and store.layout.get('mode') == 'experience':
                    self.engine.library.summary(store)
            self.run_io(after, lambda _: None, tr('保存文件处理还原点…'), foreground=False)

    def cancel_transfers(self):
        self.export_pending = False
        for dialog in self.findChildren(JobDialog):
            dialog.close()
        if self.export_progress:
            self.export_progress.close()
        if self.export_task:
            self.export_task.requestInterruption()
        if self.metadata_job:
            job = self.metadata_job
            job['cancelled'] = True
            job['dialog'].close()
            if not self.io_task:
                self.finish_metadata(job, tr('操作已取消'))
