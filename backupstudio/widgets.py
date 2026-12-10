from __future__ import annotations
from .i18n import tr
from .groups_ui import UNASSIGNED_PLAYLIST
from .image_io import image_codec_lock
import math
import os
import re
import time
import datetime as dt
from collections import OrderedDict
from PySide6.QtCore import Qt, Signal, QLine, QRectF, QSize, QByteArray, QBuffer, QIODevice, QAbstractTableModel, QModelIndex, QSortFilterProxyModel, QTimer, QEvent
from PySide6.QtGui import QColor, QPainter, QPen, QIcon, QPixmap, QImageReader, QPalette, QBrush
from PySide6.QtWidgets import QWidget, QFrame, QVBoxLayout, QLabel, QTableView, QAbstractItemView, QStyledItemDelegate, QStyleOptionViewItem, QStyle, QHeaderView

PATH_ROLE = Qt.ItemDataRole.UserRole + 1
WAVE_ROLE = Qt.ItemDataRole.UserRole + 2
GROUP_COLOR_ROLE = Qt.ItemDataRole.UserRole + 3
GROUP_HEADER_ROLE = Qt.ItemDataRole.UserRole + 4
GROUP_COLLAPSED_ROLE = Qt.ItemDataRole.UserRole + 5
PLAYLIST_COLORS_ROLE = Qt.ItemDataRole.UserRole + 6


