"""Searchable session library, loaded off the GUI thread."""
from .i18n import tr
from .i18n import status_text
from pathlib import Path
from html import escape
import json
import time
import threading
from collections import OrderedDict
from PySide6.QtCore import Qt, Signal, QSortFilterProxyModel, QUrl, QThread, QTimer, QSize, QRectF
from PySide6.QtGui import QStandardItemModel, QStandardItem, QPixmap, QColor, QDesktopServices, QIcon, QPainter
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton,
    QLabel, QListWidget, QListWidgetItem, QTableView, QHeaderView, QAbstractItemView, QSplitter, QWidget, QTextBrowser, QSizePolicy, QMenu, QStyle)
from .catalog import list_sessions, session_files
from .widgets import size_text


LOAD_ALL_ROLE = Qt.ItemDataRole.UserRole + 2

def history_entries(root, cancelled=lambda: False):
    entries = []
    for label, folder in list_sessions(root):
        if cancelled():
            raise InterruptedError(tr('历史会话加载已取消'))
        item = {"folder": str(folder), "day": folder.parent.name, "time": folder.name.split(" - ", 1)[0].removeprefix(folder.parent.name + "_"),
                "name": folder.name.split(" - ", 1)[-1] if " - " in folder.name else tr('尚无体验信息'), "count": 0,
                "server_id": "", "place_id": "", "universe_id": "", "status": tr('未识别'), "description": ""}
        try:
            index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
            item["count"] = len(index["files"])
            item["session_id"] = index.get("session_id", "")
            try:
                info = json.loads((folder / "experience.json").read_text(encoding="utf-8"))
                if info.get("session_id") == item["session_id"]:
                    for key in ("name", "server_id", "place_id", "universe_id", "description"):
                        item[key] = str(info.get(key) or item[key])
                    item["status"] = {"ready": tr('已识别'), "error": tr('获取失败'), "pending": tr('获取中')}.get(info.get("status"), tr('未识别'))
                    item['fetch_error'] = str(info.get('error') or '')
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            try:
                item["count"] = len(session_files(folder))
                item["status"] = tr('可重建索引')
            except OSError:
                item["status"] = tr('无法读取')
        entries.append(item)
    return entries


class CoverTask(QThread):
    ready = Signal(object)

    def __init__(self, folders, parent):
        super().__init__(parent)
        self.folders = folders
        self.started_at = self.heartbeat_at = time.monotonic()
        self.operation_label = 'History covers'
        self.python_thread_id = None

    def run(self):
        self.python_thread_id = threading.get_ident()
        from .widgets import decode_cover
        results = []
        for folder in self.folders:
            self.heartbeat_at = time.monotonic()
            self.operation_label = 'History cover: ' + str(folder)
            if self.isInterruptionRequested():
                break
            path = Path(folder) / 'experience.png'
            try:
                stat = path.stat()
                if stat.st_size > 8 * 1024 * 1024 or path.is_symlink():
                    results.append((folder, None, None))
                    continue
                results.append((folder, (stat.st_mtime_ns, stat.st_size), decode_cover(path.read_bytes(), 100)))
            except OSError:
                results.append((folder, None, None))
        self.ready.emit(results)


