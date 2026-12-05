"""Owner: Person B.

Copy every message of the Oasis approval room into MongoDB, so the conversation is kept even if
Oasis does not keep it (its API documents no retention).

    python -m approval.oasis_archive          # fetch all pages, insert the ones not yet archived

Collection `oasis_messages`: one document per Oasis message, `_id` = the Oasis message id, the
message exactly as the API returned it, plus `room_id` and `archived_at`. Re-running inserts only
new messages, never duplicates. This is a raw archive of the channel; the hash-chained record of
what the desk did stays in `approval_audit` (approval/audit.py).
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

COLLECTION = "oasis_messages"
MAX_PAGES = 40


def fetch_all(client, max_pages: int = MAX_PAGES) -> list[dict]:
    """Every message in the room, oldest first, following the `before` cursor page by page."""
    seen: dict[str, dict] = {}
    before = None
    for _ in range(max_pages):
        params = {"limit": 50} | ({"before": before} if before else {})
        r = client.http.get(f"{client.base}/rooms/{client.room_id}/messages", headers=client.headers,
                            params=params, timeout=15)
        r.raise_for_status()
        d = r.json()
        page = d.get("messages", [])
        new = [m for m in page if str(m.get("id")) not in seen]
        for m in page:
            seen[str(m["id"])] = m
        if not d.get("has_more") or not new:
            break
        before = d.get("oldest_cursor") or min(page, key=lambda m: m.get("sent_at", ""))["id"]
    return sorted(seen.values(), key=lambda m: m.get("sent_at", ""))


def archive(messages: list[dict], coll, room_id: str) -> tuple[int, int]:
    """Insert messages not yet archived. Returns (inserted, already there)."""
    have = {d["_id"] for d in coll.find({"_id": {"$in": [str(m["id"]) for m in messages]}}, {"_id": 1})}
    now = datetime.now(timezone.utc).isoformat()
    new = [{**m, "_id": str(m["id"]), "room_id": room_id, "archived_at": now}
           for m in messages if str(m["id"]) not in have]
    if new:
        coll.insert_many(new, ordered=False)
    return len(new), len(have)


def count(coll=None) -> int | None:
    """Archived messages, or None without MongoDB (for the Approvals tab)."""
    try:
        from approval import audit

        mongo = audit._mongo()
        coll = coll if coll is not None else (mongo.database[COLLECTION] if mongo is not None else None)
        return coll.count_documents({}) if coll is not None else None
    except Exception:
        from approval import audit

        audit.mark_down()
        return None


def latest(skip: int = 0, limit: int = 20, coll=None) -> list[dict]:
    """Archived messages, newest first, for the Approvals tab. Empty without MongoDB."""
    try:
        from approval import audit

        mongo = audit._mongo()
        coll = coll if coll is not None else (mongo.database[COLLECTION] if mongo is not None else None)
        if coll is None:
            return []
        cur = coll.find({}, {"_id": 1, "sent_at": 1, "content": 1, "sender_type": 1}).sort("sent_at", -1)
        return list(cur.skip(skip).limit(limit))
    except Exception:
        from approval import audit

        audit.mark_down()
        return []


def main() -> None:
    from approval import audit
    from approval.oasis import OasisClient

    audit._mongo()  # loads MONGODB_* from .env
    from dotenv import load_dotenv

    load_dotenv()
    mongo = audit._mongo()
    if mongo is None:
        sys.exit("MONGODB_URI is not set: nowhere to archive to")
    client = OasisClient.from_env()
    msgs = fetch_all(client)
    inserted, had = archive(msgs, mongo.database[COLLECTION], client.room_id)
    print(f"Oasis room {client.room_id}: {len(msgs)} messages; archived {inserted} new, {had} already in MongoDB "
          f"({COLLECTION})")


if __name__ == "__main__":
    main()
