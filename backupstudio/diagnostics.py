"""Rate-limited diagnostics for background stalls without terminating writers."""
import logging
import sys
import time
import traceback


TASK_NAMES = ('io_task', 'wave_task', 'cover_task', 'list_wave_task', 'memory_task',
              'history_task', 'browse_task', 'play_prepare_task', 'export_task')


def inspect_tasks(window, now=None):
    now = time.monotonic() if now is None else now
    frames = None
    tasks = [(name, getattr(window, name, None)) for name in TASK_NAMES]
    dialog = getattr(window, 'history_dialog', None)
    if dialog is not None:
        tasks.append(('history_cover_task', dialog.cover_task))
    for name, task in tasks:
        if task is None or not task.isRunning():
            continue
        elapsed = now - task.started_at
        if elapsed < 60 or now - getattr(task, 'last_diagnostic', -1000) < 60:
            continue
        task.last_diagnostic = now
        idle = now - getattr(task, 'heartbeat_at', task.started_at)
        logging.warning('Background wait: %s elapsed=%.1fs idle=%.1fs operation=%s; writer=%s queued=%d mutating=%s rename=%s library=%s browse_token=%s',
                        name, elapsed, idle, getattr(task, 'operation_label', ''),
                        bool(window.io_task), len(window.io_queue), window.files_mutating,
                        window.scan_renaming, getattr(window, 'library_busy', False), window.browse_token)
        if frames is None:
            frames = sys._current_frames()
        # Include executor workers: the QThread may be waiting on their futures.
        import threading
        threads = {t.ident: t.name for t in threading.enumerate()}
        for ident, frame in frames.items():
            if ident == getattr(task, 'python_thread_id', None) or threads.get(ident, '').startswith('list-wave'):
                logging.warning('Worker stack %s / %s:\n%s', name, threads.get(ident, ident),
                                ''.join(traceback.format_stack(frame, limit=12)))
        if idle >= 120 and name != 'io_task' and not task.isInterruptionRequested():
            # Cooperative cancellation releases all snapshot leases normally.
            # Never QThread.terminate(), and never interrupt a durable writer.
            task.requestInterruption()
            from .i18n import tr
            window.notify_error(tr('后台加载长时间没有进展，已请求停止；可以重新选择音频或会话。'))
