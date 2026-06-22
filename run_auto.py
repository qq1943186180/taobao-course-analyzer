#!/usr/bin/env python3
"""Wrapper that logs to file instead of stdout."""
import sys, os, time

LOG = os.path.join(os.path.dirname(__file__), "auto_run.log")
# Clear log
with open(LOG, "w", encoding="utf-8") as f:
    f.write(f"[{time.strftime('%H:%M:%S')}] Starting auto_discover...\n")

# Monkey-patch print to also write to log file
import builtins
_original_print = builtins.print
def log_print(*args, **kwargs):
    _original_print(*args, **kwargs)
    msg = " ".join(str(a) for a in args)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
builtins.print = log_print

from auto_discover import main
main()
with open(LOG, "a", encoding="utf-8") as f:
    f.write(f"[{time.strftime('%H:%M:%S')}] DONE\n")
