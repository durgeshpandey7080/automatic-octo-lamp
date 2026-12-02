import json
import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase as UnitTestCase
from cryptography.fernet import Fernet
from django.core.management import call_command

from backup_runner import create_bundle
from pump.recovery_drill import run_recovery_drill


class Phase6RecoveryDrillTests(UnitTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key = Fernet.generate_key()
        self.project = self.root / 'project'
        self.project.mkdir()
        (self.project / '.env').write_text('PUMP_SECRET_KEY=test-recovery')
        (self.project / 'README.md').write_text('recovery instructions')

        # Setup 2 station sqlite databases
        for station in ('station1', 'station2'):
            folder = self.root / 'sources' / station
            folder.mkdir(parents=True)
            with sqlite3.connect(folder / 'db.sqlite3') as db:
                db.executescript(
                    'CREATE TABLE django_migrations(app TEXT, name TEXT); '
                    'CREATE TABLE auth_user(id INTEGER PRIMARY KEY); '
                    'CREATE TABLE pump_shift(id INTEGER PRIMARY KEY, date TEXT); '
                    'CREATE TABLE pump_reading(id INTEGER PRIMARY KEY);'
                )
                db.execute('INSERT INTO pump_shift VALUES (?, ?)', (1, '2026-11-13'))
            (folder / 'media').mkdir()
            (folder / 'media' / 'sample.txt').write_text(f'media-{station}')

        # Create encrypted bundle
        bundle_res = create_bundle(self.root / 'sources', self.project, self.root / 'bundles', self.key)
        self.bundle_file = self.root / 'bundles' / bundle_res['filename']

    def test_disaster_recovery_drill_verification_and_rto(self):
        """Verify the recovery drill unpacks, validates SQLite integrity, checks schema and benchmarks RTO."""
        metrics = run_recovery_drill(bundle_path=self.bundle_file, key=self.key)

        self.assertEqual(metrics['overall_status'], 'PASSED')
        self.assertTrue(metrics['rto_achieved'])
        self.assertLess(metrics['elapsed_seconds'], 5.0)  # Should finish in under 5 seconds
        self.assertIn('station1', metrics['stations'])
        self.assertIn('station2', metrics['stations'])
        self.assertEqual(metrics['stations']['station1']['status'], 'INTEGRITY_VERIFIED')
        self.assertEqual(metrics['stations']['station1']['shift_count'], 1)

    def test_corrupted_bundle_fails_drill(self):
        """Verify that a corrupted bundle is detected and raises an error before database execution."""
        corrupt_bundle = self.root / 'corrupt.pumpbackup'
        corrupt_bundle.write_bytes(self.bundle_file.read_bytes()[:-16] + b'BADKEYBADTOKEN!!')

        with self.assertRaises(Exception):
            run_recovery_drill(bundle_path=corrupt_bundle, key=self.key)
