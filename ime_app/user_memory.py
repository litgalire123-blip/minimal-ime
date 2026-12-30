"""
Persistent Personal Word Frequency & Bigram Habit Memory (`user_memory.sqlite`).
Records every committed word so frequently used words automatically rise to #1.
"""

from __future__ import annotations

import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, List, Tuple


class UserMemory:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_words (
                py_key TEXT NOT NULL,
                word TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 1,
                last_ts REAL NOT NULL,
                PRIMARY KEY (py_key, word)
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_bigrams (
                prev_tail TEXT NOT NULL,
                word TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 1,
                last_ts REAL NOT NULL,
                PRIMARY KEY (prev_tail, word)
            )
            """
        )
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_uw_py ON user_words(py_key, count DESC)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_ub_prev ON user_bigrams(prev_tail, count DESC)")
        self.conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except Exception:
                pass

    def record_commit(self, raw_py: str, word: str, prev_context: str = "") -> None:
        """Record a user selection so future predictions prioritize personal habits."""
        py_clean = "".join(ch for ch in raw_py.lower() if "a" <= ch <= "z")
        word = word.strip()
        if not py_clean or not word:
            return
        now = time.time()
        # Extract last 2 CJK chars of prev_context as bigram trigger (if any)
        prev_cjk = "".join(ch for ch in prev_context[-8:] if "\u4e00" <= ch <= "\u9fff")
        prev_tail = prev_cjk[-2:] if prev_cjk else ""

        with self._lock:
            self.conn.execute(
                """
                INSERT INTO user_words(py_key, word, count, last_ts)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(py_key, word) DO UPDATE SET
                    count = count + 1,
                    last_ts = excluded.last_ts
                """,
                (py_clean, word, now),
            )
            if prev_tail:
                self.conn.execute(
                    """
                    INSERT INTO user_bigrams(prev_tail, word, count, last_ts)
                    VALUES (?, ?, 1, ?)
                    ON CONFLICT(prev_tail, word) DO UPDATE SET
                        count = count + 1,
                        last_ts = excluded.last_ts
                    """,
                    (prev_tail, word, now),
                )
            self.conn.commit()

    def lookup(self, raw_py: str, prev_context: str = "", limit: int = 8) -> Dict[str, Tuple[float, int]]:
        """
        Return {word: (boost_score, use_count)} for personal memory hits matching `raw_py`
        plus optional bigram context bonus.
        """
        py_clean = "".join(ch for ch in raw_py.lower() if "a" <= ch <= "z")
        if not py_clean:
            return {}
        now = time.time()
        prev_cjk = "".join(ch for ch in prev_context[-8:] if "\u4e00" <= ch <= "\u9fff")
        prev_tail = prev_cjk[-2:] if prev_cjk else ""

        out: Dict[str, Tuple[float, int]] = {}
        with self._lock:
            rows = self.conn.execute(
                "SELECT word, count, last_ts FROM user_words WHERE py_key = ? ORDER BY count DESC, last_ts DESC LIMIT ?",
                (py_clean, limit),
            ).fetchall()
            bg_map: Dict[str, int] = {}
            if prev_tail:
                for bw, bc in self.conn.execute(
                    "SELECT word, count FROM user_bigrams WHERE prev_tail = ? ORDER BY count DESC LIMIT 16",
                    (prev_tail,),
                ).fetchall():
                    bg_map[bw] = int(bc)

        for word, cnt, last_ts in rows:
            age_hours = max(0.0, (now - float(last_ts)) / 3600.0)
            recency = 1.0 / (1.0 + age_hours / 48.0)  # Decays smoothly over days
            boost = 2.6 + 1.85 * math.log1p(int(cnt)) + 0.9 * recency
            if word in bg_map:
                boost += 0.9 * math.log1p(bg_map[word])
            out[word] = (boost, int(cnt))
        return out

    def total_entries(self) -> int:
        with self._lock:
            row = self.conn.execute("SELECT COUNT(*) FROM user_words").fetchone()
            return int(row[0]) if row else 0

    def top_words(self, limit: int = 10) -> List[Tuple[str, str, int]]:
        with self._lock:
            return list(
                self.conn.execute(
                    "SELECT word, py_key, count FROM user_words ORDER BY count DESC, last_ts DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            )

    def clear(self) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM user_words")
            self.conn.execute("DELETE FROM user_bigrams")
            self.conn.commit()
