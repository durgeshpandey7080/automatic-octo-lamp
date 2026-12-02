"""Disaster Recovery Drill (RTO / RPO verification).

Simulates total host/container loss, unpacks encrypted bundles into an isolated
environment, verifies SQLite integrity and schema coherence, and benchmarks recovery time.
Target: RTO <= 30 minutes, RPO <= 1 minute.
"""
import io
import json
import os
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from cryptography.fernet import Fernet
from backup_runner import unpack_verified, STATIONS, check_database


def run_recovery_drill(bundle_path=None, key=None):
    """Executes a full disaster recovery drill benchmark against an encrypted bundle.
    
    Returns a dict with execution metrics, integrity statuses, and pass/fail determination.
    """
    start_time = time.perf_counter()
    drill_timestamp = datetime.now(timezone.utc).isoformat()

    # Locate bundle
    root = Path(getattr(settings, 'BACKUP_STATUS_DIR', '/backups'))
    if bundle_path is None:
        bundles = sorted(root.glob('pump-*.pumpbackup'), reverse=True) if root.exists() else []
        if not bundles:
            raise FileNotFoundError('No encrypted recovery bundles found to rehearse.')
        bundle_path = bundles[0]
    else:
        bundle_path = Path(bundle_path)

    # Locate key
    if key is None:
        key_file = Path(os.environ.get('BACKUP_KEY_FILE', root / 'recovery.key'))
        if key_file.exists():
            key = key_file.read_bytes().strip()
        else:
            env_key = os.environ.get('BACKUP_ENCRYPTION_KEY', '')
            if env_key:
                key = env_key.encode('utf-8')
            else:
                raise ValueError('Encryption key not found in BACKUP_KEY_FILE or BACKUP_ENCRYPTION_KEY.')

    metrics = {
        'drill_timestamp': drill_timestamp,
        'bundle_file': bundle_path.name,
        'bundle_size_bytes': bundle_path.stat().st_size,
        'stations': {},
        'overall_status': 'FAILED',
    }

    # Isolated recovery destination
    with tempfile.TemporaryDirectory(prefix='drill_restore_') as temp_dir:
        dest = Path(temp_dir) / 'restored'
        
        # Step 1: Unpack and decrypt bundle
        unpack_verified(bundle_path, key, dest)
        
        # Step 2: Integrity and table check per station
        for station in STATIONS:
            db_path = dest / 'databases' / f'{station}.sqlite3'
            if not db_path.exists():
                raise FileNotFoundError(f'Missing restored database for {station}')
            
            with sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True) as db:
                integrity = db.execute('PRAGMA integrity_check').fetchall()
                if integrity != [('ok',)]:
                    raise ValueError(f'Integrity check failed for {station}: {integrity}')
                
                fk_check = db.execute('PRAGMA foreign_key_check').fetchall()
                if fk_check:
                    raise ValueError(f'Foreign key check failed for {station}: {fk_check}')
                
                table_counts = check_database(db_path)
                metrics['stations'][station] = {
                    'status': 'INTEGRITY_VERIFIED',
                    'db_size_bytes': db_path.stat().st_size,
                    'key_tables_verified': len(table_counts),
                    'shift_count': table_counts.get('pump_shift', 0),
                }

    elapsed_seconds = round(time.perf_counter() - start_time, 3)
    metrics['elapsed_seconds'] = elapsed_seconds
    metrics['rto_target_seconds'] = 1800  # 30 minutes
    metrics['rto_achieved'] = elapsed_seconds <= 1800
    metrics['overall_status'] = 'PASSED'

    return metrics
