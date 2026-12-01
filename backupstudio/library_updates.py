"""Explicit application of refreshed public details to an experience collection."""
from dataclasses import replace
import hashlib
from pathlib import Path
from .storage import atomic_json
from .experience import read_experience, folder_title, repair_folder_icon
from .library import applied_info
from .restore import checkpoint
from .customization import customize_record
from .renaming import rename_batch
from .naming import naming_plan
from .i18n import tr


GAME_MODES = {'date_game_title', 'game_number_title', 'number_game_title'}


def owned_fields(store, record, old):
    """Do not replace a field merely because a fill-policy once inspected it."""
    from mutagen import File
    from .comments import comment_values, comment_hash
    from .catalog import cover_bytes
    audio = File(str(store.folder / record.filename))
    tags = audio.tags if audio is not None else None
    result = {}
    for key in record.options.get('fields', {}):
        if key not in record.customized or not tags:
            continue
        if key in ('album', 'title', 'artist'):
            if hasattr(tags, 'getall'):
                code = {'album': 'TALB', 'title': 'TIT2', 'artist': 'TPE1'}[key]
                values = [str(v) for frame in tags.getall(code) for v in frame.text]
            else:
                values = [str(v) for v in tags.get(key, [])]
            if values == [str(old.get('name', ''))] and old.get('name'):
                result[key] = 'replace'
        elif key == 'comment' and record.comment_state.get('written_hash'):
            if comment_hash(comment_values(audio)) == record.comment_state['written_hash']:
                result[key] = 'append' if record.options.get('fields', {}).get('comment') == 'append' else 'replace'
        elif key == 'cover' and old.get('cover_hash'):
            if hashlib.sha256(cover_bytes(store.folder / record.filename)).hexdigest() == old['cover_hash']:
                result[key] = 'replace'
    return result


def apply_updates(store, engine, choices, cancelled=lambda: False, automatic=False, limit=None):
    settings = engine.experience.settings
    info = read_experience(store)
    old = dict(info.get('applied_info') or {})
    if store.layout.get('mode') != 'experience':
        raise ValueError(tr('请先打开一个按体验分类的音频库。'))
    if not info.get('name') and any(choices.get(k) for k in ('folder', 'filenames', 'metadata')):
        raise ValueError(tr('尚未取得体验名称，请先重新获取资料。'))
    if not any(choices.values()):
        return dict(store=store, renames=[], changes=[], more=False)
    # A baseline exists before the first modified byte. Subsequent batches share it.
    if not info.get('apply_in_progress'):
        checkpoint(store, settings, tr('应用体验资料之前'), cancelled)
        info['apply_in_progress'] = dict(choices)
        info['apply_done'] = []
        atomic_json(store.folder / 'experience.json', info)
    else:
        choices = info['apply_in_progress']
    done = set(info.get('apply_done', []))
    changes, renames = [], []
    candidates = [r for r in store.records if r.id not in done] if choices.get('filenames') or choices.get('metadata') else []
    selected = candidates[:limit] if limit else candidates
    for record in selected:
        if cancelled():
            raise InterruptedError(tr('操作已取消'))
        current = record
        if choices.get('metadata'):
            fields = owned_fields(store, record, old) if automatic else dict(record.options.get('fields') or
                                  (settings.metadata_fields if settings.metadata_enabled else {}))
            if fields:
                draft = replace(record, options=dict(record.options, fields=fields, mode='date_title'),
                                customized=[k for k in record.customized if k not in fields], comment_state=dict(record.comment_state))
                change = customize_record(store, draft, info, cancelled)
                if change:
                    change[2].options = dict(record.options)
                    store.save()
                    changes.append(change)
                    current = change[2]
        if choices.get('filenames') and not current.manual_name and current.options.get('mode', settings.filename_mode) in GAME_MODES:
            mode = current.options.get('mode', settings.filename_mode)
            plan = naming_plan(store, [current], mode, info, (p.name for p in store.folder.iterdir()))
            result = rename_batch(store, [current.id], plan, cancelled)
            changes.extend(result['changes'])
            if result.get('warnings'):
                raise ValueError('; '.join(result['warnings']))
            if result.get('error'):
                raise ValueError(result['error'])
        done.add(record.id)
        info['apply_done'] = list(done)
        atomic_json(store.folder / 'experience.json', info)
    more = len(selected) < len(candidates)
    if more:
        return dict(store=store, changes=changes, renames=[], more=True)
    if choices.get('folder'):
        old_folder = store.folder
        target = old_folder.parent / (store.layout['key'] + ' - ' + folder_title(info['name']))
        if target != old_folder:
            if target.exists():
                raise ValueError(tr('目标目录已存在，未覆盖。'))
            old_folder.rename(target)
            store.folder = target
            renames.append((old_folder, target, store.session_id))
        info['folder_applied_name'] = info['name']
    if choices.get('icon') and (store.folder / 'experience.png').exists():
        from .experience import image_assets, atomic_bytes
        _, ico = image_assets((store.folder / 'experience.png').read_bytes())
        atomic_bytes(store.folder / 'folder.ico', ico)
        repair_folder_icon(store.folder)
    if choices.get('filenames'):
        info['applied_filename_name'] = info['name']
    if choices.get('metadata'):
        info['applied_info'] = {k: info[k] for k in ('name', 'description', 'creator', 'root_place_id') if k in info}
        if (store.folder / 'experience.png').is_file():
            info['applied_info']['cover_hash'] = hashlib.sha256((store.folder / 'experience.png').read_bytes()).hexdigest()
    info.update(update_available=False, apply_in_progress={}, apply_done=[], initial_apply=False)
    atomic_json(store.folder / 'experience.json', info)
    if engine.library:
        engine.library.summary(store)
    checkpoint(store, settings, tr('应用体验资料之后'), cancelled)
    return dict(store=store, changes=changes, renames=renames, more=False)


def automatic_updates(engine, protected, cancelled=lambda: False):
    result = dict(changes=[], renames=[], logs=[])
    for entry in list(engine.experience.entries.values()):
        store, info = entry['store'], read_experience(entry['store'])
        if store.layout.get('mode') != 'experience' or store.folder in protected:
            continue
        settings = engine.experience.settings
        if (not info.get('update_available') and not info.get('apply_in_progress')) or not info.get('name'):
            continue
        choices = dict(folder=settings.update_folder and info.get('folder_applied_name') != info.get('name'),
                       filenames=settings.update_filenames and info.get('applied_filename_name', info.get('applied_info', {}).get('name')) != info.get('name'),
                       metadata=settings.update_metadata and info.get('update_available'), icon=False)
        if not any(choices.values()) and not info.get('apply_in_progress'):
            continue
        try:
            update = apply_updates(store, engine, choices, cancelled, automatic=True, limit=4)
            result['changes'].extend(update['changes']); result['renames'].extend(update['renames'])
            entry['data'] = read_experience(store)
            return result
        except InterruptedError:
            raise
        except (OSError, ValueError) as exc:
            result['logs'].append(str(exc))
    return result
