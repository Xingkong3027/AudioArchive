from __future__ import annotations
from .i18n import tr

from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, replace
from pathlib import Path
import datetime as dt
import json
import logging
import os
import shutil
import time
import html
import hashlib
from threading import BoundedSemaphore

from PySide6.QtCore import Qt, QEvent, QSignalBlocker, QThread, Signal, QTimer, QStandardPaths, QItemSelectionModel, QItemSelection, QUrl, QSize, QPointF
from PySide6.QtGui import QAction, QKeySequence, QPixmap, QDesktopServices, QWheelEvent, QRegion
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QFrame, QLineEdit, QComboBox, QTableView, QAbstractItemView,
    QHeaderView, QSplitter, QTabWidget, QStackedWidget, QPlainTextEdit, QSlider,
    QMenu, QFileDialog, QMessageBox, QDialog, QFormLayout, QSpinBox, QCheckBox,
    QDialogButtonBox, QSizePolicy, QTextBrowser, QScrollArea, QAbstractSpinBox, QTabBar, QGridLayout)
from .config import Settings
from . import __version__
from .storage import SessionStore, copy_export, atomic_json
from .catalog import BackupEngine, browse_session, list_sessions, rebuild_index, verify_session, cover_bytes
from .audio import AudioPlayer, waveform
from .playback_ui import PlaybackSpeedBox
from .audio_details import AudioDetailsActions
from .platforms import copy_files, flush_clipboard, open_external, reveal_file
from .clipboard_cache import ClipboardExports
from .widgets import FileModel, FileFilter, FileTable, SourceTable, RowWaveDelegate, Waveform, duration_text, size_text, decode_cover
from .experience import ExperienceArchive, LANGUAGES, SIDECARS, read_experience, repair_folder_icon
from .experience_retry import requested_fields, retry_state
from .experience_network import ExperienceClient
from .cache import AudioCache
from .history import HistoryDialog, history_entries
from .history_loader import stream_history, stream_session
from .history_maintenance_ui import HistoryMaintenanceActions
from .i18n import configure_language
from .file_options import policy, hide_auxiliary
from .customization import CustomizationQueue
from .residual import ResidualMonitor, roblox_running
from .history_loader import basic_entry
from .metadata_ui import ArchiveTransferPreferences, TagOptions, bind_form_fields
from .transfer_ui import TransferActions
from .groups_ui import GroupActions, UNASSIGNED_PLAYLIST, audio_groups, playlist_colors
from .media_controls import MediaControls
from .naming import NAMING_MODES
from .library import LibraryManager
from .library_ui import LibraryActions
from .restore import checkpoint
from .deletion_ui import DeleteActions
from .performance_ui import PerformanceActions
from .memory_audio import MemoryAudioCache
from .manual_naming import ManualNamingActions
from .diagnostics import inspect_tasks
from .library_updates import automatic_updates
from .shared import SharedLibrary
from .shared_ui import SharedActions
from .shared_transfer_ui import SharedTransferPreferences


class Task(QThread):
    result = Signal(object)
    progress = Signal(object)
    error = Signal(str)

    def __init__(self, action, parent=None):
        super().__init__(parent)
        self.action = action
        self.started_at = self.heartbeat_at = time.monotonic()
        self.operation_label = getattr(action, '__qualname__', 'background')
        self.python_thread_id = None

    def cancelled(self):
        self.heartbeat_at = time.monotonic()
        return self.isInterruptionRequested()

    def run(self):
        import threading
        self.python_thread_id = threading.get_ident()
        try:
            self.result.emit(self.action(self.cancelled))
        except InterruptedError:
            self.error.emit(tr('操作已取消；已经完成的文件保留。'))
        except Exception as exc:
            logging.exception("Background operation failed")
            self.error.emit(str(exc))


