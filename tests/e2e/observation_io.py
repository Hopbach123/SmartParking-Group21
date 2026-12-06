"""Small filesystem boundary shared by the live recorder and its regression."""
import json
import time


def replace_snapshot(directory, snapshot, attempts=20, retry_seconds=.025):
    temporary = directory / 'current.tmp'
    temporary.write_text(json.dumps(snapshot, default=str), encoding='utf8')
    for attempt in range(attempts):
        try:
            temporary.replace(directory / 'current.json')
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(retry_seconds)
