"""Details for archived and source audio, with background inspection."""
from pathlib import Path

from mutagen import File, MutagenError
from mutagen.id3 import ID3
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from .catalog import metadata
from .experience import read_experience
from .i18n import tr
from .storage import file_hash
from .widgets import decode_cover, duration_text, size_text


def tags_of(audio):
    tags = getattr(audio, 'tags', None)
    rows = []
    if isinstance(tags, ID3):
        for key, frame in tags.items():
            rows.append((key, frame.pprint().partition('=')[2] or frame.pprint()))
    elif tags is not None:
        for key, values in tags.items():
            values = values if isinstance(values, (list, tuple)) else [values]
            for value in values:
                if key.casefold() in ('metadata_block_picture', 'coverart'):
                    value = tr('封面数据 · {0}', size_text(len(value) * 3 // 4))
                elif isinstance(value, (bytes, bytearray)):
                    value = tr('二进制数据 · {0}', size_text(len(value)))
                rows.append((key, str(value)))
    for picture in getattr(audio, 'pictures', ()):
        rows.append(('PICTURE', f'{picture.mime} · {picture.width} × {picture.height} · {size_text(len(picture.data))}'))
    vendor = getattr(tags, 'vendor', '')
    if vendor:
        rows.append(('Vendor', vendor))
    return sorted(rows, key=lambda row: row[0].casefold())


def read_audio_details(path, record, cancelled):
    before = path.stat()
    measured = metadata(path)
    try:
        audio = File(str(path))
        tags = tags_of(audio)
    except (OSError, MutagenError, ValueError, AttributeError):
        audio, tags = None, []
    digest = file_hash(path, cancelled)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise OSError(tr('源文件仍在变化，稍后重试'))
    fmt = measured['format']
    info = getattr(audio, 'info', None)
    duration = measured['duration'] or (record.duration if record else 0)
    rate = measured['sample_rate'] or (record.sample_rate if record else 0)
    fields = [
        (tr('文件'), path.name),
        (tr('大小'), f'{size_text(after.st_size)} ({after.st_size:,} B)'),
        (tr('时长'), f'{duration_text(duration)} ({duration:.3f} s)' if duration else '—'),
        (tr('容器格式'), fmt),
        (tr('编码'), measured['codec']),
        (tr('采样率'), f'{rate:,} Hz' if rate else '—'),
    ]
    for key, title, unit in (('channels', '声道数', ''), ('bits_per_sample', '采样位深', ' bit'),
                             ('bitrate', '比特率', ' bit/s')):
        value = getattr(info, key, None)
        if value:
            fields.append((tr(title), f'{value:,}{unit}'))
    fields.append((tr('实际文件 SHA-256'), digest))
    if record:
        fields.append((tr('原始文件名'), record.original_name or '—'))
        if record.source_sha256:
            fields.append((tr('源音频 SHA-256'), record.source_sha256))
        if record.sha256 and record.sha256 != digest:
            fields.append((tr('索引文件 SHA-256'), record.sha256))
    fields.append((tr('路径'), str(path)))
    return fields, tags, digest


def cover_image(folder):
    if folder is None:
        return None
    try:
        path = folder / 'experience.png'
        if not path.is_symlink() and path.stat().st_size <= 8 * 1024 * 1024:
            return decode_cover(path.read_bytes(), 88)
    except OSError:
        pass
    return None


def assigned_experiences(library, view, record, digest, cancelled):
    if library and (view is None or view.layout.get('mode') == 'shared'):
        key_hash = record.id if record else digest
        data = library.reload()
        events = {}
        for visit in data['visits'].values():
            if key_hash not in visit['audio']:
                continue
            times = visit.get('observations', {}).get(key_hash) or [
                {'at': visit['audio'][key_hash], 'source': ''}]
            server, place = (visit['identity'].get(k) or '—' for k in ('server_id', 'place_id'))
            items = events.setdefault(visit['key'], [])
            for seen in times:
                items.append((seen['at'], visit['started_at'], place, server, seen.get('source', '')))
        rows = []
        for key, experience in data['experiences'].items():
            if cancelled():
                raise InterruptedError()
            if key in events or key_hash in experience['links']:
                rows.append((key, library.info(key, experience), cover_image(library.experience_folder(key)), events.get(key, [])))
        return rows
    data = read_experience(view)
    if data:
        return [('', data, cover_image(view.folder), [])]
    return []


class AudioDetailsDialog(QDialog):
    def __init__(self, report, experiences, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('音频信息'))
        self.resize(790, 525)
        self.setMinimumSize(540, 350)
        self.setStyleSheet(
            "QListWidget, QTreeWidget {background:#131d29;color:#dce7f5;border:1px solid #26364a;}"
            "QListWidget::item:selected, QTreeWidget::item:selected {background:#284b4b;color:#e8fff9;}"
            "QTreeWidget {alternate-background-color:#172231;}"
        )
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        fields, tags, _ = report
        info = QPlainTextEdit()
        info.setReadOnly(True)
        info.setPlainText('\n'.join(f'{key}   {value}' for key, value in fields))
        tabs.addTab(info, tr('文件详情'))

        tag_list = QTreeWidget()
        tag_list.setHeaderLabels([tr('标签'), tr('值')])
        tag_list.setRootIsDecorated(False)
        tag_list.setAlternatingRowColors(True)
        tag_list.setColumnWidth(0, 200)
        tag_values = QPlainTextEdit()
        tag_values.setReadOnly(True)
        tag_values.setPlaceholderText(tr('选择标签查看完整内容。') if tags else tr('没有可读取的元数据标签。'))
        for key, value in tags:
            item = QTreeWidgetItem([key, value.split('\n', 1)[0][:180]])
            item.setData(1, Qt.ItemDataRole.UserRole, value)
            tag_list.addTopLevelItem(item)

        def show_tag(item, _):
            tag_values.setPlainText(item.data(1, Qt.ItemDataRole.UserRole) if item else '')
        tag_list.currentItemChanged.connect(show_tag)
        tag_panel = QSplitter(Qt.Orientation.Vertical)
        tag_panel.addWidget(tag_list)
        tag_panel.addWidget(tag_values)
        tag_panel.setSizes([235, 170])
        tabs.addTab(tag_panel, tr('元数据'))

        pane = QSplitter()
        listing = QListWidget()
        listing.setIconSize(QSize(44, 44))
        listing.setMinimumWidth(170)
        listing.setUniformItemSizes(True)
        for key, experience, cover, events in experiences:
            name = experience.get('name') or key or tr('未识别体验')
            item = QListWidgetItem(name + '\n' + f"Universe ID  {experience.get('universe_id') or '—'}")
            item.setToolTip(name)
            item.setSizeHint(QSize(170, 58))
            if cover is not None and not cover.isNull():
                item.setIcon(QIcon(QPixmap.fromImage(cover)))
            listing.addItem(item)
        pane.addWidget(listing)
        events = QPlainTextEdit()
        events.setReadOnly(True)
        events.setPlaceholderText(tr('暂无已记录的体验。'))
        pane.addWidget(events)
        pane.setSizes([250, 490])
        tabs.addTab(pane, tr('出现过的体验'))
        def show_experience(row):
            if row < 0:
                events.clear()
                return
            _, data, _, rows = experiences[row]
            lines = [data.get('name') or tr('未识别体验'), f"Universe ID  {data.get('universe_id') or '—'}",
                     f"Place ID  {data.get('place_id') or '—'}", tr('服务器 ID') + '  ' + (data.get('server_id') or '—')]
            for seen, entered, place, server, source in sorted(rows, reverse=True):
                lines.extend(('', tr('发现时间 {0}', seen or tr('未记录')), tr('进入时间 {0}', entered or '—'),
                              f'Place ID  {place}', tr('服务器 ID') + '  ' + server))
                if source:
                    lines.append(tr('原始文件名') + '  ' + source)
            events.setPlainText('\n'.join(lines))
        listing.currentRowChanged.connect(show_experience)
        listing.setCurrentRow(0)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr('关闭'))
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)


