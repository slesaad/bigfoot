"""Add the newer part of a Timeline export to data/Timeline-new.json.

Usage (from backend/): python add_export.py <export.json>

The export may hold the full history or only recent days. Everything up to the end
of the current file is kept as it is, so corrections made there survive.
"""
import copy
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta

from data_generator import FLIGHT_MIN_METERS, _is_new_format, _location_latlng
from public_data import km

# A place this close to a known one is the same place under another ID.
SAME_PLACE_KM = 0.1
GAP = timedelta(hours=12)


def _time(stamp):
    return datetime.fromisoformat(stamp)


def _start(segment):
    return _time(segment["startTime"])


def _end(segment):
    return _time(segment["endTime"])


def _is_path(segment):
    return "timelinePath" in segment


def _reuse_place_ids(segments, known_segments):
    """Rename places in `segments` to the most visited known place at the same spot."""
    visits = Counter()
    where = {}
    for s in known_segments:
        top = s.get("visit", {}).get("topCandidate", {})
        ll = _location_latlng(top.get("placeLocation"))
        if top.get("placeId") and ll:
            visits[top["placeId"]] += 1
            where.setdefault(top["placeId"], ll)
    renamed = {}
    for s in segments:
        top = s.get("visit", {}).get("topCandidate", {})
        pid, ll = top.get("placeId"), _location_latlng(top.get("placeLocation"))
        if not pid or not ll or pid in where:
            continue
        if pid not in renamed:
            near = [k for k, at in where.items()
                    if abs(at[0] - ll[0]) < 0.01 and km(at, ll) <= SAME_PLACE_KM]
            renamed[pid] = max(near, key=visits.__getitem__) if near else pid
        top["placeId"] = renamed[pid]


def add_segments(current, export):
    """Return `current` plus the segments of `export` that end after it."""
    cutoff = max(map(_end, current))
    newer = copy.deepcopy([s for s in export if _end(s) > cutoff])
    kept = current
    for is_path in (False, True):
        # A segment in progress when the current file was exported is cut short
        # there. Its complete version replaces whatever it covers.
        starts = [_start(s) for s in newer if _is_path(s) == is_path]
        if starts and min(starts) < cutoff:
            first = min(starts)
            kept = [s for s in kept if _is_path(s) != is_path or _start(s) < first]
    _reuse_place_ids(newer, kept)
    return kept + sorted(newer, key=_start)


def find_gaps(segments, since):
    """Return (start, end) of stretches longer than GAP without data after `since`."""
    since = _time(since)
    gaps = []
    covered = None
    for s in sorted((s for s in segments if _end(s) >= since), key=_start):
        if covered and _start(s) - covered > GAP:
            gaps.append((covered, _start(s)))
        covered = max(covered, _end(s)) if covered else _end(s)
    return gaps


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit(f"Cannot read {path}: {e}")
    if not _is_new_format(data) or not data["semanticSegments"]:
        raise SystemExit(f"{path} is not a Timeline export with 'semanticSegments'")
    return data


def _write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def add_export(current_path, export_path, backup_dir, log=print):
    data = _load(current_path)
    current = data["semanticSegments"]
    export = _load(export_path)["semanticSegments"]
    cutoff = max(current, key=_end)["endTime"]
    log(f"Current file ends {cutoff[:16]}")

    merged = add_segments(current, export)
    if merged == current:
        log("Nothing newer in this export; no files changed.")
        return

    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    backup = os.path.join(backup_dir, f"Timeline-new-{stamp}.json")
    with open(current_path, "rb") as f:
        _write_private(backup, f.read())
    log(f"Backup: {backup}")

    data["semanticSegments"] = merged
    partial = backup + ".partial"
    _write_private(partial, json.dumps(data, ensure_ascii=False).encode("utf-8"))
    os.replace(partial, current_path)

    added = [s for s in merged if _end(s) > _time(cutoff)]
    log(f"Added {sum('visit' in s for s in added)} visits and "
        f"{sum('activity' in s for s in added)} trips, "
        f"up to {max(added, key=_end)['endTime'][:16]}")
    for s in added:
        activity = s.get("activity", {})
        metres = float(activity.get("distanceMeters") or 0)
        kind = activity.get("topCandidate", {}).get("type") or ""
        if kind.upper() == "FLYING" and metres > FLIGHT_MIN_METERS:
            log(f"  flight {s['startTime'][:16]} {metres / 1000:,.0f} km")
    for start, end in find_gaps(merged, cutoff):
        log(f"  no data from {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
    data_dir = os.path.normpath(data_dir)
    add_export(os.path.join(data_dir, "Timeline-new.json"), sys.argv[1],
               os.path.join(data_dir, "private"))
