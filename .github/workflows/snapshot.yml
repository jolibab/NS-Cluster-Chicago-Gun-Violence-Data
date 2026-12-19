"""Daily job: pull citywide gunshot victims and merge them into data/victims_archive.csv.

Run by .github/workflows/snapshot.yml. You can also run it by hand: python update_snapshot.py
Citywide (not just the cluster) so the job doesn't depend on the My Maps file, and so the
archive still works if the service-area boundaries change.
"""
import sys
from datetime import date

from victims_store import fetch, load_archive, merge, save_archive

# Re-check from Jan 1 of last year, so late edits to last year's cases are still picked up.
# Older cases already in the archive are kept as they are.
start = f"{date.today().year - 1}-01-01"

live = fetch(start)
archive, _ = load_archive()
merged, filled = merge(archive, live, start)

if merged.empty:
    sys.exit("City returned no rows and there's no archive yet. Not saving anything.")

before = 0 if archive is None else len(archive)
save_archive(merged, {"live_rows": len(live), "archive_rows": len(merged),
                      "kept_from_archive": filled, "checked_since": start})
print(f"Live pull: {len(live)} rows since {start}. Archive: {before} -> {len(merged)} rows.")
if filled:
    print(f"City's data was short today: kept {filled} cases it was missing.")
