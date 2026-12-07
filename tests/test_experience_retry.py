from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backupstudio.config import Settings
from backupstudio.experience import ExperienceArchive, read_experience
from backupstudio.storage import SessionStore, atomic_json


class ExperienceRetryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = Settings(str(self.root / 'source'), str(self.root / 'backup'),
                                 auto_update_info=False, auto_update_cover=False)
        self.archive = ExperienceArchive(self.settings)
        self.clock = 100_000
        timer = patch('time.time', side_effect=lambda: self.clock)
        timer.start()
        self.addCleanup(timer.stop)

    def attach(self, mode, data=None):
        folder = self.root / mode
        folder.mkdir(exist_ok=True)
        store = SessionStore(folder)
        store.layout['mode'] = mode
        state = data or dict(version=1, session_id=store.session_id, place_id='10', universe_id='20',
                             server_id='first', latest_visit_id='visit-1', decorated=True)
        store.session_id = state['session_id']
        atomic_json(folder / 'experience.json', state)
        self.archive.entries[store.session_id] = dict(store=store, data=state, inflight=False)
        self.archive.current_session_id = store.session_id
        return store

    def test_first_fetch_and_independent_freeze_in_all_modes(self):
        for mode in ('time', 'experience', 'shared_identity'):
            with self.subTest(mode=mode):
                store = self.attach(mode)
                job, = self.archive.jobs(only=store.session_id)
                self.assertTrue(job['api_info'] and job['api_cover'])
                self.archive.apply_result(dict(job=job, info=dict(name='Experience', universe_id='20'),
                                               cover_error='HTTP 503: temporary outage'))
                self.clock += self.settings.experience_retry_seconds
                cover, = self.archive.jobs(only=store.session_id)
                self.assertFalse(cover['api_info'])
                self.assertTrue(cover['api_cover'])
                self.assertIn('HTTP 503', read_experience(store)['error'])

    def test_three_retries_persist_through_restart_and_manual_refresh_resets(self):
        store = self.attach('time')
        for i in range(4):
            job, = self.archive.jobs()
            self.archive.apply_result(dict(job=job, error='HTTP 429', retry_after=60))
            self.assertEqual(read_experience(store)['fetch_failures']['info']['count'], i + 1)
            self.clock += 59
            self.assertFalse(self.archive.jobs())
            self.clock += 1
        self.clock += 86_400
        self.assertFalse(self.archive.jobs())
        saved = read_experience(store)
        self.archive = ExperienceArchive(self.settings)
        store = self.attach('time', saved)
        self.assertFalse(self.archive.jobs())
        manual, = self.archive.retry(store)
        self.assertTrue(manual['force_refresh'])
        self.assertEqual(read_experience(store)['fetch_failures'], {})

    def test_timed_and_new_visit_reset(self):
        for policy, seconds in (('hour', 3600), ('day', 86400), ('visit', 0)):
            with self.subTest(policy=policy):
                self.archive = ExperienceArchive(replace(self.settings, experience_retry_limit=0, experience_retry_reset=policy))
                store = self.attach('experience')
                job, = self.archive.jobs()
                self.archive.apply_result(dict(job=job, error='Offline'))
                state = read_experience(store)
                if seconds:
                    self.clock += seconds - 1
                    self.assertFalse(self.archive.jobs())
                    self.clock += 1
                else:
                    self.assertFalse(self.archive.jobs())
                    state['latest_visit_id'] = 'visit-2'
                    store = self.attach('experience', state)
                new_attempt, = self.archive.jobs()
                self.archive.apply_result(dict(job=new_attempt, error='Still offline'))
                self.assertEqual(read_experience(store)['fetch_failures']['info']['count'], 1)

    def test_universe_only_failure_records_reason(self):
        store = self.attach('shared_identity')
        state = read_experience(store)
        state.update(name='Saved', universe_id='')
        (store.folder / 'experience.png').write_bytes(b'previous image')
        store = self.attach('shared_identity', state)
        job, = self.archive.jobs()
        self.assertTrue(job['resolve_only'])
        self.assertIs(self.archive.apply_result(dict(job=job, error='Place lookup returned HTTP 403')), store)
        self.assertIn('Place lookup returned HTTP 403', read_experience(store)['error'])
