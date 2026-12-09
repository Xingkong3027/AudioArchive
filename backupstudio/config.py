from pathlib import Path
from dataclasses import dataclass, asdict, field
import json
import os
from .storage import atomic_json

FILENAME_MODES = ('date_title', 'date_game_title', 'game_number_title', 'number_title', 'number_game_title')


def conversion_options(data):
    mode = data.get('conversion_mode')
    target = data.get('target_format')
    return dict(conversion_mode=mode if mode in ('keep', 'different', 'always') else 'keep',
                target_format=target if target in ('ogg', 'wav', 'mp3', 'flac') else 'flac',
                preserve_source_tags=data.get('preserve_source_tags') is not False)


def shared_transfer_options(value):
    value = value if isinstance(value, dict) else {}
    fields = value.get('fields', {})
    parts = value.get('comment_parts', ['description'])
    names = value.get('names')
    source = value.get('source')
    directory = value.get('directory', '')
    return dict(
        **conversion_options(value),
        names=names if names in ('display', 'original', 'hash') else 'display',
        source=source if source in ('appearance', 'first', 'last', 'hash') else 'appearance',
        directory=directory if isinstance(directory, str) else '',
        skip_dialog=value.get('skip_dialog') is True,
        metadata_enabled=value.get('metadata_enabled') is True,
        fields={k: v for k, v in fields.items()
                if k in ('album', 'title', 'artist', 'date', 'comment', 'cover')
                and (v in ('fill', 'replace') or (k == 'comment' and v == 'append'))}
               if isinstance(fields, dict) else {},
        comment_parts=[k for k in ('name', 'universe_id', 'place_id', 'server_id', 'description') if k in parts]
                      if isinstance(parts, list) else [],
    )


def archive_transfer_options(value, filename_mode, *, clipboard=False):
    value = value if isinstance(value, dict) else {}
    common = shared_transfer_options(value)
    mode = value.get('rename_mode')
    return dict(
        **conversion_options(common),
        directory='' if clipboard else common['directory'],
        skip_dialog=common['skip_dialog'],
        metadata_enabled=common['metadata_enabled'], fields=common['fields'],
        comment_parts=common['comment_parts'],
        rename=value.get('rename') is True,
        rename_mode=mode if mode in FILENAME_MODES else filename_mode,
        preserve_manual=value.get('preserve_manual') is not False,
        **{key: not clipboard and value.get(key) is not False for key in ('json', 'png', 'icon')},
    )


