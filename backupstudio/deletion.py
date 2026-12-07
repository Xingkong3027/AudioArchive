"""Recoverable archive deletion/renumbering and content based collection rules."""
from dataclasses import asdict, replace
from pathlib import Path
import json
import re
import uuid
from .storage import atomic_json, file_hash, safe_name, timestamp
from .naming import prepared_record, requested_name
from .library import identity_key, applied_info
from .i18n import tr

RULES = '.audio-rules.json'
JOURNAL = '.delete-transaction.json'
NUMBER_MODES = ('game_number_title', 'number_title', 'number_game_title')


def read_rules(store):
    path = store.folder / RULES
    try:
        stat = path.stat()
        signature = (str(path), stat.st_size, stat.st_mtime_ns)
        if getattr(store, '_rules_stamp', None) == signature:
            return store._rules_data
        data = json.loads(path.read_text('utf-8'))
    except FileNotFoundError:
        return dict(version=1, session_id=store.session_id, removed={}, blacklist={})
    if (not isinstance(data, dict) or data.get('version') != 1 or data.get('session_id') != store.session_id or
            any(not isinstance(data.get(k), dict) for k in ('removed', 'blacklist')) or
            any(not re.fullmatch('[0-9a-f]{64}', h) or not isinstance(v, dict)
                for k in ('removed', 'blacklist') for h, v in data[k].items())):
        raise ValueError(tr('删除标记或黑名单损坏，请保留文件并检查。'))
    store._rules_stamp, store._rules_data = signature, data
    return data


def block_reason(store, digest, identity):
    rules = read_rules(store)
    if digest in rules['blacklist']:
        return tr('黑名单' if store.layout.get('mode') == 'experience' else '已加入黑名单')
    item = rules['removed'].get(digest)
    if item and (store.layout.get('mode') != 'experience' or item.get('identity') == identity_key(identity)):
        return tr('已删除 · 本次不收录')
    return ''


def remove_blacklist(store, hashes):
    rules = read_rules(store)
    rules = dict(rules, removed=dict(rules['removed']), blacklist=dict(rules['blacklist']))
    for digest in hashes:
        rules['blacklist'].pop(digest, None)
        # Removing a blacklist entry explicitly permits a new backup now.
        rules['removed'].pop(digest, None)
    atomic_json(store.folder / RULES, rules)


def merge_rules(source, target):
    left, right = read_rules(source), read_rules(target)
    right = dict(right, removed=dict(right['removed']), blacklist=dict(right['blacklist']))
    for key in ('removed', 'blacklist'):
        right[key].update(left[key])
    atomic_json(target.folder / RULES, right)


def delete_audio(store, ids, identity=None, blacklist=False, renumber=False, cancelled=lambda: False):
    store.recover()
    chosen = {str(i) for i in ids}
    old = [replace(r) for r in store.records]
    for record in old:
        if not record.sha256 and (record.id in chosen or renumber):
            source = store.folder / record.filename
            if not safe_name(record.filename) or source.is_symlink():
                raise ValueError(tr('删除记录含无效路径。'))
            record.sha256 = file_hash(source, cancelled)
            record.source_sha256 = record.source_sha256 or record.sha256
    records = {r.id: r for r in old}
    if not chosen or not chosen.issubset(records):
        raise ValueError(tr('音频记录已变化，已取消删除。'))
    kept = [r for r in old if r.id not in chosen]
    rules = read_rules(store)
    rules = dict(rules, removed=dict(rules['removed']), blacklist=dict(rules['blacklist']))
    for rid in chosen:
        r = records[rid]
        digest = r.source_sha256 or r.sha256
        if not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError(tr('缺少音频内容校验值，无法安全记录删除。'))
        item = dict(filename=r.filename, title=r.original_title, deleted_at=timestamp(), identity=identity_key(identity))
        rules['removed'][digest] = item
        if blacklist and store.layout.get('mode') == 'experience':
            rules['blacklist'][digest] = item
    renamed = {}
    if renumber:
        occupied = {p.name.casefold() for p in store.folder.iterdir() if p.name not in {r.filename for r in old}}
        occupied.update(r.filename.casefold() for r in kept if r.options.get('mode') not in NUMBER_MODES or r.manual_name)
        info = applied_info(store)
        for number, record in enumerate(kept, 1):
            mode = record.options.get('mode', 'date_title')
            draft = replace(record, sequence=number)
            if mode in NUMBER_MODES and not record.manual_name:
                draft = prepared_record(record, mode, number, store.created_at)
                name = requested_name(draft, info)
                base, suffix = name, 2
                while name.casefold() in occupied:
                    name = f'{Path(base).stem} ({suffix}){Path(base).suffix}'; suffix += 1
                draft.filename = name
                draft.customized = list(dict.fromkeys(draft.customized + ['filename']))
            occupied.add(draft.filename.casefold())
            renamed[record.id] = draft
        kept = [renamed[r.id] for r in kept]
    affected = [r for r in old if r.id in chosen or (r.id in renamed and renamed[r.id].filename != r.filename)]
    moves = []
    token = uuid.uuid4().hex
    holding = '.delete-' + token
    for record in affected:
        if not safe_name(record.id) or not safe_name(record.filename):
            raise ValueError(tr('删除记录含无效路径。'))
        source = store.folder / record.filename
        if source.is_symlink() or file_hash(source, cancelled) != record.sha256:
            raise ValueError(tr('备份已被外部修改，未执行删除。'))
        target = renamed[record.id].filename if record.id in renamed and record.id not in chosen else ''
        if target and not safe_name(target):
            raise ValueError(tr('删除记录含无效路径。'))
        moves.append(dict(old=record.filename, held=record.id + '.audio', target=target, hash=record.sha256))
    if cancelled():
        raise InterruptedError(tr('操作已取消'))
    index = json.loads(store.path.read_text('utf-8')) if store.path.exists() else dict(version=1,
        session_id=store.session_id, created_at=store.created_at, note=store.note, layout=store.layout)
    index.update(files=[asdict(r) for r in kept], next_sequence=len(kept) + 1 if renumber else store.next_sequence)
    atomic_json(store.folder / JOURNAL, dict(version=1, session_id=store.session_id, holding=holding,
                moves=moves, index=index, rules=rules, phase='staging'))
    recover_deletion(store)
    store.load()
    return [(str(store.folder / r.filename), str(store.folder / renamed[r.id].filename), renamed[r.id])
            for r in old if r.id in renamed and r.id not in chosen], [records[i] for i in chosen]


