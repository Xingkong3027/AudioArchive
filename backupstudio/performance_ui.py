"""Background memory warming and preview loading policies."""
from itertools import chain
import time
from PySide6.QtCore import QTimer


def memory_key(row):
    return row.get('source_sha256') or row.get('sha256') or ('legacy', row.get('stable_id', row['path']), row.get('size', 0))


class PerformanceActions:
    def preview_audio_rows(self, kind):
        visible = self.visible_audio_rows(margin=8)
        mode = self.settings.waveform_loading if kind == 'wave' else self.settings.cover_loading
        if mode != 'all':
            return visible
        return chain(visible, self.model.rows)

    def pending_previews(self, kind, cache, limit, active=None, active_key=None):
        rows = self.preview_audio_rows(kind)
        if active:
            rows = chain((active,), rows)
        now = time.monotonic()
        pending, delayed, seen = {}, [], set()
        for row in rows:
            if not row['path']:
                continue
            key = self.model.cover_key(row)
            if key in seen:
                continue
            seen.add(key)
            if key in cache:
                cache.move_to_end(key)
                if key != active_key or key == self.current_art_key:
                    continue
            if self.preview_retry.get((kind, key), 0) > now:
                delayed.append(key)
            else:
                pending[key] = dict(row)
                if len(pending) == limit:
                    break
        return pending, delayed

    def sync_performance_scope(self):
        keys = {memory_key(r) for r in self.model.rows if r["path"]}
        row_keys = {self.model.cover_key(r) for r in self.model.rows if r["path"]}
        self.preview_retry = {key: due for key, due in self.preview_retry.items() if key[1] in row_keys}
        self.memory_cache.retain(keys if self.settings.memory_playback else set())
        self.model.cover_limit = max(384, len(self.model.rows)) if self.settings.cover_loading == 'all' else 384
        self.model.wave_limit = max(384, len(self.model.rows)) if self.settings.waveform_loading == 'all' else 384
        for cache, limit in ((self.model.covers, self.model.cover_limit), (self.model.waveforms, self.model.wave_limit)):
            while len(cache) > limit:
                cache.popitem(last=False)
        self.schedule_covers()
        if self.settings.memory_playback and not self.close_pending:
            self.memory_timer.start(200)

    def load_memory_audio(self):
        if (self.close_pending or not self.settings.memory_playback or self.memory_task or self.files_mutating
                or self.scan_renaming or self.play_prepare_task or self.wave_task or self.list_wave_task
                or self.cover_task or self.io_task or getattr(self, 'library_busy', False)):
            if not self.close_pending and self.settings.memory_playback:
                self.memory_timer.start(300)
            return
        # A small serial batch yields between files to foreground playback,
        # backup and waveform work, rather than creating a task per sound.
        candidates = sorted((r for r in self.model.rows if r["path"]), key=lambda r: r['path'] != self.current_path)
        rows = [dict(r) for r in candidates if self.memory_cache.pending(memory_key(r))][:4]
        if not rows:
            return
        from .app import Task
        epoch = self.memory_cache.epoch
        def work(cancelled):
            for row in rows:
                stop = lambda: cancelled() or epoch != self.memory_cache.epoch or not self.settings.memory_playback
                if stop():
                    break
                key = memory_key(row)
                try:
                    with self.audio_cache.acquire_audio(row['path'], stop, row.get('sha256', ''), row.get('source_sha256', '')) as snapshot:
                        if isinstance(key, tuple):
                            with self.memory_cache.lock:
                                self.memory_cache.aliases[key] = snapshot.digest
                            key = snapshot.digest
                        self.memory_cache.preload(snapshot.path, key, stop, priority=row['path'] == self.current_path)
                except InterruptedError:
                    break
                except (OSError, ValueError):
                    with self.memory_cache.lock:
                        self.memory_cache.attempted.add(key)
        task = Task(work, self); self.memory_task = task
        def finished():
            self.memory_task = None; task.deleteLater()
            if self.close_pending:
                self.try_finish_close()
            else:
                self.memory_timer.start(250)
        task.error.connect(self.log); task.finished.connect(finished); task.start()
