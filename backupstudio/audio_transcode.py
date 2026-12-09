"""Block-based export transcoding and metadata migration on private copies."""

import base64
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import time

from mutagen import File, MutagenError, id3
from mutagen.flac import FLAC, Picture
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from .i18n import tr


FORMATS = {
    'ogg': ('OGG', 'VORBIS', '.ogg'),
    'wav': ('WAV', 'PCM_24', '.wav'),
    'mp3': ('MP3', 'MPEG_LAYER_III', '.mp3'),
    'flac': ('FLAC', 'PCM_24', '.flac'),
}
CONVERSION_MODES = ('keep', 'different', 'always')
WAV_FORMATS = {'WAV', 'WAVEX', 'RF64'}
WAV_PCM = {'PCM_U8', 'PCM_16', 'PCM_24', 'PCM_32', 'FLOAT', 'DOUBLE'}

ID3_TEXT = dict(TIT2='title', TPE1='artist', TALB='album', TRCK='tracknumber', TPOS='discnumber',
                TDRC='date', TCON='genre', TBPM='bpm', TDRL='releasedate', TSOA='albumsort',
                TSOT='titlesort', GRP1='itunesgrouping', TIT1='grouping', TPUB='publisher',
                TCAT='category', TCOM='composer', TPE2='albumartist', TSO2='albumartistsort',
                TIT3='subtitle', TCOP='copyright', TEXT='lyricist', TSRC='isrc', TSST='discsubtitle',
                TSOP='artistsort', TLAN='language', TMOO='mood', TENC='encodedby', TSSE='source_encoder')
ID3_FRAMES = {name: code for code, name in ID3_TEXT.items()}
PORTABLE_TAGS = (FLAC, OggVorbis, OggOpus)


def cancelled_check(cancelled):
    if cancelled():
        raise InterruptedError(tr('操作已取消'))


def audio_suffix(path, options):
    """Use the requested output extension only in the conversion modes."""
    target = options.get('target_format')
    if options.get('conversion_mode') in ('different', 'always') and target in FORMATS:
        return FORMATS[target][2]
    return Path(path).suffix


def matching_format(info, target):
    if target == 'wav':
        return info.format in WAV_FORMATS and info.subtype in WAV_PCM
    fmt, codec, _ = FORMATS[target]
    return (info.format, info.subtype) == (fmt, codec) or (target == 'flac' and info.format == fmt)


def normalized_values(fields):
    return {key: list(dict.fromkeys(str(v).replace('T', ' ', 1) if key in ('date', 'releasedate') else str(v)
                                   for v in values)) for key, values in fields.items() if values}


def picture_identity(pic):
    return pic.type, hashlib.sha256(pic.data).digest()


@dataclass
class AudioTags:
    fields: dict = field(default_factory=dict)
    pictures: list = field(default_factory=list)
    id3_source: object = None
    unportable: list = field(default_factory=list)


