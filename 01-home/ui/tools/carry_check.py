#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""carry_check.py: size report for the program files loaded on every wake.

Reads programs/*.md (none ship; you add your own) and flags files that are too
large or that keep stacking dated day sections instead of replacing them.
"""

import os
import re
import sys
import glob

PROGRAMS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "programs")

SOFT = 40_000    # large enough to review soon
HARD = 64_000    # large enough to cost noticeable context on every wake

DAY_BLOCK = re.compile(r"^#{2,3}\s+DAY\s+\d+\b", re.IGNORECASE | re.MULTILINE)
# A line admitting that newer text replaces older text above it.
SUPERSEDES = re.compile(r"supersedes everything above", re.IGNORECASE)


def tokens(nbytes):
    """Rough estimate, about 4.2 bytes per token for English markdown."""
    return int(nbytes / 4.2)


def verdict(nbytes, stack):
    if stack >= 3:
        return "FAIL", "%d stacked day sections. Merge them and keep only the newest." % stack
    if nbytes >= HARD:
        return "FAIL", "over hard budget (%s KB)" % (HARD // 1000)
    if stack == 2:
        return "WARN", "2 day sections. Replace the older one rather than adding a third"
    if nbytes >= SOFT:
        return "WARN", "over soft budget (%s KB)" % (SOFT // 1000)
    return "ok", ""


def check(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        body = fh.read()
    nbytes = len(body.encode("utf-8"))
    stack = len(DAY_BLOCK.findall(body))
    conf = len(SUPERSEDES.findall(body))
    state, why = verdict(nbytes, stack)
    return {
        "name": os.path.basename(path),
        "bytes": nbytes,
        "tokens": tokens(nbytes),
        "stack": stack,
        "confessions": conf,
        "state": state,
        "why": why,
    }


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    quiet = "--quiet" in sys.argv or "-q" in sys.argv

    if args:
        paths = [os.path.join(PROGRAMS, a if a.endswith(".md") else a + ".md") for a in args]
        paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            print("no such program file: %s" % ", ".join(args))
            return 2
    else:
        paths = sorted(p for p in glob.glob(os.path.join(PROGRAMS, "*.md"))
                       if not os.path.basename(p).startswith("_"))

    rows = [check(p) for p in paths]
    rows.sort(key=lambda r: -r["bytes"])

    shown = [r for r in rows if not quiet or r["state"] != "ok"]

    if not shown:
        print("carry_check: all %d program files are within budget." % len(rows))
        return 0

    print("")
    print("  %-24s %9s %8s %6s  %s" % ("file", "bytes", "~tokens", "blocks", "verdict"))
    print("  " + "-" * 74)
    for r in shown:
        mark = {"ok": "  ", "WARN": "! ", "FAIL": "!!"}[r["state"]]
        print("%s%-24s %9s %8s %6d  %s %s" % (
            mark, r["name"], "{:,}".format(r["bytes"]), "{:,}".format(r["tokens"]),
            r["stack"], r["state"], r["why"]))

    total = sum(r["bytes"] for r in rows)
    fails = [r for r in rows if r["state"] == "FAIL"]
    print("  " + "-" * 74)
    print("  %d files, %s KB total, about %s tokens loaded across all companions per full round of wakes."
          % (len(rows), "{:,}".format(total // 1000), "{:,}".format(tokens(total))))

    if fails:
        print("")
        print("  Cutting lines here and there does not last. Sort the content by how long it matters:")
        print("    lasting rules and reference  -> keep, and add to it only on purpose")
        print("    the current state            -> rewrite in full each time, never append")
        print("    past days and history        -> move to your archive or memory service")
        print("  Keep important rules and archive the history before shortening a program file.")

    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
