#!/usr/bin/env python3
"""
Verifies every quote in failure-log.md against the real raw CLI output file
it cites. A quote is written as:

    ציטוט מ-`<filename>`: `<exact text>`

The script parses that filename as JSON, decodes it fully (so a Hebrew
abbreviation like ש"ח compares correctly instead of as its JSON-escaped
ש\\"ח), recursively collects every leaf value (strings and numbers) in the
file, and checks the quoted text is a substring of at least one of them.
Run from anywhere:

    python3 your_solution/stage1-single-agent/verify_quotes.py
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RAW_DIR = os.path.join(HERE, "raw-runs")
LOG_PATH = os.path.join(HERE, "failure-log.md")

CITATION_RE = re.compile(r"ציטוט מ-`([^`]+)`:\*{0,2}\s*`([^`]+)`")


def leaf_strings(value, out):
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, (int, float)):
        out.append(str(value))
    elif isinstance(value, dict):
        for v in value.values():
            leaf_strings(v, out)
    elif isinstance(value, list):
        for v in value:
            leaf_strings(v, out)


def main():
    log_text = open(LOG_PATH, encoding="utf-8").read()
    citations = CITATION_RE.findall(log_text)
    if not citations:
        print("לא נמצאו ציטוטים בפורמט הצפוי ב-failure-log.md")
        sys.exit(1)

    cache = {}
    bad = 0
    for filename, quote in citations:
        if filename not in cache:
            path = os.path.join(RAW_DIR, filename)
            if not os.path.exists(path):
                cache[filename] = None
            else:
                data = json.load(open(path, encoding="utf-8"))
                values = []
                leaf_strings(data, values)
                cache[filename] = values
        values = cache[filename]
        if values is None:
            print(f"✗ {filename}: הקובץ לא נמצא ב-raw-runs/")
            bad += 1
            continue
        if any(quote in v for v in values):
            print(f"✓ {filename}: \"{quote[:60]}{'...' if len(quote) > 60 else ''}\"")
        else:
            print(f"✗ {filename}: הציטוט לא נמצא כתת-מחרוזת של שום שדה בקובץ: \"{quote}\"")
            bad += 1

    print(f"\n{len(citations)} ציטוטים נבדקו, {bad} נכשלו.")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