class FileTable(QTableView):
    """Restore the reader's anchor, or follow new rows only when already at the end."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.follow_enabled = True
        self.interaction_epoch = 0
        self.restore_epoch = 0
        for obj in (self, self.viewport(), self.verticalScrollBar()):
            obj.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Wheel, QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.TouchBegin):
            self.interaction_epoch += 1
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        snapshot = self.scroll_snapshot() if self.model() is not None else None
        super().resizeEvent(event)
        if snapshot:
            self.restore_scroll(snapshot, added=True)

    def scroll_snapshot(self):
        bar = self.verticalScrollBar()
        row = self.rowAt(0)
        return (bar.value(), bar.value() >= bar.maximum(),
                self.model().index(row, 0).data(PATH_ROLE) if row >= 0 else None,
                self.rowViewportPosition(row) if row >= 0 else 0, self.interaction_epoch)

    def restore_scroll(self, snapshot, added=False):
        value, at_end, anchor, offset, interaction = snapshot
        self.restore_epoch += 1
        epoch = self.restore_epoch
        def restore():
            if self.restore_epoch != epoch or self.interaction_epoch != interaction:
                return  # Never override a wheel/drag/key action after the update.
            self.doItemsLayout()
            if added and at_end and self.follow_enabled:
                self.scrollToBottom()
            else:
                index = self.anchor_index(anchor)
                if index.isValid():
                    self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtTop)
                    self.verticalScrollBar().setValue(self.verticalScrollBar().value() - offset)
                else:
                    self.verticalScrollBar().setValue(value)
        restore()
        # Qt can update the viewport size after empty-state labels/panels change.
        QTimer.singleShot(0, self, restore)

    def anchor_index(self, path):
        if not path:
            return QModelIndex()
        model = self.model()
        proxy = hasattr(model, 'sourceModel')
        source = model.sourceModel() if proxy else model
        if hasattr(source, 'row_for_path'):
            index = source.index(source.row_for_path(path), 0)
            return model.mapFromSource(index) if proxy else index
        indices = model.match(model.index(0, 0), PATH_ROLE, path, 1, Qt.MatchFlag.MatchExactly)
        return indices[0] if indices else QModelIndex()


class SourceTable(FileTable):
    """Fit the cache columns to the viewport, including when the splitter moves."""
    def __init__(self):
        super().__init__()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def fit_columns(self):
        model = self.model()
        if model is None or model.columnCount() != 4:
            return
        width = self.viewport().width()
        if width < 100:
            return
        header = self.horizontalHeader()
        header.setMinimumSectionSize(24)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        self.setColumnHidden(2, width < 345)
        self.setColumnWidth(1, min(88, width // 4))
        self.setColumnWidth(2, 64)
        self.setColumnWidth(3, min(116, width * 3 // 8))

    def viewportEvent(self, event):
        result = super().viewportEvent(event)
        if event.type() == QEvent.Type.Resize:
            self.fit_columns()
        return result


class RowWaveDelegate(QStyledItemDelegate):
    def __init__(self, table, enabled=True):
        super().__init__(table)
        self.table, self.enabled = table, enabled
        self.wave_tiles = OrderedDict()
        self.wave_tile_bytes = 0

    def waveform_tile(self, peaks, width, height, ratio):
        key = id(peaks), width, height, ratio
        cached = self.wave_tiles.get(key)
        if cached:
            self.wave_tiles.move_to_end(key)
            return cached[1]
        tile = QPixmap(math.ceil(width * ratio), math.ceil(height * ratio))
        tile.setDevicePixelRatio(ratio)
        tile.fill(Qt.GlobalColor.transparent)
        count = min(len(peaks), max(1, width // 3))
        maximum = max(max(peaks), .01)
        middle = (height - 1) // 2
        lines = []
        for i in range(count):
            amplitude = peaks[i * len(peaks) // count] / maximum * height * .4
            x = int((i + .5) * width / count)
            lines.append(QLine(x, int(middle - amplitude), x, int(middle + amplitude)))
        painter = QPainter(tile)
        color = QColor('#70dec0')
        color.setAlpha(48)
        painter.setPen(QPen(color, 2))
        painter.drawLines(lines)
        painter.end()
        size = tile.width() * tile.height() * 4
        if size <= 16 * 1024 * 1024:
            while self.wave_tile_bytes + size > 16 * 1024 * 1024:
                _, (_, _, previous_size) = self.wave_tiles.popitem(last=False)
                self.wave_tile_bytes -= previous_size
            # Retain peaks so a recycled object ID cannot reuse an unrelated waveform.
            self.wave_tiles[key] = peaks, tile, size
            self.wave_tile_bytes += size
        return tile

    def paint(self, painter, option, index):
        peaks = index.data(WAVE_ROLE) if self.enabled else None
        model = index.model()
        source = model.sourceModel() if hasattr(model, 'sourceModel') else model
        date = source.columns[index.column()][0] in ('backed_at', 'created_ns')
        tint = index.data(GROUP_COLOR_ROLE)
        header = index.data(GROUP_HEADER_ROLE)
        colors = index.data(PLAYLIST_COLORS_ROLE) if index.column() == 0 else ()
        if not peaks and not tint and not header and not colors:
            if not date:
                return super().paint(painter, option, index)
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            opt.text = ''
            painter.save()
            painter.setClipRect(opt.rect)
            self.table.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, self.table)
            self.paint_date(painter, opt, index)
            painter.restore()
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        alternate = bool(opt.features & QStyleOptionViewItem.ViewItemFeature.Alternate)
        painter.save()
        painter.setClipRect(opt.rect)
        painter.fillRect(opt.rect, QColor("#284b4b" if selected else "#172231" if alternate else "#131d29"))
        if tint:
            color = QColor(tint)
            color.setAlpha(115 if header else 58 if selected else 35)
            painter.fillRect(opt.rect, color)
        if header and index.column() == 0:
            font = opt.font
            font.setBold(True)
            opt.font = font
            if tint:
                painter.fillRect(opt.rect.adjusted(0, 0, 3 - opt.rect.width(), 0), QColor(tint))
            x, y = opt.rect.left() + 11, opt.rect.center().y()
            painter.setPen(QPen(opt.palette.color(QPalette.ColorRole.Text), 2))
            if index.data(GROUP_COLLAPSED_ROLE):
                painter.drawLine(x - 2, y - 4, x + 2, y)
                painter.drawLine(x + 2, y, x - 2, y + 4)
            else:
                painter.drawLine(x - 4, y - 2, x, y + 2)
                painter.drawLine(x, y + 2, x + 4, y - 2)
            opt.rect.adjust(18, 0, 0, 0)
        middle = opt.rect.center().y()
        if peaks:
            left = -self.table.horizontalScrollBar().value()
            width = max(self.table.viewport().width(), self.table.horizontalHeader().length(), 1)
            tile = self.waveform_tile(peaks, width, opt.rect.height(), self.table.devicePixelRatioF())
            opacity = painter.opacity()
            painter.setOpacity(opacity * (1 if selected else 38 / 48))
            painter.drawPixmap(left, opt.rect.top(), tile)
            painter.setOpacity(opacity)
        if colors:
            for offset, color in enumerate(colors[:4]):
                painter.fillRect(opt.rect.right() - 6 - offset * 5, middle - 6, 3, 12, QColor(color))
            opt.rect.adjust(0, 0, -8 - min(4, len(colors)) * 5, 0)
        # The normal Qt renderer draws icon, elided text and focus above our background.
        opt.state &= ~QStyle.StateFlag.State_Selected
        opt.features &= ~QStyleOptionViewItem.ViewItemFeature.Alternate
        opt.backgroundBrush = QBrush(Qt.BrushStyle.NoBrush)
        if selected:
            opt.palette.setColor(QPalette.ColorRole.Text, QColor("#e8fff9"))
        if date:
            opt.text = ''
        self.table.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, self.table)
        if date and not header:
            self.paint_date(painter, opt, index)
        painter.restore()

    @staticmethod
    def paint_date(painter, option, index):
        # Native item elision can collapse newlines in a short row. Render the
        # two date lines explicitly without changing the table's 36px height.
        font = option.font
        font.setPointSize(8)
        painter.setFont(font)
        role = QPalette.ColorRole.HighlightedText if option.state & QStyle.StateFlag.State_Selected else QPalette.ColorRole.Text
        painter.setPen(option.palette.color(role))
        painter.drawText(option.rect.adjusted(3, 2, -3, -2), Qt.AlignmentFlag.AlignCenter, index.data() or '')


def duration_text(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60:02d}:{seconds % 60:02d}"


def size_text(value):
    if value < 1024:
        return f'{value} B'
    for unit in ('KB', 'MB', 'GB', 'TB', 'PB'):
        value /= 1024
        if value < 1024 or unit == 'PB':
            return f'{value:.1f} {unit}'


def decode_cover(data, pixels=84):
    """Decode a bounded thumbnail; QImage is safe to produce in a worker thread."""
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    with image_codec_lock:
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(QSize(pixels, pixels), Qt.AspectRatioMode.KeepAspectRatio))
        return reader.read()


def record_date(row):
    stamp = row.get('name_stamp', '')
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:_\d{6,7})?', stamp or ''):
        return stamp[:26] if len(stamp) >= 26 else stamp + '_000000'
    try:
        return dt.datetime.fromisoformat(row.get('backed_at', '')).strftime('%Y-%m-%d_%H-%M-%S_%f')
    except (TypeError, ValueError):
        return ''


class FileModel(QAbstractTableModel):
    def __init__(self, source=False, parent=None):
        super().__init__(parent)
        self.rows = []
        self.source = source
        self.cover_limit = self.wave_limit = 384
        self._row_by_key = {}
        self._row_by_path = {}
        self.covers = OrderedDict()
        self.waveforms = OrderedDict()
        pixmap = QPixmap(56, 56)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#25413f"))
        painter.drawRoundedRect(QRectF(0, 0, 56, 56), 9, 9)
        painter.setPen(QPen(QColor("#91d6c3"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for x, height in ((14, 8), (21, 22), (28, 32), (35, 18), (42, 10)):
            painter.drawLine(x, 28 - height // 2, x, 28 + height // 2)
        painter.end()
        self.placeholder = QIcon(pixmap)
        self.columns = [("name", tr('源文件名')), ("state", tr('状态')), ("size", tr('大小')), ("created_ns", tr('创建时间'))] if source else [
            ("name", tr('音频文件')), ("duration", tr('时长')), ("size", tr('大小')),
            ("backed_at", tr('日期')), ("sample_rate", tr('采样率')), ("codec", tr('编码')), ("original_name", tr('原始文件名'))]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.columns[section][1]

    def flags(self, index):
        if index.isValid() and self.rows[index.row()].get('group_header'):
            return Qt.ItemFlag.ItemIsEnabled
        return super().flags(index)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        row = self.rows[index.row()]
        key = self.columns[index.column()][0]
        value = row.get(key, "")
        if role == PLAYLIST_COLORS_ROLE:
            return [p[2] for p in row.get('playlists', ())]
        if role == GROUP_COLOR_ROLE:
            playlists = row.get('playlists')
            return playlists[0][2] if playlists else row.get('group_color')
        if role == GROUP_HEADER_ROLE:
            return bool(row.get('group_header'))
        if row.get('group_header'):
            return row['name'] if key == 'name' and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole) else None
        if role == PATH_ROLE:
            return row["path"]
        if role == WAVE_ROLE:
            return self.waveforms.get(self.cover_key(row))
        if role == Qt.ItemDataRole.DecorationRole and key == "name" and not self.source:
            cached = self.covers.get(self.cover_key(row))
            return cached if cached is not None else self.placeholder
        if role == Qt.ItemDataRole.UserRole:
            return record_date(row) if key == 'backed_at' else value
        if role == Qt.ItemDataRole.ToolTipRole:
            if key == 'backed_at':
                return record_date(row) or '—'
            created = dt.datetime.fromtimestamp(row["created_ns"] / 1e9).strftime("%Y-%m-%d %H:%M:%S") if row.get("created_ns") else ""
            if self.source:
                return '\n'.join(part for part in (row['path'], row.get('state', ''), size_text(row['size']), created) if part)
            if row.get('playlists') and key == 'name':
                return row['name'] + '\n' + ', '.join(p[1] for p in row['playlists'])
            return (str(row.get('format', '')) + ' / ' + str(row.get('codec', '')) + '\n') + tr('{0}\n原名：{1}\n{2}\n{3}', row.get('path', ''), row.get('original_name', ''), row.get('state', ''), created).rstrip()
        if role == Qt.ItemDataRole.ForegroundRole and key == "state":
            colors = {
                tr('已备份'): '#73d9bc', tr('已重复'): '#87b9fd', tr('重复(体验)'): '#87b9fd',
                tr('重复(全局)'): '#a9a2ff', tr('稍后重试'): '#e1b276',
                tr('黑名单'): '#e1b276', tr('黑名单(体验)'): '#e1b276',
                tr('黑名单(全局)'): '#f29b87',
            }
            return QColor(colors.get(value, '#93a5be'))
        if role == Qt.ItemDataRole.FontRole and key == 'backed_at':
            from PySide6.QtGui import QFont
            font = QFont(); font.setPointSize(8); return font
        if role == Qt.ItemDataRole.TextAlignmentRole and key == 'backed_at':
            return Qt.AlignmentFlag.AlignCenter
        if role == Qt.ItemDataRole.DisplayRole:
            if key == 'backed_at':
                stamp = record_date(row)
                return stamp[:19].replace('_', '\n') if stamp else '—'
            if key == "duration":
                return duration_text(value) if value else "—"
            if key == "size":
                return size_text(value)
            if key == "sample_rate":
                return f"{value:,} Hz" if value else "—"
            if key == "created_ns":
                return dt.datetime.fromtimestamp(value / 1e9).strftime("%m-%d\n%H:%M:%S") if value else "—"
            return tr(str(value)) if key in ('state', 'format') else str(value)

    @staticmethod
    def cover_key(row):
        return (row.get("stable_id", row["path"]), row.get("size", 0),
                row.get("sha256", ""), row.get("source_mtime_ns", 0),
                row.get("experience_cover", ""), row.get("experience_cover_revision", 0))

    def set_covers(self, results):
        changed = set()
        for key, image in results:
            row = self._row_by_key.get(key)
            if row is None:
                continue
            self.covers[key] = QIcon(QPixmap.fromImage(image)) if not image.isNull() else None
            self.covers.move_to_end(key)
            changed.add(row)
        while len(self.covers) > self.cover_limit:
            key, _ = self.covers.popitem(last=False)
            if key in self._row_by_key:
                changed.add(self._row_by_key[key])
        self.notify_preview_rows(changed, 0, Qt.ItemDataRole.DecorationRole)
        return changed

    def set_waveform(self, key, peaks):
        self.set_waveforms({key: peaks})

    def set_waveforms(self, results):
        changed = set()
        for key, peaks in results.items():
            if key not in self._row_by_key:
                continue
            self.waveforms[key] = peaks
            self.waveforms.move_to_end(key)
            changed.add(self._row_by_key[key])
        while len(self.waveforms) > self.wave_limit:
            key, _ = self.waveforms.popitem(last=False)
            if key in self._row_by_key:
                changed.add(self._row_by_key[key])
        self.notify_preview_rows(changed, len(self.columns) - 1, WAVE_ROLE)

    def notify_preview_rows(self, changed, column, *roles):
        start = end = None
        for row in sorted(changed):
            if end is not None and row != end + 1:
                self.dataChanged.emit(self.index(start, 0), self.index(end, column), list(roles))
                start = None
            if start is None:
                start = row
            end = row
        if end is not None:
            self.dataChanged.emit(self.index(start, 0), self.index(end, column), list(roles))

    def set_playlist_rows(self, updates):
        changed = set()
        for path, values in updates.items():
            row = self.row_for_path(path)
            if row >= 0 and any(self.rows[row].get(key) != value for key, value in values.items()):
                self.rows[row].update(values)
                changed.add(row)
        self.notify_preview_rows(changed, len(self.columns) - 1, GROUP_COLOR_ROLE,
                                 PLAYLIST_COLORS_ROLE, Qt.ItemDataRole.ToolTipRole)

    def row_for_path(self, path):
        return self._row_by_path.get(os.path.normcase(str(path)), -1)

    def update_row_metadata(self, index, values):
        row = self.rows[index]
        before = self.cover_key(row)
        row.update(values)
        after = self.cover_key(row)
        if before != after:
            self._row_by_key.pop(before, None)
            self._row_by_key[after] = index

    def update_rows(self, rows):
        if self.rows == rows:
            return
        self._row_by_key = {self.cover_key(r): i for i, r in enumerate(rows)}
        self._row_by_path = {os.path.normcase(r['path']): i for i, r in enumerate(rows) if r['path']}
        old_rows = self.rows
        previous = {r.get('stable_id', r['path']): r for r in self.rows}
        for row in rows:
            old = previous.get(row.get('stable_id', row['path']))
            if old and row.get('source_sha256') and row['source_sha256'] == old.get('source_sha256'):
                old_key, new_key = self.cover_key(old), self.cover_key(row)
                if old_key in self.waveforms and old_key != new_key:
                    self.waveforms[new_key] = self.waveforms[old_key]
        keys = set(self._row_by_key)
        for cache in (self.covers, self.waveforms):
            for key in list(cache):
                if key not in keys:
                    cache.pop(key)
        old_keys = [r.get("stable_id", r["path"]) for r in self.rows]
        new_keys = [r.get("stable_id", r["path"]) for r in rows]
        if new_keys == old_keys:
            if rows != self.rows:
                self.rows = rows
                self.notify_changed_rows(old_rows, rows)
        elif len(new_keys) > len(old_keys) and new_keys[:len(old_keys)] == old_keys:
            self.beginInsertRows(QModelIndex(), len(old_keys), len(new_keys) - 1)
            self.rows = rows
            self.endInsertRows()
            self.notify_changed_rows(old_rows, rows[:len(old_rows)])
        else:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()

    def notify_changed_rows(self, before, after):
        start = None
        for i, (old, new) in enumerate(zip(before, after)):
            if old != new and start is None:
                start = i
            if old == new and start is not None:
                self.dataChanged.emit(self.index(start, 0), self.index(i - 1, len(self.columns) - 1))
                start = None
        if start is not None:
            self.dataChanged.emit(self.index(start, 0), self.index(len(before) - 1, len(self.columns) - 1))

    def append_rows(self, rows):
        if rows:
            self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows) + len(rows) - 1)
            offset = len(self.rows)
            self.rows.extend(rows)
            self._row_by_key.update((self.cover_key(r), offset + i) for i, r in enumerate(rows))
            self._row_by_path.update((os.path.normcase(r['path']), offset + i) for i, r in enumerate(rows) if r['path'])
            self.endInsertRows()


class FileFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.query = ""
        self.playlist = ''
        self.extension = tr('全部格式')
        self.collapsed = set()
        self.setSortRole(Qt.ItemDataRole.UserRole)
        self.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

    def filterAcceptsRow(self, source_row, parent):
        row = self.sourceModel().rows[source_row]
        if row.get('group_header'):
            return True
        if 'group_order' in row and row['group_id'] in self.collapsed and not self.query:
            return False
        playlists = row.get('playlists', ())
        if self.playlist == UNASSIGNED_PLAYLIST:
            return not any(pid is not None for pid, _, _ in playlists) and self.matches_audio(row)
        if self.playlist and not any(p[0] == self.playlist for p in playlists):
            return False
        return self.matches_audio(row)

    def matches_audio(self, row):
        if self.extension != tr('全部格式') and row.get('format') != self.extension:
            return False
        if not self.query:
            return True
        fields = ('name', 'original_name', 'title', 'original_title', 'sha256', 'source_sha256')
        return self.query in ' '.join(str(row.get(key, '')) for key in fields).casefold()

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == GROUP_COLOR_ROLE and self.playlist and index.isValid():
            row = self.sourceModel().rows[self.mapToSource(index).row()]
            for pid, _, color in row.get('playlists', ()):
                if pid == self.playlist:
                    return color
        if role == GROUP_COLLAPSED_ROLE and index.isValid():
            row = self.sourceModel().rows[self.mapToSource(index).row()]
            return bool(row.get('group_header') and self.group_collapsed(row['group_id']))
        return super().data(index, role)

    def lessThan(self, left, right):
        rows = self.sourceModel().rows
        a, b = rows[left.row()], rows[right.row()]
        ka = (a.get('group_order', 0), not a.get('group_header'))
        kb = (b.get('group_order', 0), not b.get('group_header'))
        if ka != kb:
            return ka < kb if self.sortOrder() == Qt.SortOrder.AscendingOrder else kb < ka
        if left.column() == 0 and 'shared_name_order' in a and 'shared_name_order' in b:
            return a['shared_name_order'] < b['shared_name_order']
        return super().lessThan(left, right)

    def group_collapsed(self, key):
        return key in self.collapsed and not self.query

    def toggle_group(self, key):
        self.beginFilterChange()
        self.collapsed.symmetric_difference_update({key})
        self.endFilterChange()
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, 0), [GROUP_COLLAPSED_ROLE])

    def clear_collapsed(self):
        if self.collapsed:
            self.beginFilterChange()
            self.collapsed.clear()
            self.endFilterChange()

    def apply(self, query, extension, playlist=''):
        query = query.strip().casefold()
        if (query, extension, playlist) == (self.query, self.extension, self.playlist):
            return
        playlist_changed = self.playlist != playlist
        self.beginFilterChange()
        self.query, self.extension, self.playlist = query, extension, playlist
        self.endFilterChange()
        if playlist_changed and self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1), [GROUP_COLOR_ROLE])


class Waveform(QWidget):
    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.peaks = []
        self.duration = 0.0
        self.position = 0.0
        self.dragging = False
        self.awaiting_seek = None
        self.message = tr('单击一个备份音频，开始试听')
        self.setMinimumHeight(70)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName(tr('音频波形与播放进度，点击或拖动跳转'))

    def clear(self, message=tr('正在加载波形…')):
        self.peaks = []
        self.duration = self.position = 0
        self.awaiting_seek = None
        self.dragging = False
        self.message = message
        self.update()

    def set_data(self, peaks, duration):
        self.peaks = peaks
        if not self.duration:
            self.duration = duration
        self.update()

    def set_duration(self, duration):
        if duration != self.duration:
            self.duration = duration
            self.update()

    def set_position(self, position):
        if self.dragging:
            return
        if self.awaiting_seek:
            target, deadline = self.awaiting_seek
            if time.monotonic() < deadline and abs(target - position) > .25:
                return
            self.awaiting_seek = None
        if position != self.position:
            self.position = position
            self.update()

    def x_to_time(self, x):
        return min(1, max(0, (x - 8) / max(1, self.width() - 16))) * self.duration

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.duration:
            self.dragging = True
            self.position = self.x_to_time(event.position().x())
            self.update()

    def mouseMoveEvent(self, event):
        if self.dragging:
            self.position = self.x_to_time(event.position().x())
            self.update()
        elif self.duration:
            self.setToolTip(tr('跳转到 {0}', duration_text(self.x_to_time(event.position().x()))))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.dragging:
            self.position = self.x_to_time(event.position().x())
            self.dragging = False
            self.awaiting_seek = (self.position, time.monotonic() + 1.0)
            self.seekRequested.emit(self.position)
            self.update()

    def keyPressEvent(self, event):
        offset = -5 if event.key() == Qt.Key.Key_Left else 5 if event.key() == Qt.Key.Key_Right else None
        if offset is not None and self.duration:
            self.position = min(self.duration, max(0, self.position + offset))
            self.awaiting_seek = (self.position, time.monotonic() + 1.0)
            self.seekRequested.emit(self.position)
            self.update()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#101923"))
        progress = self.position / self.duration if self.duration else 0
        x_play = 8 + progress * (self.width() - 16)
        p.fillRect(QRectF(0, 0, x_play, self.height()), QColor("#172d30"))
        if len(self.peaks):
            count = min(len(self.peaks), max(1, self.width() // 2))
            maximum = max(max(self.peaks), 0.01)
            mid = self.height() / 2
            for i in range(count):
                left, right = int(i * len(self.peaks) / count), max(int((i + 1) * len(self.peaks) / count), 1)
                value = max(self.peaks[left:right]) / maximum
                x = 8 + i / max(1, count - 1) * (self.width() - 16)
                p.setPen(QPen(QColor("#72dcc0" if x <= x_play else "#536a83"), 1.5))
                height = max(1, value * (mid - 9))
                p.drawLine(int(x), int(mid - height), int(x), int(mid + height))
        else:
            p.setPen(QColor("#8b9bb0"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
        if self.duration:
            p.setPen(QPen(QColor("#d9fff1"), 2))
            p.drawLine(int(x_play), 5, int(x_play), self.height() - 5)
        if self.dragging:
            p.setPen(QColor("#ffffff"))
            p.drawText(12, 18, duration_text(self.position))


STYLE = """
QWidget { color: #e1e8f0; font-family: 'Microsoft YaHei', 'Segoe UI'; font-size: 12px; }
QMainWindow, QDialog { background: #0d131c; }
QLabel:disabled, QCheckBox:disabled { color: #77869a; }
QCheckBox::indicator {width:14px;height:14px;border:1px solid #53677f;border-radius:3px;background:#172536;}
QCheckBox::indicator:checked {background:#71dec0;border-color:#b4f1df;}
QCheckBox::indicator:disabled {background:#263344;border-color:#394b60;}
QLabel#brand { font-size: 25px; font-weight: 700; color: #f1f6fc; }
QLabel#eyebrow { font-size: 10px; color: #7cdbbf; letter-spacing: 2px; }
QLabel#muted { color: #8e9fb5; }
QFrame#panel { background: #171f2c; border: 1px solid #2b3749; border-radius: 10px; }
QLabel#section { font-size: 14px; font-weight: 600; }
QPushButton, QToolButton { background: #253448; border: 1px solid #374b62; border-radius: 6px; padding: 7px 12px; }
QPushButton:hover, QToolButton:hover { background: #354b60; border-color: #668aa4; }
QPushButton#primary, QPushButton#monitor:checked { background: #71dec0; color: #102b26; font-weight: 700; border: 1px solid #71dec0; }
QPushButton:disabled, QToolButton:disabled { color: #77869a; background: #1d2938; border-color: #2c3c50; }
QLineEdit, QComboBox, QSpinBox { background: #101923; border: 1px solid #34465a; border-radius: 6px; padding: 6px; min-height: 20px; }
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled { color: #77869a; background: #161f2b; border-color: #2a394b; }
QComboBox QAbstractItemView { background: #1b2939; selection-background-color: #2d4e50; }
QTableView { background: #131d29; alternate-background-color: #172231; border: none; gridline-color: #29394c; selection-background-color: #284b4b; selection-color: #e8fff9; }
QTableView::item { border-bottom: 1px solid #202d3f; padding: 3px; }
QHeaderView::section { background: #1d2b3b; color: #95a9c0; border: none; padding: 8px; }
QTableCornerButton::section { background: #1d2b3b; border: none; }
QTabWidget::pane { border: none; }
QTabBar::tab { background: #182536; color: #9caec1; padding: 8px 20px; border-radius: 5px; margin-right: 4px; }
QTabBar::tab:selected { background: #294d49; color: #a5f1d8; }
QTabBar::tab:disabled, QTabBar::tab:selected:disabled { background: #161f2b; color: #77869a; }
QMenuBar { background: #0d131c; color: #91a3b9; }
QMenuBar::item:selected, QMenu::item:selected { background: #2d4b52; }
QMenu { background: #1a2737; border: 1px solid #395065; padding: 5px; }
QMenu::item { padding: 7px 22px; }
QPlainTextEdit { background: #111b28; border: 1px solid #304156; color: #9badc1; }
QSlider::groove:horizontal { height: 4px; background: #34465b; border-radius: 2px; }
QSlider::handle:horizontal { width: 12px; background: #7ddfc4; border-radius: 6px; margin: -4px 0; }
QSlider::sub-page:horizontal { background: #60bda4; }
QScrollBar:vertical { background: #111b28; width: 8px; }
QScrollBar::handle:vertical { background: #3c526a; min-height: 24px; border-radius: 4px; }
QScrollBar:horizontal { background: #111b28; height: 8px; }
QScrollBar::handle:horizontal { background: #3c526a; min-width: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QStatusBar { color: #91a5bd; }
QToolTip { background: #26384b; border: 1px solid #55728b; color: #eef9ff; padding: 6px; }
"""
