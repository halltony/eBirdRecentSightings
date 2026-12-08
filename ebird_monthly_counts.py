#!/usr/bin/env python3
"""
Count eBird records per month (rows, Jan-Dec) and year (columns, 2022-2026)
from:
  * a single tab-separated file of sensitive species records, and
  * a folder of tab-separated files of non-sensitive species records, one per
    year, named eBird_Clyde_clipped_CCYY (any extension, e.g. .txt or .tsv).

Records from every file are combined and written as a CSV. Works with the
eBird Basic Dataset ("OBSERVATION DATE") and exports using a "Date" column.
Files are read in chunks, so large extracts are fine.

Usage:
    python ebird_monthly_counts.py sensitive.txt path/to/folder -o counts.csv
    python ebird_monthly_counts.py sensitive.txt path/to/folder --start 2022 --end 2026
"""

import argparse
import calendar
import csv
import re
import sys
from pathlib import Path

import pandas as pd

DATE_COLUMNS = ["OBSERVATION DATE", "Date", "observation_date", "OBSERVATION_DATE"]
FILENAME_RE = re.compile(r"^eBird_Clyde_clipped_(\d{4})(?!\d)", re.IGNORECASE)
CHUNK_SIZE = 250_000


def find_date_column(path):
    """Return the name of the date column in the file's header."""
    header = pd.read_csv(path, sep="\t", nrows=0, quoting=csv.QUOTE_NONE,
                         encoding="utf-8-sig").columns
    lookup = {c.strip().lower(): c for c in header}
    for candidate in DATE_COLUMNS:
        if candidate.lower() in lookup:
            return lookup[candidate.lower()]
    sys.exit(f"No date column found in {path}. Looked for: {', '.join(DATE_COLUMNS)}\n"
             f"Columns present: {', '.join(header)}")


def count_file(path, counts):
    """Add the (year, month) record counts from one file into `counts`."""
    date_col = find_date_column(path)
    total = 0
    bad = 0
    reader = pd.read_csv(
        path,
        sep="\t",
        usecols=[date_col],
        dtype=str,
        quoting=csv.QUOTE_NONE,   # EBD fields can contain stray quote characters
        encoding="utf-8-sig",
        chunksize=CHUNK_SIZE,
        on_bad_lines="skip",
    )
    for chunk in reader:
        dates = pd.to_datetime(chunk[date_col], errors="coerce")
        total += len(dates)
        bad += int(dates.isna().sum())
        dates = dates.dropna()
        grouped = dates.groupby([dates.dt.year, dates.dt.month]).size()
        for (year, month), n in grouped.items():
            key = (int(year), int(month))
            counts[key] = counts.get(key, 0) + int(n)
    print(f"{path.name}: {total:,} records read, {bad:,} with unparseable dates",
          file=sys.stderr)


def yearly_files(folder, start, end):
    """Yield the per-year files in `folder` whose filename year is in range."""
    found = []
    for path in sorted(folder.iterdir()):
        if not path.is_file():
            continue
        m = FILENAME_RE.match(path.name)
        if m and start <= int(m.group(1)) <= end:
            found.append(path)
    if not found:
        sys.exit(f"No files named eBird_Clyde_clipped_CCYY for {start}-{end} found in {folder}")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sensitive", type=Path, help="file of all sensitive species records")
    parser.add_argument("folder", type=Path,
                        help="folder of per-year non-sensitive files (eBird_Clyde_clipped_CCYY)")
    parser.add_argument("-o", "--output", default="ebird_monthly_counts.csv",
                        help="output CSV path (default: %(default)s)")
    parser.add_argument("--start", type=int, default=2022, help="first year (default: 2022)")
    parser.add_argument("--end", type=int, default=2026, help="last year (default: 2026)")
    args = parser.parse_args()

    if not args.sensitive.is_file():
        sys.exit(f"Sensitive records file not found: {args.sensitive}")
    if not args.folder.is_dir():
        sys.exit(f"Folder not found: {args.folder}")

    files = [args.sensitive] + yearly_files(args.folder, args.start, args.end)

    counts = {}
    for path in files:
        count_file(path, counts)

    years = list(range(args.start, args.end + 1))
    table = pd.DataFrame(
        {year: [counts.get((year, m), 0) for m in range(1, 13)] for year in years},
        index=[calendar.month_abbr[m] for m in range(1, 13)],
    )
    table.index.name = "Month"
    table.to_csv(args.output)
    print(f"Written {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