def read_audio_tags(path, fallback=None):
    tags = AudioTags()
    try:
        audio = File(path)
    except MutagenError:
        audio = None
        tags.unportable.append(tr('原标签无法完整读取'))
    if audio is None:
        if not tags.unportable:
            tags.unportable.append(tr('原标签无法完整读取'))
    elif isinstance(audio.tags, id3.ID3):
        tags.id3_source = audio.tags
        for frame in audio.tags.values():
            code = frame.FrameID
            if code == 'APIC':
                pic = Picture()
                pic.type, pic.mime, pic.desc, pic.data = int(frame.type), frame.mime, frame.desc, frame.data
                tags.pictures.append(pic)
                continue
            if code in ID3_TEXT:
                key = ID3_TEXT[code]
            elif code == 'COMM':
                key = 'comment'
                if frame.desc or frame.lang != 'eng':
                    tags.unportable.append(frame.HashKey)
            elif code == 'TXXX':
                key = frame.desc.lower()
                if key.startswith('audioarchive:'):
                    key = key.removeprefix('audioarchive:')
                elif key in ID3_FRAMES or key in ('comment', 'encoder'):
                    key = 'custom_' + key
            else:
                tags.unportable.append(frame.HashKey)
                continue
            if key:
                tags.fields.setdefault(key, []).extend(str(v) for v in frame.text)
    elif isinstance(audio, PORTABLE_TAGS):
        if isinstance(audio, FLAC):
            tags.pictures.extend(audio.pictures)
        legacy_art = []
        for key, value in audio.tags or ():
            key = key.casefold()
            if key == 'metadata_block_picture':
                try:
                    tags.pictures.append(Picture(base64.b64decode(value, validate=True)))
                except (MutagenError, ValueError):
                    tags.unportable.append(key)
            elif key == 'coverart':
                legacy_art.append(value)
            elif key != 'coverartmime':
                tags.fields.setdefault('source_encoder' if key == 'encoder' else key, []).append(value)
        for index, value in enumerate(legacy_art):
            try:
                pic = Picture()
                mimes = audio.tags.get('coverartmime', [])
                pic.type, pic.data = 3, base64.b64decode(value, validate=True)
                pic.mime = mimes[index] if index < len(mimes) else (
                    'image/png' if pic.data.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg')
                tags.pictures.append(pic)
            except ValueError:
                tags.unportable.append('coverart')
    elif audio is not None and audio.tags:
        tags.unportable.append(type(audio).__name__)
    for key, value in (fallback or {}).items():
        name = 'source_encoder' if key == 'software' else key
        tags.fields.setdefault(name, [value])
    return tags


def migrate_audio_tags(path, tags):
    """Write one representation per field, then verify by reading the saved file."""
    output = File(path)
    if output is None:
        raise ValueError(tr('无法打开转换后的音频。'))
    if output.tags is None:
        output.add_tags()
    fields = {k: list(dict.fromkeys(v)) for k, v in tags.fields.items() if v}
    pictures = {}
    for original in tags.pictures:
        pic = deepcopy(original)
        if pic.type == 0 and len(tags.pictures) == 1:
            pic.type = 3
        pictures.setdefault(picture_identity(pic), pic)
    notices = []
    native_id3 = isinstance(output.tags, id3.ID3) and tags.id3_source is not None
    unmapped = [] if native_id3 else list(tags.unportable)
    output.tags.clear()
    if isinstance(output.tags, id3.ID3):
        if native_id3:
            for frame in tags.id3_source.values():
                if frame.FrameID != 'APIC':
                    frame = deepcopy(frame)
                    if hasattr(frame, 'text'):
                        frame.text = list({str(value): value for value in frame.text}.values())
                    output.tags.add(frame)
            for key, values in fields.items():
                if key in ID3_FRAMES and not output.tags.getall(ID3_FRAMES[key]):
                    output.tags.add(getattr(id3, ID3_FRAMES[key])(encoding=3, text=values))
                elif key == 'comment' and not output.tags.getall('COMM'):
                    output.tags.add(id3.COMM(encoding=3, lang='eng', desc='', text=values))
                elif key not in ID3_FRAMES and key != 'comment':
                    current = read_native_text(output.tags, key)
                    if not current:
                        output.tags.add(id3.TXXX(encoding=3, desc='AUDIOARCHIVE:' + key, text=values))
        else:
            for key, values in fields.items():
                if key == 'comment':
                    output.tags.add(id3.COMM(encoding=3, lang='eng', desc='', text=values))
                elif key in ID3_FRAMES:
                    output.tags.add(getattr(id3, ID3_FRAMES[key])(encoding=3, text=values))
                else:
                    output.tags.add(id3.TXXX(encoding=3, desc='AUDIOARCHIVE:' + key, text=values))
        for pic in pictures.values():
            frame = id3.APIC(encoding=3, mime=pic.mime, type=pic.type, desc=pic.desc, data=pic.data)
            while frame.HashKey in output.tags:
                frame.desc += ' ' if frame.desc else 'Artwork'
            output.tags.add(frame)
        output.save(v2_version=4)
    else:
        for key, values in fields.items():
            if key and all(32 <= ord(char) <= 125 and char != '=' for char in key):
                output.tags[key] = values
            else:
                unmapped.append(key)
        if isinstance(output, FLAC):
            output.clear_pictures()
            for pic in pictures.values():
                output.add_picture(pic)
        elif pictures:
            output.tags['metadata_block_picture'] = [base64.b64encode(pic.write()).decode('ascii')
                                                     for pic in pictures.values()]
        output.save()
    checked = read_audio_tags(path)
    expected = normalized_values({k: v for k, v in fields.items() if k not in unmapped})
    actual = normalized_values(checked.fields)
    missing = [key for key, value in expected.items() if actual.get(key) != value]
    if set(map(picture_identity, checked.pictures)) != set(pictures) or len(checked.pictures) != len(pictures):
        raise ValueError(tr('转换后的封面未通过校验。'))
    if missing:
        notices.append(tr('转换后的标签校验不一致：{0}', ', '.join(sorted(missing))))
    if unmapped:
        notices.append(tr('目标格式无法完整迁移这些标签：{0}', ', '.join(sorted(set(unmapped)))))
    return notices


def read_native_text(tags, key):
    for frame in tags.getall('TXXX'):
        name = frame.desc.casefold()
        if name.startswith('audioarchive:'):
            name = name.removeprefix('audioarchive:')
        elif name in ID3_FRAMES or name in ('comment', 'encoder'):
            name = 'custom_' + name
        if name == key:
            return frame.text
    return ()


def transcode_copy(source, target, options, cancelled, progress):
    """Convert a verified snapshot. Return None when its actual encoding already matches."""
    import soundfile as sf

    output_format = options['target_format']
    fmt, subtype, _ = FORMATS[output_format]
    cancelled_check(cancelled)
    with sf.SoundFile(source) as reader:
        if options.get('conversion_mode') == 'different' and matching_format(reader, output_format):
            return None
        rate, channels, frames = reader.samplerate, reader.channels, reader.frames
        if not frames:
            raise ValueError(tr('音频没有可解码的采样'))
        tags = read_audio_tags(source, reader.copy_metadata()) if options.get('preserve_source_tags', True) else None
        if not sf.check_format(fmt, subtype):
            raise ValueError(tr('此版本的编码器无法写入目标格式。'))
        last = 0
        with sf.SoundFile(target, 'w', samplerate=rate, channels=channels, format=fmt, subtype=subtype) as writer:
            for block in reader.blocks(blocksize=65536, dtype='float64', always_2d=True):
                cancelled_check(cancelled)
                writer.write(block)
                now = time.monotonic()
                if now - last >= .12:
                    progress(min(.93, .93 * reader.tell() / frames))
                    last = now
    cancelled_check(cancelled)
    progress(.95)
    warnings = migrate_audio_tags(target, tags) if tags is not None else []
    with sf.SoundFile(target) as check:
        tolerance = max(1, rate // 10) if output_format in ('ogg', 'mp3') else 0
        if (not matching_format(check, output_format) or check.channels != channels or check.samplerate != rate
                or abs(check.frames - frames) > tolerance or not len(check.read(1))):
            raise ValueError(tr('转换后的音频未通过格式、采样率或时长校验。'))
        duration = check.frames / rate
    return duration, rate, warnings