def recover_deletion(store):
    path = store.folder / JOURNAL
    if not path.exists():
        return False
    tx = json.loads(path.read_text('utf-8'))
    if (not isinstance(tx, dict) or tx.get('version') != 1 or tx.get('session_id') != store.session_id or
            not re.fullmatch(r'\.delete-[0-9a-f]{32}', tx.get('holding', '')) or
            tx['index'].get('session_id') != store.session_id or tx['rules'].get('session_id') != store.session_id
            or tx.get('phase') not in ('staging', 'publishing')):
        raise ValueError(tr('删除事务身份不一致，已停止恢复。'))
    new_names = [r.get('filename', '') for r in tx['index'].get('files', [])]
    moves = tx.get('moves', [])
    if (any(not safe_name(n) for n in new_names) or len(set(n.casefold() for n in new_names)) != len(new_names)
            or len({m['held'] for m in moves}) != len(moves)
            or any(m['target'] and m['target'] not in new_names for m in moves)):
        raise ValueError(tr('删除记录含无效路径。'))
    holding = store.folder / tx['holding']
    if holding.is_symlink():
        raise ValueError(tr('删除记录含无效路径。'))
    holding.mkdir(exist_ok=True)
    for m in tx['moves']:
        if not all(safe_name(n) for n in (m['old'], m['held'])) or (m['target'] and not safe_name(m['target'])):
            raise ValueError(tr('删除记录含无效路径。'))
    if tx['phase'] == 'staging':
        # Every moving file leaves the public namespace before any target name
        # is published: 3->2 and 4->3 can never overwrite one another.
        for m in tx['moves']:
            source, held = store.folder / m['old'], holding / m['held']
            proof = held if held.exists() else source
            if proof.is_symlink() or file_hash(proof) != m['hash']:
                raise ValueError(tr('删除事务文件已变化，已停止恢复。'))
            if not held.exists():
                source.rename(held)
        tx['phase'] = 'publishing'; atomic_json(path, tx)
    for m in tx['moves']:
        if not m['target']:
            continue
        held, target = holding / m['held'], store.folder / m['target']
        if target.exists():
            if target.is_symlink() or held.exists() or file_hash(target) != m['hash']:
                raise ValueError(tr('目标文件发生冲突，已停止恢复。'))
        else:
            if held.is_symlink() or file_hash(held) != m['hash']:
                raise ValueError(tr('删除事务文件已变化，已停止恢复。'))
            held.rename(target)
    atomic_json(store.folder / RULES, tx['rules'])
    atomic_json(store.path, tx['index'])
    atomic_json(store.folder / '.index-backup.json', tx['index'])
    # Journal stays until deleted bytes are removed. Recovery is idempotent even
    # when a crash occurs during cleanup after the index commit.
    for m in tx['moves']:
        held = holding / m['held']
        if held.exists():
            if held.is_symlink() or file_hash(held) != m['hash']:
                raise ValueError(tr('删除事务文件已变化，已停止恢复。'))
            held.unlink()
    holding.rmdir(); path.unlink()
    return True
