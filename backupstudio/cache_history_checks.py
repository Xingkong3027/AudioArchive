"""Cache and history-window integration checks, included in the frozen release."""
from pathlib import Path
from dataclasses import replace
import datetime as dt
import shutil
from .storage import SessionStore, atomic_json


def check_cache_history(window, app, wait, root, report):
    import miniaudio
    window.resize(1100, 760)
    window.experience_button.setChecked(False)
    window.list_wave_action.setChecked(True)
    app.processEvents()
    keys = [window.model.cover_key(row) for row in window.model.rows]
    wait(lambda: all(window.model.waveforms.get(key) for key in keys))
    window.player._device_factory = lambda: miniaudio.PlaybackDevice(nchannels=2, sample_rate=44100,
        buffersize_msec=50, backends=[miniaudio.Backend.NULL])
    errors = []
    window.player.failed.connect(errors.append)
    window.table.selectRow(0)
    window.play_path(window.proxy_row(0)["path"])
    wait(lambda: window.player.state == "playing" and window.player.position > .05)
    window.play_pause()
    wait(lambda: window.player.state == "paused" and not window.wave_task and not window.io_task)
    cached = Path(window.player.path)
    assert cached.parent == window.audio_cache.blobs and str(cached) != window.current_path
    window.list_wave_action.setChecked(False)
    wait(lambda: not window.cover_task and not window.list_wave_task)
    old_wave = {key: window.model.waveforms[key] for key in keys}
    resets = []
    window.model.modelReset.connect(lambda: resets.append(True))
    store = window.engine.store
    old_folder = store.folder
    window.open_history()
    wait(lambda: not window.history_dialog.loading and window.io_task is None)
    window.history_dialog.search.setText(str(old_folder))
    assert window.history_dialog.selected()["folder"] == str(old_folder)
    window.history_dialog.search.clear()
    archive = window.engine.experience
    archive.settings = replace(archive.settings, experience_enabled=True)
    window.settings.experience_enabled = True
    job = archive.retry(store)[0]
    archive.apply_result({"job": job, "info": {"name": "星光小镇 · 缓存播放测试", "description": "目录更新时，试听与列表波形保持稳定。", "universe_id": "200"},
                          "image": (store.folder / "experience.png").read_bytes()})
    window.start_scan()
    wait(lambda: window.io_task is None)
    assert store.folder != old_folder and not old_folder.exists()
    assert window.live_folder == store.folder
    assert window.history_dialog.selected()["folder"] == str(store.folder)
    assert window.history_dialog.isEnabled()
    window.history_dialog.close()
    assert Path(window.current_path).parent == store.folder
    assert Path(window.player.path) == cached and window.player.state == "paused" and not errors
    assert not resets, "Renaming reset the audio model"
    assert [window.model.cover_key(row) for row in window.model.rows] == keys
    assert all(window.model.waveforms[key] is old_wave[key] for key in keys), "Renaming discarded cached row waveforms"
    window.clean_audio_cache()
    wait(lambda: window.io_task is None)
    assert cached.is_file() and all((store.folder / record.filename).is_file() for record in store.records)
    window.player.seek(.6)
    wait(lambda: abs(window.player.position - .6) < .05)
    assert window.player.state == "paused"
    # Representative synthetic history, including several dates and duplicate game names.
    for day in range(4):
        for i in range(4):
            example = SessionStore.create(window.engine.root, dt.datetime(2026, 9, 20 + day, 18 + i, 10, 20))
            example.records = list(store.records[:(i % len(store.records)) + 1])
            example.save()
            atomic_json(example.folder / "experience.json", {"version": 1, "session_id": example.session_id,
                "name": ["海港夜景", "星光小镇", "山谷探索", "城市漫游"][i], "server_id": f"server-{day}-{i}",
                "place_id": str(1000 + i), "universe_id": str(2000 + i), "status": "ready", "description": "示例历史会话，可按日期、名称或 ID 查找。"})
            shutil.copyfile(store.folder / "experience.png", example.folder / "experience.png")
    window.open_history()
    dialog = window.history_dialog
    wait(lambda: not dialog.loading and window.io_task is None)
    assert not dialog.all_days
    dialog.load_all.click()
    wait(lambda: not dialog.loading and window.history_task is None)
    assert dialog.proxy.rowCount() >= 18 and dialog.dates.count() >= 5
    dialog.search.setText("2002")
    assert dialog.proxy.rowCount() == 4
    dialog.search.setText("no-such-experience")
    assert dialog.proxy.rowCount() == 0 and not dialog.open.isEnabled()
    dialog.search.clear()
    dialog.dates.setCurrentRow(2)
    assert 0 < dialog.proxy.rowCount() < len(dialog.entries)
    dialog.dates.setCurrentRow(0)
    for width, height, label in ((960, 600, "history"), (700, 460, "history-compact")):
        dialog.resize(width, height)
        app.processEvents()
        assert dialog.width() == width and dialog.height() == height
        assert dialog.preview_panel.isVisible() == (width >= 900)
        dialog.grab().save(str(Path(report).parent / f"AudioArchive-{label}.png"))
    dialog.choose(str(store.folder))
    wait(lambda: window.io_task is None and window.browse_task is None)
    assert window.history_folder == store.folder and window.view_store.session_id == store.session_id
    # History playback uses the same validated snapshot; changing the archive folder cannot affect it.
    window.release_player()
    wait(lambda: window.player.path is None)
    window.play_path(window.proxy_row(0)["path"])
    wait(lambda: window.player.state == "playing" and window.player.position > .05)
    assert Path(window.player.path).parent == window.audio_cache.blobs
    window.live_button.click()
    assert window.history_folder is None and window.view_store.session_id == store.session_id
    window.release_player()
    wait(lambda: window.player.path is None and not window.wave_task)
    window.settings.experience_enabled = False
    archive.settings = replace(archive.settings, experience_enabled=False)
    return ["live and history playback use pinned cache snapshots", "folder rename preserves playback and row waveforms without model reset",
            "cache cleanup skips playback and never deletes backups", "history window date and ID search", "history window 960x600 and 700x460 layouts", "history selection and return to live"]
