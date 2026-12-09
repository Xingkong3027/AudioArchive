"""Naming, codec detection and opt-in tags. Source files are never modified here."""
import base64
import datetime as dt
import os
import re
from pathlib import Path
from .i18n import tr


def codec_name(audio):
    if audio is None:
        return tr('未知')
    kind = type(audio).__name__
    if kind == 'MP3':
        return 'MP3'
    if kind == 'OggVorbis':
        return 'Vorbis'
    if kind == 'OggOpus':
        return 'Opus'
    if kind in ('FLAC', 'OggFLAC'):
        return 'FLAC'
    if kind == 'OggSpeex':
        return 'Speex'
    if kind == 'MP4':
        return str(getattr(audio.info, 'codec_description', '') or getattr(audio.info, 'codec', '') or tr('未知'))
    if kind == 'WAVE':
        # A WAVE container need not contain PCM. Read its actual format code.
        try:
            import struct
            with open(audio.filename, 'rb') as stream:
                stream.seek(12)
                while header := stream.read(8):
                    if len(header) != 8:
                        break
                    chunk, size = struct.unpack('<4sI', header)
                    if chunk == b'fmt ':
                        data = stream.read(min(size, 64))
                        code, bits = struct.unpack_from('<H', data)[0], struct.unpack_from('<H', data, 14)[0]
                        if code == 65534 and len(data) >= 40:
                            code = struct.unpack_from('<H', data, 24)[0]
                        return {1: f'PCM {bits}-bit', 3: f'Float {bits}-bit', 6: 'A-law', 7: 'μ-law', 17: 'IMA ADPCM'}.get(code, f'WAVE ({code})')
                    stream.seek(size + size % 2, 1)
        except (OSError, ValueError, struct.error):
            pass
        return tr('未知')
    return {'AAC': 'AAC', 'AIFF': 'PCM', 'ASF': 'WMA'}.get(kind, tr('未知'))


def policy(settings):
    from .i18n import current_language
    return dict(mode=settings.filename_mode, fields=dict(settings.metadata_fields) if settings.metadata_enabled else {},
                hide=settings.hide_sidecars, comment_parts=list(settings.comment_parts), comment_language=current_language())


def clean_component(text, limit=70):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(text)).strip(' .')
    # Count UTF-16 units, including supplementary characters.
    while len(value.encode('utf-16-le')) // 2 > limit:
        value = value[:-1]
    return value.rstrip(' .')


def custom_name(record, info):
    mode = record.options.get('mode', 'date_title')
    if mode == 'date_title':
        return record.filename
    game = clean_component(info.get('_filename_name') or info.get('name') or ('Place-' + str(info['place_id']) if info.get('place_id') else tr('未识别体验')), 40)
    title = clean_component(record.original_title, 65)
    number = f'{record.sequence:06d}'
    parts = {'date_game_title': [record.name_stamp, game, title],
             'game_number_title': [game, number, title], 'number_title': [number, title],
             'number_game_title': [number, game, title]}[mode]
    return ' - '.join(part for part in parts if part) + Path(record.filename).suffix


def set_hidden(path, hidden):
    path = Path(path)
    if os.name != 'nt' or not path.exists() or path.is_symlink():
        return
    import ctypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
    kernel.GetFileAttributesW.restype = ctypes.c_uint32
    kernel.SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
    old = kernel.GetFileAttributesW(str(path))
    if old == 0xFFFFFFFF or not kernel.SetFileAttributesW(str(path), old | 2 if hidden else old & ~2):
        raise ctypes.WinError(ctypes.get_last_error())


def hide_auxiliary(folder, hidden):
    for name in ('index.json', '.index-backup.json', 'experience.json', 'experience.png', 'folder.ico', 'visits.json', '.audio-rules.json'):
        set_hidden(Path(folder) / name, hidden)


