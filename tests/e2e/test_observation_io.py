"""Regression for transient Windows destination locks; no database/device writes."""
import json
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from observation_io import replace_snapshot


@pytest.mark.skipif(os.name != 'nt', reason='Windows file sharing behavior')
def test_actual_windows_reader_lock_is_retried():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        replace_snapshot(root, dict(at='2026-12-05T00:00:00Z', value='old'))
        locked = threading.Event()

        def reader():
            with (root / 'current.json').open('rb'):
                locked.set()
                threading.Event().wait(.12)

        thread = threading.Thread(target=reader)
        thread.start()
        assert locked.wait(2)
        row = dict(at='2026-12-05T00:00:01Z', value='new')
        replace_snapshot(root, row)
        thread.join()
        assert json.loads((root / 'current.json').read_bytes()) == row


def test_persistent_lock_fails_without_replacing_last_good_observation():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        row = dict(at='2026-12-05T00:00:00Z', value='old')
        replace_snapshot(root, row)
        with patch.object(Path, 'replace', side_effect=PermissionError('locked')) as replace:
            with pytest.raises(PermissionError):
                replace_snapshot(root, dict(at='2026-12-05T00:00:01Z'), attempts=3, retry_seconds=0)
            assert replace.call_count == 3
        assert json.loads((root / 'current.json').read_bytes()) == row
