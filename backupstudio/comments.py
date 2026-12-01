"""Whole-text comments, with per-record language and safe deferred completion."""
import hashlib
import json

PARTS = ('name', 'universe_id', 'place_id', 'server_id', 'description')
LABELS = {
    'zh-CN': ('体验名称', 'Universe ID', 'Place ID', '服务器 ID', '体验描述'),
    'en': ('Experience name', 'Universe ID', 'Place ID', 'Server ID', 'Experience description'),
}


def text_value(value):
    # Embedded NUL is an ID3 string separator, not a printable description character.
    return str(value or '').replace('\x00', '').replace('\r\n', '\n').replace('\r', '\n')


def compose_comment(options, info):
    ready = info.get('details_status') == 'ready'
    if 'comment_parts' not in options:
        # Keep pre-2.5.2 pending records' exact description-only policy.
        return text_value(info.get('description')), ready
    selected = [key for key in PARTS if key in options.get('comment_parts', [])]
    english = options.get('comment_language') == 'en'
    labels = dict(zip(PARTS, LABELS['en' if english else 'zh-CN']))
    separator = ': ' if english else '：'
    blocks, complete = [], True
    for key in selected:
        value = text_value(info.get(key))
        if not value.strip():
            if key != 'description' or not ready:
                complete = False
            continue
        if key == 'description':
            blocks.append(('\n' if blocks else '') + labels[key] + (':\n' if english else '：\n') + value)
            if not ready:
                complete = False
        else:
            blocks.append(labels[key] + separator + value)
    return '\n'.join(blocks), complete


def comment_hash(values):
    if all(isinstance(value, str) for value in values):
        # ID3 can reorder frames while saving; ownership describes the complete
        # multiset of texts, not the serializer's frame order.
        values = sorted(values)
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode('utf-8')).hexdigest()


def comment_plan(record, info):
    text, complete = compose_comment(record.options, info)
    signature = comment_hash([text, complete])
    if record.comment_state.get('input_hash') == signature or (not text and not complete):
        return None
    return text, complete, signature


def comment_values(audio):
    if audio is None or audio.tags is None:
        return []
    from mutagen.id3 import ID3
    if isinstance(audio.tags, ID3):
        return [str(text) for frame in audio.tags.getall('COMM') for text in frame.text]
    from mutagen.mp4 import MP4
    key = '\xa9cmt' if isinstance(audio, MP4) else 'comment'
    return [str(text) for text in audio.tags.get(key, [])]


def read_comments(path):
    from mutagen import File
    return comment_values(File(str(path)))


def apply_comment(audio, record, mode, plan):
    """Return (complete, changed); ownership survives retries/restarts in the index."""
    from mutagen.mp3 import MP3
    from mutagen.id3 import COMM, Encoding
    text, complete, signature = plan
    existing = comment_values(audio)
    owner = record.comment_state.get('written_hash')
    if owner and comment_hash(existing) != owner:
        # Never take over a comment changed since our partial write.
        return True, False
    if not owner and mode == 'fill' and any(value.strip() for value in existing):
        return True, False
    if mode == 'append':
        # Keep every existing frame/value. Replace only our own partial block on
        # deferred API completion; exports with a fresh state still deduplicate.
        if not text:
            record.comment_state['input_hash'] = signature
            return complete, False
        if not owner and any(value == text or value.endswith('\n\n' + text) for value in existing):
            record.comment_state['input_hash'] = signature
            return complete, False
        base = record.comment_state.get('append_base', existing)
        if isinstance(audio, MP3):
            frames = audio.tags.getall('COMM')
            frame = audio.tags.get(record.comment_state.get('append_frame', ''))
            if frame is None:
                frame = next((f for f in frames if not f.desc), frames[0] if frames else None)
            if frame is None:
                frame = COMM(encoding=Encoding.UTF16, lang='eng', desc='', text=[])
                audio.tags.add(frame)
            first = record.comment_state.get('append_first', list(map(str, frame.text)))
            # Put the addition in the existing ordinary comment, so players
            # that only display one COMM frame can also show the appended text.
            frame.encoding = Encoding.UTF16
            frame.text = ([first[0] + '\n\n' + text] + list(first[1:])) if first else [text]
            record.comment_state.update(append_frame=frame.HashKey, append_first=list(first))
        else:
            audio.tags['comment'] = ([base[0] + '\n\n' + text] + list(base[1:])) if base else [text]
        record.comment_state.update(input_hash=signature, append_base=list(base),
                                    written_hash=comment_hash(comment_values(audio)))
        return complete, True
    changed = bool(text) and existing != [text]
    if changed:
        if isinstance(audio, MP3):
            audio.tags.delall('COMM')
            audio.tags.add(COMM(encoding=Encoding.UTF16, lang='eng', desc='', text=[text]))
        else:
            audio.tags['comment'] = [text]
    record.comment_state['input_hash'] = signature
    if text:
        record.comment_state['written_hash'] = comment_hash([text])
    return complete, changed
