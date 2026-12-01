"""Isolated integration checks also executed by the compiled application's --self-test."""
from dataclasses import replace
from pathlib import Path
import time
from .experience import ExperienceArchive
from .storage import SessionStore


def check_experience(window, app, wait, root, report):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage, QColor
    from .app import SettingsDialog
    from .experience_network import ExperienceClient
    image = QImage(128, 128, QImage.Format.Format_ARGB32)
    image.fill(QColor("#398e7e"))
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    store = window.engine.store
    source_index = store.path.read_bytes()
    settings = replace(window.settings, experience_enabled=True, roblox_logs=str(root / "empty-logs"))
    archive = window.engine.experience = ExperienceArchive(settings)
    archive.tracker.identity = {"server_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "place_id": "100", "universe_id": "200"}
    archive.bind(store, time.monotonic())
    job = archive.jobs()[0]
    archive.apply_result({"job": job, "info": {"name": "星光小镇 · 体验示例", "description": "方形体验封面与会话信息独立保存。\n这段内容用于验证窄窗口布局。", "universe_id": "200"}, "image": bytes(raw)})
    window.settings.experience_enabled = True
    window.list_wave_action.setChecked(False)
    window.release_player()
    wait(lambda: not window.wave_task and not window.cover_task and not window.list_wave_task and not window.player.path)
    window.history_folder = store.folder
    window.display_store(SessionStore(store.folder).load())
    window.table.selectRow(0)
    window.table.setFocus()
    window.copy_selected()
    copied_before = window.copied_paths
    wait(lambda: not window.cover_task)
    window.start_scan()
    wait(lambda: window.io_task is None)
    assert " - 星光小镇" in store.folder.name
    assert window.history_folder == store.folder
    assert window.view_store.folder == store.folder
    assert all(Path(row["path"]).is_file() for row in window.model.rows)
    assert source_index == store.path.read_bytes()
    assert window.copied_paths != copied_before
    assert all(Path(path).is_file() for path in window.copied_paths)
    assert tuple(Path(url.toLocalFile()) for url in app.clipboard().mimeData().urls()) == tuple(map(Path, window.copied_paths))
    window.experience_button.setChecked(True)
    for width, height, label in ((1100, 760, "experience"), (820, 600, "experience-compact")):
        window.resize(width, height)
        app.processEvents()
        if window.compact:
            window.tabs.setCurrentWidget(window.experience_panel)
        app.processEvents()
        assert window.size().width() == width and window.size().height() == height, (label, window.size())
        assert window.experience_panel.isVisible()
        if not window.compact:
            assert window.backup_panel.isVisible() and window.table.viewport().width() > 180
        assert window.experience_text.viewport().height() > 70
        assert "星光小镇" in window.experience_text.toPlainText()
        assert "aaaaaaaa-bbbb" in window.experience_text.toPlainText()
        window.grab().save(str(Path(report).parent / f"AudioArchive-{label}.png"))
    dialog = SettingsDialog(settings, window)
    assert dialog.language.currentData() == ""
    assert dialog.retry_seconds.value() == 15
    dialog.auto_retry.setChecked(False)
    assert not dialog.retry_seconds.isEnabled()
    dialog.deleteLater()
    class FakeClient(ExperienceClient):
        def __init__(self):
            super().__init__()
            self.calls = []
        def get(self, context, url, callback, binary=False, on_error=None):
            self.calls.append((context["job"]["language"], url))
            if binary:
                callback(bytes(raw))
            elif "/places/" in url:
                callback({"universeId": 200})
            elif "/games/icons?" in url:
                callback({"data": [{"targetId": 200, "state": "Completed", "imageUrl": "https://test.rbxcdn.com/icon.png"}]})
            else:
                callback({"data": [{"id": 200, "name": "Test", "description": "", "rootPlaceId": 100, "creator": {"name": "Creator"}}]})
    client = FakeClient()
    results = []
    client.completed.connect(results.append)
    client.offer([{**job, "token": "test-one", "universe_id": ""}])
    assert results and results[0]["info"]["universe_id"] == "200"
    before = len(client.calls)
    client.offer([{**job, "token": "test-two"}])
    assert len(client.calls) == before
    client.offer([{**job, "token": "test-three", "language": "en-US"}])
    assert len(client.calls) > before
    assert len(results) == 3
    client.cancel()
    client.deleteLater()
    window.settings.experience_enabled = False
    window.experience_button.setChecked(False)
    window.history_folder = None
    window.display_store(window.engine.store)
    return ["session-bound API response and language cache", "square PNG and multi-size ICO", "serialized folder rename and history paths",
            "experience sidebar and 820x600 tab layout", "experience retry settings"]


def check_live_api(wait):
    """Opt-in release check: public example IDs only, never the user's current experience."""
    from .experience_network import ExperienceClient
    from PySide6.QtGui import QImage
    client = ExperienceClient()
    results = []
    def accept(result):
        image = QImage.fromData(result.get("image", b""))
        results.append({"language": result["job"]["language"], "error": result.get("error", ""),
                        "name": result.get("info", {}).get("name", ""), "image_size": [image.width(), image.height()]})
    client.completed.connect(accept)
    try:
        client.offer([{"session_id": "release-diagnostic", "token": language or "default", "generation": "diagnostic",
                       "place_id": "920587237", "universe_id": "", "server_id": "diagnostic", "language": language}
                      for language in ("", "en-US")])
        wait(lambda: len(results) == 2, 55)
        assert all(not result["error"] and result["name"] and result["image_size"] == [512, 512] for result in results), results
        return results
    finally:
        client.cancel()
        client.deleteLater()
