"""Source/frozen regressions for multi-selection metadata restoration."""
from pathlib import Path
import sys
from unittest.mock import patch
from PySide6.QtCore import QItemSelectionModel, QPoint
from PySide6.QtWidgets import QDialog, QMenu
from .app import MainWindow
from .config import Settings
from .storage import SessionStore
from .catalog import metadata, verify_session
from .customization import customize_record, pending
from .metadata_restore import extract_tags
from .metadata_ui import MetadataRestoreDialog
from .i18n import configure_language


def check_version211(app, wait, root, report):
    import miniaudio
    source=root/'v211-source'; source.mkdir()
    settings=Settings(str(source),str(root/'v211-archives'),backup_auto_start=False,
                      experience_enabled=False,api_info=False,api_cover=False,volume=0,list_waveforms=False)
    asset=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[1]))/'assets/test-tone.ogg'
    store=SessionStore.create(Path(settings.backup_root))
    originals={}
    for i in range(6):
        record,_=store.copy_source(asset,dict(metadata(asset),_policy=dict(mode='number_title',fields={'title':'replace'})),source_name=f'source-{i}')
        originals[record.id]=extract_tags(asset)
        customize_record(store,record,dict(name='Experience title'))
    window=MainWindow(root/'v211-profile',settings,autostart=False)
    window.player._device_factory=lambda:miniaudio.PlaybackDevice(nchannels=2,sample_rate=44100,backends=[miniaudio.Backend.NULL])
    try:
        window.engine.store=store; window.live_folder=store.folder
        window.show(); window.display_store(store); app.processEvents()
        chosen={r.id for r in store.records[:5]}; untouched=store.records[5]
        before=(store.folder/untouched.filename).read_bytes()
        for row in range(window.proxy.rowCount()):
            if window.proxy_row(row)['id'] in chosen:
                window.table.selectionModel().select(window.proxy.index(row,0),
                    QItemSelectionModel.SelectionFlag.Select|QItemSelectionModel.SelectionFlag.Rows)
        assert len(window.selected_paths())==5
        labels=[]
        class InspectMenu(QMenu):
            def exec(self, *_):
                labels.extend(a.text() for a in self.actions())
        with patch('backupstudio.app.QMenu',InspectMenu):
            window.context_menu(QPoint(8,window.table.rowViewportPosition(0)+8))
        assert '还原选中音频的元数据…' in labels
        # Right-clicking a selected row must retain all five selected records.
        assert len(window.selected_paths())==5
        path=str(store.folder/store.records[0].filename)
        window.play_path(path)
        wait(lambda:window.player.state=='playing' and not window.wave_task and not window.play_prepare_task)
        window.player.toggle(); wait(lambda:window.player.state=='paused')
        dialog=MetadataRestoreDialog(6,5,parent=window)
        assert dialog.scope.currentData()=='selected'
        dialog.show(); app.processEvents()
        dialog.grab().save(str(report.with_name(report.stem+'-v211-restore.png')))
        dialog.close(); dialog.deleteLater()
        with patch.object(MetadataRestoreDialog,'exec',lambda _:QDialog.DialogCode.Accepted):
            window.restore_metadata()
            assert window.metadata_job and len(window.metadata_job['ids'])==5
            wait(lambda:not window.metadata_job and not window.io_task and not window.io_queue,seconds=25)
        assert len(store.records)==6 and verify_session(store.folder)==(6,[])
        assert all(extract_tags(store.folder/r.filename)==originals[r.id] and not pending(r)
                   and r.metadata_restored_at for r in store.records if r.id in chosen)
        assert (store.folder/untouched.filename).read_bytes()==before
        assert window.player.state=='paused' and window.current_path==path
        assert window.table.verticalHeader().defaultSectionSize()==36
        assert sum(bool(r.metadata_restored_at) for r in window.view_store.records)==5
        # The same controller works from a loaded history session and selects all
        # only when requested from the session menu.
        window.history_folder=store.folder; window.display_store(store); app.processEvents()
        assert '还原元数据' in [a.text() for a in window.history_more_button.menu().actions()]
        configure_language('en')
        english=MetadataRestoreDialog(6,5,True,window)
        assert english.windowTitle()=='Restore audio metadata' and english.scope.currentData()=='all'
        english.show(); app.processEvents()
        english.grab().save(str(report.with_name(report.stem+'-v211-restore-en.png')))
        english.close(); english.deleteLater(); configure_language('zh-CN')
        with patch.object(MetadataRestoreDialog,'exec',lambda _:QDialog.DialogCode.Accepted):
            window.restore_metadata(True)
            wait(lambda:not window.metadata_job and not window.io_task and not window.io_queue,seconds=25)
        assert all(r.metadata_restored_at for r in store.records)
        assert verify_session(store.folder)==(6,[])
    finally:
        configure_language('zh-CN'); window.close()
        wait(lambda:not window.isVisible())
    return ['multi-select metadata restoration in live and history lists',
            'restoration retains paused preview, 36px rows and unselected files',
            'metadata recovery dialog defaults and English layout']
