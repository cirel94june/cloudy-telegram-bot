"""Local legacy-route mode. Shared Home execution never uses this fallback.

Absent setting preserves the old installation; explicit fixed mode and
unrecognized values select one primary model, without automatic fallback.
The first configured primary model is the fixed selection. No config writes.
"""
import os
import random

def automatic():
    return os.environ.get("AIONSHOME_TG_ROUTE_MODE","legacy").strip().lower()=="legacy"

def models(configured):
    return list(configured) if automatic() else list(configured[:1])

def choose(configured):
    available=models(configured)
    if not available:
        raise ValueError("no_primary_model")
    return random.choice(available) if automatic() else available[0]

def backup_allowed(key,url,configured):
    return automatic() and bool(key and url and configured)

def cache_retry_count():
    return 2 if automatic() else 0
