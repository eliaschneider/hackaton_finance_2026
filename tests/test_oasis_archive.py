"""Person B: raw archive of the Oasis room in MongoDB. Fake HTTP and fake collection."""

from approval import oasis_archive as oa


class Resp:
    def __init__(self, d):
        self.d = d

    def raise_for_status(self):
        pass

    def json(self):
        return self.d


class Http:
    """Two pages of 3 + 2 messages, newest first, like the API."""

    def __init__(self):
        self.msgs = [{"id": f"m{i}", "content": f"msg {i}", "sent_at": f"2026-12-05T19:0{i}:00+00:00"} for i in range(5)]

    def get(self, url, headers=None, params=None, timeout=None):
        older = [m for m in reversed(self.msgs) if not params.get("before") or m["id"] < params["before"]]
        page = older[:3]
        return Resp({"messages": page, "has_more": len(older) > 3, "oldest_cursor": page[-1]["id"] if page else None})


class Client:
    http, base, room_id, headers = Http(), "https://x", "room-1", {}


class Coll:
    def __init__(self):
        self.docs = {}

    def find(self, q, proj=None):
        return [{"_id": i} for i in q["_id"]["$in"] if i in self.docs]

    def insert_many(self, docs, ordered=False):
        for d in docs:
            assert d["_id"] not in self.docs
            self.docs[d["_id"]] = d

    def count_documents(self, q):
        return len(self.docs)


def test_fetch_all_follows_pages_oldest_first():
    msgs = oa.fetch_all(Client())
    assert [m["id"] for m in msgs] == ["m0", "m1", "m2", "m3", "m4"]


def test_archive_is_idempotent_and_keeps_the_raw_message():
    coll, msgs = Coll(), oa.fetch_all(Client())
    assert oa.archive(msgs, coll, "room-1") == (5, 0)
    assert oa.archive(msgs, coll, "room-1") == (0, 5)
    assert coll.docs["m3"]["content"] == "msg 3" and coll.docs["m3"]["room_id"] == "room-1"
    assert oa.count(coll) == 5


def test_latest_is_newest_first_and_paged():
    class Cur(list):
        def sort(self, k, d):
            return Cur(sorted(self, key=lambda m: m[k], reverse=d == -1))

        def skip(self, n):
            return Cur(self[n:])

        def limit(self, n):
            return Cur(self[:n])

    class C:
        def find(self, q, proj=None):
            return Cur({"_id": f"m{i}", "sent_at": f"2026-12-05T19:{i:02d}:00+00:00", "content": "x"} for i in range(25))

    assert [m["_id"] for m in oa.latest(0, 3, coll=C())] == ["m24", "m23", "m22"]
    assert [m["_id"] for m in oa.latest(20, 20, coll=C())] == ["m4", "m3", "m2", "m1", "m0"]
