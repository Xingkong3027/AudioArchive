import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from unittest.mock import patch
from backupstudio.catalog import BackupEngine, browse_session, rebuild_index, list_sessions
from backupstudio.config import Settings
from backupstudio.demo import create_demo
from backupstudio.experience import ExperienceArchive, LogTracker, read_experience, image_assets, repair_folder_icon
from backupstudio.storage import atomic_json, SessionStore

SERVER_A = "aaaaaaaa-1111-2222-3333-444444444444"
SERVER_B = "bbbbbbbb-1111-2222-3333-444444444444"


def join(server=SERVER_A, place="100", universe="200"):
    return (f"2026-09-30T08:00:00.000Z,1,1,6 [FLog::Output] ! Joining game '{server}' place {place} at 127.0.0.1\n"
            f"2026-09-30T08:00:00.001Z,1,1,6 [FLog::GameJoinLoadTime] Report game_join_loadtime: placeid:{place}, universeid:{universe},\n")


def icon_bytes():
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage, QColor
    image = QImage(64, 64, QImage.Format.Format_ARGB32)
    image.fill(QColor("#438578"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = replace(create_demo(self.root), experience_enabled=True, roblox_logs=str(self.root / "logs"))
        self.logs = Path(self.settings.roblox_logs)
        self.logs.mkdir()
        self.log = self.logs / "test_Player_1.log"
        self.log.write_text(join(), encoding="utf-8")
        self.engine = BackupEngine(self.settings.source, self.settings.backup_root, stable_seconds=0)
        self.archive = self.engine.experience = ExperienceArchive(self.settings)
        self.clock = time.monotonic() + 10

    def tearDown(self):
        self.tmp.cleanup()

    def scan(self, enabled=True, seconds=2):
        self.clock += seconds
        with patch("time.monotonic", return_value=self.clock):
            return self.engine.scan(enabled)

    def backed(self):
        self.scan()
        return self.scan()["store"]

    def append(self, text):
        with self.log.open("a", encoding="utf-8") as handle:
            handle.write(text)

    def add_audio(self, name):
        source = Path(self.settings.source)
        shutil.copyfile(source / "glass_theme", source / name)

    def success(self, job, title="测试 / 体验: A"):
        return {"job": job, "info": {"universe_id": "200", "name": title, "description": "测试简介"}, "image": icon_bytes()}

    def test_metadata_sidecar_and_audio_index_separate(self):
        store = self.backed()
        data = read_experience(store)
        self.assertEqual((data["server_id"], data["place_id"], data["universe_id"]), (SERVER_A, "100", "200"))
        self.assertEqual(len(store.records), 3)
        before = (store.folder / "experience.json").read_bytes()
        store.save()
        self.assertEqual(before, (store.folder / "experience.json").read_bytes())

    def test_late_response_updates_old_session_only(self):
        old = self.backed()
        old_index = old.path.read_bytes()
        job = self.archive.jobs()[0]
        self.append(join(SERVER_B, "101", "201"))
        self.add_audio("new_sound")
        self.scan(seconds=.5)
        new = self.scan()["store"]
        self.archive.apply_result(self.success(job))
        self.assertEqual(read_experience(old)["name"], "测试 / 体验: A")
        self.assertEqual(read_experience(new)["server_id"], SERVER_B)
        self.assertFalse(read_experience(new)["name"])
        self.assertEqual([r.original_name for r in new.records], ["new_sound"])
        self.assertEqual(old_index, old.path.read_bytes())

    def test_stale_request_and_changed_identity_cannot_write(self):
        store = self.backed()
        first = self.archive.jobs()[0]
        second = self.archive.retry(store)[0]
        self.assertIsNone(self.archive.apply_result(self.success(first)))
        data = read_experience(store)
        data["server_id"] = SERVER_B
        atomic_json(store.folder / "experience.json", data)
        self.assertIsNone(self.archive.apply_result(self.success(second)))
        self.assertFalse((store.folder / "experience.png").exists())

    def test_request_language_change_invalidates_inflight(self):
        store = self.backed()
        job = self.archive.jobs()[0]
        self.archive.configure(replace(self.settings, experience_language="en-US"))
        self.assertIsNone(self.archive.apply_result(self.success(job)))
        self.assertEqual(self.archive.jobs()[0]["language"], "en-US")
        self.assertFalse(read_experience(store)["name"])

    def test_retry_disabled_manual_retry_and_retry_after(self):
        store = self.backed()
        job = self.archive.jobs()[0]
        self.archive.apply_result({"job": job, "error": "429", "retry_after": 60})
        self.assertEqual(self.archive.jobs(), [])
        self.archive.configure(replace(self.settings, experience_auto_retry=False))
        with patch("time.monotonic", return_value=self.clock + 1000):
            self.assertEqual(self.archive.jobs(), [])
        self.assertTrue(self.archive.retry(store))
        self.assertNotIn(" - ", store.folder.name)
        self.assertFalse((store.folder / "desktop.ini").exists())

    def test_named_folder_icon_and_committed_paths_and_index_rebuild(self):
        store = self.backed()
        original = store.folder
        records = [r.filename for r in store.records]
        self.archive.apply_result(self.success(self.archive.jobs()[0]))
        self.assertEqual(self.archive.decorate(self.engine, {original}), [])
        renames = self.archive.decorate(self.engine, set())
        self.assertEqual(len(renames), 1)
        self.assertIn(" - 测试 _ 体验_ A", store.folder.name)
        self.assertFalse(original.exists())
        self.assertTrue(all(path.is_file() for _, path in self.engine.committed.values()))
        self.assertEqual(len(list_sessions(self.engine.root)), 1)
        self.assertEqual([r.filename for r in browse_session(store.folder).records], records)
        self.assertEqual([r.filename for r in rebuild_index(store.folder).records], records)
        self.assertIn("IconResource=folder.ico,0", (store.folder / "desktop.ini").read_text(encoding="utf-16"))
        import struct
        self.assertEqual(struct.unpack("<HHH", (store.folder / "folder.ico").read_bytes()[:6]), (0, 1, 7))
        repair_folder_icon(store.folder)
        self.assertEqual(self.archive.decorate(self.engine, set()), [])

    def test_icon_failure_leaves_time_only_folder(self):
        store = self.backed()
        result = self.success(self.archive.jobs()[0])
        result["image"] = b"not png"
        self.archive.apply_result(result)
        self.assertEqual(read_experience(store)["status"], "error")
        self.assertEqual(self.archive.decorate(self.engine, set()), [])
        self.assertNotIn(" - ", store.folder.name)

    def test_unknown_old_session_never_uses_live_identity(self):
        self.backed()
        old = SessionStore.create(self.engine.root)
        with self.assertRaisesRegex(ValueError, "可靠"):
            self.archive.retry(old)

    def test_leave_then_join_keeps_new_files_seen_during_transition(self):
        old = self.backed()
        self.append("2026-09-30T08:00:01Z,1,1,6 [FLog::SingleSurfaceApp] leaveUGCGameInternal\n")
        self.scan(seconds=.5)
        self.add_audio("between_games")
        self.scan(seconds=.3)
        self.append(join(SERVER_B, "101", "201"))
        self.scan(seconds=.3)
        new = self.scan()["store"]
        self.assertNotEqual(new.session_id, old.session_id)
        self.assertEqual([r.original_name for r in new.records], ["between_games"])

    def test_join_and_cache_deletion_only_one_boundary(self):
        self.backed()
        self.append(join(SERVER_B, "101", "201"))
        self.add_audio("new_sound")
        self.scan(seconds=.5)
        new = self.scan(seconds=1)["store"]
        (Path(self.settings.source) / "glass_theme").unlink()
        self.scan(seconds=.5)
        self.scan(seconds=1.1)
        self.assertEqual(new.session_id, self.engine.store.session_id)
        self.assertEqual(len(list_sessions(self.engine.root)), 2)

    def test_pause_log_switch_does_not_write_or_create_until_resumed(self):
        old = self.backed()
        self.append(join(SERVER_B, "101", "201"))
        self.add_audio("after_pause")
        self.scan(False)
        self.scan(False)
        self.assertEqual(len(list_sessions(self.engine.root)), 1)
        self.assertIs(self.engine.store, old)
        self.scan()
        new = self.scan()["store"]
        self.assertNotEqual(old.session_id, new.session_id)
        self.assertEqual([r.original_name for r in new.records], ["after_pause"])

    def test_partial_lines_and_mismatched_old_metrics(self):
        reader = LogTracker(self.logs)
        reader.poll()
        self.append(join(SERVER_B, "101", "201").split("\n")[0])
        reader.poll()
        self.assertEqual(reader.identity["server_id"], SERVER_A)
        self.append("\n")
        reader.poll()
        self.assertEqual(reader.identity["server_id"], SERVER_B)
        reader.consume("[FLog::GameJoinLoadTime] placeid:100, universeid:200")
        self.assertEqual(reader.identity["universe_id"], "")

    def test_old_log_not_used_and_truncation_clears_previous_universe(self):
        os.utime(self.log, (time.time() - 900, time.time() - 900))
        reader = LogTracker(self.logs)
        reader.poll()
        self.assertIsNone(reader.identity)
        self.log.write_text(join(), encoding="utf-8")
        reader.poll()
        self.assertEqual(reader.identity["universe_id"], "200")
        self.log.write_text(join(SERVER_B, "1", "2"), encoding="utf-8")
        reader.poll()
        self.assertEqual(reader.identity["universe_id"], "2")

    def test_settings_round_trip_and_limits(self):
        profile = self.root / "profile"
        replace(self.settings, experience_retry_seconds=1, experience_language="injected\r\nvalue").save(profile)
        loaded = Settings.load(profile, self.root)
        self.assertEqual(loaded.experience_retry_seconds, 5)
        self.assertEqual(loaded.experience_language, "")

    def test_same_universe_different_server_rotates(self):
        old = self.backed()
        self.append(join(SERVER_B))
        self.add_audio("another_server")
        self.scan()
        new = self.scan()["store"]
        self.assertNotEqual(old.session_id, new.session_id)
        self.assertEqual(read_experience(new)["universe_id"], "200")
        self.assertEqual(read_experience(new)["server_id"], SERVER_B)

    def test_cache_loss_then_delayed_join_does_not_create_extra_session(self):
        old = self.backed()
        self.add_audio("new_sound")
        (Path(self.settings.source) / "night_signal").unlink()
        self.scan(seconds=.5)
        self.scan(seconds=1.1)
        self.append(join(SERVER_B, "101", "201"))
        self.scan(seconds=.5)
        new = self.scan(seconds=2)["store"]
        self.assertNotEqual(old.session_id, new.session_id)
        self.assertEqual(read_experience(new)["server_id"], SERVER_B)
        self.assertEqual(len(list_sessions(self.engine.root)), 2)

    def test_sidecar_write_error_does_not_block_audio_backup(self):
        self.scan()
        with patch("backupstudio.experience.atomic_json", side_effect=OSError("locked sidecar")):
            result = self.scan()
        self.assertEqual(len(result["store"].records), 3)

    def test_rename_collision_never_overwrites_another_session(self):
        store = self.backed()
        occupied = store.folder.parent / (store.folder.name + " - Test")
        occupied.mkdir()
        marker = occupied / "precious.txt"
        marker.write_text("preserve me")
        self.archive.apply_result(self.success(self.archive.jobs()[0], "Test"))
        self.archive.decorate(self.engine, set())
        self.assertTrue(store.folder.name.endswith("Test (2)"))
        self.assertEqual(marker.read_text(), "preserve me")


if __name__ == "__main__":
    unittest.main()