class SessionFilter(QSortFilterProxyModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.query = self.day = ""
        self.kind = "time"
        self.show_load_all = False

    def filterAcceptsRow(self, row, parent):
        index = self.sourceModel().index(row, 0, parent)
        if index.data(LOAD_ALL_ROLE):
            return self.show_load_all
        data = index.data(Qt.ItemDataRole.UserRole)
        if not data:
            return False
        if data.get('kind') == 'shared-all':
            return True
        return (data.get('kind', 'time') == self.kind and (not self.day or self.day == data['day'])
                and self.query in ' '.join(str(value) for value in data.values()).casefold())

    def lessThan(self, left, right):
        footer_left = bool(left.siblingAtColumn(0).data(LOAD_ALL_ROLE))
        footer_right = bool(right.siblingAtColumn(0).data(LOAD_ALL_ROLE))
        if footer_left != footer_right:
            return footer_left if self.sortOrder() == Qt.SortOrder.DescendingOrder else footer_right
        return super().lessThan(left, right)

    def apply(self, query, day, show_load_all):
        self.beginFilterChange()
        self.query, self.day = query.casefold().strip(), day
        self.show_load_all = show_load_all
        self.endFilterChange()


class SharedSessionFilter(SessionFilter):
    def lessThan(self, left, right):
        source = self.sourceModel()
        a = source.index(left.row(), 0).data(Qt.ItemDataRole.UserRole)
        b = source.index(right.row(), 0).data(Qt.ItemDataRole.UserRole)
        all_a = bool(a and a.get('kind') == 'shared-all')
        all_b = bool(b and b.get('kind') == 'shared-all')
        if all_a != all_b:
            return all_b if self.sortOrder() == Qt.SortOrder.DescendingOrder else all_a
        return super().lessThan(left, right)


class StorageBar(QWidget):
    def __init__(self):
        super().__init__()
        self.values = (0, 0, 0)
        self.setFixedHeight(9)
        self.setAccessibleName(tr('备份盘存储占用'))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#495468'))
        total = sum(self.values)
        if total:
            left = 0.0
            for value, color in zip(self.values, ('#e8b456', '#4a88d1', '#495468')):
                width = value * self.width() / total
                painter.fillRect(QRectF(left, 0, width, self.height()), QColor(color))
                left += width


class HistoryDialog(QDialog):
    session_filter = SessionFilter
    chosen = Signal(object)
    refresh_requested = Signal()
    all_requested = Signal()
    stop_requested = Signal()
    library_changed = Signal(str)
    delete_requested = Signal(object)
    usage_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('历史会话 · Audio Archive'))
        self.resize(1080, 650)
        self.setMinimumSize(700, 460)
        self.loading = False
        self.entries = []
        self.days = 7
        self.experience_limit = 30
        self.full_history = set()
        self.cover_task = None
        self.cover_cache = OrderedDict()
        self.cover_timer = QTimer(self)
        self.cover_timer.setSingleShot(True)
        self.cover_timer.setInterval(80)
        self.cover_timer.timeout.connect(self.load_covers)
        self.row_paths = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 14)
        title = QLabel(tr('浏览历史会话'))
        title.setObjectName("section")
        outer.addWidget(title)
        hint = QLabel(tr('按日期缩小范围，搜索体验名或 ID；查看历史时，实时备份继续运行。'))
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        outer.addWidget(hint)
        top = QHBoxLayout()
        from PySide6.QtWidgets import QComboBox
        self.library = QComboBox()
        self.library.addItem(tr('独立库'), 'archive')
        self.library.addItem(tr('共享库'), 'shared')
        self.library.currentIndexChanged.connect(lambda: self.library_changed.emit(self.library.currentData()))
        top.addWidget(self.library)
        self.kind = QComboBox(); self.kind.addItem(tr('按时间'), 'time'); self.kind.addItem(tr('按体验'), 'experience')
        self.kind.currentIndexChanged.connect(self.change_kind); top.addWidget(self.kind)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr('搜索体验名、日期、Place / Universe / 服务器 ID'))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        top.addWidget(self.search, 1)
        self.refresh = QPushButton(tr('刷新'))
        self.refresh.clicked.connect(self.refresh_requested)
        top.addWidget(self.refresh)
        self.load_all = QPushButton(tr('加载全部'))
        self.load_all.clicked.connect(self.all_requested)
        top.addWidget(self.load_all)
        self.stop = QPushButton(tr('停止加载'))
        self.stop.clicked.connect(self.stop_requested)
        self.stop.hide()
        top.addWidget(self.stop)
        live = QPushButton(tr('回到实时'))
        live.clicked.connect(lambda: self.choose(None))
        top.addWidget(live)
        outer.addLayout(top)
        splitter = QSplitter()
        self.dates = QListWidget()
        self.dates.setStyleSheet("QListWidget {background:#131d29;border:0;border-radius:6px;} QListWidget::item {padding:9px 7px;} QListWidget::item:selected {background:#284b4b;color:#e8fff9;}")
        self.dates.setMinimumWidth(130)
        self.dates.setMaximumWidth(175)
        self.dates.currentItemChanged.connect(self.apply_filter)
        splitter.addWidget(self.dates)
        self.model = QStandardItemModel(self)
        self.model.setHorizontalHeaderLabels([tr('日期 / 时间'), tr('体验'), tr('音频'), tr('大小'), tr('状态')])
        self.load_all_item = QStandardItem(tr('加载全部会话'))
        self.load_all_item.setData(True, LOAD_ALL_ROLE)
        self.load_all_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.load_all_item.setForeground(QColor('#73d9bc'))
        self.load_all_item.setEditable(False)
        font = self.load_all_item.font()
        font.setUnderline(True)
        self.load_all_item.setFont(font)
        self.model.appendRow([self.load_all_item] + [QStandardItem() for _ in range(self.model.columnCount() - 1)])
        self.proxy = self.session_filter(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole + 1)
        self.placeholder = (parent.model.placeholder if parent and hasattr(parent, "model") else
                            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.table.setIconSize(QSize(36, 36))
        self.table.verticalScrollBar().valueChanged.connect(lambda _: self.cover_timer.start())
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(45)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 144)
        self.table.setColumnWidth(2, 52)
        self.table.setColumnWidth(3, 86)
        self.table.setColumnWidth(4, 78)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.table.selectionModel().selectionChanged.connect(self.preview)
        self.table.clicked.connect(self.activate_load_all)
        self.table.activated.connect(self.activate_load_all)
        self.table.doubleClicked.connect(
            lambda index: self.open_selected() if index.siblingAtColumn(0).data(Qt.ItemDataRole.UserRole) else None)
        self.proxy.layoutChanged.connect(self.span_load_all)
        splitter.addWidget(self.table)
        self.preview_panel = QWidget()
        preview_layout = QVBoxLayout(self.preview_panel)
        self.cover = QLabel(tr('选择会话\n查看体验封面'))
        self.cover.setFixedHeight(110)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(self.cover)
        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.setStyleSheet("QTextBrowser {background:#101a25;color:#dce7f5;border:0;padding:8px}")
        self.details.setMinimumWidth(0)
        preview_layout.addWidget(self.details, 1)
        splitter.addWidget(self.preview_panel)
        splitter.setSizes([145, 650, 235])
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter, 1)
        self.status = QLabel(tr('正在读取会话…'))
        self.status.setObjectName("muted")
        outer.addWidget(self.status)
        self.storage_bar = StorageBar()
        outer.addWidget(self.storage_bar)
        self.storage_auto = True
        self.storage_label = QLabel(tr('正在统计备份存储占用…'))
        self.storage_label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse |
                                                   Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.storage_label.linkActivated.connect(lambda _: self.usage_requested.emit())
        self.storage_label.setObjectName("muted")
        self.storage_label.setWordWrap(True)
        outer.addWidget(self.storage_label)
        self.path_label = QLabel()
        self.path_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.path_label.setWordWrap(True)
        self.path_label.setObjectName("muted")
        self.path_label.setMaximumHeight(42)
        outer.addWidget(self.path_label)
        buttons = QHBoxLayout()
        self.reveal = QPushButton(tr('打开所在文件夹'))
        self.reveal.clicked.connect(self.reveal_selected)
        buttons.addWidget(self.reveal)
        buttons.addStretch()
        close = QPushButton(tr('关闭'))
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        self.open = QPushButton(tr('打开会话'))
        self.open.setObjectName("primary")
        self.open.setDefault(True)
        self.open.clicked.connect(self.open_selected)
        buttons.addWidget(self.open)
        outer.addLayout(buttons)
        self.preview()

    def load_covers(self):
        if self.cover_task or not self.isVisible():
            return
        start = max(0, self.table.rowAt(0))
        end = self.table.rowAt(self.table.viewport().height() - 1)
        if end < 0:
            end = min(self.proxy.rowCount() - 1, start + 18)
        targets = {}
        for row in range(max(0, start - 3), min(self.proxy.rowCount(), end + 4)):
            data = self.proxy.index(row, 0).data(Qt.ItemDataRole.UserRole)
            if not data:
                continue
            folder = data.get('cover_folder', data['folder'])
            if not folder:
                continue
            model_row = self.row_paths.get(data['folder'])
            if model_row is None:
                continue
            saved = self.cover_cache.get(folder)
            if saved:
                item = self.model.item(model_row, 1)
                if saved[1] is not None and item.icon().cacheKey() != saved[1].cacheKey():
                    item.setIcon(saved[1])
            else:
                targets.setdefault(folder, []).append(data['folder'])
        if not targets:
            return
        task = self.cover_task = CoverTask(list(targets)[:24], self)
        def accept(results):
            for folder, stamp, image in results:
                icon = QIcon(QPixmap.fromImage(image)) if image is not None and not image.isNull() else None
                self.cover_cache[folder] = stamp, icon, image
                self.cover_cache.move_to_end(folder)
                if icon is not None:
                    for row_id in targets.get(folder, ()):
                        row = self.row_paths.get(row_id)
                        if row is not None:
                            self.model.item(row, 1).setIcon(icon)
            while len(self.cover_cache) > 256:
                self.cover_cache.popitem(last=False)
            self.preview()
        def finished():
            self.cover_task = None
            task.deleteLater()
            if self.parent() and getattr(self.parent(), 'close_pending', False):
                self.parent().try_finish_close()
            elif self.isVisible():
                self.cover_timer.start()
        task.ready.connect(accept)
        task.finished.connect(finished)
        task.start(QThread.Priority.LowPriority)

    def closeEvent(self, event):
        self.cover_timer.stop()
        if self.cover_task:
            self.cover_task.requestInterruption()
        super().closeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.preview_panel.setVisible(self.width() >= 900)
        self.table.setColumnHidden(4, self.width() < 800)
        self.cover_timer.start()

    def set_loading(self, value):
        self.loading = value
        self.refresh.setEnabled(not value)
        self.stop.setVisible(value)
        self.apply_filter()
        if value:
            self.status.setText(tr('正在后台读取会话，现有列表仍可浏览…'))

    def entry_count(self):
        return sum(row.get('kind', 'time') == self.proxy.kind for row in self.entries)

    def matching_entry_count(self):
        return self.proxy.rowCount() - int(self.proxy.show_load_all)

    def limit_for(self, kind):
        if kind in self.full_history:
            return 0
        return self.experience_limit if kind == 'experience' else self.days

    @property
    def all_days(self):
        return not self.limit_for(self.kind.currentData())

    @all_days.setter
    def all_days(self, enabled):
        kind = self.kind.currentData()
        if enabled:
            self.full_history.add(kind)
        else:
            self.full_history.discard(kind)

    def set_limits(self, days, experiences):
        if days != self.days:
            self.days = days
            self.full_history.discard('time')
        if experiences != self.experience_limit:
            self.experience_limit = experiences
            self.full_history.discard('experience')
        self.apply_filter()

    def span_load_all(self, *_):
        self.table.clearSpans()
        index = self.proxy.mapFromSource(self.load_all_item.index())
        if index.isValid():
            self.table.setSpan(index.row(), 0, 1, self.proxy.columnCount())

    def activate_load_all(self, index):
        if self.proxy.show_load_all and index.siblingAtColumn(0).data(LOAD_ALL_ROLE):
            self.all_requested.emit()

    def set_library(self, value):
        previous = self.library.blockSignals(True)
        self.library.setCurrentIndex(self.library.findData(value))
        self.library.blockSignals(previous)

    def set_storage(self, data, *, pending=False, failed=False):
        self.storage_bar.values = data or (0, 0, 0)
        self.storage_bar.update()
        if data:
            total = max(sum(data), 1)
            parts = [tr('{0}（{1}%）', size_text(value), f'{value * 100 / total:.1f}') for value in data]
            message = tr('存储占用 · 本程序备份 {0} · 其他文件 {1} · 可用 {2}', *parts)
        elif pending:
            message = tr('正在统计备份存储占用…')
        elif failed:
            message = tr('无法统计备份存储占用。')
        else:
            message = tr('存储占用')
        if not self.storage_auto and not pending:
            link = '<a style="color:#73d9bc" href="measure">' + escape(tr('点击统计空间')) + '</a>'
            message = escape(message) + ' · ' + link
        self.storage_label.setText(message)

    def context_menu(self, point):
        index = self.table.indexAt(point)
        if not index.isValid() or index.siblingAtColumn(0).data(LOAD_ALL_ROLE):
            return
        self.table.selectRow(index.row())
        selected = self.selected()
        if not selected or selected.get('kind') == 'shared-all':
            return
        menu = QMenu(self)
        label = '删除体验备份…' if 'shared_scope' in selected else '删除整个会话…'
        menu.addAction(tr(label), lambda: self.delete_requested.emit(dict(selected)))
        menu.exec(self.table.viewport().mapToGlobal(point))

    def refresh_dates(self, day=''):
        counts = {}
        for entry in self.entries:
            if entry.get('kind', 'time') == self.proxy.kind and entry['day']:
                counts[entry['day']] = counts.get(entry['day'], 0) + 1
        self.dates.blockSignals(True)
        self.dates.clear()
        self.dates.addItem(tr('全部日期 · {0}', self.entry_count()))
        self.dates.item(0).setData(Qt.ItemDataRole.UserRole, '')
        selected = 0
        for date in sorted(counts, reverse=True):
            item = QListWidgetItem(tr('{0}\n{1} 个会话', date, counts[date]))
            item.setData(Qt.ItemDataRole.UserRole, date)
            self.dates.addItem(item)
            if date == day:
                selected = self.dates.count() - 1
        self.dates.setCurrentRow(selected)
        self.dates.blockSignals(False)

    def row_items(self, row, data):
        size, count = data.get('size_bytes'), data.get('count')
        values = [data['day'] + '\n' + data['time'].replace('-', ':', 2), data['name'],
                  count if count is not None else -1, size if size is not None else -1, data['status']]
        labels = [str(v) for v in values]
        labels[2] = '…' if count is None else str(count)
        labels[3] = '…' if size is None else size_text(size)
        if row == self.load_all_item.row():
            items = [QStandardItem() for _ in values]
            items[1].setIcon(self.placeholder)
            self.model.insertRow(row, items)
        for column, value in enumerate(values):
            item = self.model.item(row, column)
            item.setData(value, Qt.ItemDataRole.UserRole + 1)
            item.setText(labels[column])
            item.setToolTip(data.get('fetch_error') or data['folder'] if column == 4 else data['folder'])
        self.model.item(row, 0).setData(data, Qt.ItemDataRole.UserRole)
        self.model.item(row, 4).setForeground(QColor('#73d9bc' if data['status'] == tr('已识别') else '#93a5be'))

    def set_entries(self, entries, error=""):
        selected = self.selected()
        wanted = selected.get("folder") if selected else None
        wanted_id = selected.get("session_id") if selected else None
        day = self.dates.currentItem().data(Qt.ItemDataRole.UserRole) if self.dates.currentItem() else ""
        entries = list({data['folder']: data for data in entries}.values())
        self.entries = entries
        self.row_paths = {data['folder']: row for row, data in enumerate(entries)}
        self.model.removeRows(0, self.load_all_item.row())
        self.proxy.setDynamicSortFilter(False)
        try:
            for row, data in enumerate(entries):
                self.row_items(row, data)
        finally:
            self.proxy.setDynamicSortFilter(True)
        self.refresh_dates(day)
        self.apply_filter()
        for row in range(self.proxy.rowCount()):
            candidate = self.proxy.index(row, 0).data(Qt.ItemDataRole.UserRole)
            if candidate and (candidate["folder"] == wanted or (wanted_id and candidate.get("session_id") == wanted_id)):
                self.table.selectRow(row)
                break
        if error:
            self.status.setText(tr('读取失败：') + error)

    def append_entries(self, entries):
        new_days = False
        self.table.setUpdatesEnabled(False)
        self.proxy.setDynamicSortFilter(False)
        try:
            for data in entries:
                data = dict(data, status=status_text(data['status']))
                if not data.get('universe_id') and data['name'] in ('尚无体验信息', 'No experience details yet'):
                    data['name'] = status_text(data['name'])
                row = self.row_paths.get(data['folder'])
                if row is not None and self.entries[row].get('status') != data.get('status'):
                    self.cover_cache.pop(data['folder'], None)
                if row is None:
                    row = len(self.entries)
                    self.row_paths[data['folder']] = row
                    self.entries.append(data)
                    new_days = True
                else:
                    self.entries[row] = data
                self.row_items(row, data)
            if new_days:
                self.refresh_dates(self.proxy.day)
        finally:
            self.proxy.setDynamicSortFilter(True)
            self.table.setUpdatesEnabled(True)
        self.apply_filter()

    def change_kind(self):
        self.proxy.kind = self.kind.currentData()
        self.refresh_dates()
        self.model.setHorizontalHeaderLabels([tr('最近活动') if self.proxy.kind == 'experience' else tr('日期 / 时间'),
                                             tr('体验'), tr('音频'), tr('大小'), tr('状态')])
        self.apply_filter()

    def apply_filter(self, *_):
        item = self.dates.currentItem()
        day = item.data(Qt.ItemDataRole.UserRole) if item else ""
        self.load_all.setEnabled(not self.all_days)
        self.proxy.apply(self.search.text(), day, bool(item and not day and not self.all_days))
        self.span_load_all()
        count = self.matching_entry_count()
        self.status.setText(tr('{0} 个匹配会话 / 共 {1} 个', count, self.entry_count()))
        limit = self.limit_for(self.proxy.kind)
        scope = (tr('全部会话') if not limit else tr('最近 {0} 个体验', limit)
                 if self.proxy.kind == 'experience' else tr('最近 {0} 天', limit))
        self.status.setText(scope + ' · ' + self.status.text() + (tr(' · 加载中…') if self.loading else ''))
        if not count and not self.all_days:
            self.status.setText(self.status.text() + tr(' · 可点击加载全部查找更早的会话'))
        if count and not self.selected():
            self.table.selectRow(0)
        self.preview()
        self.cover_timer.start()

    def relocate(self, old, new):
        for data in self.entries:
            if Path(data["folder"]) == old:
                data["folder"] = str(new)
                data["name"] = new.name.split(" - ", 1)[-1]
                data["status"] = tr('已识别')
        self.set_entries(self.entries)

    def selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.proxy.index(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None

    def preview(self, *_):
        data = self.selected()
        self.open.setEnabled(bool(data))
        self.reveal.setEnabled(bool(data))
        self.cover.clear()
        self.details.clear()
        self.path_label.setText((data.get('cover_folder') or data['folder']) if data else tr('选择一个会话后可打开，或双击列表。'))
        if not data:
            self.cover.setText(tr('尚未选择会话'))
            return
        cached = self.cover_cache.get(data.get('cover_folder', data['folder']))
        pixmap = QPixmap.fromImage(cached[2]) if cached and cached[2] is not None else QPixmap()
        if not pixmap.isNull():
            self.cover.setPixmap(pixmap.scaled(100, 100, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        else:
            self.cover.setPixmap(self.placeholder.pixmap(88, 88))
        description = data['description']
        if data.get('fetch_error'):
            reason = tr('获取失败：{0}', data['fetch_error'])
            description = '\n\n'.join(part for part in (reason, description) if part)
        if 'shared_scope' in data:
            key, visit = data['shared_scope']
            content = tr('{0}\n\n{1} 个音频 · {2}', data['name'], data['count'], data['status'])
            if key:
                if not visit:
                    content += '\n' + tr('{0} 次进入', data['visits'])
                content += '\n\n' + tr('Universe ID: {0}\nPlace ID: {1}\n服务器 ID: {2}',
                                          data['universe_id'] or '—', data['place_id'] or '—', data['server_id'] or '—')
                if description:
                    content += '\n\n' + description
            self.details.setPlainText(content)
            return
        if data.get('kind') == 'experience':
            self.details.setPlainText(tr('{0}\n\n{1} 个独立音频 · {2} 次进入\n{3} 个还原点\n\nUniverse ID: {4}\n最近 Place ID: {5}\n\n{6}',
                data['name'], data['count'], data.get('visits', 0), data.get('restore_count', 0), data['universe_id'] or '—',
                data['place_id'] or '—', description))
            return
        self.details.setPlainText(tr('{0}\n\n{1} 个音频 · {2}\n\nPlace ID: {3}\nUniverse ID: {4}\n服务器 ID: {5}\n\n{6}', data['name'], data['count'], data['status'], data['place_id'] or '—', data['universe_id'] or '—', data['server_id'] or '—', description))

    def choose(self, folder):
        self.chosen.emit(folder)
        self.close()

    def open_selected(self):
        data = self.selected()
        if data:
            self.choose(data["folder"])

    def reveal_selected(self):
        data = self.selected()
        if data:
            try:
                folder = data.get('cover_folder') or data['folder']
                if not Path(folder).is_dir():
                    raise FileNotFoundError(tr('会话目录已不存在，请刷新列表'))
                QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
            except OSError as exc:
                self.status.setText(str(exc))
