"""Stable naming plans shared by history edits and exported copies."""
from dataclasses import replace
from pathlib import Path
import datetime as dt
import re
from .file_options import clean_component, custom_name
from .storage import audio_filename, safe_name
from .i18n import tr

NAMING_MODES = (('完整日期 + 歌名', 'date_title'), ('完整日期 + 体验名称 + 歌名', 'date_game_title'),
                ('体验名 + 编号 + 歌名', 'game_number_title'), ('编号 + 歌名', 'number_title'),
                ('编号 + 体验名 + 歌名', 'number_game_title'))


def prepared_record(record, mode, sequence, created_at=''):
    if mode not in {value for _, value in NAMING_MODES}:
        raise ValueError(tr('无效的音频命名方式。'))
    stamp = record.name_stamp
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_\d{7}', stamp or ''):
        match = re.match(r'\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:_\d{7})?', record.filename)
        stamp = match.group() if match else ''
        if not stamp:
            try:
                when = dt.datetime.fromisoformat(record.backed_at or created_at)
                # Integer arithmetic retains microseconds without float roundoff.
                seconds = int(when.replace(microsecond=0).timestamp())
                stamp = audio_filename('', '', seconds * 10**9 + when.microsecond * 1000)
            except (ValueError, TypeError, OverflowError, OSError):
                raise ValueError(tr('缺少首次备份时间，无法生成日期文件名。'))
        elif len(stamp) == 19:
            stamp += '_0000000'
    title = record.original_title
    # 2.7.0 could persist an RBX cache basename after a legacy rename. Limit
    # repair to a matching cache ID with an empty TITLE; keep ordinary saved names.
    if (title and not record.title and 'filename' in record.customized and record.original_name
            and re.fullmatch(r'RBX[0-9a-fA-F]{32}', title) and title == Path(record.original_name).stem):
        title = ''
    if not record.name_stamp and not record.sequence:
        # A source/cache filename is never a song title. Legacy records can use
        # an actual saved TITLE, unless it was replaced by experience metadata.
        title = title or (record.title if 'title' not in record.customized else '')
    return replace(record, sequence=sequence, original_title=title, name_stamp=stamp,
                   options=dict(record.options, mode=mode), customized=list(record.customized),
                   comment_state=dict(record.comment_state))


def requested_name(record, info):
    if record.options['mode'] == 'date_title':
        title = clean_component(record.original_title, 65)
        return record.name_stamp + (f' - {title}' if title else '') + Path(record.filename).suffix
    return custom_name(record, info)


def naming_plan(store, records, mode, info, occupied=(), preserve_manual=True):
    """Reserve unrelated/current names so no move overwrites another audio file.

    Existing positive sequence numbers stay unchanged. Legacy missing/duplicate
    numbers receive fresh values in index order, including unselected records.
    """
    selected = {record.id for record in records}
    if len(selected) != len(records):
        raise ValueError(tr('导出记录含无效或重复文件名。'))
    used_numbers, sequences = set(), {}
    next_number = max(store.next_sequence, max((r.sequence for r in store.records), default=0) + 1)
    for record in store.records:
        number = record.sequence
        if not isinstance(number, int) or number < 1 or number in used_numbers:
            number = next_number; next_number += 1
        used_numbers.add(number); sequences[record.id] = number
    names = {str(name).casefold() for name in occupied}
    result, allocated = {}, {r.filename.casefold() for r in records if preserve_manual and r.manual_name}
    for record in records:
        if not safe_name(record.filename):
            raise ValueError(tr('导出记录含无效或重复文件名。'))
        if preserve_manual and record.manual_name:
            result[record.id] = replace(record, options=dict(record.options), customized=list(record.customized),
                                        comment_state=dict(record.comment_state))
            continue
        draft = prepared_record(record, mode, sequences.get(record.id, next_number), store.created_at)
        draft.manual_name, draft.manual_named_at = False, '' 
        name = requested_name(draft, info)
        own = record.filename.casefold()
        candidate, count = name, 2
        while candidate.casefold() in allocated or (candidate.casefold() in names and candidate.casefold() != own):
            candidate = f'{Path(name).stem} ({count}){Path(name).suffix}'; count += 1
        # Exact current spelling avoids Windows case-only rename ambiguity.
        if candidate.casefold() == own:
            candidate = record.filename
        if not safe_name(candidate):
            raise ValueError(tr('导出记录含无效或重复文件名。'))
        allocated.add(candidate.casefold())
        draft.filename = candidate
        if 'filename' not in draft.customized:
            draft.customized.append('filename')
        result[record.id] = draft
    return result