class HistoryTask(Task):
    """Bound the GUI event backlog while allowing worker and painting to overlap."""
    def __init__(self, action, parent):
        super().__init__(action, parent)
        self.batches = BoundedSemaphore(6)

    def publish(self, value):
        while not self.batches.acquire(timeout=.05):
            if self.isInterruptionRequested():
                raise InterruptedError(tr('历史加载已停止'))
        if self.isInterruptionRequested():
            self.batches.release()
            raise InterruptedError(tr('历史加载已停止'))
        self.progress.emit(value)

    def delivered(self, callback, value):
        try:
            callback(value)
        finally:
            self.batches.release()


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('设置'))
        available = self.screen().availableGeometry()
        self.resize(min(1000, available.width() - 32), min(700, available.height() - 40))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.source = QLineEdit(settings.source)
        self.root = QLineEdit(settings.backup_root)
        for title, widget in ((tr('源缓存目录'), self.source), (tr('备份根目录'), self.root)):
            row = QHBoxLayout()
            row.addWidget(widget)
            button = QPushButton(tr('选择…'))
            button.clicked.connect(lambda _, field=widget: self.choose(field))
            row.addWidget(button)
            form.addRow(title, row)
        self.interval = QSpinBox()
        self.interval.setRange(500, 30000)
        self.interval.setSingleStep(500)
        self.interval.setValue(settings.scan_ms)
        self.interval.setSuffix(" ms")
        form.addRow(tr('扫描间隔'), self.interval)
        self.auto = QCheckBox(tr('缓存持续减少时自动开始新会话'))
        self.auto.setChecked(settings.auto_session)
        form.addRow(tr('会话划分'), self.auto)
        self.backup_layout = QComboBox()
        self.backup_layout.addItem(tr('按备份时间分类（默认）'), 'time')
        self.backup_layout.addItem(tr('按体验分类并去重'), 'experience')
        self.backup_layout.addItem(tr('共享音频库（跨体验去重）'), 'shared')
        self.backup_layout.setCurrentIndex(max(0, self.backup_layout.findData(settings.backup_layout)))
        form.addRow(tr('备份目录模式'), self.backup_layout)
        self.shared_appearance = QComboBox()
        for label, value in (('文件哈希 · 原封面', 'hash'), ('首次备份体验 · 名称与封面', 'first'),
                             ('最近发现体验 · 名称与封面', 'last')):
            self.shared_appearance.addItem(tr(label), value)
        self.shared_appearance.setCurrentIndex(max(0, self.shared_appearance.findData(settings.shared_appearance)))
        form.addRow(tr('所有音频显示方式'), self.shared_appearance)
        self.shared_playlist_priority = QComboBox()
        self.archive_playlist_priority = QComboBox()
        for title, value in (('编号越小越优先', 'small'), ('编号越大越优先', 'large')):
            self.shared_playlist_priority.addItem(tr(title), value)
            self.archive_playlist_priority.addItem(tr(title), value)
        self.shared_playlist_priority.setCurrentIndex(max(0, self.shared_playlist_priority.findData(settings.shared_playlist_color_priority)))
        self.archive_playlist_priority.setCurrentIndex(max(0, self.archive_playlist_priority.findData(settings.archive_playlist_color_priority)))
        form.addRow(tr('歌单颜色优先级'), self.shared_playlist_priority)
        form.addRow(tr('歌单颜色优先级'), self.archive_playlist_priority)
        self.layout_hint = QLabel(tr('切换只影响之后的备份；体验分类需要开启本地体验检测。'))
        self.layout_hint.setWordWrap(True); form.addRow(self.layout_hint)
        self.restore_enabled = QCheckBox(tr('为体验库创建回退版本'))
        self.restore_enabled.setChecked(settings.restore_enabled)
        form.addRow(self.restore_enabled)
        self.restore_count = QSpinBox(); self.restore_count.setRange(1, 100); self.restore_count.setValue(settings.restore_count)
        form.addRow(tr('保留还原点数量'), self.restore_count)
        bind_form_fields(form, self.restore_enabled.toggled, self.restore_enabled.isChecked, self.restore_count)
        restore_hint = QLabel(tr('建议保留 10 个。音频版本增量保存；修改前和收录新音频后建立还原点。'))
        restore_hint.setWordWrap(True); form.addRow(restore_hint)
        self.backup_auto_start = QCheckBox(tr('程序启动后自动开启备份'))
        self.backup_auto_start.setChecked(settings.backup_auto_start)
        form.addRow(self.backup_auto_start)
        startup_hint = QLabel(tr('仅影响下次启动；关闭后启动保持暂停，不自动扫描源缓存或日志。'))
        startup_hint.setWordWrap(True)
        form.addRow(startup_hint)
        self.ui_language = QComboBox()
        for label, value in ((tr('自动（跟随系统）'), 'auto'), (tr('简体中文'), 'zh-CN'), ('English', 'en')):
            self.ui_language.addItem(label, value)
        self.ui_language.setCurrentIndex(max(0, self.ui_language.findData(settings.ui_language)))
        form.addRow(tr('界面语言'), self.ui_language)
        language_hint = QLabel(tr('更改界面语言后重启生效；中文系统使用简体中文，其他系统使用英文。'))
        language_hint.setWordWrap(True)
        form.addRow(language_hint)
        self.auto_scroll = QCheckBox(tr('列表位于最下方时跟随新增音频'))
        self.auto_scroll.setChecked(settings.auto_scroll)
        form.addRow(tr('自动滚动'), self.auto_scroll)
        self.register_smtc = QCheckBox(tr('在系统媒体传输控件注册 (SMTC)'))
        self.register_smtc.setChecked(settings.register_smtc)
        form.addRow(tr('媒体按键'), self.register_smtc)
        self.history_days = QComboBox()
        for days in (7, 15, 30, 0):
            self.history_days.addItem(tr('最近 {0} 天', days) if days else tr('不限制（直接加载全部）'), days)
        self.history_days.setCurrentIndex(max(0, self.history_days.findData(settings.history_days)))
        form.addRow(tr('历史加载范围（按时间）'), self.history_days)
        self.history_experiences = QComboBox()
        for count in (15, 30, 50, 100, 0):
            label = tr('最近 {0} 个体验', count) if count else tr('不限制（直接加载全部）')
            self.history_experiences.addItem(label, count)
        self.history_experiences.setCurrentIndex(self.history_experiences.findData(settings.history_experiences))
        form.addRow(tr('历史加载范围（按体验）'), self.history_experiences)
        self.history_storage_auto = QCheckBox(tr('打开会话后自动统计占用'))
        self.history_storage_auto.setChecked(settings.history_storage_auto)
        form.addRow(self.history_storage_auto)
        pages = QTabWidget()
        pages.setUsesScrollButtons(True)
        pages.tabBar().setExpanding(False)
        def add_settings_page(page, label):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            page.setObjectName('settingsPage')
            area.setStyleSheet('QScrollArea, QWidget#settingsPage {background:#111b28;}')
            area.setWidget(page)
            return pages.addTab(area, tr(label))

        basic = QWidget()
        basic.setLayout(form)
        add_settings_page(basic, '备份')
        experience = QWidget()
        exp_form = QFormLayout(experience)
        self.experience_enabled = QCheckBox(tr('读取 Roblox 日志并检测体验'))
        self.experience_enabled.setChecked(settings.experience_enabled)
        exp_form.addRow(tr('体验识别'), self.experience_enabled)
        self.api_info = QCheckBox(tr('从 API 获取体验信息')); self.api_info.setChecked(settings.api_info)
        self.api_cover = QCheckBox(tr('从 API 获取封面')); self.api_cover.setChecked(settings.api_cover)
        exp_form.addRow(self.api_info); exp_form.addRow(self.api_cover)
        api_hint = QLabel(tr('本地检测与 API 获取独立。关闭获取保留已有资料；两个 API 开关都关闭时不联网。'))
        api_hint.setWordWrap(True); exp_form.addRow(api_hint)
        self.auto_update_info = QCheckBox(tr('自动更新体验信息'))
        self.auto_update_cover = QCheckBox(tr('自动更新封面'))
        for api, automatic, checked in ((self.api_info, self.auto_update_info, settings.auto_update_info),
                                        (self.api_cover, self.auto_update_cover, settings.auto_update_cover)):
            automatic.setChecked(checked)
            automatic.setEnabled(api.isChecked())
            api.toggled.connect(automatic.setEnabled)
            exp_form.addRow(automatic)
        refresh_hint = QLabel(tr('自动更新只用于已有资料。对应 API 开启时，缺少的体验信息与封面仍会自动获取。体验 ID 随进入记录更新。'))
        refresh_hint.setWordWrap(True)
        exp_form.addRow(refresh_hint)
        self.update_auto = QCheckBox(tr('随体验资料更新自动应用文件修改'))
        self.update_auto.setChecked(settings.update_folder or settings.update_filenames or settings.update_metadata)
        exp_form.addRow(self.update_auto)
        self.update_boxes = {}
        for key, label in (('update_folder', '文件夹名称'), ('update_filenames', '包含体验名称的音频文件名'),
                           ('update_metadata', '程序添加的音频元数据')):
            box = QCheckBox(tr(label)); box.setChecked(getattr(settings, key)); box.setEnabled(self.update_auto.isChecked())
            self.update_auto.toggled.connect(box.setEnabled); self.update_boxes[key] = box; exp_form.addRow(box)
        self.update_icon = QCheckBox(tr('文件夹图标随新封面更新')); self.update_icon.setChecked(settings.update_icon)
        exp_form.addRow(self.update_icon)
        update_hint = QLabel(tr('自动修改默认关闭。资料变化后可在历史体验库菜单中选择应用；已有元数据和歌名受保护。'))
        update_hint.setWordWrap(True); exp_form.addRow(update_hint)
        self.logs_path = QLineEdit(settings.roblox_logs)
        logs_row = QHBoxLayout()
        logs_row.addWidget(self.logs_path)
        choose_logs = QPushButton(tr('选择…'))
        choose_logs.clicked.connect(lambda: self.choose(self.logs_path))
        logs_row.addWidget(choose_logs)
        exp_form.addRow(tr('Player 日志目录'), logs_row)
        self.language = QComboBox()
        for label, value in LANGUAGES:
            self.language.addItem(tr(label), value)
        self.language.setCurrentIndex(max(0, self.language.findData(settings.experience_language)))
        exp_form.addRow(tr('请求语言'), self.language)
        self.auto_retry = QCheckBox(tr('获取失败后自动重试'))
        self.auto_retry.setChecked(settings.experience_auto_retry)
        exp_form.addRow(tr('自动重试'), self.auto_retry)
        self.retry_seconds = QSpinBox()
        self.retry_seconds.setRange(5, 3600)
        self.retry_seconds.setValue(settings.experience_retry_seconds)
        self.retry_seconds.setSuffix(tr(' 秒'))
        exp_form.addRow(tr('失败后等待'), self.retry_seconds)
        self.retry_limit = QSpinBox()
        self.retry_limit.setRange(0, 50)
        self.retry_limit.setValue(settings.experience_retry_limit)
        exp_form.addRow(tr('最多重试次数'), self.retry_limit)
        self.retry_reset = QComboBox()
        for label, value in (('不重置（直到手动）', 'manual'), ('每次进入会话', 'visit'),
                             ('每 1 小时', 'hour'), ('每 24 小时', 'day')):
            self.retry_reset.addItem(tr(label), value)
        self.retry_reset.setCurrentIndex(max(0, self.retry_reset.findData(settings.experience_retry_reset)))
        exp_form.addRow(tr('重试次数重置'), self.retry_reset)
        bind_form_fields(exp_form, self.auto_retry.toggled, self.auto_retry.isChecked,
                         self.retry_seconds, self.retry_limit, self.retry_reset)
        retry_hint = QLabel(tr('重试次数不含首次请求。按时间重置从最近一次失败算起，“重新获取”会立即重置。'))
        retry_hint.setWordWrap(True)
        exp_form.addRow(retry_hint)
        exp_hint = QLabel(tr('建议 15 秒；服务器限流时会等得更久。语言是请求偏好，实际内容由 Roblox 决定。\n更改语言用于之后的请求；已有会话可用“重新获取”更新。'))
        exp_hint.setWordWrap(True)
        exp_hint.setObjectName("muted")
        exp_form.addRow(exp_hint)
        add_settings_page(experience, '体验')
        network = QWidget(); network_form = QFormLayout(network)
        self.proxy_mode = QComboBox()
        for label, value in (('使用系统代理（默认）', 'system'), ('不使用代理', 'none'), ('手动代理', 'manual')):
            self.proxy_mode.addItem(tr(label), value)
        self.proxy_mode.setCurrentIndex(max(0, self.proxy_mode.findData(settings.proxy_mode)))
        network_form.addRow(tr('API 网络代理'), self.proxy_mode)
        self.proxy_fields = QWidget(); proxy_form = QFormLayout(self.proxy_fields)
        self.proxy_type = QComboBox(); self.proxy_type.addItem('HTTP', 'http'); self.proxy_type.addItem('SOCKS5', 'socks5')
        self.proxy_type.setCurrentIndex(max(0, self.proxy_type.findData(settings.proxy_type)))
        proxy_form.addRow(tr('代理类型'), self.proxy_type)
        self.proxy_host = QLineEdit(settings.proxy_host); proxy_form.addRow(tr('代理地址'), self.proxy_host)
        self.proxy_port = QSpinBox(); self.proxy_port.setRange(1, 65535); self.proxy_port.setValue(settings.proxy_port)
        proxy_form.addRow(tr('端口'), self.proxy_port)
        self.proxy_user = QLineEdit(settings.proxy_user); proxy_form.addRow(tr('用户名（可选）'), self.proxy_user)
        self.proxy_password = QLineEdit(settings.proxy_password); self.proxy_password.setEchoMode(QLineEdit.EchoMode.Password)
        proxy_form.addRow(tr('密码（可选）'), self.proxy_password)
        network_form.addRow(self.proxy_fields)
        self.proxy_mode.currentIndexChanged.connect(lambda: self.proxy_fields.setVisible(self.proxy_mode.currentData() == 'manual'))
        self.proxy_fields.setVisible(settings.proxy_mode == 'manual')
        network_hint = QLabel(tr('仅影响本程序的体验 API 和图片请求，不改变 Roblox 的连接。\n不使用代理表示不用应用层代理，系统 VPN 路由仍可能生效。'))
        network_hint.setWordWrap(True); network_form.addRow(network_hint)
        self.proxy_test = QPushButton(tr('测试连接')); network_form.addRow(self.proxy_test)
        self.proxy_status = QLabel(); self.proxy_status.setWordWrap(True); network_form.addRow(self.proxy_status)
        self.proxy_test.clicked.connect(self.test_proxy)
        add_settings_page(network, '网络')
        cache_page = QWidget()
        cache_form = QFormLayout(cache_page)
        self.cache_mb = QSpinBox()
        self.cache_mb.setRange(256, 32768)
        self.cache_mb.setSingleStep(256)
        self.cache_mb.setSuffix(" MB")
        self.cache_mb.setValue(settings.audio_cache_mb)
        cache_form.addRow(tr('音频缓存上限'), self.cache_mb)
        self.experience_hours = QSpinBox()
        self.experience_hours.setRange(1, 720)
        self.experience_hours.setSuffix(tr(' 小时'))
        self.experience_hours.setValue(settings.experience_cache_hours)
        cache_form.addRow(tr('体验缓存有效期'), self.experience_hours)
        experience_cache_hint = QLabel(tr('默认 24 小时；重启后仍可复用体验详情和封面。重新获取会绕过缓存。\n体验资料按 Universe ID 和请求语言保存，不共享服务器或会话身份。'))
        experience_cache_hint.setWordWrap(True)
        cache_form.addRow(experience_cache_hint)
        cache_hint = QLabel(tr('实时备份先生成完整缓存，再提交正式文件。试听与波形读取缓存副本。\n历史音频按需载入；自动清理较旧的缓存，播放中和待恢复备份的文件始终保留。\n缓存位置位于程序设置目录的 audio-cache；清理缓存不会删除正式备份。'))
        cache_hint.setWordWrap(True)
        cache_form.addRow(cache_hint)
        add_settings_page(cache_page, '缓存')
        performance = QWidget(); performance_form = QFormLayout(performance)
        for key, label in (('waveform_loading', '列表波形加载'), ('cover_loading', '音频封面加载')):
            choice = QComboBox(); choice.addItem(tr('按可见区域加载'), 'visible'); choice.addItem(tr('完全加载当前会话'), 'all')
            choice.setCurrentIndex(max(0, choice.findData(getattr(settings, key))))
            setattr(self, key, choice); performance_form.addRow(tr(label), choice)
        self.experience_cover_fallback = QCheckBox(tr('音频没有封面时显示体验封面'))
        self.experience_cover_fallback.setChecked(settings.experience_cover_fallback)
        performance_form.addRow(self.experience_cover_fallback)
        self.memory_playback = QCheckBox(tr('将当前会话载入内存以快速试听'))
        self.memory_playback.setChecked(settings.memory_playback); performance_form.addRow(self.memory_playback)
        self.memory_limit_mb = QSpinBox(); self.memory_limit_mb.setRange(64, 4096); self.memory_limit_mb.setSuffix(' MB')
        self.memory_limit_mb.setValue(settings.memory_limit_mb)
        performance_form.addRow(tr('试听内存上限'), self.memory_limit_mb)
        bind_form_fields(performance_form, self.memory_playback.toggled, self.memory_playback.isChecked,
                         self.memory_limit_mb)
        hint = QLabel(tr('默认按可见区域加载，内存试听关闭。完全加载仍分批进行，优先显示区域。\n内存模式在后台解码当前查看会话，已缓存的音频可快速播放和跳转；切换会话释放旧缓存。\n超过上限或不支持的音频使用磁盘缓存试听；上限不包含界面、解码临时空间和正在播放的音频。'))
        hint.setWordWrap(True); performance_form.addRow(hint); add_settings_page(performance, '性能')
        files = QWidget()
        files_form = QFormLayout(files)
        self.filename_mode = QComboBox()
        for label, value in NAMING_MODES:
            self.filename_mode.addItem(tr(label), value)
        self.filename_mode.setCurrentIndex(max(0, self.filename_mode.findData(settings.filename_mode)))
        files_form.addRow(tr('新音频命名'), self.filename_mode)
        self.hide_sidecars = QCheckBox(tr('隐藏会话 JSON、体验 PNG 和 ICO'))
        self.hide_sidecars.setChecked(settings.hide_sidecars)
        files_form.addRow(tr('辅助文件'), self.hide_sidecars)
        files_hint = QLabel(tr('只影响之后的备份。编号在各会话内递增，至少六位；超过六位自动扩展。\n体验信息未就绪时先保存文件，获取成功后补全名称。\n工具菜单可将隐藏设置应用到已有会话。'))
        files_hint.setWordWrap(True)
        files_form.addRow(files_hint)
        files_tab = add_settings_page(files, '文件')
        cleanup = QWidget()
        cleanup_form = QFormLayout(cleanup)
        self.residual_enabled = QCheckBox(tr('检测音频缓存残留'))
        self.residual_enabled.setChecked(settings.residual_enabled)
        cleanup_form.addRow(self.residual_enabled)
        self.residual_auto = QCheckBox(tr('自动隔离疑似残留（不弹窗）'))
        self.residual_auto.setChecked(settings.residual_auto)
        self.residual_auto.setEnabled(settings.residual_enabled)
        self.residual_enabled.toggled.connect(self.residual_auto.setEnabled)
        cleanup_form.addRow(self.residual_auto)
        cleanup_hint = QLabel(tr('同一源文件在至少三次真实服务器切换后仍未变化、已观察至少十分钟且已有完整备份，才列为疑似残留。\n清理前再次核对源文件和备份；移入备份目录的 .quarantine，便于找回。\n自动处理仅用于默认 Roblox sounds 目录，暂停期间不执行。'))
        cleanup_hint.setWordWrap(True)
        cleanup_form.addRow(cleanup_hint)
        cleanup_tab = add_settings_page(cleanup, '残留')
        tags = QWidget()
        tags_form = QFormLayout(tags)
        tag_choices = TagOptions(settings)
        tags_form.addRow(tag_choices)
        self.metadata_enabled = tag_choices.enabled
        self.tag_fields = tag_choices.fields
        self.comment_boxes = tag_choices.comment_boxes
        tags_hint = QLabel(tr('启用后，程序会在备份完成后自动写入所选元数据。需要体验资料的字段会在资料可用后补写。\n支持 MP3、Ogg Vorbis / Opus，仅修改新备份副本。'))
        tags_hint.setWordWrap(True)
        tags_form.addRow(tags_hint)
        comment_hint = QLabel(tr('注释字段标签使用备份时的界面语言，名称和描述保留 API 返回的语言。\n仅补充空缺会保留已有注释；覆盖会替换整条注释。所有子项未选中时不清空注释。\n已确定的 ID 可先写入，名称与描述获取成功后补全。右键音频可查看完整注释。'))
        comment_hint.setWordWrap(True)
        tags_form.addRow(comment_hint)
        tags_tab = add_settings_page(tags, '元数据')
        self._transfer_factories = {}
        self._loaded_transfer = {}
        archive_transfer = QTabWidget()
        transfer_page = QTabWidget()
        self.advanced_copy = QCheckBox(tr('启用高级复制'))
        self.advanced_copy.setChecked(settings.advanced_copy)
        def archive_copy():
            panel = ArchiveTransferPreferences(settings, clipboard=True)
            panel.setEnabled(self.advanced_copy.isChecked())
            self.advanced_copy.toggled.connect(panel.setEnabled)
            return panel
        for tabs, prefix, copy_factory, export_factory in (
            (archive_transfer, 'archive', archive_copy, lambda: ArchiveTransferPreferences(settings, clipboard=False)),
            (transfer_page, 'shared', lambda: SharedTransferPreferences(settings, True),
             lambda: SharedTransferPreferences(settings, False)),
        ):
            for kind, label, factory in (('copy', '复制', copy_factory), ('export', '导出', export_factory)):
                holder = QWidget()
                body = QVBoxLayout(holder)
                body.setAlignment(Qt.AlignmentFlag.AlignTop)
                key = f'{prefix}_{kind}_options'
                if key == 'archive_copy_options':
                    body.addWidget(self.advanced_copy)
                self._transfer_factories[key] = body, factory
                tabs.addTab(holder, tr(label))
            tabs.currentChanged.connect(lambda index, prefix=prefix: self.transfer_preferences(
                f"{prefix}_{'export' if index == 1 else 'copy'}_options") if index >= 0 else None)
        archive_transfer_tab = add_settings_page(archive_transfer, '复制与导出')
        shared_transfer_tab = add_settings_page(transfer_page, '共享库复制与导出')
        restricted_tabs = (files_tab, cleanup_tab, tags_tab)
        def layout_changed():
            shared = self.backup_layout.currentData() == 'shared'
            form.setRowVisible(self.shared_appearance, shared)
            form.setRowVisible(self.shared_playlist_priority, shared)
            form.setRowVisible(self.archive_playlist_priority, not shared)
            pages.setTabVisible(shared_transfer_tab, shared)
            pages.setTabVisible(archive_transfer_tab, not shared)
            for widget in (self.restore_enabled, self.restore_count, restore_hint):
                form.setRowVisible(widget, not shared)
            for index in restricted_tabs:
                pages.setTabVisible(index, not shared)
            for widget in (self.update_auto, *self.update_boxes.values(), self.update_icon, update_hint):
                exp_form.setRowVisible(widget, not shared)
            self.layout_hint.setText(tr('共享库按内容去重。原件保留原标签，导出与复制时可为副本设置名称和元数据。')
                                     if shared else tr('切换只影响之后的备份；体验分类需要开启本地体验检测。'))
        self.backup_layout.currentIndexChanged.connect(layout_changed)
        layout_changed()
        def open_transfer_page(index):
            if index in (archive_transfer_tab, shared_transfer_tab):
                prefix, tabs = ('archive', archive_transfer) if index == archive_transfer_tab else ('shared', transfer_page)
                kind = 'export' if tabs.currentIndex() == 1 else 'copy'
                self.transfer_preferences(f'{prefix}_{kind}_options')
        pages.currentChanged.connect(open_transfer_page)
        pages.setCurrentIndex(0)
        layout.addWidget(pages)
        hint = QLabel(tr('文件会先等待写入稳定。浏览历史会话时，实时备份继续进行。\n每个会话在音频旁保存 index.json；暂停时停止自动检测与处理。'))
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr('保存'))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('取消'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for control_type in (QComboBox, QAbstractSpinBox, QSlider, QTabBar):
            for control in self.findChildren(control_type):
                control.installEventFilter(self)

    def transfer_preferences(self, key):
        if key not in self._loaded_transfer:
            layout, factory = self._transfer_factories[key]
            panel = self._loaded_transfer[key] = factory()
            layout.addWidget(panel, 1)
            for control_type in (QComboBox, QAbstractSpinBox, QSlider, QTabBar):
                for control in panel.findChildren(control_type):
                    control.installEventFilter(self)
        return self._loaded_transfer[key]

    @property
    def archive_copy_preferences(self):
        return self.transfer_preferences('archive_copy_options')

    @property
    def archive_export_preferences(self):
        return self.transfer_preferences('archive_export_options')

    @property
    def shared_copy_preferences(self):
        return self.transfer_preferences('shared_copy_options')

    @property
    def shared_export_preferences(self):
        return self.transfer_preferences('shared_export_options')

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel and isinstance(watched, (QComboBox, QAbstractSpinBox, QSlider, QTabBar)):
            area = watched.parentWidget()
            while area and not isinstance(area, QScrollArea):
                area = area.parentWidget()
            if area:
                viewport = area.viewport()
                position = viewport.mapFromGlobal(event.globalPosition().toPoint())
                forwarded = QWheelEvent(QPointF(position), event.globalPosition(), event.pixelDelta(), event.angleDelta(),
                                        event.buttons(), event.modifiers(), event.phase(), event.inverted(),
                                        event.source(), event.pointingDevice())
                QApplication.sendEvent(viewport, forwarded)
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def accept(self):
        if self.backup_layout.currentData() in ('experience', 'shared') and not self.experience_enabled.isChecked():
            QMessageBox.information(self, tr('需要开启体验检测'), tr('按体验分类需要开启体验栏中的“读取 Roblox 日志并检测体验”。'))
            return
        if self.proxy_mode.currentData() == 'manual' and not self.proxy_host.text().strip():
            self.proxy_status.setText(tr('请填写代理地址。')); return
        super().accept()

    def proxy_settings(self):
        return replace(Settings('', ''), proxy_mode=self.proxy_mode.currentData(), proxy_type=self.proxy_type.currentData(),
                       proxy_host=self.proxy_host.text().strip(), proxy_port=self.proxy_port.value(),
                       proxy_user=self.proxy_user.text(), proxy_password=self.proxy_password.text())

    def test_proxy(self):
        if self.proxy_mode.currentData() == 'manual' and not self.proxy_host.text().strip():
            self.proxy_status.setText(tr('请填写代理地址。')); return
        client = ExperienceClient(self)
        client.configure_proxy(self.proxy_settings()); self.proxy_test.setEnabled(False)
        self.proxy_status.setText(tr('正在测试连接…'))
        self.finished.connect(lambda _: client.cancel())
        def complete(result):
            self.proxy_test.setEnabled(True)
            self.proxy_status.setText(tr('连接成功。') if not result.get('error') else tr('连接失败：{0}', result['error']))
            client.deleteLater()
        client.completed.connect(complete)
        client.offer([dict(token='proxy-test', place_id='1818', universe_id='', language='', api_info=True, api_cover=False)])

    def choose(self, field):
        path = QFileDialog.getExistingDirectory(self, tr('选择目录'), field.text())
        if path:
            field.setText(path)


class MainWindow(AudioDetailsActions, SharedActions, GroupActions, ManualNamingActions, DeleteActions, PerformanceActions, LibraryActions, TransferActions, HistoryMaintenanceActions, QMainWindow):
    def __init__(self, profile: Path, settings=None, autostart=True):
        super().__init__()
        self.profile = Path(profile)
        self.profile.mkdir(parents=True, exist_ok=True)
        self.documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        self.settings = settings or Settings.load(profile, self.documents)
        configure_language(self.settings.ui_language)
        self.engine = BackupEngine(self.settings.source, self.settings.backup_root, self.settings.auto_session)
        self.audio_cache = AudioCache(self.profile / "audio-cache", self.settings.audio_cache_mb)
        self.memory_cache = MemoryAudioCache(self.settings.memory_limit_mb)
        self.memory_task = None
        self.memory_scope_sid = None
        self.memory_timer = QTimer(self); self.memory_timer.setSingleShot(True)
        self.memory_timer.timeout.connect(self.load_memory_audio)
        self.engine.audio_cache = self.audio_cache
        self.history_dialog = None
        self.init_history_usage()
        self.shared_history = None
        self.shared_history_dialog = None
        self.shared_history_request = 0
        self.shared_playlist_scope = None
        self.comment_dialogs = []
        self.export_task = None
        self.export_progress = None
        self.metadata_job = None
        self.export_pending = False
        self.history_task = self.browse_task = None
        self.history_next = self.browse_next = None
        self.history_epoch = 0
        self.path_aliases = {}
        self.engine.experience = ExperienceArchive(replace(self.settings))
        self.configure_engine(self.engine, self.settings)
        self.residual_candidates = []
        self.auto_cleanup_due = 0
        self.experience_client = ExperienceClient(self, self.profile / 'experience-cache', self.settings.experience_cache_hours)
        self.experience_client.configure_proxy(self.settings)
        self.experience_client.completed.connect(self.experience_result)
        self.scan_renaming = False
        self.files_mutating = False
        self.io_task = None
        self.scanning = False
        self.io_queue = deque()
        self.wave_task = None
        self.wave_pending = None
        self.wave_ready = False
        self.play_prepare_task = None
        self.play_prepare_next = None
        self.play_request_id = 0
        self.preview_waiting = False
        self.cover_task = None
        self.cover_timer = QTimer(self)
        self.cover_timer.setSingleShot(True)
        self.cover_timer.setInterval(35)
        self.cover_timer.timeout.connect(self.load_visible_covers)
        self.list_wave_task = None
        self.list_wave_keys = set()
        self.preview_retry = {}
        self.list_wave_timer = QTimer(self)
        self.list_wave_timer.setSingleShot(True)
        self.list_wave_timer.setInterval(40)
        self.list_wave_timer.timeout.connect(self.load_list_waveform)
        self.wave_updates = {}
        self.wave_update_timer = QTimer(self)
        self.wave_update_timer.setSingleShot(True)
        self.wave_update_timer.timeout.connect(self.publish_list_waveforms)
        self.source_links = {}
        self.displayed_index_stamp = None
        self.close_pending = False
        self.view_store = None
        self.live_folder = None
        self.history_folder = None
        self.browse_token = 0
        self.sessions = []
        self.last_session_refresh = 0
        self.compact = None
        self.current_path = None
        self.current_cache_path = None
        self.current_audio_key = None
        self.current_art_key = None
        self.cover_generation = 0
        self.archive_cover_stamp = None
        self.copied_paths = ()
        self.clipboard_exports = ClipboardExports(self.profile)
        QApplication.clipboard().dataChanged.connect(self.update_clipboard_references)
        self.clipboard_prune_timer = QTimer(self)
        self.clipboard_prune_timer.setInterval(60_000)
        self.clipboard_prune_timer.timeout.connect(self.prune_clipboard_exports)
        self.clipboard_prune_timer.start()
        QTimer.singleShot(0, self.prune_clipboard_exports)
        self.wave_token = 0
        self.last_clicked = (None, 0)
        self.last_error = ""
        self.player = AudioPlayer(self)
        self.media_controls = MediaControls(self)
        self.player.set_volume(self.settings.volume / 100)
        self.player.changed.connect(self.player_changed)
        self.player.failed.connect(self.notify_error)
        self.player.ended.connect(self.play_finished)
        self.setWindowTitle(tr('Audio Archive {0} · Roblox 音频备份', __version__))
        self.resize(max(820, min(1800, self.settings.width)), max(600, min(1200, self.settings.height)))
        self.setMinimumSize(820, 600)
        self.build_ui()
        self.build_menus()
        self.diagnostic_timer = QTimer(self)
        self.diagnostic_timer.setInterval(15000)
        self.diagnostic_timer.timeout.connect(lambda: inspect_tasks(self))
        self.diagnostic_timer.start()
        self.timer = QTimer(self)
        self.timer.setInterval(self.settings.scan_ms)
        self.timer.timeout.connect(self.start_scan)
        if autostart and self.settings.backup_auto_start:
            self.timer.start()
            QTimer.singleShot(100, self.start_scan)
        self.experience_timer = QTimer(self)
        self.experience_timer.setInterval(500)
        self.experience_timer.timeout.connect(lambda: self.start_scan(log_only=True) if self.settings.experience_enabled else None)
        if autostart and self.settings.backup_auto_start:
            self.experience_timer.start()
        if not self.settings.backup_auto_start:
            self.engine.pause()
            self.status_label.setText(tr('备份已暂停'))
        QTimer.singleShot(0, self.adapt_layout)
        self.log(tr('Audio Archive {0} 已就绪。单击音频内置播放；右键或播放器按钮可使用系统播放器打开。', __version__))
        self.update_actions()

    def configure_engine(self, engine, settings):
        digest = hashlib.sha256((str(engine.source.resolve()) + str(engine.root.resolve())).encode()).hexdigest()[:20]
        engine.layout = settings.backup_layout
        engine.library = LibraryManager(engine.root, settings) if settings.backup_layout == 'experience' else None
        if engine.library:
            engine.library.cache_folder = self.profile / 'experience-cache'
        engine.shared = SharedLibrary(engine.root, settings.shared_appearance) if settings.backup_layout == 'shared' else None
        engine.options = policy(settings)
        engine.customizations = CustomizationQueue(self.profile / ('file-jobs-' + digest + '.json'), engine.root)
        engine.residual = ResidualMonitor(self.profile / ('residual-' + digest + '.json'), engine.source, engine.root, settings.residual_enabled and not engine.shared)

    def panel(self, heading):
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(9)
        title = QLabel(heading)
        title.setObjectName("section")
        layout.addWidget(title)
        return panel, layout

    def build_ui(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        self.outer_layout = outer
        outer.setContentsMargins(20, 14, 20, 8)
        outer.setSpacing(12)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        eyebrow = QLabel("LOCAL AUDIO / ROBLOX CACHE")
        self.eyebrow = eyebrow
        eyebrow.setObjectName("eyebrow")
        titles.addWidget(eyebrow)
        title = QLabel("Audio Archive")
        title.setObjectName("brand")
        titles.addWidget(title)
        subtitle = QLabel(tr('留住声音，随时回听。'))
        self.subtitle = subtitle
        subtitle.setObjectName("muted")
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch()
        self.monitor_button = QPushButton(tr('备份已开启') if self.settings.backup_auto_start else tr('备份已暂停'))
        self.monitor_button.setObjectName("monitor")
        self.monitor_button.setCheckable(True)
        self.monitor_button.setChecked(self.settings.backup_auto_start)
        self.monitor_button.toggled.connect(self.toggle_monitor)
        header.addWidget(self.monitor_button)
        self.new_button = QPushButton(tr('新建会话'))
        self.new_button.clicked.connect(self.new_session)
        header.addWidget(self.new_button)
        self.experience_button = QPushButton(tr('展开体验'))
        self.experience_button.setCheckable(True)
        self.experience_button.setChecked(self.settings.experience_visible)
        self.experience_button.toggled.connect(self.toggle_experience)
        header.addWidget(self.experience_button)
        config_button = QPushButton(tr('设置'))
        config_button.clicked.connect(self.open_settings)
        header.addWidget(config_button)
        outer.addLayout(header)
        row = QHBoxLayout()
        self.history_button = QPushButton(tr('历史会话…'))
        self.history_button.clicked.connect(self.open_history)
        row.addWidget(self.history_button)
        self.session_label = QLabel(tr('当前会话 · 实时备份'))
        self.session_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.session_label, 1)
        self.live_button = QPushButton(tr('回到实时'))
        self.live_button.clicked.connect(lambda: self.select_session(None))
        self.live_button.hide()
        row.addWidget(self.live_button)
        self.refresh_button = QPushButton(tr('刷新'))
        self.refresh_button.clicked.connect(self.refresh_history)
        row.addWidget(self.refresh_button)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr('搜索名称、原文件名或 SHA-256'))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        row.addWidget(self.search, 2)
        self.format_combo = QComboBox()
        self.format_combo.addItems([tr('全部格式'), "MP3", "OGG", "WAV", "FLAC", "OPUS", "AAC", "M4A", tr('未知')])
        self.format_combo.currentTextChanged.connect(self.apply_filter)
        row.addWidget(self.format_combo)
        outer.addLayout(row)

        self.source_panel, source_layout = self.panel(tr('源缓存'))
        self.source_hint = QLabel(tr('等待扫描'))
        self.source_hint.setObjectName("muted")
        source_layout.addWidget(self.source_hint)
        self.source_model = FileModel(source=True, parent=self)
        self.source_proxy = FileFilter(self)
        self.source_proxy.setSourceModel(self.source_model)
        self.source_table = self.make_table(self.source_proxy)
        self.source_table.setItemDelegate(RowWaveDelegate(self.source_table, enabled=False))
        self.source_table.fit_columns()
        self.source_table.sortByColumn(3, Qt.SortOrder.AscendingOrder)
        self.source_table.clicked.connect(self.source_clicked)
        self.source_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.source_table.customContextMenuRequested.connect(self.source_context_menu)
        source_layout.addWidget(self.source_table, 1)
        self.backup_panel, backup_layout = self.panel(tr('备份音频'))
        heading = backup_layout.takeAt(0).widget()
        backup_heading = QHBoxLayout()
        backup_heading.addWidget(heading, 1)
        self.residual_button = QPushButton()
        self.residual_button.setStyleSheet('QPushButton {color:#ffd580;background:#49391f;border:1px solid #8a6a32;padding:4px 8px;}')
        self.residual_button.clicked.connect(self.show_residuals)
        self.residual_button.hide()
        backup_heading.addWidget(self.residual_button)
        self.add_group_button = QPushButton(tr('添加歌单'))
        self.add_group_button.setStyleSheet('QPushButton { padding: 3px 9px; }')
        self.add_group_button.clicked.connect(lambda: self.edit_shared_playlist() if self.is_shared_view() else self.create_group())
        backup_heading.addWidget(self.add_group_button)
        self.history_more_button = QPushButton('· · ·')
        self.history_more_button.setToolTip(tr('备份音频操作'))
        self.history_more_button.setAccessibleName(tr('备份音频操作'))
        self.history_more_button.setStyleSheet('QPushButton { padding: 3px 9px; }')
        self.history_more_button.setMaximumWidth(58)
        more_menu = QMenu(self.history_more_button)
        self.playlist_batch_menu = more_menu.addMenu(tr('批量处理'))
        self.playlist_quick_export = self.playlist_batch_menu.addAction(tr('快速另存为…'), self.quick_export_playlist)
        self.playlist_export = self.playlist_batch_menu.addAction(tr('详细另存为…'), self.export_playlist)
        self.playlist_restore = self.playlist_batch_menu.addAction(tr('还原音频元数据…'), self.restore_playlist)
        self.playlist_delete = self.playlist_batch_menu.addAction(tr('删除音频…'), self.delete_playlist_audio)
        self.playlist_copy = more_menu.addAction(tr('复制所有音频'), self.copy_current_playlist)
        self.playlist_edit = more_menu.addAction(tr('编辑歌单'), self.edit_current_playlist)
        self.playlist_dissolve = more_menu.addAction(tr('解散歌单'), self.dissolve_current_playlist)
        self.playlist_history_separator = more_menu.addSeparator()
        self.legacy_more = [
            more_menu.addAction(tr('补充元数据'), self.supplement_history),
            more_menu.addAction(tr('还原元数据'), lambda: self.restore_metadata(True)),
            more_menu.addAction(tr('重命名所有文件'), self.rename_history),
        ]
        self.history_more_button.setMenu(more_menu)
        more_menu.aboutToShow.connect(self.refresh_playlist_menu)
        self.history_more_button.hide()
        backup_heading.addWidget(self.history_more_button)
        backup_layout.insertLayout(0, backup_heading)
        self.backup_hint = QLabel(tr('文件写入稳定后将自动备份'))
        self.backup_hint.setObjectName("muted")
        self.backup_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        backup_info = QHBoxLayout(); backup_info.addWidget(self.backup_hint, 1)
        self.last_backup_label = QLabel()
        self.last_backup_label.setObjectName('muted')
        self.last_backup_label.setMinimumWidth(0)
        self.last_backup_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.last_backup_label.hide(); backup_info.addWidget(self.last_backup_label)
        self.shared_playlist = QComboBox()
        self.shared_playlist.setMaximumWidth(170)
        self.shared_playlist.setToolTip(tr('选择歌单后，可用右上角三个点批量处理或管理歌单。'))
        self.shared_playlist.currentIndexChanged.connect(self.shared_playlist_changed)
        self.shared_playlist.hide()
        backup_info.insertWidget(0, self.shared_playlist)
        backup_layout.addLayout(backup_info)
        self.model = FileModel(parent=self)
        self.proxy = FileFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table = self.make_table(self.proxy)
        self.list_delegate = RowWaveDelegate(self.table, self.settings.list_waveforms)
        self.table.setItemDelegate(self.list_delegate)
        self.table.installEventFilter(self)
        self.table.clicked.connect(self.file_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.table.selectionModel().selectionChanged.connect(self.update_actions)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.table.setIconSize(QSize(28, 28))
        self.table.verticalScrollBar().valueChanged.connect(self.schedule_covers)
        self.table.horizontalHeader().sortIndicatorChanged.connect(self.schedule_covers)
        backup_layout.addWidget(self.table, 1)
        self.empty_label = QLabel(tr('尚无备份音频 · 等待缓存出现，或选择历史会话'))
        self.empty_label.setObjectName("muted")
        self.empty_label.setWordWrap(True)
        backup_layout.addWidget(self.empty_label)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self.schedule_covers)
        self.views = QStackedWidget()
        self.views.addWidget(self.splitter)
        self.views.addWidget(self.tabs)
        outer.addWidget(self.views, 1)
        self.experience_panel, experience_layout = self.panel(tr('会话体验'))
        self.experience_text = QTextBrowser()
        self.experience_text.setStyleSheet("QTextBrowser { background:#101a25; color:#dce7f5; border:0; padding:8px; }")
        self.experience_text.setOpenLinks(False)
        self.experience_text.setMinimumSize(0, 0)
        self.experience_text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        experience_layout.addWidget(self.experience_text, 1)
        exp_buttons = QHBoxLayout()
        self.experience_retry = QPushButton(tr('重新获取'))
        self.experience_retry.clicked.connect(self.retry_experience)
        self.experience_repair = QPushButton(tr('修复图标'))
        self.experience_repair.clicked.connect(self.repair_experience)
        exp_buttons.addWidget(self.experience_retry)
        exp_buttons.addWidget(self.experience_repair)
        experience_layout.addLayout(exp_buttons)

        self.player_panel, player_layout = self.panel(tr('试听播放器'))
        self.player_heading = player_layout.itemAt(0).widget()
        now_row = QHBoxLayout()
        self.cover = QLabel(tr('声'))
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(42, 42)
        self.cover.setStyleSheet("background:#25413f;color:#a0ebd5;border-radius:7px;font-size:24px;")
        now_row.addWidget(self.cover)
        self.now_playing = QLabel(tr('未选择音频'))
        self.now_playing.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        now_row.addWidget(self.now_playing, 1)
        self.clock_label = QLabel("00:00 / 00:00")
        self.clock_label.setObjectName("muted")
        now_row.addWidget(self.clock_label)
        self.external_button = QPushButton(tr('系统播放器打开'))
        self.external_button.clicked.connect(self.open_current_external)
        self.external_button.setEnabled(False)
        now_row.addWidget(self.external_button)
        player_layout.addLayout(now_row)
        self.wave = Waveform()
        self.wave.seekRequested.connect(self.seek_preview)
        self.preview_seek = 0
        player_layout.addWidget(self.wave)
        self.player_transport = QWidget()
        controls = QHBoxLayout(self.player_transport)
        controls.setContentsMargins(0, 0, 0, 0)
        self.previous_button = QPushButton(tr('上一首'))
        self.previous_button.clicked.connect(lambda: self.play_neighbor(-1))
        self.play_button = QPushButton(tr('播放'))
        self.play_button.setObjectName("primary")
        self.play_button.clicked.connect(self.play_pause)
        self.next_button = QPushButton(tr('下一首'))
        self.next_button.clicked.connect(lambda: self.play_neighbor(1))
        for button in (self.previous_button, self.play_button, self.next_button):
            controls.addWidget(button)
        self.stop_button = QPushButton(tr('停止'))
        self.stop_button.clicked.connect(self.release_player)
        controls.addWidget(self.stop_button)
        self.player_controls_compact = None
        self.play_mode = QComboBox()
        self.play_mode.setAccessibleName(tr('播放模式'))
        self.sync_play_modes()
        self.play_mode.currentIndexChanged.connect(self.play_mode_changed)
        controls.addWidget(self.play_mode)
        self.player_options = QWidget()
        options = QHBoxLayout(self.player_options)
        options.setContentsMargins(0, 0, 0, 0)
        self.speed_box = PlaybackSpeedBox(self)
        self.speed_pitch = QCheckBox(tr('随速变调'))
        self.speed_pitch.setChecked(True)
        self.speed_pitch.setToolTip(tr('开启时倍速会改变音调，关闭时保留原音调。'))
        self.speed_box.speed_changed.connect(self.apply_preview_speed)
        self.speed_pitch.toggled.connect(self.apply_preview_speed)
        options.addWidget(self.speed_box)
        options.addWidget(self.speed_pitch)
        options.addSpacing(8)
        options.addWidget(QLabel(tr('音量')))
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(self.settings.volume)
        self.volume.setFixedWidth(95)
        self.volume.valueChanged.connect(lambda value: self.player.set_volume(value / 100))
        options.addWidget(self.volume)
        self.player_controls = QGridLayout()
        self.player_controls.setColumnStretch(0, 1)
        self.player_controls.addWidget(self.player_transport, 0, 0, Qt.AlignmentFlag.AlignLeft)
        self.player_options_below = None
        player_layout.addLayout(self.player_controls)
        for control in (self.wave, self.volume, self.play_mode, self.speed_pitch, self.previous_button,
                        self.play_button, self.next_button, self.stop_button, self.external_button):
            control.installEventFilter(self)
        outer.addWidget(self.player_panel)
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.document().setMaximumBlockCount(600)
        self.logs.setMaximumHeight(110)
        self.logs.hide()
        outer.addWidget(self.logs)
        self.setCentralWidget(root)
        self.status_label = QLabel(tr('本地处理 · 音频文件保持原样'))
        self.statusBar().addWidget(self.status_label, 1)
        self.cancel_button = QPushButton(tr('取消操作'))
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self.cancel_io)
        self.statusBar().addPermanentWidget(self.cancel_button)

    def make_table(self, model):
        file_model = model.sourceModel() if hasattr(model, 'sourceModel') else model
        table = SourceTable() if file_model.source else FileTable()
        table.follow_enabled = self.settings.auto_scroll
        table.setModel(model)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setSortingEnabled(True)
        table.setWordWrap(not file_model.source)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(36)
        table.horizontalHeader().setStretchLastSection(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, model.columnCount()):
            key = file_model.columns[column][0]
            table.setColumnWidth(column, {'duration': 64, 'size': 76, 'backed_at': 92, 'sample_rate': 88,
                                         'codec': 72, 'original_name': 155}.get(key, 100))
        table.setMinimumWidth(200)
        return table

    def action(self, menu, text, callback, shortcut=None, checkable=False):
        action = QAction(text, self)
        action.setCheckable(checkable)
        action.triggered.connect(callback)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        menu.addAction(action)
        return action

    def build_menus(self):
        files = self.menuBar().addMenu(tr('文件'))
        self.copy_action = self.action(files, tr('复制文件'), self.copy_selected, "Ctrl+C")
        self.action(files, tr('复制路径文本'), self.copy_paths)
        self.export_action = self.action(files, tr('快速另存为选中的音频'), lambda: self.export_files(False), "Ctrl+S")
        self.action(files, tr('快速另存为全部音频'), lambda: self.export_files(True))
        files.addSeparator()
        self.detailed_selected_action = self.action(files, tr('另存为选中的音频(详细)'), lambda: self.export_detailed(False))
        self.action(files, tr('另存为全部音频(详细)'), lambda: self.export_detailed(True))
        files.addSeparator()
        self.action(files, tr('删除选中的音频…'), self.delete_selected, 'Delete')
        self.action(files, tr('导入旧版设置…'), self.import_legacy_settings)
        self.action(files, tr('退出'), self.close)
        view = self.menuBar().addMenu(tr('视图'))
        self.source_action = self.action(view, tr('显示源缓存面板'), self.toggle_source, checkable=True)
        self.source_action.setChecked(self.settings.source_visible)
        self.list_wave_action = QAction(tr('列表背景波形'), self)
        self.list_wave_action.setCheckable(True)
        self.list_wave_action.setChecked(self.settings.list_waveforms)
        self.list_wave_action.toggled.connect(self.toggle_list_waveforms)
        view.addAction(self.list_wave_action)
        self.log_action = self.action(view, tr('显示日志'), self.toggle_logs, checkable=True)
        self.action(view, tr('清空日志'), self.logs.clear)
        self.action(view, tr('导出日志…'), self.export_log)
        tools = self.menuBar().addMenu(tr('工具'))
        self.new_session_action = self.action(tools, tr('新建备份会话'), self.new_session)
        self.shared_diagnose_action = self.action(tools, tr('诊断和修复共享音频库'), self.diagnose_shared_library)
        self.action(tools, tr('清理未使用的试听缓存'), self.clean_audio_cache)
        self.action(tools, tr('重建索引 / 导入旧版标记'), self.rebuild_current)
        self.action(tools, tr('检查备份完整性'), self.verify_current)
        self.shared_import_action = self.action(tools, tr('从体验分类库导入到共享库…'), self.import_shared)
        self.shared_import_details_action = self.action(tools, tr('查看上次迁移失败明细…'), self.show_last_shared_failures)
        tools.addSeparator()
        self.action(tools, tr('清理 Roblox 源缓存…'), self.clean_cache)
        self.action(tools, tr('将隐藏设置应用到已有会话…'), self.apply_hidden_existing)
        self.action(tools, tr('重置设置…'), self.reset_settings)
        help_menu = self.menuBar().addMenu(tr('帮助'))
        self.action(help_menu, tr('使用说明'), self.help)
        self.action(help_menu, tr('关于'), lambda: QMessageBox.information(self, tr('关于'), tr('Audio Archive {0}\nRoblox 音频缓存备份与试听\n\n原项目：星ベ空\nPySide6 · NumPy · miniaudio\n\n所有素材在本机处理，不上传音频。', __version__)))
        play = QAction(self)
        play.setShortcut(QKeySequence("Space"))
        play.triggered.connect(self.play_pause)
        self.addAction(play)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "views"):
            self.adapt_layout()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress:
            player_panel = getattr(self, 'player_panel', None)
            in_player = player_panel is not None and isinstance(obj, QWidget) and player_panel.isAncestorOf(obj)
            if (obj is getattr(self, 'table', None) or in_player) and QApplication.activePopupWidget() is None:
                if self.group_key_pressed(event):
                    return True
        return super().eventFilter(obj, event)

    def adapt_layout(self):
        compact = self.width() < 1000
        compact_player = self.width() < 1100
        if compact_player != self.player_controls_compact:
            self.player_controls_compact = compact_player
            self.player_transport.setStyleSheet('QPushButton {padding:5px 4px;}' if compact_player else '')
            self.player_transport.layout().setSpacing(4 if compact_player else 6)
            self.player_options.layout().setSpacing(4 if compact_player else 6)
            self.previous_button.setText(tr('上首') if compact_player else tr('上一首'))
            self.play_mode.setMaximumWidth(128 if compact_player else 186)
            self.sync_play_modes()
            self.speed_pitch.setText(tr('变调') if compact_player else tr('随速变调'))
        controls_width = self.player_transport.sizeHint().width() + self.player_options.sizeHint().width() + 66
        options_below = self.width() < controls_width
        if options_below != self.player_options_below:
            self.player_controls.removeWidget(self.player_options)
            self.player_controls.addWidget(self.player_options, 1 if options_below else 0, 0 if options_below else 1,
                                           1, 2 if options_below else 1, Qt.AlignmentFlag.AlignRight)
            self.player_options_below = options_below
        if compact != self.compact:
            self.source_panel.setParent(None)
            self.backup_panel.setParent(None)
            self.experience_panel.setParent(None)
            self.outer_layout.removeWidget(self.logs)
            self.logs.setParent(None)
            if compact:
                self.tabs.addTab(self.source_panel, tr('源缓存'))
                self.tabs.addTab(self.backup_panel, tr('备份音频'))
                self.tabs.addTab(self.logs, tr('日志'))
                self.tabs.addTab(self.experience_panel, tr('体验'))
                self.tabs.setCurrentIndex(1)
                self.views.setCurrentWidget(self.tabs)
            else:
                self.splitter.addWidget(self.source_panel)
                self.splitter.addWidget(self.backup_panel)
                self.splitter.addWidget(self.experience_panel)
                self.splitter.setSizes([240, 530, 290])
                self.views.setCurrentWidget(self.splitter)
                self.outer_layout.addWidget(self.logs)
            self.compact = compact
        self.eyebrow.setVisible(not compact)
        self.subtitle.setVisible(not compact)
        self.player_heading.setVisible(not compact)
        visible = self.settings.source_visible
        if compact:
            self.tabs.setTabVisible(0, visible)
            self.tabs.setTabVisible(2, self.log_action.isChecked())
            self.tabs.setTabVisible(3, self.settings.experience_visible)
        else:
            self.source_panel.setVisible(visible)
            self.backup_panel.show()
            self.logs.setVisible(self.log_action.isChecked())
            self.experience_panel.setVisible(self.settings.experience_visible)
        self.experience_button.setText(tr('收起体验') if self.settings.experience_visible else tr('展开体验'))
        # Secondary columns remain accessible by widening the window, without forcing a large minimum.
        for column, (key, _) in enumerate(self.model.columns):
            self.table.setColumnHidden(column, (key == 'original_name' and self.width() < 1450)
                                      or (key == 'sample_rate' and self.width() < 1200)
                                      or (key == 'codec' and self.width() < 1000))
        self.source_table.fit_columns()
        self.schedule_covers()

    def schedule_covers(self, *_):
        if not self.close_pending:
            if not self.cover_task and (not self.cover_timer.isActive() or self.cover_timer.remainingTime() > 35):
                self.cover_timer.start(35)
            if self.settings.list_waveforms:
                if not self.list_wave_task and (not self.list_wave_timer.isActive() or self.list_wave_timer.remainingTime() > 30):
                    self.list_wave_timer.start(30)
                if (self.list_wave_task and self.list_wave_keys and self.settings.waveform_loading == 'visible'
                        and self.list_wave_keys.isdisjoint(self.model.cover_key(r) for r in self.visible_audio_rows(margin=8))):
                    self.list_wave_task.requestInterruption()

    def visible_audio_rows(self, margin=0):
        count = self.proxy.rowCount()
        if not self.table.isVisible() or not count:
            return []
        first = min(count - 1, max(0, self.table.rowAt(0)))
        last = self.table.rowAt(self.table.viewport().height() - 1)
        if last < 0:
            last = min(self.proxy.rowCount() - 1, first + 40)
        last = min(last, count - 1)
        indices = list(range(first, last + 1))
        for distance in range(1, margin + 1):
            if last + distance < count:
                indices.append(last + distance)
            if first - distance >= 0:
                indices.append(first - distance)
        return [row for i in indices if (row := self.proxy_row(i))['path']]

    def toggle_list_waveforms(self, value):
        self.settings.list_waveforms = value
        self.list_delegate.enabled = value
        if hasattr(self, "list_wave_action"):
            self.list_wave_action.setChecked(value)
        self.table.viewport().update()
        if value:
            self.schedule_covers()
            self.list_wave_timer.start(0)
        else:
            self.list_wave_timer.stop()
            self.wave_update_timer.stop()
            self.wave_updates.clear()
            if self.list_wave_task:
                self.list_wave_task.requestInterruption()
        self.save_preferences()

    def load_list_waveform(self):
        if self.play_prepare_task:
            return
        if self.close_pending or self.scan_renaming or self.files_mutating or getattr(self, 'library_busy', False) or self.metadata_job or not self.settings.list_waveforms or self.list_wave_task or self.wave_task:
            return
        pending, delayed = self.pending_previews('wave', self.model.waveforms, 16)
        if not pending:
            self.schedule_preview_retry('wave', delayed, self.list_wave_timer)
            return
        self.list_wave_keys = set(pending)
        def decode(key, cancelled):
            try:
                if cancelled():
                    return None
                import numpy as np
                row = pending[key]
                with self.audio_cache.acquire_audio(row["path"], cancelled, row.get("sha256", ""), row.get("source_sha256", "")) as snapshot:
                    peaks, _, _ = waveform(snapshot.path, self.profile / "wave-cache", cancelled, include_cover=False, content_hash=snapshot.digest, audio_hash=row.get("source_sha256") or snapshot.digest)
                group = max(1, int(np.ceil(len(peaks) / 256)))
                small = np.pad(peaks, (0, (-len(peaks)) % group)).reshape(-1, group).max(axis=1)
                return None if cancelled() else tuple(float(value) for value in small)
            except InterruptedError:
                return None
            except OSError:
                return None  # A transient disk/cache failure is not unsupported audio.
            except Exception:
                return ()  # Unsupported files keep their normal row; do not retry every scan.
        def action(cancelled):
            # Two decoders keep a long file from blocking the whole visible list.
            # Cached items run in the same batch with no per-row timer/thread delay.
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="list-wave") as pool:
                jobs = {pool.submit(decode, key, cancelled): key for key in pending}
                for job in as_completed(jobs):
                    if cancelled():
                        for remaining in jobs:
                            remaining.cancel()
                        break
                    peaks = job.result()
                    task.progress.emit((jobs[job], peaks))
        task = Task(action, self)
        self.list_wave_task = task
        def accept(result):
            key, peaks = result
            if not task.isInterruptionRequested() and self.settings.list_waveforms:
                if peaks is None:
                    self.preview_retry['wave', key] = time.monotonic() + 5
                else:
                    self.preview_retry.pop(('wave', key), None)
                    self.wave_updates[key] = peaks
                    if not self.wave_update_timer.isActive():
                        self.wave_update_timer.start(16)
                self.list_wave_keys.discard(key)
        task.progress.connect(accept)
        task.error.connect(self.log)
        task.finished.connect(self.list_wave_finished)
        task.start()

    def publish_list_waveforms(self):
        if not self.close_pending and self.settings.list_waveforms:
            self.model.set_waveforms(self.wave_updates)
        self.wave_updates.clear()

    def list_wave_finished(self):
        task, self.list_wave_task = self.list_wave_task, None
        self.list_wave_keys.clear()
        self.wave_update_timer.stop()
        self.publish_list_waveforms()
        task.deleteLater()
        if self.close_pending:
            self.try_finish_close()
        elif self.settings.list_waveforms:
            self.list_wave_timer.start(0)

    def load_visible_covers(self):
        if self.play_prepare_task:
            return
        if self.close_pending or self.scan_renaming or self.files_mutating or getattr(self, 'library_busy', False) or self.metadata_job or self.cover_task:
            return
        active = self.backup_row(self.current_path)
        active_key = self.model.cover_key(active) if active else None
        if not active and not self.table.isVisible() and self.settings.cover_loading != 'all':
            return
        pending, delayed = self.pending_previews('cover', self.model.covers, 20, active, active_key)
        if not pending:
            self.schedule_preview_retry('cover', delayed, self.cover_timer)
            return
        include_fallback = self.settings.experience_cover_fallback
        generation = self.cover_generation
        def action(cancelled):
            results = []
            experience_images = {}
            publish_at = time.monotonic()
            for key, row in pending.items():
                if cancelled():
                    break
                task.operation_label = 'Audio cover: ' + row['path']
                try:
                    with self.audio_cache.acquire(row["path"], cancelled, row.get("sha256", "")) as snapshot:
                        cover = cover_bytes(snapshot.path)
                except InterruptedError:
                    break
                except OSError:
                    results.append((key, None)); continue
                except ValueError:
                    cover = b""
                pixels = 192 if key == active_key else 84
                image = decode_cover(cover, pixels=pixels)
                if image.isNull() and include_fallback:
                    fallback = row.get('experience_cover') if row.get('shared') else str(Path(row['path']).with_name('experience.png'))
                    if fallback:
                        cache_key = fallback, pixels
                        if cache_key not in experience_images:
                            try:
                                with Path(fallback).open('rb') as stream:
                                    data = stream.read(8 * 1024 * 1024 + 1)
                                experience_images[cache_key] = decode_cover(data, pixels=pixels) if len(data) <= 8 * 1024 * 1024 else None
                            except OSError:
                                experience_images[cache_key] = None
                        artwork = experience_images[cache_key]
                        if artwork is not None and not artwork.isNull():
                            image = artwork
                results.append((key, image))
                if len(results) >= 4 or time.monotonic() >= publish_at:
                    task.progress.emit(results)
                    results = []
                    publish_at = time.monotonic() + .035
            return results
        task = Task(action, self)
        self.cover_task = task
        def accept(results):
            if generation != self.cover_generation:
                return
            completed = [(key, image) for key, image in results if image is not None]
            for key, image in results:
                if image is None:
                    self.preview_retry['cover', key] = time.monotonic() + 5
                else:
                    self.preview_retry.pop(('cover', key), None)
            changed = self.model.set_covers(completed)
            viewport = self.table.viewport()
            repaint = QRegion()
            for row in changed:
                index = self.proxy.mapFromSource(self.model.index(row, 0))
                if index.isValid():
                    rect = self.table.visualRect(index).intersected(viewport.rect())
                    if not rect.isEmpty():
                        repaint += rect
            if not repaint.isEmpty():
                viewport.update(repaint)
            current = self.backup_row(self.current_path)
            current_key = self.model.cover_key(current) if current else None
            for key, image in results:
                if image is not None and key == active_key == current_key:
                    self.current_art_key = key
                    self.set_playing_artwork(QPixmap.fromImage(image))
        task.result.connect(accept)
        task.progress.connect(accept)
        task.error.connect(self.log)
        task.finished.connect(self.covers_finished)
        task.start()

    def invalidate_artwork(self):
        self.cover_generation += 1
        self.current_art_key = None
        self.model.covers.clear()
        self.preview_retry = {entry: due for entry, due in self.preview_retry.items() if entry[0] != 'cover'}
        if self.model.rows:
            last = self.model.index(len(self.model.rows) - 1, self.model.columnCount() - 1)
            self.model.dataChanged.emit(self.model.index(0, 0), last, [Qt.ItemDataRole.DecorationRole])
        self.schedule_covers()

    def covers_finished(self):
        task, self.cover_task = self.cover_task, None
        task.deleteLater()
        if self.close_pending:
            self.try_finish_close()
        else:
            self.schedule_covers()

    def schedule_preview_retry(self, kind, keys, timer):
        deadlines = [self.preview_retry[(kind, key)] for key in keys if (kind, key) in self.preview_retry]
        if deadlines and not self.close_pending:
            timer.start(max(100, int((min(deadlines) - time.monotonic()) * 1000) + 1))

    def toggle_logs(self, visible):
        if self.compact:
            self.tabs.setTabVisible(2, visible)
            if visible:
                self.tabs.setCurrentIndex(2)
        else:
            self.logs.setVisible(visible)

    def toggle_source(self, visible):
        self.settings.source_visible = visible
        self.adapt_layout()
        self.save_preferences()

    def log(self, message):
        logging.info(message)
        if hasattr(self, "logs"):
            self.logs.appendPlainText(f"{dt.datetime.now():%H:%M:%S}  {message}")

    def notify_error(self, message):
        self.last_error = message
        self.log(message)
        self.status_label.setText(message[:130])
        self.status_label.setToolTip(message)

    def run_io(self, action, completed, label=tr('正在处理…'), foreground=True, progress=None):
        if self.close_pending:
            return
        if self.io_task:
            self.io_queue.append((action, completed, label, foreground, progress))
            return
        self.status_label.setText(label)
        self.cancel_button.setVisible(foreground)
        task = Task(action if progress is None else lambda stop: action(stop, task.progress.emit), self)
        if progress is not None:
            task.progress.connect(progress)
        task.operation_label = label
        task.started_at = time.monotonic()
        self.io_task = task
        def accept(value):
            try:
                completed(value)
            except Exception as exc:
                logging.exception("UI completion failed")
                self.notify_error(str(exc))
        task.result.connect(accept)
        task.error.connect(self.notify_error)
        task.finished.connect(lambda: self.io_finished(task))
        task.start()

    def io_finished(self, finished_task=None):
        if finished_task is not None and self.io_task is not finished_task:
            finished_task.deleteLater(); return
        self.files_mutating = False
        task, self.io_task = self.io_task, None
        if task is None:
            return
        elapsed = time.monotonic() - task.started_at
        if elapsed >= 2:
            logging.info('Background operation: %.2fs; %s', elapsed, task.operation_label)
        task.deleteLater()
        self.scanning = False
        self.scan_renaming = False
        self.centralWidget().setEnabled(True)
        self.menuBar().setEnabled(True)
        if self.history_dialog:
            self.history_dialog.setEnabled(True)
        self.setUpdatesEnabled(True)
        for widget in (self.views, self.splitter, self.tabs, self.backup_panel, self.source_panel,
                       self.experience_panel, self.table, self.source_table, self.logs, self.player_panel):
            if not widget.updatesEnabled():
                logging.warning('Restoring widget painting after operation: %s', type(widget).__name__)
                widget.setUpdatesEnabled(True)
        self.views.update()
        self.table.viewport().update()
        self.source_table.viewport().update()
        self.cancel_button.hide()
        self.cancel_button.setEnabled(True)
        if self.close_pending:
            self.try_finish_close()
        else:
            self.schedule_covers()
            if self.io_queue:
                args = self.io_queue.popleft()
                self.run_io(*args)

    def cancel_io(self):
        if self.io_task:
            self.io_task.requestInterruption()
            self.cancel_button.setEnabled(False)
            self.status_label.setText(tr('正在安全结束当前操作…'))

    def start_scan(self, log_only=False):
        if not self.monitor_button.isChecked():
            return
        if self.io_task or self.io_queue or self.close_pending or getattr(self, "library_busy", False):
            return
        engine, enabled = self.engine, self.monitor_button.isChecked()
        # A rename is done only in a scan with no queued user operation and no readers.
        # Playback holds a cache lease, independent of the archive directory.
        can_rename = not any((self.wave_task, self.cover_task, self.list_wave_task, self.memory_task, self.browse_task, self.play_prepare_task, self.export_task, self.metadata_job,
                              self.history_task, self.history_dialog.cover_task if self.history_dialog else None))
        try:
            protected = self.audio_cache.pending_folders()
        except (OSError, ValueError, KeyError, TypeError):
            protected = {entry["store"].folder for entry in engine.experience.entries.values()}
        pending_rename = any(engine.experience.decoration_ready(entry, protected)
                             for entry in engine.experience.entries.values())
        if not engine.shared and self.settings.experience_enabled and can_rename and pending_rename:
            self.scan_renaming = True
            self.centralWidget().setEnabled(False)
            self.menuBar().setEnabled(False)
            if self.history_dialog:
                self.history_dialog.setEnabled(False)
            def rename_action(_):
                renames = engine.experience.decorate(engine, protected | self.audio_cache.pending_folders())
                for old, new, _sid in renames:
                    self.audio_cache.relocate(old, new)
                    engine.customizations.relocate(old, new)
                    engine.residual.relocate(old, new)
                file_changes = list(engine.library_changes); engine.library_changes.clear()
                resolved = {sid: (engine.store if engine.store and engine.store.folder == new else SessionStore(new).load())
                            for _, new, sid in renames}
                return renames, list_sessions(engine.root, self.settings.history_days or None,
                                                       experience_limit=self.settings.history_experiences), file_changes, resolved
            def rename_done(result):
                viewed_id = self.view_store.session_id if self.view_store else None
                self.apply_file_changes(result[2])
                self.apply_renames(result[0])
                if self.history_folder and viewed_id in result[3]:
                    self.view_store = result[3][viewed_id]
                    self.display_store(self.view_store)
                self.set_sessions(result[1])
                if self.history_folder is None:
                    self.display_store(engine.store)
                self.show_experience()
            self.run_io(rename_action, rename_done, tr('更新体验目录…'), foreground=False)
            return
        refresh_sessions = time.monotonic() - self.last_session_refresh > 10
        def action(cancelled):
            if log_only:
                log_messages = []
                revision = engine.experience.revision
                pending = engine.experience.before_scan(engine, time.monotonic(), log_messages, enabled)
                result = dict(engine.last_result, store=engine.store, logs=log_messages, file_changes=[],
                              log_pending=pending, log_changed=revision != engine.experience.revision)
            else:
                result = engine.scan(enabled, cancelled)
            # Keep file rewrites away from independent readers of history/cover files.
            if not engine.shared and can_rename and not log_only:
                changes, messages = engine.customizations.run(engine, cancelled, defer=lambda: self.preview_waiting)
                result['file_changes'] = changes
                result['logs'].extend(messages)
                if any(e['store'].layout.get('mode') == 'experience' for e in engine.experience.entries.values()):
                    update = automatic_updates(engine, protected, cancelled)
                    result['file_changes'].extend(update['changes'])
                    result['renames'] = update['renames']
                    result['logs'].extend(update['logs'])
                    for old, new, _ in update['renames']:
                        self.audio_cache.relocate(old, new)
                        engine.customizations.relocate(old, new)
                        engine.residual.relocate(old, new)
            if not engine.shared and not log_only and self.settings.residual_auto and self.settings.residual_enabled and time.monotonic() >= self.auto_cleanup_due:
                self.auto_cleanup_due = time.monotonic() + 60
                if engine.source.resolve() == Path(Settings.defaults(self.documents).source).resolve():
                    moved, messages = engine.residual.clean(cancelled) if engine.residual.candidates() else ([], [])
                    self.forget_cleaned(moved)
                    result['logs'].extend(messages)
                    result['residuals'] = engine.residual.candidates()
            try:
                result["experience_jobs"] = engine.experience.jobs()
            except (OSError, ValueError) as exc:
                result["logs"].append(tr('体验信息暂未更新：{0}', exc))
            if not engine.shared and not log_only and (refresh_sessions or (result["store"] and result["store"].folder != self.live_folder)):
                result["sessions"] = list_sessions(engine.root, self.settings.history_days or None,
                                                       experience_limit=self.settings.history_experiences)
            return result
        self.files_mutating = not engine.shared and can_rename and not log_only and bool(engine.customizations.entries)
        self.scanning = True
        self.run_io(action, self.log_scan_done if log_only else self.scan_done, tr('扫描缓存…'), foreground=False)

    def log_scan_done(self, result):
        self.experience_client.offer(result.get('experience_jobs', []))
        for message in result['logs']:
            self.log(message)
        self.show_experience()
        if result.get('log_changed'):
            QTimer.singleShot(150, self.start_scan)
        elif self.engine.experience.tracker.backlog:
            QTimer.singleShot(80, lambda: self.start_scan(log_only=True))

    def apply_renames(self, renames):
        for old, new, sid in renames:
            self.engine.committed = {key: (sig, new / path.name if path.parent == old else path)
                                     for key, (sig, path) in self.engine.committed.items()}
            self.path_aliases[str(old)] = str(new)
            # Only update a clipboard that is still exactly the file list set by this app.
            mime = QApplication.clipboard().mimeData()
            urls = tuple(url.toLocalFile() for url in mime.urls()) if mime else ()
            if self.copied_paths and tuple(map(Path, urls)) == tuple(map(Path, self.copied_paths)):
                updated = tuple(str(new / Path(path).name) if Path(path).parent == old else path for path in urls)
                if updated != urls:
                    copy_files(updated)
                    self.copied_paths = updated
            if self.history_folder == old:
                self.history_folder = new
            if self.live_folder == old:
                self.live_folder = new
            if self.history_dialog:
                self.history_dialog.cover_cache.pop(str(old), None)
                self.history_dialog.cover_cache.pop(str(new), None)
                self.history_dialog.relocate(old, new)
            if self.current_path and Path(self.current_path).parent == old:
                self.current_path = str(new / Path(self.current_path).name)
                self.now_playing.setToolTip(self.current_path)
            if self.view_store and self.view_store.session_id == sid:
                self.view_store.folder = new
                self.display_store(self.view_store)
            self.log(tr('体验目录已更新：{0}', new.name))
        if renames:
            self.rebuild_source_links()
        self.update_session_label()
        self.update_live_history()

    def scan_done(self, result):
        self.apply_file_changes(result.get('file_changes', []))
        self.apply_renames(result.get('renames', []))
        self.residual_candidates = result.get('residuals', self.residual_candidates)
        self.update_residual_button()
        self.experience_client.offer(result.get("experience_jobs", []))
        if self.source_model.rows != result['sources']:
            snapshot = self.source_table.scroll_snapshot()
            old_paths = {row['path'] for row in self.source_model.rows}
            self.source_model.update_rows(result['sources'])
            self.rebuild_source_links()
            self.source_table.restore_scroll(snapshot, any(row['path'] not in old_paths for row in result['sources']))
        self.source_hint.setText(tr('等待缓存目录出现') if result["waiting"] else tr('{0} 个缓存文件', len(result['sources'])))
        self.source_hint.setToolTip(str(self.engine.source))
        store = result["store"]
        self.live_folder = store.folder if store else None
        if self.shared_history is None and (self.history_folder is None or (store and self.history_folder == store.folder and not self.browse_task)):
            if self.engine.shared:
                if store is not self.view_store:
                    self.display_store(store)
            elif store is not self.view_store or (store and (
                    self.displayed_index_stamp is None or self.store_index_stamp(store) != self.displayed_index_stamp)):
                self.display_store(store)
            elif store:
                self.show_experience()
        if "sessions" in result:
            self.set_sessions(result["sessions"])
        for message in result["logs"]:
            self.log(message)
        mode = tr('浏览历史 · 实时备份继续') if (self.history_folder or self.shared_history is not None) and self.monitor_button.isChecked() else tr('备份已暂停') if not self.monitor_button.isChecked() else tr('正在监测新音频')
        if result.get("session_pending") and self.monitor_button.isChecked():
            mode = result.get('pending_reason') or tr('正在确认会话 · 确认后自动继续')
        self.status_label.setText(tr('等待源缓存目录出现 · 可在设置中修改路径') if result["waiting"] else mode)
        if result.get('more') or result.get('session_pending'):
            QTimer.singleShot(150, self.start_scan)
        self.update_live_history()


    def set_sessions(self, sessions):
        self.sessions = sessions
        self.last_session_refresh = time.monotonic()
        self.update_session_label()

    def select_session(self, value):
        self.shared_history = None
        if value:
            value = self.path_aliases.get(str(value), str(value))
        self.history_folder = Path(value) if value else None
        self.update_session_label()
        self.browse_token += 1
        token = self.browse_token
        if value:
            folder = Path(value)
            self.start_history_audio(folder, token)
        else:
            if self.browse_task:
                self.browse_task.requestInterruption()
            self.browse_next = None
            self.display_store(self.engine.store)

    def start_history_audio(self, folder, token):
        if self.files_mutating:
            QTimer.singleShot(100, lambda: self.start_history_audio(folder, token) if token == self.browse_token and not self.close_pending else None)
            return
        if self.browse_task:
            self.browse_next = (folder, token)
            self.browse_task.requestInterruption()
            return
        # Recover durable filename/tag commits through the serialized writer,
        # before the independent history reader sees temporary/missing paths.
        if next(Path(folder).glob('.customize-*.json'), None) is not None or (Path(folder) / '.restore' / 'transaction.json').exists() or (Path(folder) / '.delete-transaction.json').exists():
            if self.io_task or self.io_queue or self.cover_task or self.list_wave_task or self.memory_task or self.play_prepare_task:
                QTimer.singleShot(100, lambda: self.start_history_audio(folder, token) if token == self.browse_token and not self.close_pending else None)
                return
            self.files_mutating = True
            def recover(_):
                store = self.engine.store if self.engine.store and self.engine.store.folder == Path(folder) else SessionStore(folder).load()
                before = {r.id: str(store.folder / r.filename) for r in store.records}
                store.recover()
                changes = [(before[r.id], str(store.folder / r.filename), r) for r in store.records
                           if r.id in before and before[r.id] != str(store.folder / r.filename)]
                for _, path, record in changes:
                    self.audio_cache.remember(Path(path), record.sha256)
                return changes
            def recovered(changes):
                self.apply_file_changes(changes)
                QTimer.singleShot(0, lambda: self.start_history_audio(folder, token) if token == self.browse_token and not self.close_pending else None)
            self.run_io(recover, recovered, tr('恢复未完成的文件处理…'), foreground=False)
            return
        self.defer_history_usage()
        for reader in (self.cover_task, self.list_wave_task, self.memory_task):
            if reader:
                reader.requestInterruption()
        self.display_store(None)
        row_indices = {}
        def action(cancelled):
            return stream_session(folder, task.publish, cancelled)
        task = HistoryTask(action, self)
        self.browse_task = task
        task.operation_label = 'History audio: ' + str(folder)
        def accept(value):
            if token != self.browse_token or self.close_pending:
                return
            kind, payload = value
            if kind == 'start':
                self.display_store(payload)
            elif kind == 'records' and self.view_store:
                snapshot = self.table.scroll_snapshot()
                self.view_store.records.extend(payload)
                self.update_backup_time(self.view_store, payload)
                rows = []
                playlists = audio_groups(self.view_store)
                large_first = self.settings.archive_playlist_color_priority == 'large'
                for record in payload:
                    row_indices[record.id] = len(self.model.rows) + len(rows)
                    row = {key: value for key, value in vars(record).items() if key not in ('options', 'customized', 'comment_state')}
                    row.update(name=record.filename, path=str(folder / record.filename), stable_id=(self.view_store.session_id, record.id))
                    row['playlists'] = playlist_colors(record, playlists, large_first)
                    rows.append(row)
                self.model.append_rows(rows)
                self.sync_performance_scope()
                self.backup_hint.setText(tr('已加载 {0} 个音频 · 加载中…', len(self.model.rows)))
                self.table.restore_scroll(snapshot, False)
                self.cover_timer.start()
                self.list_wave_timer.start()
            elif kind == 'metadata' and self.view_store:
                self.proxy.setDynamicSortFilter(False)
                try:
                    indices = []
                    for record in payload:
                        index = row_indices[record.id]
                        self.view_store.records[index] = record
                        self.model.update_row_metadata(index, asdict(record))
                        indices.append(index)
                    if indices:
                        self.model.dataChanged.emit(self.model.index(min(indices), 0), self.model.index(max(indices), self.model.columnCount() - 1))
                finally:
                    self.proxy.setDynamicSortFilter(True)
        def finished():
            self.browse_task = None
            task.deleteLater()
            if token == self.browse_token and self.view_store:
                self.display_store(self.view_store)
                if self.view_store.layout.get('mode') == 'experience' and self.settings.experience_enabled:
                    loaded = self.view_store
                    def register(_):
                        current = self.engine.store if self.engine.store and self.engine.store.session_id == loaded.session_id else SessionStore(loaded.folder).load()
                        info = read_experience(current)
                        self.engine.experience.entries.setdefault(current.session_id, dict(store=current, data=info, inflight=False))
                        return self.engine.experience.jobs()
                    self.run_io(register, self.experience_client.offer, tr('检查体验资料缓存…'), foreground=False)
            if self.close_pending:
                self.try_finish_close()
            elif self.browse_next:
                args, self.browse_next = self.browse_next, None
                self.start_history_audio(*args)
        task.progress.connect(lambda value: task.delivered(accept, value))
        task.error.connect(lambda message: self.notify_error(message) if token == self.browse_token and not task.isInterruptionRequested() else None)
        task.finished.connect(finished)
        task.start(QThread.Priority.LowPriority)

    def update_session_label(self):
        text = tr('历史 · {0} / {1}', self.history_folder.parent.name, self.history_folder.name) if self.history_folder else tr('当前会话 · 实时备份')
        if self.shared_history is not None and self.is_shared_view():
            text = tr('共享库历史 · {0}', self.view_store.scope_name)
        elif self.engine.shared and self.history_folder is None:
            text = tr('共享音频库 · 实时备份')
        self.session_label.setText(text)
        self.session_label.setToolTip(text)
        self.live_button.setVisible(self.history_folder is not None or self.shared_history is not None)

    def change_history_library(self, library):
        closing = self.history_dialog if library == 'shared' else self.shared_history_dialog
        if closing:
            closing.close()
        self.open_history(library)

    def open_history(self, library=None):
        if library == 'shared' or (library != 'archive' and self.engine.shared):
            return self.open_shared_history()
        if self.history_dialog is None:
            self.history_dialog = HistoryDialog(self)
            self.history_dialog.kind.setCurrentIndex(max(0, self.history_dialog.kind.findData(self.settings.backup_layout)))
            self.history_dialog.set_limits(self.settings.history_days, self.settings.history_experiences)
            self.history_dialog.chosen.connect(self.select_session)
            self.history_dialog.refresh_requested.connect(lambda: self.load_history_picker(force=True))
            self.history_dialog.all_requested.connect(lambda: self.load_history_picker(all_days=True))
            self.history_dialog.stop_requested.connect(self.stop_history_picker)
            self.history_dialog.finished.connect(self.stop_history_picker)
            self.history_dialog.library_changed.connect(self.change_history_library)
            self.history_dialog.delete_requested.connect(self.delete_history_entry)
            self.history_dialog.usage_requested.connect(
                lambda: self.request_history_usage(self.history_dialog, force=True, manual=True))
        self.history_dialog.set_library('archive')
        self.history_dialog.cover_cache.clear()
        self.history_dialog.show()
        self.history_dialog.raise_()
        self.load_history_picker()

    def stop_history_picker(self, *_):
        self.history_next = None
        if self.history_task:
            self.history_task.requestInterruption()

    def load_history_picker(self, all_days=None, force=False):
        dialog, root = self.history_dialog, self.engine.root
        if not dialog or self.close_pending:
            return
        if all_days is not None:
            dialog.all_days = all_days
        if self.history_task:
            self.history_next = (None, force)
            self.history_task.requestInterruption()
            return
        if force or dialog.property('root') != str(root):
            dialog.set_entries([])
        dialog.setProperty('root', str(root))
        self.history_epoch += 1
        token = self.history_epoch
        days = dialog.limit_for('time') or None
        experience_limit = dialog.limit_for('experience')
        seen_paths = set()
        dialog.set_loading(True)
        self.defer_history_usage()
        self.request_history_usage(dialog, force)
        def action(cancelled):
            return stream_history(root, task.publish, cancelled, days, self.profile / 'history-cache', force,
                                  experience_limit=experience_limit)
        task = HistoryTask(action, self)
        self.history_task = task
        def accept(batch):
            if token == self.history_epoch and root == self.engine.root and not self.close_pending:
                for item in batch:
                    item['folder'] = self.path_aliases.get(item['folder'], item['folder'])
                    seen_paths.add(item['folder'])
                dialog.append_entries(batch)
        def finished():
            self.history_task = None
            task.deleteLater()
            if not task.isInterruptionRequested() and root == self.engine.root and not self.close_pending:
                retained = [item for item in dialog.entries if item['folder'] in seen_paths]
                if len(retained) != len(dialog.entries):
                    dialog.set_entries(retained)
            dialog.set_loading(False)
            self.update_live_history()
            if self.close_pending:
                self.try_finish_close()
            elif self.history_next:
                args, self.history_next = self.history_next, None
                self.load_history_picker(*args)
        task.progress.connect(lambda value: task.delivered(accept, value))
        task.error.connect(lambda message: dialog.status.setText(message) if not task.isInterruptionRequested() else None)
        task.finished.connect(finished)
        task.start(QThread.Priority.LowPriority)

    def apply_file_changes(self, changes):
        if not changes:
            return
        changed = {old: new for old, new, _record in changes}
        for key, (signature, path) in list(self.engine.committed.items()):
            if str(path) in changed:
                self.engine.committed[key] = signature, Path(changed[str(path)])
        # Flatten prior file aliases and remove keys whose names are now in use.
        # A -> B -> C -> A must not leave a cycle pointing to missing files.
        for alias, value in list(self.path_aliases.items()):
            if value in changed:
                self.path_aliases[alias] = changed[value]
        for target in changed.values():
            self.path_aliases.pop(target, None)
        self.path_aliases.update({old: new for old, new in changed.items() if old != new})
        self.rebuild_source_links()
        if self.current_path in changed:
            self.current_path = changed[self.current_path]
            self.now_playing.setToolTip(self.current_path)
            self.now_playing.setText(Path(self.current_path).name)
        mime = QApplication.clipboard().mimeData()
        urls = tuple(url.toLocalFile() for url in mime.urls()) if mime else ()
        if self.copied_paths and tuple(map(Path, urls)) == tuple(map(Path, self.copied_paths)):
            by_path = {Path(old): new for old, new in changed.items()}
            updated = tuple(by_path.get(Path(path), path) for path in urls)
            if updated != urls:
                copy_files(updated)
                self.copied_paths = updated
        if self.view_store:
            by_id = {record.id: record for old, _, record in changes if Path(old).parent == self.view_store.folder}
            self.view_store.records = [by_id.get(record.id, record) for record in self.view_store.records]
            if self.history_folder:
                self.display_store(self.view_store)

    def update_live_history(self):
        dialog, store = self.history_dialog, self.engine.store
        if self.engine.shared or not dialog or not store:
            return
        item = basic_entry(store.folder)
        entry = self.engine.experience.entries.get(store.session_id)
        info = entry['data'] if entry else {}
        item.update(count=len(store.records), size_bytes=sum(r.size for r in store.records),
                    session_id=store.session_id, status=tr('未识别'))
        for key in ('name', 'description', 'server_id', 'place_id', 'universe_id'):
            if info.get(key):
                item[key] = info[key]
        item['status'] = {'ready': tr('已识别'), 'pending': tr('获取中'), 'error': tr('待重试')}.get(info.get('status'), tr('未识别'))
        index = dialog.row_paths.get(item['folder'])
        if index is None or dialog.entries[index] != item:
            dialog.append_entries([item])
        limit = dialog.limit_for('experience')
        if item['kind'] == 'experience' and limit and not dialog.loading:
            experiences = [row for row in dialog.entries if row['kind'] == 'experience']
            if len(experiences) > limit:
                recent = sorted(experiences, key=lambda row: (row.get('activity', 0), row['folder']), reverse=True)[:limit]
                dialog.set_entries([row for row in dialog.entries if row['kind'] == 'time'] + recent)

    def update_residual_button(self):
        visible = bool(self.residual_candidates and self.settings.residual_enabled and not self.settings.residual_auto)
        self.residual_button.setVisible(visible)
        self.residual_button.setText(tr('疑似残留 {0} 个', len(self.residual_candidates)))

    def show_residuals(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr('疑似音频缓存残留'))
        dialog.resize(580, 360)
        layout = QVBoxLayout(dialog)
        hint = QLabel(tr('检测到 {0} 个疑似残留音频。重复使用的公共音效也可能符合条件，请按需处理。\n清理所有缓存：请先退出 Roblox，移出 sounds 内的全部文件。\n仅清理疑似残留：核验后隔离这些音频，可能不需要退出 Roblox。\n文件保存在备份目录的 .quarantine，历史备份不会删除。', len(self.residual_candidates)))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        listing = QPlainTextEdit()
        listing.setReadOnly(True)
        listing.setPlainText('\n'.join(tr('{0} · 经历 {1} 次服务器切换', item['name'], item['transitions']) for item in self.residual_candidates))
        layout.addWidget(listing, 1)
        buttons = QHBoxLayout()
        for text, callback in ((tr('清理所有缓存'), self.clean_cache), (tr('仅清理疑似残留'), self.clean_residuals), (tr('忽略'), None)):
            button = QPushButton(text)
            button.clicked.connect(lambda _=False, action=callback: (dialog.accept(), action() if action else None))
            buttons.addWidget(button)
        layout.addLayout(buttons)
        dialog.exec()

    def forget_cleaned(self, names):
        # Intentional cleanup must not look like a Roblox cache/session transition.
        for name in names:
            self.engine.observed.pop(name, None)
            self.engine.committed.pop(name, None)
            self.engine.excluded.pop(name, None)
        self.engine.previous_names.difference_update(names)
        self.engine.latest_names.difference_update(names)
        self.engine.pending_removal = None

    def clean_residuals(self):
        if self.engine.source.resolve() != Path(Settings.defaults(self.documents).source).resolve():
            self.notify_error(tr('清理功能仅用于默认 Roblox sounds 缓存目录，自定义源目录请自行管理。'))
            return
        def action(cancelled):
            moved, logs = self.engine.residual.clean(cancelled)
            self.forget_cleaned(moved)
            return logs, self.engine.residual.candidates()
        def accept(result):
            logs, self.residual_candidates = result
            for message in logs:
                self.log(message)
            self.update_residual_button()
            self.start_scan()
        self.run_io(action, accept, tr('核验并隔离疑似残留…'))

    def apply_hidden_existing(self):
        if self.engine.shared:
            return
        if QMessageBox.question(self, tr('辅助文件显示设置'), tr('将当前隐藏设置应用到备份根目录下的已有会话？仅处理程序生成的 JSON、PNG、ICO。')) != QMessageBox.StandardButton.Yes:
            return
        root, hidden = self.engine.root, self.settings.hide_sidecars
        def action(cancelled):
            count = 0
            for _, folder in list_sessions(root):
                if cancelled():
                    raise InterruptedError(tr('操作已取消'))
                hide_auxiliary(folder, hidden)
                count += 1
            return count
        self.run_io(action, lambda count: self.log(tr('已更新 {0} 个会话的辅助文件显示设置。', count)), tr('更新辅助文件显示设置…'))

    def clean_audio_cache(self):
        def accept(result):
            removed, remaining = result
            self.log(tr('已清理 {0} 试听缓存，剩余 {1}；播放中及待恢复文件保留，正式备份未改动。', size_text(removed), size_text(remaining)))
        self.run_io(lambda stop: self.audio_cache.prune(clear=True, cancelled=stop), accept, tr('清理未使用的试听缓存…'))

    def refresh_history(self):
        if self.shared_history is not None or (self.engine.shared and self.history_folder is None):
            if self.shared_history is not None or not self.monitor_button.isChecked():
                self.refresh_shared_view()
            else:
                self.start_scan()
            return
        if self.history_folder:
            self.model.waveforms.clear()
            self.model.covers.clear()
            self.select_session(str(self.history_folder))
            return
        folder = self.history_folder
        token = self.browse_token
        def action(_):
            return list_sessions(self.engine.root), browse_session(folder) if folder else self.engine.store
        def accept(result):
            self.set_sessions(result[0])
            if token == self.browse_token:
                self.model.waveforms.clear()
                self.model.covers.clear()
                self.display_store(result[1])
        self.run_io(action, accept, tr('刷新会话…'))

    @staticmethod
    def store_index_stamp(store):
        if store:
            try:
                stat = store.path.stat()
                return store.folder, id(store.records), len(store.records), stat.st_mtime_ns, stat.st_ino, stat.st_size
            except OSError:
                pass
        return None

    def display_store(self, store):
        selection = {self.proxy_row(i.row()).get("stable_id", self.proxy_row(i.row())["path"])
                     for i in self.table.selectionModel().selectedRows()}
        snapshot = self.table.scroll_snapshot()
        old_paths = {row.get("stable_id", row["path"]) for row in self.model.rows}
        same_session = not self.view_store or bool(store and self.view_store.session_id == store.session_id)
        self.view_store = store
        self.displayed_index_stamp = None if self.is_shared_view() else self.store_index_stamp(store)
        scope = store.session_id if store else None
        if scope != self.memory_scope_sid:
            self.proxy.clear_collapsed()
            self.memory_scope_sid = scope
            self.memory_cache.retain(set()); self.memory_cache.configure(self.settings.memory_limit_mb)
            if self.memory_task:
                self.memory_task.requestInterruption()
        rows = []
        shared = self.is_shared_view()
        archive_playlists = audio_groups(store) if not shared else {}
        large_first = self.settings.archive_playlist_color_priority == 'large'
        members = self.shared_playlist_colors(store) if shared else {}
        if store:
            for record in store.records:
                row = {key: value for key, value in vars(record).items() if key not in ('options', 'customized', 'comment_state')}
                row.update(name=record.filename, path=str(store.folder / record.filename), stable_id=(store.session_id, record.id))
                if shared:
                    cover, revision = store.cover_paths.get(record.id, ('', 0))
                    row.update(name=store.display_names[record.id], shared=True,
                               experience_cover=str(cover), experience_cover_revision=revision,
                               shared_name_order=store.name_order[record.id], playlists=members[record.id])
                else:
                    row['playlists'] = playlist_colors(record, archive_playlists, large_first)
                rows.append(row)
        self.sync_shared_playlists(store)
        self.model.update_rows(rows)
        if shared and self.current_path:
            playing = next((row for row in rows if row['path'] == self.current_path), None)
            if playing is not None:
                self.update_playing_label(playing)
        self.update_session_label()
        self.sync_play_modes()
        self.sync_performance_scope()
        selection_model = self.table.selectionModel()
        if selection:
            restored = QItemSelection()
            for row, data in enumerate(self.model.rows):
                if data.get('stable_id', data['path']) in selection:
                    index = self.proxy.mapFromSource(self.model.index(row, 0))
                    if index.isValid():
                        restored.select(index, self.proxy.index(index.row(), self.proxy.columnCount() - 1))
            selection_model.select(restored, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        text = tr('{0} 个音频 · {1}', len(rows), size_text(sum((r['size'] for r in rows))))
        if shared:
            text += f" · {store.scope_name}"
        elif store:
            text += f" · {store.folder.parent.name} / {store.folder.name}"
        self.backup_hint.setText(text)
        self.backup_hint.setToolTip(str(store.folder) if store else "")
        self.update_backup_time(store)
        if store and store.warning:
            self.notify_error(store.warning)
        self.apply_filter()
        added = same_session and bool({row.get("stable_id", row["path"]) for row in rows} - old_paths)
        self.table.restore_scroll(snapshot, added)
        self.update_actions()

        self.show_experience()

    def toggle_experience(self, visible):
        self.settings.experience_visible = visible
        self.adapt_layout()
        if visible and self.compact:
            self.tabs.setCurrentIndex(3)
        elif visible:
            self.splitter.setSizes([220, 510, 290])
        elif self.compact:
            self.tabs.setCurrentWidget(self.backup_panel)
        self.show_experience()
        self.save_preferences()

    def show_experience(self):
        store = self.view_store
        data = read_experience(store)
        self.experience_retry.setEnabled(bool(data.get("place_id")) and self.settings.experience_enabled and (self.settings.api_info or self.settings.api_cover))
        shared = self.is_shared_view()
        if not shared and self.settings.experience_cover_fallback:
            stamp = None
            if store:
                try:
                    cover = (store.folder / 'experience.png').stat()
                    stamp = store.session_id, cover.st_mtime_ns, cover.st_size
                except OSError:
                    pass
            if stamp != self.archive_cover_stamp:
                self.archive_cover_stamp = stamp
                self.invalidate_artwork()
        if shared and store.visit_id:
            data = data | store.visit_identity
        folder = store.experience_folder if shared else store.folder if store else None
        self.experience_repair.setEnabled(bool(folder and (folder / "folder.ico").is_file()))
        esc = lambda value: html.escape(str(value or tr('尚未识别')))
        if not store:
            message = self.engine.experience.tracker.message if self.settings.experience_enabled else tr('体验识别已关闭，可在设置中开启。')
            self.experience_text.setHtml(tr('<p>尚无备份会话</p><p>{0}</p><p>开始备份后在这里显示此会话的体验信息。</p>', esc(message)))
            return
        if shared and not folder:
            self.experience_text.setHtml(tr('<p>所有音频</p><p>右键音频可查看它出现过的体验。也可从历史会话打开单个体验。</p>'))
            return
        parts = []
        if data.get('fetched_at'):
            obtained = dt.datetime.fromtimestamp(data['fetched_at']).strftime('%Y-%m-%d %H:%M')
            source = tr('来自缓存') if data.get('cache_hit') else tr('来自 API')
            parts.append(f'<p>{source} · {obtained}</p>')
        if data.get('stale_cache'):
            parts.append(tr('<p>更新失败，暂时显示旧缓存；有效期没有延长。</p>'))
        icon = folder / "experience.png"
        image_tag = ""
        if icon.is_file() and data:
            image_tag = f'<td width="80"><img src="{html.escape(QUrl.fromLocalFile(str(icon)).toString(), quote=True)}" width="72" height="72"></td>'
        parts.append(f"<table cellspacing='0' cellpadding='2'><tr>{image_tag}<td><b>{esc(data.get('name') or tr('等待体验信息'))}</b><br><br>{(tr('历史会话') if self.history_folder or self.shared_history is not None else tr('当前备份会话'))}</td></tr></table>")
        parts.append(tr('<p>Place ID：{0}<br>Universe ID：{1}<br>服务器 ID：<br>{2}</p>', esc(data.get('place_id')), esc(data.get('universe_id')), esc(data.get('server_id'))))
        status = data.get("status")
        now = time.time()
        pending = requested_fields(self.settings, data, folder, now)
        if not self.settings.api_info and not self.settings.api_cover:
            parts.append(tr('<p>API 获取已关闭；本地体验检测和音频备份继续。</p>'))
        if status == 'error':
            reason = data.get('error') or tr('这个旧会话未记录具体失败原因')
            parts.append(tr('<p>获取失败：{0}</p>', html.escape(str(reason)).replace('\n', '<br>')))
            counts = [retry_state(self.settings, data, field, now)[0] for field in pending]
            if self.settings.experience_auto_retry and counts:
                if min(counts) > self.settings.experience_retry_limit:
                    parts.append(tr('<p>已达到自动重试上限（{0} 次）。可手动重新获取。</p>', self.settings.experience_retry_limit))
                else:
                    parts.append(tr('<p>自动重试间隔为 {0} 秒，限流时会延长。</p>', self.settings.experience_retry_seconds))
            elif self.settings.api_info or self.settings.api_cover:
                parts.append(tr('<p>可手动重新获取。</p>'))
        elif pending:
            parts.append(tr('<p>等待获取缺少或已过期的体验资料…</p>'))
        elif status == 'ready':
            parts.append(tr('<p>体验信息已保存。</p>'))
        elif not data.get('place_id') and (self.settings.api_info or self.settings.api_cover):
            parts.append(tr('<p>此会话尚无可靠的体验记录；不会用其他游戏的信息补写。</p>'))
        if data.get("decoration_error"):
            parts.append(tr('<p>目录更新待重试：{0}</p>', esc(data['decoration_error'])))
        if store.layout.get('mode') == 'experience':
            parts.append(tr('<p>体验音频库 · {0} 次进入<br>服务器 ID 表示最近一次进入，完整记录在历史菜单中。</p>', store.layout.get('visits', 0)))
            if data.get('update_available'):
                parts.append(tr('<p>体验资料有更新；可在历史菜单中选择应用到目录、文件名或元数据。</p>'))
        if data.get("description"):
            parts.append("<hr><p>" + esc(data["description"]).replace("\n", "<br>") + "</p>")
        # Refresh only changed HTML so a periodic scan does not reset the user's scroll.
        content = "".join(parts)
        if self.experience_text.property("content") != content:
            position = self.experience_text.verticalScrollBar().value()
            self.experience_text.setHtml(content)
            self.experience_text.setProperty("content", content)
            self.experience_text.verticalScrollBar().setValue(position)

    def experience_result(self, result):
        engine = self.engine
        def accept(store):
            if store and self.engine is engine and store.layout.get('mode') == 'shared_identity':
                if engine.store and engine.shared and engine.shared.key:
                    engine.store.revision = None
                if self.is_shared_view():
                    self.refresh_shared_view()
                return
            if store and self.view_store and store.session_id == self.view_store.session_id:
                self.show_experience()
            if store and self.history_dialog:
                self.history_dialog.cover_cache.pop(str(store.folder), None)
                self.history_dialog.cover_timer.start()
            self.update_live_history()
        self.run_io(lambda _: engine.experience.apply_result(result), accept, tr('保存体验信息…'), foreground=False)

    def retry_experience(self):
        if not self.view_store:
            return
        store, engine = self.view_store, self.engine
        if self.is_shared_view():
            if not store.experience_folder:
                return
            store = self.shared_catalogue().identity_store(store.key)
        def accept(jobs):
            self.experience_client.offer(jobs)
            self.show_experience()
        self.run_io(lambda _: engine.experience.retry(store), accept, tr('重新获取此会话的体验信息…'))

    def repair_experience(self):
        if self.view_store:
            folder = self.view_store.experience_folder if self.is_shared_view() else self.view_store.folder
            if not folder:
                return
            self.run_io(lambda _: repair_folder_icon(folder), lambda _: self.log(tr('文件夹图标已修复；资源管理器缓存可能需要刷新。')), tr('修复文件夹图标…'))

    def apply_filter(self, *_):
        if not hasattr(self, "proxy"):
            return
        playlist = self.shared_playlist.currentData() or ''
        self.proxy.apply(self.search.text(), self.format_combo.currentText(), playlist)
        self.empty_label.setVisible(self.proxy.rowCount() == 0)
        self.empty_label.setText(tr('没有匹配的音频') if self.model.rows else tr('尚无备份音频 · 等待缓存出现，或选择历史会话'))
        self.schedule_covers()

    def update_backup_time(self, store, records=None):
        if records is None:
            self._backup_latest = None
        for record in records if records is not None else (store.records if store else []):
            try:
                value = dt.datetime.fromisoformat(record.backed_at).astimezone()
                if self._backup_latest is None or value > self._backup_latest:
                    self._backup_latest = value
            except (ValueError, TypeError, OverflowError, OSError):
                continue
        self.last_backup_label.setVisible(bool(store and store.records))
        self.last_backup_label.setText(tr('最后备份：{0}', self._backup_latest.strftime('%Y-%m-%d_%H-%M-%S'))
                                      if self._backup_latest else tr('最后备份时间：未记录'))
        self.last_backup_label.setToolTip(tr('最后一个音频在 {0} 备份', self._backup_latest.strftime('%Y-%m-%d_%H-%M-%S'))
                                         if self._backup_latest else tr('最后备份时间：未记录'))

    def proxy_row(self, row):
        return self.model.rows[self.proxy.mapToSource(self.proxy.index(row, 0)).row()]

    def selected_paths(self):
        if not hasattr(self, "table"):
            return []
        return [path for index in self.table.selectionModel().selectedRows()
                if (path := self.proxy_row(index.row())['path'])]

    def update_actions(self, *_):
        if hasattr(self, "copy_action"):
            enabled = bool(self.selected_paths())
            self.copy_action.setEnabled(enabled)
            self.export_action.setEnabled(enabled)
            self.detailed_selected_action.setEnabled(enabled)
        shared = self.is_shared_view()
        self.shared_import_action.setVisible(self.engine.shared is not None)
        self.shared_import_details_action.setVisible(self.engine.shared is not None)
        self.shared_diagnose_action.setVisible(self.engine.shared is not None)
        timed = self.settings.backup_layout == 'time'
        self.new_button.setVisible(timed)
        self.new_session_action.setVisible(timed)
        self.add_group_button.setEnabled(bool(self.view_store and not self.group_edit_busy()))
        historical = bool(self.history_folder and self.view_store)
        for action in self.legacy_more:
            action.setVisible(historical and not shared)
        self.playlist_history_separator.setVisible(bool(historical or shared or
            (self.view_store and self.view_store.layout.get('mode') == 'experience')))
        menu = self.history_more_button.menu()
        for action in list(menu.actions()):
            if action.property('library_action'):
                menu.removeAction(action); action.deleteLater()
        if self.view_store and self.view_store.layout.get('mode') == 'experience':
            for label, callback in (('应用体验资料更新', self.update_library), ('查看进入记录', self.visits_library),
                                    ('建立还原点', self.checkpoint_library), ('回退版本', self.restore_library), ('恢复收录', self.resume_library), ('音频黑名单', self.manage_blacklist)):
                action = menu.addAction(tr(label), callback); action.setProperty('library_action', True)
        if shared:
            actions = [('全局黑名单', lambda: self.shared_blacklist(True))]
            if self.view_store.key:
                actions += [('体验黑名单', lambda: self.shared_blacklist(False))]
            for label, callback in actions:
                menu.addAction(tr(label), callback).setProperty('library_action', True)
        self.history_more_button.setVisible(self.view_store is not None)
        self.history_more_button.setEnabled(bool(self.view_store and not self.group_edit_busy()))
        ready = self.current_path is not None
        self.play_button.setEnabled(ready or bool(self.selected_paths()))
        self.previous_button.setEnabled(any(row["path"] for row in self.model.rows))
        self.next_button.setEnabled(self.previous_button.isEnabled())
        self.media_controls.update()

    def file_clicked(self, index):
        if QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            return
        row = self.proxy_row(index.row())
        if row.get('group_header'):
            self.toggle_group(row['group_id'])
            return
        if len(self.selected_paths()) != 1:
            return
        path = row["path"]
        now = time.monotonic()
        if self.last_clicked[0] == path and now - self.last_clicked[1] < QApplication.doubleClickInterval() / 1000:
            return
        self.last_clicked = (path, now)
        self.play_path(path)
        self.locate_source(row)

    def source_target(self, source):
        committed = self.engine.committed.get(source['name'])
        if committed and source.get('backup_path') and committed[0] == source.get('source_signature'):
            return committed[1]
        return None

    def rebuild_source_links(self):
        links = defaultdict(list)
        for index, row in enumerate(self.source_model.rows):
            target = self.source_target(row)
            if target is not None:
                links[target].append(index)
        self.source_links = links

    def backup_row(self, path):
        index = self.model.row_for_path(path) if path else -1
        return self.model.rows[index] if index >= 0 else None

    def locate_source(self, row):
        target = Path(row['path'])
        matches = [(i, source) for i in self.source_links.get(target, ())
                   if self.source_target(source := self.source_model.rows[i]) == target]
        if not matches:
            self.source_table.clearSelection()
            return
        # A backup may have several source aliases in this visit. Preserve the
        # current alias, otherwise prefer its original name and then the newest.
        current = self.source_proxy.mapToSource(self.source_table.currentIndex()).row()
        i, _ = max(matches, key=lambda match: (match[0] == current,
                   match[1]['name'] == row.get('original_name'), match[1].get('created_ns', 0)))
        index = self.source_proxy.mapFromSource(self.source_model.index(i, 0))
        self.source_table.selectRow(index.row())
        self.source_table.scrollTo(index)

    def source_clicked(self, index):
        source_index = self.source_proxy.mapToSource(index)
        target = self.source_target(self.source_model.rows[source_index.row()])
        if target is None:
            self.table.clearSelection()
            return
        i = self.model.row_for_path(target)
        if i < 0:
            self.table.clearSelection()
            return
        row = self.model.rows[i]
        selected = self.shared_playlist.currentData()
        memberships = {pid for pid, _, _ in row.get('playlists', ()) if pid is not None}
        if selected and selected not in (memberships or {UNASSIGNED_PLAYLIST}):
            self.shared_playlist.setCurrentIndex(0)
        index = self.proxy.mapFromSource(self.model.index(i, 0))
        if index.isValid():
            if self.compact:
                self.tabs.setCurrentWidget(self.backup_panel)
            self.table.selectRow(index.row())
            self.table.scrollTo(index)
        else:
            self.table.clearSelection()

    def update_playing_label(self, row):
        filename = Path(self.current_path).name
        name = row.get('name') if row.get('shared') else ''
        title = f'{name} ({filename})' if name and name != filename else filename
        self.now_playing.setText(title)
        self.now_playing.setToolTip(title + '\n' + self.current_path if name else self.current_path)

    def play_path(self, path, request_id=None):
        if request_id is None:
            self.play_request_id += 1
            request_id = self.play_request_id
            self.defer_history_usage()
        if request_id != self.play_request_id or self.close_pending:
            return
        if self.files_mutating or self.scan_renaming:
            self.preview_waiting = True
            QTimer.singleShot(60, lambda: self.play_path(self.path_aliases.get(str(path), str(path)), request_id))
            return
        self.preview_waiting = False
        if self.memory_task:
            self.memory_task.requestInterruption()
        if self.current_path == path and self.current_cache_path and self.player.path == self.current_cache_path and self.player.state in ("playing", "paused"):
            self.retry_wave_preview()
            self.player.toggle()
            return
        if not Path(path).is_file():
            self.notify_error(tr('音频文件已不存在，请刷新列表。'))
            return
        self.current_path = str(path)
        self.current_cache_path = None
        self.current_audio_key = None
        self.current_art_key = None
        record = self.backup_row(self.current_path) or {}
        self.update_playing_label(record)
        self.external_button.setEnabled(True)
        art = None
        if record:
            self.current_audio_key = self.model.cover_key(record)
            icon = self.model.covers.get(self.current_audio_key)
            if icon is not None:
                art = icon.pixmap(192, 192)
                self.current_art_key = self.current_audio_key
        self.set_playing_artwork(art)
        self.wave.clear()
        duration = record.get('duration', 0) or 0
        self.wave.set_duration(duration)
        self.wave_ready = False
        cached_peaks = self.model.waveforms.get(self.current_audio_key)
        if cached_peaks is not None and len(cached_peaks):
            self.wave.set_data(cached_peaks, duration)
        self.clock_label.setText(f"{duration_text(0)} / {duration_text(duration)}")
        self.play_button.setText(tr('播放'))
        self.preview_seek = 0
        if self.list_wave_task:
            self.list_wave_task.requestInterruption()
        if self.cover_task:
            self.cover_task.requestInterruption()
        self.player.unload()
        self.wave_token += 1
        token = self.wave_token
        self.wave_pending = None
        if self.wave_task:
            self.wave_task.requestInterruption()
        expected = record.get('sha256', '')
        audio_hash = record.get('source_sha256', '')
        def prepared(result):
            snapshot, error, pcm = result
            if snapshot is None:
                if error and token == self.wave_token and not self.close_pending:
                    self.wave.clear(tr('无法载入试听缓存 · 可重试播放'))
                    self.notify_error(error)
                return
            if token != self.wave_token or self.close_pending:
                snapshot.release()
                return
            self.current_cache_path = str(snapshot.path)
            self.player.load(snapshot.path, snapshot, pcm, duration=duration, position=self.preview_seek,
                             loop=self.play_mode.currentData() == 'one')
            if self.settings.memory_playback and pcm is None:
                with self.memory_cache.lock:
                    self.memory_cache.attempted.discard(audio_hash or snapshot.digest)
                self.memory_timer.start(150)
            self.wave_pending = (str(snapshot.path), token, audio_hash or snapshot.digest)
            if not self.wave_task:
                self.start_wave()
        def prepare(cancelled):
            stop = lambda: cancelled() or token != self.wave_token
            try:
                snapshot = self.audio_cache.acquire_audio(path, stop, expected, audio_hash)
                pcm = None
                if self.settings.memory_playback:
                    # A RAM miss starts streaming immediately; background warming
                    # must never make the first click wait for a complete decode.
                    pcm = self.memory_cache.get(audio_hash or snapshot.digest)
                return snapshot, "", pcm
            except InterruptedError:
                return None, "", None
            except (OSError, ValueError) as exc:
                return None, str(exc), None
        def launch():
            if token != self.wave_token or self.close_pending:
                return
            task = Task(prepare, self)
            self.play_prepare_task = task
            task.result.connect(prepared)
            task.error.connect(lambda message: self.notify_error(message) if token == self.wave_token and not self.close_pending else None)
            def finished():
                self.play_prepare_task = None
                task.deleteLater()
                if self.close_pending:
                    self.try_finish_close()
                elif self.play_prepare_next:
                    next_action, self.play_prepare_next = self.play_prepare_next, None
                    next_action()
                else:
                    self.schedule_covers()
            task.finished.connect(finished)
            task.start()
        if self.play_prepare_task:
            self.play_prepare_task.requestInterruption()
            self.play_prepare_next = launch
        else:
            launch()
        self.update_actions()

    def start_wave(self):
        if not self.wave_pending or self.close_pending:
            return
        path, token, audio_hash = self.wave_pending
        self.wave_pending = None
        def action(cancelled):
            with self.audio_cache.pin(path, cancelled) as snapshot:
                return waveform(snapshot.path, self.profile / "wave-cache", cancelled, include_cover=False, content_hash=snapshot.digest, audio_hash=audio_hash)
        task = Task(action, self)
        self.wave_task = task
        task.operation_label = 'Player waveform: ' + str(path)
        def accept(result):
            if token != self.wave_token:
                return
            peaks, duration, cover = result
            self.wave_ready = True
            self.wave.set_data(peaks, duration)
            if cover:
                image = QPixmap.fromImage(decode_cover(cover))
                if not image.isNull():
                    self.set_playing_artwork(image)
        def error(message):
            if token == self.wave_token and not self.close_pending:
                self.wave.message = tr('波形加载已停止 · 点击音频可重试') if task.isInterruptionRequested() else tr('无法生成波形 · 可使用系统播放器打开')
                self.wave.update()
                self.log(message)
        task.result.connect(accept)
        task.error.connect(error)
        task.finished.connect(self.wave_finished)
        task.start()

    def seek_preview(self, seconds):
        if self.current_cache_path:
            self.player.seek(seconds)
        elif self.current_path:
            self.preview_seek = seconds
            self.clock_label.setText(f"{duration_text(seconds)} / {duration_text(self.wave.duration)}")

    def wave_finished(self):
        task, self.wave_task = self.wave_task, None
        task.deleteLater()
        if self.close_pending:
            self.try_finish_close()
        elif self.wave_pending:
            self.start_wave()
        elif self.settings.list_waveforms:
            self.list_wave_timer.start(0)

    def player_changed(self, state, position, duration):
        if self.current_path and (self.current_cache_path is None or self.player.path != self.current_cache_path):
            return
        self.media_controls.update(state)
        self.play_button.setText(tr('暂停') if state == "playing" else tr('播放'))
        if duration:
            self.wave.set_duration(duration)
        self.wave.set_position(position)
        self.clock_label.setText(f"{duration_text(self.wave.position)} / {duration_text(duration or self.wave.duration)}")

    def play_pause(self):
        if isinstance(QApplication.focusWidget(), QLineEdit):
            return
        if self.current_path:
            if self.current_cache_path:
                self.retry_wave_preview()
                self.player.toggle()
            else:
                self.play_path(self.current_path)
        elif self.selected_paths():
            self.play_path(self.selected_paths()[0])

    def retry_wave_preview(self):
        if (self.current_cache_path and not self.wave_task and not self.close_pending
                and (not self.wave_ready or not len(self.wave.peaks))):
            row = self.backup_row(self.current_path) or {}
            self.wave.message = tr('正在加载波形…'); self.wave.update()
            self.wave_pending = (self.current_cache_path, self.wave_token, row.get('source_sha256') or Path(self.current_cache_path).stem)
            self.start_wave()

    def release_player(self):
        self.play_request_id += 1
        self.preview_waiting = False
        self.play_prepare_next = None
        if self.play_prepare_task:
            self.play_prepare_task.requestInterruption()
        self.player.unload()
        self.current_path = None
        self.current_cache_path = None
        self.current_audio_key = None
        self.current_art_key = None
        self.wave_token += 1
        self.wave_pending = None
        if self.wave_task:
            self.wave_task.requestInterruption()
        self.now_playing.setText(tr('未选择音频'))
        self.set_playing_artwork(None)
        self.external_button.setEnabled(False)
        self.wave_ready = False
        self.wave.clear(tr('单击一个备份音频，开始试听'))
        self.update_actions()

    def set_playing_artwork(self, pixmap):
        if pixmap is not None and not pixmap.isNull():
            self.cover.setPixmap(pixmap.scaled(42, 42, Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation))
        else:
            self.cover.setText(tr('声'))
        self.media_controls.set_artwork(pixmap)

    def sync_play_modes(self):
        entries = [('stop', '播完停止', '播完停止'), ('list', '顺序播放', '顺序'),
                   ('one', '单曲循环', '单曲循环'), ('all', '全部循环', '全部循环')]
        if self.shared_playlist.currentData():
            entries += [('group_loop', '歌单循环', '歌单循环'), ('group_list', '歌单顺序', '按歌单顺序')]
        labels = [tr(short if self.player_controls_compact else full) for _, full, short in entries]
        mode = self.settings.play_mode
        if len(entries) == 4:
            mode = {'group_loop': 'all', 'group_list': 'list'}.get(mode, mode)
        with QSignalBlocker(self.play_mode):
            if [self.play_mode.itemText(i) for i in range(self.play_mode.count())] != labels:
                self.play_mode.clear()
                for label, (value, full, _) in zip(labels, entries):
                    self.play_mode.addItem(label, value)
                    self.play_mode.setItemData(self.play_mode.count() - 1, tr(full), Qt.ItemDataRole.ToolTipRole)
            self.play_mode.setCurrentIndex(max(0, self.play_mode.findData(mode)))
        self.play_mode.setToolTip(self.play_mode.currentData(Qt.ItemDataRole.ToolTipRole) or '')

    def apply_preview_speed(self, *_):
        self.player.set_playback_speed(self.speed_box.speed, self.speed_pitch.isChecked())

    def play_mode_changed(self, *_):
        self.play_mode.setToolTip(self.play_mode.currentData(Qt.ItemDataRole.ToolTipRole) or '')
        self.settings.play_mode = self.play_mode.currentData() or 'stop'
        self.player.set_loop(self.settings.play_mode == 'one')
        self.save_preferences()

    def playback_sort_value(self, row):
        column = max(0, self.proxy.sortColumn())
        if column == 0 and self.is_shared_view():
            return self.model.rows[row]['shared_name_order']
        value = self.model.index(row, column).data(Qt.ItemDataRole.UserRole)
        return value.casefold() if isinstance(value, str) else value

    def playback_order(self, mode):
        return [row for row, _ in self.shared_playback_entries(mode)]

    def play_neighbor(self, direction, wrap=True):
        mode = self.play_mode.currentData()
        entries = self.shared_playback_entries(mode)
        playlist = [row for row, _ in entries]
        if not playlist:
            return
        paths = [self.model.rows[i]['path'] for i in playlist]
        if not wrap and self.current_path not in paths:
            return
        current = paths.index(self.current_path) if self.current_path in paths else (-1 if direction > 0 else len(paths))
        target = current + direction
        if not wrap and not 0 <= target < len(paths):
            return
        target %= len(paths)
        row = playlist[target]
        if mode in ('all', 'list') and self.shared_playlist.currentData():
            self.follow_shared_playback_playlist(entries[target][1], row)
        group = self.model.rows[row].get('group_id', '')
        if self.proxy.group_collapsed(group):
            self.toggle_group(group)
        index = self.proxy.mapFromSource(self.model.index(row, 0))
        if index.isValid():
            self.table.selectRow(index.row())
            self.table.scrollTo(index)
        if paths[target] == self.current_path and self.current_cache_path:
            self.player.seek(0)
            self.player.command('resume')
        else:
            self.play_path(paths[target])

    def play_finished(self):
        mode = self.play_mode.currentData()
        if mode in ('list', 'group_list'):
            self.play_neighbor(1, wrap=False)
        elif mode in ('all', 'group_loop'):
            self.play_neighbor(1)

    def open_current_external(self):
        if self.current_path:
            self.open_external_path(self.current_path)

    def open_external_path(self, path):
        try:
            self.player.stop()
            open_external(path)
        except Exception as exc:
            self.notify_error(str(exc))

    def context_menu(self, point):
        index = self.table.indexAt(point)
        if index.isValid() and not self.table.selectionModel().isRowSelected(index.row(), index.parent()):
            self.table.selectRow(index.row())
        paths = self.selected_paths()
        if not paths:
            return
        menu = QMenu(self)
        if self.is_shared_view():
            return self.shared_context_menu(menu, point, paths)
        menu.addAction(tr('删除选中的音频…'), self.delete_selected)
        menu.addAction(tr('还原选中音频的元数据…'), self.restore_metadata)
        self.add_group_move_menu(menu)
        menu.addSeparator()
        menu.addAction(tr('复制文件'), self.copy_selected)
        menu.addAction(tr('复制路径文本'), self.copy_paths)
        menu.addAction(tr('快速另存为选中的音频'), lambda: self.export_files(False))
        menu.addAction(tr('另存为选中的音频(详细)'), lambda: self.export_detailed(False))
        if len(paths) == 1:
            menu.addSeparator()
            menu.addAction(tr('查看音频信息…'), lambda: self.show_audio_information(paths[0]))
            menu.addAction(tr('手动重命名…'), self.rename_selected_manual)
            menu.addAction(tr('查看完整注释…'), lambda: self.show_full_comment(paths[0]))
            menu.addAction(tr('使用系统播放器打开'), lambda: self.open_external_path(paths[0]))
            menu.addAction(tr('打开文件所在位置'), lambda: self.reveal(paths[0]))
        menu.exec(self.table.viewport().mapToGlobal(point))

    def show_full_comment(self, path):
        # Read the formal tagged backup, not the original audio used for playback.
        # Serialized with directory/tag operations; cache pin protects the snapshot.
        def read(cancelled):
            from .comments import read_comments
            resolved = str(path)
            seen = set()
            while resolved not in seen:
                seen.add(resolved)
                if resolved in self.path_aliases:
                    resolved = self.path_aliases[resolved]
                elif str(Path(resolved).parent) in self.path_aliases:
                    resolved = str(Path(self.path_aliases[str(Path(resolved).parent)]) / Path(resolved).name)
                else:
                    break
            with self.audio_cache.acquire(Path(resolved), cancelled) as snapshot:
                values = read_comments(snapshot.path)
                if cancelled():
                    raise InterruptedError(tr('操作已取消'))
                return resolved, values
        def show(result):
            if self.close_pending:
                return
            resolved, values = result
            dialog = QDialog(self)
            dialog.setWindowTitle(tr('完整注释'))
            dialog.resize(620, 440)
            layout = QVBoxLayout(dialog)
            name = QLabel(Path(resolved).name)
            name.setWordWrap(True)
            name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            layout.addWidget(name)
            editor = QPlainTextEdit()
            editor.setReadOnly(True)
            editor.setPlaceholderText(tr('此音频没有注释。'))
            text = '\n\n'.join(values)
            editor.setPlainText(text)
            layout.addWidget(editor, 1)
            count = QLabel(tr('{0} 条注释 · {1} 个字符', len(values), len(text)))
            count.setObjectName('muted')
            layout.addWidget(count)
            buttons = QHBoxLayout()
            copy = QPushButton(tr('复制完整注释'))
            copy.setEnabled(bool(text))
            copy.clicked.connect(lambda: QApplication.clipboard().setText(text))
            buttons.addWidget(copy)
            buttons.addStretch()
            close = QPushButton(tr('关闭'))
            close.clicked.connect(dialog.accept)
            buttons.addWidget(close)
            layout.addLayout(buttons)
            self.comment_dialogs.append(dialog)
            def finished(_):
                if dialog in self.comment_dialogs:
                    self.comment_dialogs.remove(dialog)
                dialog.deleteLater()
            dialog.finished.connect(finished)
            dialog.show()
        self.run_io(read, show, tr('读取完整注释…'))

    def copy_selected(self):
        if isinstance(QApplication.focusWidget(), QLineEdit):
            QApplication.focusWidget().copy()
            return
        if self.is_shared_view():
            return self.shared_transfer(False, True)
        if self.settings.advanced_copy:
            return self.archive_transfer(clipboard=True)
        self.copy_archive_files(self.selected_paths())

    def update_clipboard_references(self):
        if self.close_pending or not self.clipboard_exports.root.is_dir():
            return
        mime = QApplication.clipboard().mimeData()
        self.clipboard_exports.update([url.toLocalFile() for url in mime.urls() if url.isLocalFile()] if mime else [])

    def prune_clipboard_exports(self):
        if self.close_pending or self.io_task or self.io_queue or not self.clipboard_exports.root.is_dir():
            return
        self.update_clipboard_references()
        self.run_io(self.clipboard_exports.prune, lambda _: None, self.status_label.text(), foreground=False)

    def copy_archive_files(self, paths):
        paths = tuple(map(str, paths))
        try:
            copy_files(paths)
            self.copied_paths = paths
            self.status_label.setText(tr('已复制 {0} 个文件，可在资源管理器粘贴', len(paths)))
            return True
        except Exception as exc:
            self.notify_error(str(exc))
            return False

    def copy_paths(self):
        QApplication.clipboard().setText("\n".join(self.selected_paths()))

    def reveal(self, path):
        try:
            reveal_file(path)
        except Exception as exc:
            self.notify_error(str(exc))

    def new_session(self):
        def accept(store):
            self.live_folder = store.folder
            if self.history_folder is None and self.shared_history is None:
                self.display_store(store)
            self.last_session_refresh = 0
            self.log(tr('已新建会话：{0}', store.folder))
            self.update_live_history()
        self.run_io(lambda _: self.engine.new_session(), accept, tr('创建新会话…'))

    def toggle_monitor(self, value):
        self.monitor_button.setText(tr('备份已开启') if value else tr('备份已暂停'))
        self.log(tr('已开启备份') if value else tr('已暂停新备份，列表和试听仍可使用；已开始的复制会安全完成。'))
        if not value:
            self.timer.stop()
            self.experience_timer.stop()
            self.experience_client.cancel()
            if self.scanning and self.io_task:
                self.io_task.requestInterruption()
            def pause(_):
                self.engine.pause()
                self.engine.residual.save()
                for entry in self.engine.experience.entries.values():
                    entry['inflight'] = False
            self.run_io(pause, lambda _: self.status_label.setText(tr('备份已暂停')), foreground=False)
        else:
            self.timer.start()
            self.experience_timer.start()
            # Serialize resume behind a scan that is still safely finishing.
            self.run_io(lambda _: None, lambda _: QTimer.singleShot(0, self.start_scan), foreground=False)

    def rebuild_current(self):
        if self.engine.shared:
            self.notify_error(tr('共享库索引记录体验关联。请使用完整性检查验证原件。'))
            return
        if self.browse_task:
            self.notify_error(tr('请等待历史会话加载完成后再重建索引。'))
            return
        folder = self.history_folder or (self.view_store.folder if self.view_store else None)
        if folder is None:
            self.notify_error(tr('请先选择一个会话。'))
            return
        def accept(store):
            if self.engine.store and self.engine.store.folder == folder:
                self.engine.store = store
                self.engine.committed.clear()
            if (self.history_folder or self.live_folder) == folder:
                self.display_store(store)
            self.log(tr('索引已重建：{0} 个音频；音频文件未改写。', len(store.records)))
        self.run_io(lambda cancelled: rebuild_index(folder, cancelled), accept, tr('读取旧标记并重建 JSON 索引…'))

    def verify_current(self):
        if not self.view_store:
            return
        folder = self.view_store.folder
        def accept(result):
            count, issues = result
            message = tr('通过校验：{0} 个\n需要检查：{1} 个', count, len(issues))
            for issue in issues:
                self.log(issue)
            QMessageBox.information(self, tr('完整性检查'), message + ("\n\n" + "\n".join(issues[:10]) if issues else ""))
        if self.is_shared_view():
            view, library = self.view_store, self.shared_catalogue()
            self.run_io(lambda cancelled: library.verify(view, cancelled), accept, tr('检查文件完整性…'))
        else:
            self.run_io(lambda cancelled: verify_session(folder, cancelled), accept, tr('检查文件完整性…'))

    def open_settings(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            updated = replace(self.settings, source=dialog.source.text().strip(), backup_root=dialog.root.text().strip(),
                              scan_ms=dialog.interval.value(), auto_session=dialog.auto.isChecked(),
                              experience_enabled=dialog.experience_enabled.isChecked(),
                              experience_language=dialog.language.currentData(), roblox_logs=dialog.logs_path.text().strip(),
                              experience_auto_retry=dialog.auto_retry.isChecked(), experience_retry_seconds=dialog.retry_seconds.value(),
                              experience_retry_limit=dialog.retry_limit.value(), experience_retry_reset=dialog.retry_reset.currentData())
            updated.backup_layout = dialog.backup_layout.currentData()
            updated.shared_appearance = dialog.shared_appearance.currentData()
            updated.shared_playlist_color_priority = dialog.shared_playlist_priority.currentData()
            updated.archive_playlist_color_priority = dialog.archive_playlist_priority.currentData()
            updated.advanced_copy = dialog.advanced_copy.isChecked()
            for key, panel in dialog._loaded_transfer.items():
                setattr(updated, key, panel.options())
            updated.restore_enabled = dialog.restore_enabled.isChecked()
            updated.restore_count = dialog.restore_count.value()
            updated.api_info = dialog.api_info.isChecked(); updated.api_cover = dialog.api_cover.isChecked()
            updated.auto_update_info = dialog.auto_update_info.isChecked()
            updated.auto_update_cover = dialog.auto_update_cover.isChecked()
            for key, box in dialog.update_boxes.items():
                setattr(updated, key, box.isChecked() and dialog.update_auto.isChecked())
            updated.update_icon = dialog.update_icon.isChecked()
            proxy = dialog.proxy_settings()
            for key in ('proxy_mode', 'proxy_type', 'proxy_host', 'proxy_port', 'proxy_user', 'proxy_password'):
                setattr(updated, key, getattr(proxy, key))
            updated.waveform_loading = dialog.waveform_loading.currentData()
            updated.cover_loading = dialog.cover_loading.currentData()
            updated.experience_cover_fallback = dialog.experience_cover_fallback.isChecked()
            updated.memory_playback = dialog.memory_playback.isChecked()
            updated.memory_limit_mb = dialog.memory_limit_mb.value()
            updated.audio_cache_mb = dialog.cache_mb.value()
            updated.experience_cache_hours = dialog.experience_hours.value()
            updated.ui_language = dialog.ui_language.currentData()
            updated.auto_scroll = dialog.auto_scroll.isChecked()
            updated.register_smtc = dialog.register_smtc.isChecked()
            updated.history_days = dialog.history_days.currentData()
            updated.history_experiences = dialog.history_experiences.currentData()
            updated.history_storage_auto = dialog.history_storage_auto.isChecked()
            updated.residual_enabled = dialog.residual_enabled.isChecked()
            updated.residual_auto = dialog.residual_auto.isChecked()
            updated.hide_sidecars = dialog.hide_sidecars.isChecked()
            updated.filename_mode = dialog.filename_mode.currentData()
            updated.metadata_enabled = dialog.metadata_enabled.isChecked()
            updated.metadata_fields = {key: mode.currentData() for key, (box, mode) in dialog.tag_fields.items() if box.isChecked()}
            updated.comment_parts = [key for key, box in dialog.comment_boxes.items() if box.isChecked()]
            updated.backup_auto_start = dialog.backup_auto_start.isChecked()
            self.apply_settings(updated)

    def apply_settings(self, settings):
        try:
            if settings.backup_layout in ('experience', 'shared') and not settings.experience_enabled:
                raise ValueError(tr('按体验分类需要开启体验检测。'))
            if not settings.source or not settings.backup_root:
                raise ValueError(tr('源目录和备份目录不能为空。'))
            engine = BackupEngine(settings.source, settings.backup_root, settings.auto_session)
            engine.experience = ExperienceArchive(replace(settings))
            engine.audio_cache = self.audio_cache
            self.configure_engine(engine, settings)
        except Exception as exc:
            self.notify_error(str(exc))
            return
        def accept(_):
            unchanged = (settings.source, settings.backup_root, settings.backup_layout) == (self.settings.source, self.settings.backup_root, self.settings.backup_layout)
            fallback_changed = settings.experience_cover_fallback != self.settings.experience_cover_fallback
            playlist_color_changed = settings.archive_playlist_color_priority != self.settings.archive_playlist_color_priority
            self.settings = settings
            if fallback_changed:
                self.archive_cover_stamp = None
                self.invalidate_artwork()
                self.set_playing_artwork(None)
            self.sync_play_modes()
            self.media_controls.failed = False
            self.memory_cache.configure(settings.memory_limit_mb)
            self.sync_performance_scope()
            self.audio_cache.limit_bytes = settings.audio_cache_mb * 1024 ** 2
            self.experience_client.disk_cache.hours = settings.experience_cache_hours
            self.experience_client.cancel()
            self.experience_client.configure_proxy(settings)
            self.list_wave_action.setChecked(settings.list_waveforms)
            if unchanged:
                self.engine.options = policy(settings)
                if self.engine.library:
                    self.engine.library.settings = settings
                self.engine.residual.enabled = settings.residual_enabled and not self.engine.shared
                if self.engine.shared:
                    self.engine.shared.appearance = settings.shared_appearance
                    self.refresh_shared_view()
                elif playlist_color_changed and not self.browse_task:
                    self.display_store(self.view_store)
                self.engine.auto_session = settings.auto_session
                self.engine.experience.configure(replace(settings))
                # Requests were cancelled even when only the retry interval changed.
                for entry in self.engine.experience.entries.values():
                    entry["inflight"] = False
            else:
                self.engine = engine
                self.history_folder = self.live_folder = None
                self.shared_history = self.shared_playlist_scope = None
                if self.shared_history_dialog:
                    self.shared_history_dialog.close()
                self.browse_token += 1
                self.display_store(None)
                self.set_sessions([])
                if self.history_dialog:
                    self.history_dialog.set_entries([])
                    self.load_history_picker()
            self.table.follow_enabled = self.source_table.follow_enabled = settings.auto_scroll
            self.update_residual_button()
            self.update_actions()
            if self.history_dialog:
                self.history_dialog.set_limits(settings.history_days, settings.history_experiences)
                if self.history_dialog.isVisible():
                    self.load_history_picker(force=True)
            if self.shared_history_dialog:
                self.shared_history_dialog.set_limits(settings.history_days, settings.history_experiences)
                if self.shared_history_dialog.isVisible():
                    self.load_shared_history(force=True)
            self.timer.setInterval(settings.scan_ms)
            self.last_session_refresh = 0
            self.settings.save(self.profile)
            self.adapt_layout()
            self.show_experience()
            self.log(tr('设置已保存，下次扫描使用新设置。'))
        self.run_io(lambda _: self.engine.library.finish() if self.engine.library else None, accept, tr('应用设置…'))

    def import_legacy_settings(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('选择旧版 config.json'), "", "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            updated = replace(self.settings, backup_root=str(data.get("backup_path", self.settings.backup_root)),
                              scan_ms=max(500, min(30000, int(data.get("scan_interval", 3000)))),
                              play_mode="one" if data.get("loop_playback", False) else "stop")
            self.play_mode.setCurrentIndex(self.play_mode.findData(updated.play_mode))
            self.apply_settings(updated)
        except Exception as exc:
            self.notify_error(tr('旧设置无法导入：{0}', exc))

    def reset_settings(self):
        if QMessageBox.question(self, tr('重置设置'), tr('恢复默认设置？所有备份音频及会话 JSON 都会保留。')) == QMessageBox.StandardButton.Yes:
            updated = Settings.defaults(self.documents)
            self.play_mode.setCurrentIndex(0)
            self.volume.setValue(70)
            self.source_action.setChecked(True)
            self.apply_settings(updated)

    def clean_cache(self):
        source = self.engine.source.resolve()
        default = Path(Settings.defaults(self.documents).source).resolve()
        if source != default or source.is_symlink():
            self.notify_error(tr('清理功能仅用于默认 Roblox sounds 缓存目录，自定义源目录请自行管理。'))
            return
        if QMessageBox.question(self, tr('清理源缓存'), tr('请先关闭 Roblox。\n\n将 {0} 内的文件移入备份根目录的 .quarantine 文件夹，便于找回；不删除历史备份。\n\n是否继续？', source)) != QMessageBox.StandardButton.Yes:
            return
        root = self.engine.root
        def action(cancelled):
            if roblox_running():
                raise OSError(tr('请先退出 Roblox，再清理所有源缓存。'))
            quarantine = root / ".quarantine" / str(time.time_ns())
            quarantine.mkdir(parents=True)
            moved, failures = 0, []
            for path in source.iterdir():
                if cancelled():
                    raise InterruptedError(tr('清理已取消'))
                if path.is_file() and not path.is_symlink() and path.resolve().parent == source:
                    try:
                        atomic_json(quarantine / (path.name + '.json'), dict(original_path=str(path), moved_at=time.time()))
                        shutil.move(str(path), str(quarantine / path.name))
                        moved += 1
                    except OSError as exc:
                        failures.append(f"{path.name}：{exc}")
            self.engine.residual.files.clear()
            self.engine.residual.save()
            self.engine.observed.clear()
            self.engine.committed.clear()
            self.engine.store = None
            return moved, quarantine, failures
        def accept(result):
            count, folder, failures = result
            self.log(tr('已移出 {0} 个缓存文件，可从 {1} 找回。', count, folder))
            for failure in failures:
                self.log(failure)
        self.run_io(action, accept, tr('正在移出源缓存…'))

    def export_log(self):
        path, _ = QFileDialog.getSaveFileName(self, tr('导出日志'), str(Path(self.documents) / "audio-archive-log.txt"), tr('文本 (*.txt)'))
        if path:
            try:
                Path(path).write_text(self.logs.toPlainText(), encoding="utf-8")
            except OSError as exc:
                self.notify_error(str(exc))

    def save_preferences(self, *_):
        if not hasattr(self, "volume"):
            return
        self.settings.volume = self.volume.value()
        self.settings.width, self.settings.height = self.width(), self.height()
        try:
            self.settings.save(self.profile)
        except OSError as exc:
            self.log(tr('设置保存失败：{0}', exc))

    def help(self):
        QMessageBox.information(self, tr('使用说明'), tr('1. 程序监测 %TEMP%/Roblox/sounds；目录不存在时会等待，可在设置中修改。\n2. 文件稳定后自动备份到 日期/时分秒/，原名与校验信息写入 index.json。\n3. 单击备份音频播放，再次单击可暂停；Ctrl/Shift 多选不会启动播放。双击不打开系统播放器。\n4. 点击或拖动波形跳转，暂停状态跳转后仍保持暂停；左右方向键快退/快进 5 秒。\n5. Ctrl+C 复制文件，可在资源管理器粘贴；系统播放器入口位于右键和底部播放器。\n6. 查看历史会话时实时备份继续。旧目录和旧标签可读取，使用工具菜单重建 JSON 索引。\n\n内置试听支持 WAV、MP3、FLAC、Ogg Vorbis；不支持的编码仍可备份及复制。\n窄窗口使用页签；源缓存面板和日志可从视图菜单切换。播放设备不可用时备份仍能正常运行。'))

    def closeEvent(self, event):
        self.close_pending = True
        self.history_usage_timer.stop()
        self.media_controls.close()
        self.cancel_transfers()
        if self.shared_history_dialog:
            self.shared_history_dialog.close()
        for dialog in list(self.comment_dialogs):
            dialog.close()
        if self.history_dialog:
            self.history_dialog.close()
        self.timer.stop()
        self.diagnostic_timer.stop()
        self.clipboard_prune_timer.stop()
        self.experience_timer.stop()
        self.experience_client.cancel()
        self.cover_timer.stop()
        self.memory_timer.stop()
        self.list_wave_timer.stop()
        self.wave_update_timer.stop()
        self.io_queue.clear()
        self.wave_pending = None
        self.history_next = self.browse_next = None
        self.play_prepare_next = None
        for task in (self.io_task, self.wave_task, self.cover_task, self.list_wave_task, self.memory_task, self.history_task, self.history_usage_task, self.browse_task, self.play_prepare_task, self.export_task):
            if task:
                task.requestInterruption()
        if self.io_task or self.wave_task or self.cover_task or self.list_wave_task or self.memory_task or self.history_task or self.history_usage_task or self.browse_task or self.play_prepare_task or self.export_task or (self.history_dialog and self.history_dialog.cover_task) or (self.shared_history_dialog and self.shared_history_dialog.cover_task):
            self.status_label.setText(tr('正在安全结束后台任务…'))
            event.ignore()
            return
        if self.engine.library and not getattr(self, 'library_finalized', False):
            self.library_finalized = True
            task = Task(lambda _: self.engine.library.finish(), self)
            task.operation_label = tr('保存最后的体验库状态…')
            task.started_at = time.monotonic()
            self.io_task = task
            task.error.connect(self.log)
            task.finished.connect(lambda: self.io_finished(task))
            task.start()
            event.ignore()
            return
        self.player.close()
        self.save_preferences()
        flush_clipboard()
        event.accept()

    def try_finish_close(self):
        if not any((self.io_task, self.wave_task, self.cover_task, self.list_wave_task, self.memory_task, self.history_task, self.history_usage_task, self.browse_task, self.play_prepare_task, self.export_task, self.history_dialog.cover_task if self.history_dialog else None,
                    self.shared_history_dialog.cover_task if self.shared_history_dialog else None)):
            QTimer.singleShot(0, self.close)
