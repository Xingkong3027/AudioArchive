"""Recoverable filename-only changes; audio bytes and source identities stay intact."""
from dataclasses import asdict, replace
from pathlib import Path
import datetime as dt
import uuid
from .storage import atomic_json, file_hash, safe_name
from .customization import recover_customizations
from .file_options import set_hidden
from .i18n import tr


def save_names_before(store):
    path = store.folder / ('.names-before-' + dt.datetime.now().strftime('%Y%m%d_%H%M%S') + '-' + uuid.uuid4().hex[:8] + '.json')
    atomic_json(path, dict(session_id=store.session_id, files=[dict(id=r.id, filename=r.filename, sequence=r.sequence,
                          options=r.options, customized=r.customized, manual_name=r.manual_name, manual_named_at=r.manual_named_at) for r in store.records]))
    set_hidden(path, True)
    return path


def rename_batch(store, ids, plan, cancelled=lambda: False):
    changes, warnings, skipped = [], [], 0
    by_id = {record.id: record for record in store.records}
    for rid in ids:
        if cancelled():
            break
        record, desired = by_id.get(rid), plan.get(rid)
        if record is None or desired is None:
            warnings.append(tr('音频记录已变化，已跳过。')); skipped += 1; continue
        source, target = store.folder / record.filename, store.folder / desired.filename
        journal = store.folder / ('.customize-' + record.id + '.json')
        try:
            if not all(safe_name(v) for v in (record.id, record.filename, desired.filename)) or source.is_symlink():
                raise ValueError(tr('导出记录含无效或重复文件名。'))
            if record.manual_name and desired == record:
                skipped += 1; continue
            digest = file_hash(source, cancelled)
            if record.sha256 and digest != record.sha256:
                raise OSError(tr('备份内容已被外部修改，已跳过标签与改名。'))
            updated = replace(record, filename=desired.filename, sequence=desired.sequence,
                original_title=desired.original_title, name_stamp=desired.name_stamp, sha256=digest,
                options=dict(desired.options), manual_name=desired.manual_name, manual_named_at=desired.manual_named_at,
                customized=list(dict.fromkeys(record.customized + ['filename'])))
            if source != target and target.exists():
                raise OSError(tr('目标文件已变化，未覆盖。'))
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
            if source == target:
                # Still persist a manual naming choice so pending automatic work
                # cannot later undo it. No audio file is touched.
                if updated == record:
                    skipped += 1
                    continue
                before = store.records
                store.records = [updated if r.id == rid else r for r in before]
                old_sequence = store.next_sequence
                store.next_sequence = max(store.next_sequence, updated.sequence + 1)
                try:
                    store.save()
                except Exception:
                    store.records, store.next_sequence = before, old_sequence
                    raise
                skipped += 1
                changes.append((str(source), str(target), updated))
                continue
            temporary = store.folder / ('.rename-' + uuid.uuid4().hex + source.suffix)
            atomic_json(journal, dict(operation='rename', session_id=store.session_id, old=source.name,
                        old_hash=digest, temporary=temporary.name, record=asdict(updated)))
            # After journal publication finish this one commit, even on cancel.
            # Windows rename refuses overwriting an externally-created target.
            recover_customizations(store)
            changes.append((str(source), str(target), updated))
        except InterruptedError:
            break
        except (OSError, ValueError) as exc:
            if journal.exists():
                return dict(changes=changes, warnings=warnings, skipped=skipped, error=str(exc))
            warnings.append(record.filename + ': ' + str(exc)); skipped += 1
    return dict(changes=changes, warnings=warnings, skipped=skipped)
