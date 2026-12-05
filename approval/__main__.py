"""Answer pending approvals from a terminal (same store as the dashboard button).

python -m approval list
python -m approval approve ORDER_ID
python -m approval reject ORDER_ID
"""

from __future__ import annotations

import sys

from approval import fallback


def main(argv: list[str]) -> int:
    if not argv or argv[0] == "list":
        for item in fallback.list_pending():
            o = item["order"]
            print(f"{o['id']}  {o['direction']} {o['mw']} MW  via {item['channel']}  since {item['submitted_at']}")
        return 0
    if argv[0] in ("approve", "reject") and len(argv) == 2:
        if not fallback.is_pending(argv[1]):
            print(f"{argv[1]} is not waiting for an answer")
            return 1
        fallback.answer(argv[1], argv[0] == "approve", approver="dashboard")
        print(f"{argv[0]}d {argv[1]}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
