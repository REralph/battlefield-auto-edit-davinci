"""
resolve/status_probe.py
--------------------------
Asks DaVinci Resolve for the connection status and prints it as one line of JSON. It is run as a process of its own
(resolve_controller.check_connection_status_apart), so that a busy Resolve keeps only this process waiting.
"""

from __future__ import annotations

import json
from dataclasses import asdict

from resolve.resolve_controller import check_connection_status

if __name__ == "__main__":
    print(json.dumps(asdict(check_connection_status())))