@dataclass
class Settings:
    source: str
    backup_root: str
    scan_ms: int = 3000
    auto_session: bool = True
    backup_auto_start: bool = True
    backup_layout: str = 'time'
    shared_appearance: str = 'hash'
    shared_playlist_color_priority: str = 'small'
    archive_playlist_color_priority: str = 'small'
    shared_copy_options: dict = field(default_factory=dict)
    shared_export_options: dict = field(default_factory=dict)
    advanced_copy: bool = False
    archive_copy_options: dict = field(default_factory=dict)
    archive_export_options: dict = field(default_factory=dict)
    restore_enabled: bool = True
    restore_count: int = 10
    api_info: bool = True
    api_cover: bool = True
    auto_update_info: bool = True
    auto_update_cover: bool = True
    proxy_mode: str = 'system'
    proxy_type: str = 'http'
    proxy_host: str = ''
    proxy_port: int = 8080
    proxy_user: str = ''
    proxy_password: str = ''
    update_folder: bool = False
    update_filenames: bool = False
    update_metadata: bool = False
    update_icon: bool = True
    play_mode: str = "stop"
    volume: int = 70
    width: int = 1100
    height: int = 760
    source_visible: bool = True
    list_waveforms: bool = True
    audio_cache_mb: int = 2048
    waveform_loading: str = 'visible'
    cover_loading: str = 'visible'
    experience_cover_fallback: bool = True
    memory_playback: bool = False
    memory_limit_mb: int = 512
    experience_enabled: bool = True
    experience_visible: bool = False
    experience_language: str = ""
    experience_auto_retry: bool = True
    experience_retry_seconds: int = 15
    experience_retry_limit: int = 3
    experience_retry_reset: str = 'manual'
    experience_cache_hours: int = 24
    ui_language: str = "auto"
    auto_scroll: bool = True
    register_smtc: bool = True
    history_days: int = 7
    history_experiences: int = 30
    history_storage_auto: bool = True
    residual_enabled: bool = True
    residual_auto: bool = False
    hide_sidecars: bool = False
    filename_mode: str = 'game_number_title'
    metadata_enabled: bool = False
    metadata_fields: dict = field(default_factory=dict)
    comment_parts: list = field(default_factory=lambda: ['description'])
    roblox_logs: str = str(Path(os.environ.get("LOCALAPPDATA", "")) / "Roblox" / "logs")

    @classmethod
    def defaults(cls, documents):
        return cls(str(Path(os.environ.get("TEMP", "")) / "Roblox" / "sounds"),
                   str(Path(documents) / "RobloxSoundsBackups"))

    @classmethod
    def load(cls, profile, documents):
        defaults = cls.defaults(documents)
        path = Path(profile) / "settings.json"
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    return defaults
                for key, value in data.items():
                    if hasattr(defaults, key) and type(value) is type(getattr(defaults, key)):
                        setattr(defaults, key, value)
            except (OSError, ValueError):
                pass
        if defaults.backup_layout not in ('time', 'experience', 'shared'):
            defaults.backup_layout = 'time'
        if defaults.shared_appearance not in ('hash', 'first', 'last'):
            defaults.shared_appearance = 'hash'
        if defaults.shared_playlist_color_priority not in ('small', 'large'):
            defaults.shared_playlist_color_priority = 'small'
        if defaults.archive_playlist_color_priority not in ('small', 'large'):
            defaults.archive_playlist_color_priority = 'small'
        defaults.shared_copy_options = shared_transfer_options(defaults.shared_copy_options)
        defaults.shared_export_options = shared_transfer_options(defaults.shared_export_options)
        if defaults.backup_layout in ('experience', 'shared') and not defaults.experience_enabled:
            defaults.backup_layout = 'time'
        defaults.restore_count = max(1, min(100, defaults.restore_count))
        defaults.proxy_port = max(1, min(65535, defaults.proxy_port))
        if defaults.proxy_mode not in ('system', 'none', 'manual'):
            defaults.proxy_mode = 'system'
        if defaults.proxy_type not in ('http', 'socks5'):
            defaults.proxy_type = 'http'
        from .secrets import unprotect
        defaults.proxy_password = unprotect(defaults.proxy_password)
        defaults.scan_ms = max(500, min(30000, defaults.scan_ms))
        defaults.volume = max(0, min(100, defaults.volume))
        defaults.audio_cache_mb = max(256, min(32768, defaults.audio_cache_mb))
        defaults.memory_limit_mb = max(64, min(4096, defaults.memory_limit_mb))
        for key in ('waveform_loading', 'cover_loading'):
            if getattr(defaults, key) not in ('visible', 'all'):
                setattr(defaults, key, 'visible')
        defaults.experience_retry_seconds = max(5, min(3600, defaults.experience_retry_seconds))
        defaults.experience_retry_limit = max(0, min(50, defaults.experience_retry_limit))
        if defaults.experience_retry_reset not in ('manual', 'visit', 'hour', 'day'):
            defaults.experience_retry_reset = 'manual'
        defaults.experience_cache_hours = max(1, min(720, defaults.experience_cache_hours))
        if defaults.history_days not in (0, 7, 15, 30):
            defaults.history_days = 7
        if defaults.history_experiences not in (0, 15, 30, 50, 100):
            defaults.history_experiences = 30
        if defaults.filename_mode not in FILENAME_MODES:
            defaults.filename_mode = 'game_number_title'
        defaults.archive_copy_options = archive_transfer_options(defaults.archive_copy_options, defaults.filename_mode, clipboard=True)
        defaults.archive_export_options = archive_transfer_options(defaults.archive_export_options, defaults.filename_mode)
        defaults.metadata_fields = {k: v for k, v in defaults.metadata_fields.items()
                                    if k in ('album', 'title', 'artist', 'date', 'comment', 'cover')
                                    and (v in ('fill', 'replace') or (k == 'comment' and v == 'append'))}
        defaults.comment_parts = [k for k in ('name', 'universe_id', 'place_id', 'server_id', 'description')
                                  if k in defaults.comment_parts]
        if defaults.ui_language not in ('auto', 'zh-CN', 'en'):
            defaults.ui_language = 'auto'
        from .experience import LANGUAGES
        if defaults.experience_language not in {value for _, value in LANGUAGES}:
            defaults.experience_language = ""
        if defaults.play_mode not in ("stop", "list", "one", "all", "group_loop", "group_list"):
            defaults.play_mode = "stop"
        return defaults

    def save(self, profile):
        from .secrets import protect
        data = asdict(self)
        data['proxy_password'] = protect(self.proxy_password)
        atomic_json(Path(profile) / "settings.json", data)