class AudioDetailsActions:
    def show_audio_information(self, path, *, source=False):
        view = None if source else self.view_store
        record = next((r for r in view.records if view.folder / r.filename == Path(path)), None) if view else None
        library = self.shared_catalogue() if self.is_shared_view() else None

        def work(cancelled):
            resolved = Path(path) if source else self.resolve_transfer_path(path)
            report = read_audio_details(resolved, record, cancelled)
            experiences = assigned_experiences(library, view, record, report[2], cancelled)
            return report, experiences

        def accept(result):
            if self.close_pending:
                return
            dialog = AudioDetailsDialog(*result, self)
            self.comment_dialogs.append(dialog)
            def finished():
                self.comment_dialogs.remove(dialog)
                dialog.deleteLater()
            dialog.finished.connect(finished)
            dialog.show()

        self.run_io(work, accept, tr('正在读取音频信息…'), foreground=False)

    def source_context_menu(self, point):
        from PySide6.QtWidgets import QMenu
        index = self.source_table.indexAt(point)
        if index.isValid():
            row = self.source_proxy.mapToSource(index).row()
            path = self.source_model.rows[row]['path']
            menu = QMenu(self)
            menu.addAction(tr('查看音频信息…'), lambda: self.show_audio_information(path, source=True))
            menu.exec(self.source_table.viewport().mapToGlobal(point))

