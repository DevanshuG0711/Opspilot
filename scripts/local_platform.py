"""Run the fake services in the background as a scenario describes (data/scenarios/<name>/platform.json).

Usage:
    python scripts/local_platform.py up <scenario>   -> start both services with that fault
    python scripts/local_platform.py status          -> versions, active faults, actions done
    python scripts/local_platform.py probe           -> send 6 test orders, show status codes
    python scripts/local_platform.py down            -> stop both services
"""

import json
import sys
from collections import Counter
from pathlib import Path

from app.adapters.executor.local import LocalPlatform
from app.core.config import get_settings

platform = LocalPlatform.from_settings(get_settings())
command = sys.argv[1] if len(sys.argv) > 1 else "status"

if command == "up":
    if len(sys.argv) < 3:
        sys.exit("usage: python scripts/local_platform.py up <scenario>")
    folders = [Path("data/scenarios"), Path("data/triage_scenarios")]  # investigation | triage
    found = [d / sys.argv[2] / "platform.json" for d in folders if (d / sys.argv[2]).is_dir()]
    if not found:
        sys.exit(f"no platform.json for {sys.argv[2]!r} in {', '.join(map(str, folders))}")
    spec_file = found[0]
    platform.up(sys.argv[2], json.loads(spec_file.read_text(encoding="utf-8")))
    print("App Insights:", "on" if platform.env else "off (no connection string in .env)")
    print(json.dumps(platform.status(), indent=2))
elif command == "down":
    platform.down()
    print("stopped")
elif command == "probe":
    print("status codes:", dict(Counter(platform.probe())))
elif command == "status":
    print(json.dumps(platform.status(), indent=2))
else:
    sys.exit(__doc__)
