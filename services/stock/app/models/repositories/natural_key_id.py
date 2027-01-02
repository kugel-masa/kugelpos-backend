# Copyright 2026 masa@kugel
"""An ``_id`` derived from a document's natural key.

A unique index guards nothing while it does not exist: a delivery that arrives
before tenant setup, or after the tenant database was dropped, makes MongoDB
create the collection with no index. ``_id`` is unique from the moment the
collection exists, so of two concurrent inserts of one key only one succeeds,
and the other gets E11000. The journal and report log writers do the same (#295).
"""

import hashlib
import json


def natural_key_id(key: dict) -> str:
    """The same key always gives the same id, whatever the order of its fields."""
    return hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode("utf-8")).hexdigest()
