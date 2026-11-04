from pathlib import Path

import aiosqlite


class Store:
    def __init__(self, path: Path):
        self.path = path

    async def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS bindings ("
                "platform TEXT NOT NULL, group_id TEXT NOT NULL, repo TEXT NOT NULL, "
                "PRIMARY KEY (platform, group_id, repo))"
            )
            await db.execute(
                "CREATE TABLE IF NOT EXISTS deliveries ("
                "delivery_id TEXT NOT NULL, target TEXT NOT NULL, sent_at INTEGER NOT NULL, "
                "PRIMARY KEY (delivery_id, target))"
            )
            await db.commit()

    async def bind(self, platform: str, group_id: str, repo: str) -> bool:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "INSERT OR IGNORE INTO bindings VALUES (?, ?, ?)",
                (platform, group_id, repo),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def unbind(self, platform: str, group_id: str, repo: str) -> bool:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "DELETE FROM bindings WHERE platform = ? AND group_id = ? AND repo = ?",
                (platform, group_id, repo),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def repositories(self, platform: str, group_id: str) -> list[str]:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT repo FROM bindings WHERE platform = ? AND group_id = ? ORDER BY repo",
                (platform, group_id),
            ) as cursor:
                rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def targets(self, repo: str) -> list[tuple[str, str]]:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT platform, group_id FROM bindings WHERE repo = ? "
                "ORDER BY platform, group_id",
                (repo,),
            ) as cursor:
                rows = await cursor.fetchall()
        return [(row[0], row[1]) for row in rows]

    async def was_delivered(self, delivery_id: str, target: str) -> bool:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT 1 FROM deliveries WHERE delivery_id = ? AND target = ?",
                (delivery_id, target),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def mark_delivered(self, delivery_id: str, target: str):
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT OR IGNORE INTO deliveries VALUES (?, ?, unixepoch())",
                (delivery_id, target),
            )
            await db.execute("DELETE FROM deliveries WHERE sent_at < unixepoch() - 604800")
            await db.commit()