def apply_tags(path, record, info, cover, fields, *, delivery=False):
    """Return completed fields. Missing experience data remains pending, not erased."""
    from mutagen import File
    from mutagen.mp3 import MP3
    from mutagen.oggvorbis import OggVorbis
    from mutagen.oggopus import OggOpus
    from mutagen.id3 import TALB, TIT2, TPE1, TDRC, APIC, Encoding, ID3
    from mutagen.flac import FLAC, Picture
    from mutagen.wave import WAVE
    from .comments import comment_plan, apply_comment
    audio = File(str(path))
    supported = (MP3, OggVorbis, OggOpus, FLAC, WAVE) if delivery else (MP3, OggVorbis, OggOpus)
    if not isinstance(audio, supported):
        return list(fields), tr('此编码不支持标签写入，已保留音频原样。')
    original_version = (2, 3, 0) if audio.tags is None else getattr(audio.tags, 'version', (2, 3, 0))
    if audio.tags is None:
        audio.add_tags()
    uses_id3 = isinstance(audio.tags, ID3)
    values = dict(album=info.get('name'), title=info.get('name'), artist=info.get('name'),
                  date=record.backed_at[:19], cover=cover)
    mapping = {'album': ('TALB', TALB), 'title': ('TIT2', TIT2), 'artist': ('TPE1', TPE1),
               'date': ('TDRC', TDRC), 'cover': ('APIC', APIC)}
    completed, changed, comment_edited = [], False, False
    written = set()
    for field, mode in fields.items():
        if field == 'comment':
            plan = comment_plan(record, info)
            if plan is not None:
                done, edited = apply_comment(audio, record, mode, plan)
                if done:
                    completed.append(field)
                changed = changed or edited
                comment_edited = edited
            continue
        value = values.get(field)
        if not value:
            continue
        if uses_id3:
            key, cls = mapping[field]
            frames = audio.tags.getall(key)
            present = any(bool(getattr(frame, 'data', b'')) if field == 'cover' else
                          any(str(v).strip() for v in getattr(frame, 'text', [])) for frame in frames)
            if mode == 'replace' or not present:
                if field == 'cover':
                    # Replace front covers only; preserve booklet/back-cover pictures.
                    for frame in frames:
                        if frame.type == 3 or (len(frames) == 1 and frame.type == 0):
                            del audio.tags[frame.HashKey]
                    frame = APIC(encoding=Encoding.UTF16, mime='image/png', type=3, desc='Experience cover', data=value)
                    while frame.HashKey in audio.tags:
                        frame.desc += ' '
                    audio.tags.add(frame)
                else:
                    audio.tags.delall(key)
                    frame = cls(encoding=Encoding.UTF16, text=[str(value)])
                    audio.tags.add(frame)
                changed = True
                written.add(field)
        elif field == 'cover' and isinstance(audio, FLAC):
            pictures = audio.pictures
            if mode == 'replace' or not pictures:
                audio.clear_pictures()
                for picture in pictures:
                    if picture.type != 3 and not (len(pictures) == 1 and picture.type == 0):
                        audio.add_picture(picture)
                picture = Picture()
                picture.type, picture.mime, picture.data = 3, 'image/png', value
                picture.width = picture.height = 512
                audio.add_picture(picture)
                changed = True
                written.add(field)
        else:
            key = 'metadata_block_picture' if field == 'cover' else field
            present = any(str(v).strip() for v in audio.tags.get(key, []))
            if field == 'cover':
                present = present or bool(audio.tags.get('coverart'))
            if mode == 'replace' or not present:
                if field == 'cover':
                    pic = Picture()
                    pic.type, pic.mime, pic.data = 3, 'image/png', value
                    pic.width = pic.height = 512
                    kept = []
                    pictures = audio.tags.get(key, [])
                    from mutagen import MutagenError
                    for encoded in pictures:
                        try:
                            role = Picture(base64.b64decode(encoded)).type
                            if role != 3 and not (len(pictures) == 1 and role == 0):
                                kept.append(encoded)
                        except (MutagenError, ValueError, TypeError):
                            kept.append(encoded)
                    audio.tags[key] = kept + [base64.b64encode(pic.write()).decode('ascii')]
                    for legacy in ('coverart', 'coverartmime'):
                        if legacy in audio.tags:
                            del audio.tags[legacy]
                else:
                    audio.tags[key] = [str(value)]
                changed = True
                written.add(field)
        completed.append(field)
    if changed:
        # Preserve existing v2.4 tags; use v2.3 for new/older MP3 tags.
        if uses_id3:
            version = 4 if isinstance(audio, WAVE) or original_version >= (2, 4, 0) else 3
            audio.save(v2_version=version)
        else:
            audio.save()
        if comment_edited:
            from .comments import comment_hash, comment_values
            if comment_hash(comment_values(File(str(path)))) != record.comment_state['written_hash']:
                raise ValueError(tr('注释写入验证失败，原文件已保留。'))
        if delivery and written:
            from .audio_transcode import read_audio_tags
            verified = read_audio_tags(path)
            failed = [key for key in sorted(written & {'album', 'title', 'artist'})
                      if verified.fields.get(key) != [str(values[key])]]
            if 'cover' in written and [pic.data for pic in verified.pictures if pic.type == 3] != [cover]:
                failed.append('cover')
            if failed:
                return completed, tr('转换后的标签校验不一致：{0}', ', '.join(failed))
    return completed, ''
