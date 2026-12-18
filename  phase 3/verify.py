# Older shortcuts call this file. It forwards their request to the current automated test runner
# and returns the same success or failure result.

"""Compatibility entry point for the original verification command."""
from run_automated_tests import main

if __name__ == "__main__":
    raise SystemExit(main())
