"""Drop-in MongoDB backend matching the original SQLite Database interface."""
import re
import time

from pymongo import MongoClient, ReturnDocument


class _Result:
    def __init__(self, lastrowid=None, rowcount: int = 0):
        self.lastrowid = lastrowid
        self.rowcount = rowcount


class Database:
    def __init__(self, uri: str, db_name: str = "skyteam"):
        self.client = MongoClient(uri, serverSelectionTimeoutMS=10000)
        self.db = self.client[db_name]
        self.counters = self.db["_counters"]
        # Release ban decisions interrupted by a restart.
        self.db["deliveries"].update_many({"status": "processing"}, {"$set": {"status": "pending"}})

    def _next_id(self, name: str) -> int:
        doc = self.counters.find_one_and_update(
            {"_id": name}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER
        )
        return int(doc["seq"])

    @staticmethod
    def _clean(doc):
        if not doc:
            return None
        d = dict(doc)
        d.pop("_id", None)
        return d

    def _int_or_str(self, val):
        if isinstance(val, str) and val.isdigit():
            return int(val)
        return val

    def run(self, sql: str, *args) -> _Result:
        s = " ".join(sql.strip().split())
        low = s.lower()

        # --- airlines ---
        if low.startswith("insert into airlines(guild_id,name)"):
            gid, name = self._int_or_str(args[0]), args[1]
            res = self.db["airlines"].update_one(
                {"guild_id": gid},
                {"$set": {"name": name}, "$setOnInsert": {"channel_id": None, "roblox_universe_id": None, "roblox_api_key": None}},
                upsert=True,
            )
            return _Result(rowcount=1 if (res.modified_count or res.upserted_id) else 0)

        if low.startswith("update airlines set channel_id=? where guild_id=?"):
            res = self.db["airlines"].update_one({"guild_id": self._int_or_str(args[1])}, {"$set": {"channel_id": args[0]}})
            return _Result(rowcount=res.modified_count)

        if low.startswith("update airlines set roblox_universe_id=null, roblox_api_key=null where guild_id=?"):
            res = self.db["airlines"].update_one(
                {"guild_id": self._int_or_str(args[0])},
                {"$set": {"roblox_universe_id": None, "roblox_api_key": None}},
            )
            return _Result(rowcount=res.modified_count)

        if low.startswith("update airlines set roblox_universe_id=?, roblox_api_key=? where guild_id=?"):
            res = self.db["airlines"].update_one(
                {"guild_id": self._int_or_str(args[2])},
                {"$set": {"roblox_universe_id": args[0], "roblox_api_key": args[1]}},
            )
            return _Result(rowcount=res.modified_count)

        if low.startswith("delete from airlines where guild_id=?"):
            res = self.db["airlines"].delete_one({"guild_id": self._int_or_str(args[0])})
            return _Result(rowcount=res.deleted_count)

        # --- entries ---
        if low.startswith("insert or ignore into entries(user_id)"):
            self.db["entries"].update_one({"user_id": self._int_or_str(args[0])}, {"$setOnInsert": {"user_id": self._int_or_str(args[0])}}, upsert=True)
            return _Result(rowcount=1)

        if low.startswith("update entries set ") and " where user_id=?" in low:
            set_part = s[len("UPDATE entries SET "):s.lower().index(" where user_id=?")]
            cols = [c.split("=")[0].strip() for c in set_part.split(",")]
            fields = dict(zip(cols, args[:-1]))
            res = self.db["entries"].update_one({"user_id": self._int_or_str(args[-1])}, {"$set": fields})
            return _Result(rowcount=res.modified_count)

        if low.startswith("delete from entries where user_id=?"):
            res = self.db["entries"].delete_one({"user_id": self._int_or_str(args[0])})
            return _Result(rowcount=res.deleted_count)

        # --- submissions ---
        if low.startswith("delete from submissions where id=?"):
            res = self.db["submissions"].delete_one({"id": self._int_or_str(args[0])})
            return _Result(rowcount=res.deleted_count)

        if low.startswith("update submissions set status=?, decided_by=?, note=? where id=? and status='pending'"):
            res = self.db["submissions"].update_one(
                {"id": self._int_or_str(args[3]), "status": "pending"},
                {"$set": {"status": args[0], "decided_by": args[1], "note": args[2]}},
            )
            return _Result(rowcount=res.modified_count)

        if low.startswith("update submissions set status='cancelled' where user_id=? and status='pending'"):
            res = self.db["submissions"].update_many(
                {"user_id": self._int_or_str(args[0]), "status": "pending"},
                {"$set": {"status": "cancelled"}},
            )
            return _Result(rowcount=res.modified_count)

        # --- blacklists ---
        if low.startswith("update blacklists set status=?, decided_by=? where id=? and status='pending'"):
            res = self.db["blacklists"].update_one(
                {"id": self._int_or_str(args[2]), "status": "pending"},
                {"$set": {"status": args[0], "decided_by": args[1]}},
            )
            return _Result(rowcount=res.modified_count)

        if low.startswith("delete from blacklists where id=?"):
            res = self.db["blacklists"].delete_one({"id": self._int_or_str(args[0])})
            return _Result(rowcount=res.deleted_count)

        # --- deliveries ---
        if low.startswith("update deliveries set status='processing', decided_by=? where blacklist_id=? and guild_id=? and status='pending'"):
            res = self.db["deliveries"].update_one(
                {"blacklist_id": self._int_or_str(args[1]), "guild_id": self._int_or_str(args[2]), "status": "pending"},
                {"$set": {"status": "processing", "decided_by": args[0]}},
            )
            return _Result(rowcount=res.modified_count)

        if low.startswith("update deliveries set status=? where blacklist_id=? and guild_id=?"):
            res = self.db["deliveries"].update_one(
                {"blacklist_id": self._int_or_str(args[1]), "guild_id": self._int_or_str(args[2])},
                {"$set": {"status": args[0]}},
            )
            return _Result(rowcount=res.modified_count)

        if low.startswith("delete from deliveries where blacklist_id=? and guild_id=?"):
            res = self.db["deliveries"].delete_one(
                {"blacklist_id": self._int_or_str(args[0]), "guild_id": self._int_or_str(args[1])}
            )
            return _Result(rowcount=res.deleted_count)

        return _Result()

    def one(self, sql: str, *args):
        low = " ".join(sql.strip().lower().split())

        if "from airlines where guild_id=?" in low:
            return self._clean(self.db["airlines"].find_one({"guild_id": self._int_or_str(args[0])}))

        if "from airlines where name=? and guild_id!=?" in low:
            regex = {"$regex": f"^{re.escape(str(args[0]))}$", "$options": "i"}
            return self._clean(self.db["airlines"].find_one({"name": regex, "guild_id": {"$ne": self._int_or_str(args[1])}}))

        if "from entries where user_id=?" in low:
            return self._clean(self.db["entries"].find_one({"user_id": self._int_or_str(args[0])}))

        if "from submissions where id=?" in low:
            return self._clean(self.db["submissions"].find_one({"id": self._int_or_str(args[0])}))

        if "from submissions where user_id=? and guild_id=? and status='pending'" in low:
            return self._clean(self.db["submissions"].find_one(
                {"user_id": self._int_or_str(args[0]), "guild_id": self._int_or_str(args[1]), "status": "pending"}
            ))

        if "from blacklists where id=?" in low:
            return self._clean(self.db["blacklists"].find_one({"id": self._int_or_str(args[0])}))

        if "from deliveries where blacklist_id=? and guild_id=?" in low:
            return self._clean(self.db["deliveries"].find_one(
                {"blacklist_id": self._int_or_str(args[0]), "guild_id": self._int_or_str(args[1])}
            ))

        return None

    def all(self, sql: str, *args) -> list:
        low = " ".join(sql.strip().lower().split())

        if "from airlines" in low:
            return [self._clean(d) for d in self.db["airlines"].find().sort("name", 1)]

        if "from entries" in low:
            return [self._clean(d) for d in self.db["entries"].find().sort("updated_at", -1)]

        if "from submissions where user_id=?" in low:
            return [self._clean(d) for d in self.db["submissions"].find(
                {"user_id": self._int_or_str(args[0])}
            ).sort("id", -1).limit(5)]

        if "from blacklists where status='approved'" in low:
            return [self._clean(d) for d in self.db["blacklists"].find({"status": "approved"})]

        if "from deliveries d join airlines a" in low:
            bid = self._int_or_str(args[0])
            out = []
            for d in self.db["deliveries"].find({"blacklist_id": bid}):
                airline = self.db["airlines"].find_one({"guild_id": d["guild_id"]})
                if airline:
                    out.append({"name": airline["name"], "status": d.get("status", "pending")})
            return out

        return []

    def insert(self, table: str, **values) -> int:
        doc = dict(values)
        if table in ("submissions", "blacklists"):
            doc["id"] = self._next_id(table)
            self.db[table].insert_one(doc)
            return doc["id"]
        if table == "deliveries":
            doc.setdefault("status", "pending")
            doc.setdefault("decided_by", None)
            self.db["deliveries"].update_one(
                {"blacklist_id": doc["blacklist_id"], "guild_id": doc["guild_id"]},
                {"$setOnInsert": doc},
                upsert=True,
            )
            return 0
        self.db[table].insert_one(doc)
        return 0

    def save_entry(self, user_id: int, by: int, **fields):
        uid = self._int_or_str(user_id)
        fields.update(updated_by=by, updated_at=int(time.time()))
        self.db["entries"].update_one({"user_id": uid}, {"$set": fields, "$setOnInsert": {"user_id": uid}}, upsert=True)
