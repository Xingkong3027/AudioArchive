"""Regression checks for shared list order, artwork, colors, and hash search."""
from base64 import b64encode
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

from mutagen.flac import Picture
from mutagen.oggvorbis import OggVorbis
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

from .app import MainWindow
from .config import Settings
from .groups_ui import UNASSIGNED_PLAYLIST
from .storage import atomic_json, file_hash
from .widgets import GROUP_COLOR_ROLE


def check_shared_presentation(app, wait, root, report):
    asset = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets/test-tone.ogg'
    work = root / 'shared-presentation'
    work.mkdir()
    settings = Settings(str(work / 'source'), str(work / 'backup'), backup_layout='shared',
                        backup_auto_start=False, experience_enabled=True, register_smtc=False,
                        cover_loading='all', ui_language='zh-CN')
    window = MainWindow(work / 'settings', settings, autostart=False)
    library = window.engine.shared
    key = 'U314'
    identity = dict(universe_id='314', place_id='271')
    experience = library.experience_folder(key)
    experience.mkdir(parents=True)
    audio_cover = QImage(36, 36, QImage.Format.Format_RGB32)
    audio_cover.fill(QColor('#f25c40'))
    art_file = work / 'art.png'
    assert audio_cover.save(str(art_file))
    cover = Picture()
    cover.type, cover.mime, cover.width, cover.height = 3, 'image/png', 36, 36
    cover.data = art_file.read_bytes()
    background = QImage(36, 36, QImage.Format.Format_RGB32)
    background.fill(QColor('#4060db'))
    assert background.save(str(experience / 'experience.png'))
    atomic_json(experience / 'experience.json', dict(identity, version=1,
                session_id='shared-experience:' + key, name='Test experience'))
    digests = {}
    with library.transaction() as data:
        exp = library.experience(data, key, identity)
        for number in (3, 1, 2):
            path = work / f'{number}.ogg'
            shutil.copy2(asset, path)
            audio = OggVorbis(path)
            audio.tags.clear()
            audio['title'] = [f'Audio {number}']
            if number == 2:
                audio['metadata_block_picture'] = [b64encode(cover.write()).decode()]
            audio.save()
            digest = digests[number] = file_hash(path)
            stamp = f'2026-10-01T09:00:00.00000{number}+08:00'
            library.ensure_audio(data, path, digest, path.name, stamp, lambda: False)
            link = library.link(exp, digest, stamp, path.name)
            if number == 2:
                link['alias'] = 'Z Alias.ogg'
        exp['playlists'].update({
            'one': dict(number=1, name='One', color='#ebb450', members=[digests[2]]),
            'two': dict(number=2, name='Two', color='#b593fc', members=[digests[2]]),
        })
        data['playlists']['global-one'] = dict(number=3, name='Global', color='#449958', members=[digests[1]])

    try:
        window.show()
        window.display_store(library.view(key))
        wait(lambda: not window.cover_task and len(window.model.covers) == 3)
        sort_column = window.table.horizontalHeader()
        expected = [digests[i] for i in (1, 2, 3)]
        def displayed_ids():
            return [window.proxy_row(i)['id'] for i in range(window.proxy.rowCount())]

        window.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        assert displayed_ids() == expected
        assert [window.proxy_row(i)['sequence'] for i in range(3)] == [1, 2, 3]
        window.search.setText('  ' + digests[2][4:20].upper() + '  ')
        assert displayed_ids() == [digests[2]]
        window.search.clear()
        window.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        assert displayed_ids() == list(reversed(expected))
        window.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        assert sort_column.sortIndicatorSection() == 0

        def icon_color(i):
            icon = window.proxy.index(i, 0).data(Qt.ItemDataRole.DecorationRole)
            return icon.pixmap(28, 28).toImage().pixelColor(14, 14).name()
        assert icon_color(0) == '#4060db' and icon_color(1) == '#f25c40'
        assert window.proxy.index(1, 0).data(GROUP_COLOR_ROLE) == '#ebb450'
        position = window.shared_playlist.findData('two')
        assert not window.shared_playlist.itemIcon(position).isNull()
        window.shared_playlist.setCurrentIndex(position)
        assert displayed_ids() == [digests[2]]
        assert window.proxy.index(0, 0).data(GROUP_COLOR_ROLE) == '#b593fc'
        window.grab().save(str(report.with_name(report.stem + '-shared-playlist-color.png')))

        window.shared_playlist.setCurrentIndex(0)
        window.table.selectRow(2)
        window.edit_shared_members('two')
        wait(lambda: not window.io_task)
        assert window.shared_playlist.currentData() == '' and displayed_ids() == expected
        assert window.proxy.index(2, 0).data(GROUP_COLOR_ROLE) == '#b593fc'

        window.settings.shared_playlist_color_priority = 'large'
        window.display_store(library.view(key))
        assert window.proxy.index(1, 0).data(GROUP_COLOR_ROLE) == '#b593fc'
        window.settings.shared_playlist_color_priority = 'small'
        window.display_store(library.view(key))
        assert window.proxy.index(1, 0).data(GROUP_COLOR_ROLE) == '#ebb450'
        rows = {row['id']: row for row in window.model.rows}
        playing = rows[digests[2]]
        window.current_path = playing['path']
        window.update_playing_label(playing)
        assert window.now_playing.text() == f"Z Alias.ogg ({Path(playing['path']).name})"

        window.shared_playlist.setCurrentIndex(window.shared_playlist.findData('one'))
        def ordered(mode):
            return [window.model.rows[i]['id'] for i in window.playback_order(mode)]

        assert ordered('group_loop') == ordered('group_list') == [digests[2]]
        assert ordered('all') == ordered('list') == [digests[2], digests[3], digests[1]]
        with patch.object(window, 'play_path') as play:
            window.play_mode.setCurrentIndex(window.play_mode.findData('group_list'))
            window.play_finished()
            play.assert_not_called()
            window.play_mode.setCurrentIndex(window.play_mode.findData('group_loop'))
            window.play_finished()
            play.assert_called_once_with(playing['path'])
            play.reset_mock()
            window.play_mode.setCurrentIndex(window.play_mode.findData('list'))
            window.play_finished()
            play.assert_called_once_with(rows[digests[3]]['path'])
            assert window.shared_playlist.currentData() == 'two'
            play.reset_mock()
            window.current_path = rows[digests[1]]['path']
            window.play_finished()
            play.assert_not_called()
            window.play_mode.setCurrentIndex(window.play_mode.findData('all'))
            window.play_finished()
            play.assert_called_once_with(playing['path'])
        window.current_path = None

        window.shared_playlist.setCurrentIndex(window.shared_playlist.findData(UNASSIGNED_PLAYLIST))
        assert displayed_ids() == [digests[1]], 'A global playlist must not change the unassigned experience scope'
        assert [record.id for record in window.shared_playlist_records(UNASSIGNED_PLAYLIST)] == displayed_ids()
        window.history_more_button.menu().aboutToShow.emit()
        assert window.playlist_batch_menu.isEnabled() and window.playlist_copy.isEnabled()
        assert not window.playlist_edit.isVisible() and not window.playlist_dissolve.isVisible()
        with patch.object(window, 'shared_transfer') as transfer, patch.object(window, 'shared_delete') as remove:
            window.playlist_copy.trigger()
            window.playlist_export.trigger()
            window.playlist_delete.trigger()
            assert [call.args for call in transfer.call_args_list] == [(True, True), (True, False)]
            assert all(call.kwargs == {'playlist': UNASSIGNED_PLAYLIST} for call in transfer.call_args_list)
            remove.assert_called_once_with(globally=False, playlist=UNASSIGNED_PLAYLIST)

        window.display_store(library.view())
        wait(lambda: not window.cover_task and
             all(window.model.cover_key(row) in window.model.covers for row in window.model.rows))
        no_art = displayed_ids().index(digests[1])
        placeholder = window.proxy.index(no_art, 0).data(Qt.ItemDataRole.DecorationRole)
        assert placeholder.cacheKey() == window.model.placeholder.cacheKey()
        window.shared_playlist.setCurrentIndex(window.shared_playlist.findData(UNASSIGNED_PLAYLIST))
        assert set(displayed_ids()) == {digests[2], digests[3]}
        assert {record.id for record in window.shared_playlist_records(UNASSIGNED_PLAYLIST)} == set(displayed_ids())
        return ['shared order by first-seen timestamps before filename aliases', 'hash substring search',
                'embedded artwork priority and restored placeholder', 'playlist row and chooser colors',
                'membership edits preserve current playlist filter and color priority',
                'shared playback label contains display name and physical hash',
                'global playback crosses playlists and group playback stays within filter',
                'unassigned shared audio follows the current library scope and backup-menu actions']
    finally:
        window.close()
        wait(lambda: not window.isVisible())

