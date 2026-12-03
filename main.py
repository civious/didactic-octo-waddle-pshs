#!/usr/bin/env python3
"""Service health monitor.

    python main.py                                  # reads config/endpoints.json
    python main.py --config config/endpoints.json
    python main.py https://ecms.example.com/health --timeout 3
    python main.py --json
    python main.py --history --period 7d

Exit codes: 0 all healthy, 1 degraded/unhealthy/unreachable/timeout, 2 error.
The HTTP API is in api.py.
"""

import sys

from health_monitor.cli import main

if __name__ == "__main__":
    sys.exit(main())
