"""Read-only shared-library audit and conservative, backed-up repairs."""
from pathlib import Path
import json
import re
import time

from .catalog import metadata
from .history_maintenance import is_link
from .i18n import tr
from .shared import digest_ok
from .storage import Record, atomic_json, timestamp


def indexed_references(data):
    for key, experience in data['experiences'].items():
        for digest in experience['links']:
            yield 'link', key, digest
        for key2, playlist in experience['playlists'].items():
            for digest in playlist['members']:
                if digest not in experience['links']:
                    yield 'playlist', key + '/' + key2, digest
    for key, playlist in data['playlists'].items():
        for digest in playlist['members']:
            yield 'link', key, digest
    for key, visit in data['visits'].items():
        links = data['experiences'].get(visit['key'], {}).get('links', {})
        for digest in visit['audio'].keys() | visit.get('observations', {}).keys():
            if digest not in links or digest not in visit['audio']:
                yield 'visit', key, digest


def pending_deletion_files(library, data):
    for journal in library.root.glob('.history-delete-*.json'):
        try:
            if is_link(journal):
                continue
            files = json.loads(journal.read_text('utf-8'))['files']
            for name in files:
                if re.fullmatch(r'[0-9a-f]{64}\.[a-z0-9]{1,10}', name) and Path(name).stem not in data['audio']:
                    yield name
        except (OSError, ValueError, KeyError, TypeError):
            continue


def inspect_library(library, cancelled, progress, data=None):
    report = dict(issues=[], recoverable={}, cleanup=False, unusable=False)
    issues = report['issues']
    if any(is_link(path) for path in (library.root, library.audio, library.index)):
        report.update(unusable=True, issues=[tr('共享库目录或索引不能是链接。')])
        return report
    try:
        data = library.reload() if data is None else data
        references = list(indexed_references(data))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        report.update(unusable=True, issues=[tr('无法读懂共享库索引：{0}', exc)])
        return report
    files = list(library.audio.iterdir()) if library.audio.is_dir() else []
    retired = set(pending_deletion_files(library, data))
    # Diagnostics must read the bytes even when normal playback has verified
    # the same file before. In-place corruption can leave its stat intact.
    library.verified.clear()
    total = len(data['audio']) + len(files)
    completed = 0

    def step():
        nonlocal completed
        if cancelled():
            raise InterruptedError()
        completed += 1
        if completed % 16 == 0 or completed == total:
            progress((completed, total))

    progress((0, total))
    indexed = set()
    for digest, record in data['audio'].items():
        try:
            path = library.audio_path(digest, record)
            indexed.add(path.name)
            if not path.is_file():
                issues.append(tr('缺少索引中的音频：{0}', path.name))
            elif not library.matches(path, digest, cancelled):
                issues.append(tr('音频校验失败：{0}', path.name))
        except InterruptedError:
            raise
        except (OSError, KeyError, ValueError, TypeError) as exc:
            issues.append(tr('无效的音频索引项 {0}：{1}', digest, exc))
        step()
    for path in files:
        if path.name not in indexed:
            if path.name in retired:
                issues.append(tr('上次删除未清理的音频：{0}', path.name))
            elif path.suffix == '.part':
                issues.append(tr('未完成的临时文件：{0}', path.name))
            elif (not is_link(path) and path.is_file() and digest_ok(path.stem) and
                    re.fullmatch(r'\.[a-z0-9]{1,10}', path.suffix)):
                if path.stem not in data['audio'] and library.matches(path, path.stem, cancelled):
                    if path.stem not in report['recoverable']:
                        report['recoverable'][path.stem] = path
                    issues.append(tr('可恢复到索引的音频：{0}', path.name))
                else:
                    issues.append(tr('未收录或哈希不匹配的文件：{0}', path.name))
            else:
                issues.append(tr('未收录或哈希不匹配的文件：{0}', path.name))
        step()
    for kind, owner, digest in references:
        if cancelled():
            raise InterruptedError()
        if kind != 'link' or digest not in data['audio']:
            issues.append(tr('索引引用不一致：{0} → {1}', owner, digest))
            if kind != 'link' or digest not in report['recoverable']:
                report['cleanup'] = True
    return report


def repair_library(library, cancelled, progress):
    restored = 0
    with library.transaction() as data:
        report = inspect_library(library, cancelled, progress, data)
        if report['unusable']:
            raise ValueError(report['issues'][0])
        if not (report['recoverable'] or report['cleanup']):
            return 0
        atomic_json(library.root / ('.index-before-diagnostics-' + str(time.time_ns()) + '.json'), data)
        for digest, path in report['recoverable'].items():
            if cancelled():
                raise InterruptedError()
            info = metadata(path)
            record = Record(digest, path.name, path.name, path.stat().st_size, digest, timestamp(),
                            info['title'], info['duration'], info['sample_rate'], info['format'],
                            source_sha256=digest, codec=info['codec'], original_title=info['title'])
            data['audio'][digest] = vars(record)
            restored += 1
        for experience in data['experiences'].values():
            links = experience['links']
            for digest in links.keys() - data['audio'].keys():
                del links[digest]
            for playlist in experience['playlists'].values():
                playlist['members'] = [digest for digest in playlist['members'] if digest in links]
        for playlist in data['playlists'].values():
            playlist['members'] = [digest for digest in playlist['members'] if digest in data['audio']]
        for visit in data['visits'].values():
            links = data['experiences'].get(visit['key'], {}).get('links', {})
            for digest in visit['audio'].keys() - links.keys():
                del visit['audio'][digest]
            observations = visit.get('observations', {})
            for digest in observations.keys() - visit['audio'].keys():
                del observations[digest]
    return restored
