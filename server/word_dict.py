"""
High-speed SQLite-backed Open-Source Chinese Lexicon Engine.
Loads & indexes:
  - rime-ice (雾凇拼音): 8105, base, ext, others, tencent
  - moegirl (萌娘百科 2026-12): internet slang, ACG, games, pop culture
  - hot_slang: curated trending buzzwords & tech terms

Compiles once into `dicts/lexicon.sqlite` with B-tree indexes on:
  - py_full (full concatenated pinyin, e.g. 'xianyanbao')
  - py_init (abbreviated initials, e.g. 'xyb', 'wmtqgs')
  - word (instant real-word lookup & frequency weight)
Typical query time: 0.1 - 0.5 ms.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from pypinyin import Style, pinyin

DICTS_DIR = Path(__file__).resolve().parent.parent / "dicts"
DB_PATH = DICTS_DIR / "lexicon.sqlite"

# (filename, default_weight, weight_scale, source_tag)
# Keeping curated high-signal dicts (~1,000,000 entries): rime-ice + moegirl 2026-12 + hot_slang
DICT_FILES: List[Tuple[str, int, float, str]] = [
    ("hot_slang.dict.yaml", 85000, 1.0, "slang"),
    ("8105.dict.yaml", 1000, 0.01, "ice-char"),
    ("base.dict.yaml", 500, 1.0, "ice-base"),
    ("others.dict.yaml", 3000, 1.0, "ice-others"),
    ("moegirl.dict.yaml", 1800, 1.0, "moegirl"),
    ("ext.dict.yaml", 200, 1.0, "ice-ext"),
]


def _clean_py_syllable(s: str) -> str:
    return s.strip().lower().replace("ü", "v").replace("u:", "v")


def _parse_rime_yaml(path: Path) -> Iterable[Tuple[str, Optional[str], Optional[int]]]:
    """Yield (word, spaced_pinyin_or_None, weight_or_None) from a Rime .dict.yaml file."""
    in_body = False
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not in_body:
                if s == "...":
                    in_body = True
                continue
            if not s or s.startswith("#"):
                continue
            parts = s.split("\t")
            word = parts[0].strip()
            if not word or len(word) > 12:
                continue
            py: Optional[str] = None
            weight: Optional[int] = None
            if len(parts) >= 3:
                py = parts[1].strip() or None
                try:
                    weight = int(float(parts[2].strip()))
                except ValueError:
                    weight = None
            elif len(parts) == 2:
                second = parts[1].strip()
                if second.isdigit():
                    weight = int(second)
                else:
                    py = second or None
            yield word, py, weight


def _build_char_primary_pinyin(dicts_dir: Path) -> Dict[str, str]:
    """Build primary pinyin map for single characters from 8105.dict.yaml (highest weight wins)."""
    char_best: Dict[str, Tuple[int, str]] = {}
    p8105 = dicts_dir / "8105.dict.yaml"
    if p8105.exists():
        for word, py, w in _parse_rime_yaml(p8105):
            if len(word) == 1 and py:
                syl = _clean_py_syllable(py.split()[0])
                wt = w if w is not None else 1
                prev = char_best.get(word)
                if prev is None or wt > prev[0]:
                    char_best[word] = (wt, syl)
    return {ch: syl for ch, (_, syl) in char_best.items()}


def _auto_pinyin(word: str, char_py: Dict[str, str]) -> Optional[str]:
    """Annotate a word without explicit pinyin (e.g. tencent.dict.yaml) using 8105 + pypinyin."""
    syls: List[str] = []
    for ch in word:
        if "a" <= ch.lower() <= "z":
            syls.append(ch.lower())
            continue
        if not ("\u4e00" <= ch <= "\u9fff"):
            return None
        syl = char_py.get(ch)
        if not syl:
            res = pinyin(ch, style=Style.NORMAL, heteronym=False, strict=False)
            if not res or not res[0]:
                return None
            syl = _clean_py_syllable(res[0][0])
            char_py[ch] = syl
        if not syl or not syl.isalpha():
            return None
        syls.append(syl)
    return " ".join(syls) if syls else None


def build_sqlite_index(dicts_dir: Path = DICTS_DIR, db_path: Path = DB_PATH) -> Dict[str, int]:
    """Compile all .dict.yaml files into an indexed SQLite database."""
    t0 = time.perf_counter()
    char_py = _build_char_primary_pinyin(dicts_dir)

    # Deduplicate in memory by (word, py_spaced) -> (weight, source)
    merged: Dict[Tuple[str, str], Tuple[int, str]] = {}
    counts: Dict[str, int] = {}

    for fname, default_w, scale, src in DICT_FILES:
        fpath = dicts_dir / fname
        if not fpath.exists():
            continue
        file_count = 0
        for word, py_raw, raw_w in _parse_rime_yaml(fpath):
            # Skip ultra-obscure non-BMP chars or punctuation-only entries
            if any(ord(ch) > 0xFFFF for ch in word):
                continue
            if py_raw:
                syls = [_clean_py_syllable(x) for x in py_raw.split() if x.strip()]
                if not syls or not all(x.isalpha() for x in syls):
                    continue
                py_spaced = " ".join(syls)
            else:
                # Auto-annotate tencent.dict.yaml; skip words longer than 6 chars to keep DB crisp
                if len(word) > 6:
                    continue
                auto = _auto_pinyin(word, char_py)
                if not auto:
                    continue
                py_spaced = auto

            w = int((raw_w if raw_w is not None else default_w) * scale)
            if w < 1:
                w = 1
            # Cap single-char weight slightly so common multi-char words can compete cleanly when needed
            key = (word, py_spaced)
            prev = merged.get(key)
            if prev is None or w > prev[0]:
                merged[key] = (w, src)
                file_count += 1
        counts[src] = file_count

    tmp_path = db_path.with_suffix(".sqlite.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    conn = sqlite3.connect(str(tmp_path))
    try:
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute(
            """
            CREATE TABLE words (
                py_full TEXT NOT NULL,
                py_spaced TEXT NOT NULL,
                py_init TEXT NOT NULL,
                word TEXT NOT NULL,
                word_len INTEGER NOT NULL,
                weight INTEGER NOT NULL,
                src TEXT NOT NULL
            )
            """
        )

        rows = []
        for (word, py_spaced), (weight, src) in merged.items():
            syls = py_spaced.split(" ")
            py_full = "".join(syls)
            py_init = "".join(s[0] for s in syls)
            rows.append((py_full, py_spaced, py_init, word, len(word), weight, src))
            if len(rows) >= 50000:
                conn.executemany("INSERT INTO words VALUES (?,?,?,?,?,?,?)", rows)
                rows.clear()
        if rows:
            conn.executemany("INSERT INTO words VALUES (?,?,?,?,?,?,?)", rows)

        conn.execute("CREATE INDEX idx_full ON words(py_full, weight DESC)")
        conn.execute("CREATE INDEX idx_init ON words(py_init, weight DESC)")
        conn.execute("CREATE INDEX idx_word ON words(word, weight DESC)")
        conn.commit()
    finally:
        conn.close()

    if db_path.exists():
        db_path.unlink()
    tmp_path.rename(db_path)

    counts["total_unique"] = len(merged)
    counts["build_ms"] = int((time.perf_counter() - t0) * 1000)
    return counts


@dataclass
class DictEntry:
    word: str
    py_spaced: str
    weight: int
    src: str
    consumed_len: int = 0  # How many letters of raw input this entry covers (0 = full input)


class WordDictionary:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        if not db_path.exists():
            build_sqlite_index(DICTS_DIR, db_path)
        self.db_path = db_path
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.execute("PRAGMA mmap_size=0")
        self.conn.execute("PRAGMA cache_size=-4096")
        self.conn.execute("PRAGMA query_only=ON")
        self._total = int(self.conn.execute("SELECT COUNT(*) FROM words").fetchone()[0])

    @property
    def total_entries(self) -> int:
        return self._total

    def close(self) -> None:
        self.conn.close()

    def word_weight(self, word: str) -> int:
        """Return highest frequency weight of `word` in the lexicon, or 0 if not present."""
        row = self.conn.execute(
            "SELECT weight FROM words WHERE word = ? ORDER BY weight DESC LIMIT 1",
            (word,),
        ).fetchone()
        return int(row[0]) if row else 0

    def lookup(
        self,
        raw_py: str,
        segs: Sequence[Sequence[Tuple[str, bool]]],
        limit: int = 12,
    ) -> List[DictEntry]:
        """
        Ultra-fast (<0.5ms) lookup supporting:
          1. Exact full pinyin (e.g. 'xianyanbao', 'fangan', 'shurufa')
          2. Exact abbreviated pinyin / 简拼 (e.g. 'xyb', 'qkl', 'hg', 'ctbz', 'wmtqgs')
          3. Mixed pinyin (e.g. 'xianyb', 'wmtqugs', 'fanga')
          4. Prefix completion while mid-typing (e.g. 'gongs' -> '公司')
        """
        py_clean = raw_py.replace("'", "").lower()
        if not py_clean:
            return []

        results: Dict[str, DictEntry] = {}

        def _add(word: str, py_sp: str, w: int, src: str, boost: float = 1.0) -> None:
            eff_w = int(w * boost)
            prev = results.get(word)
            if prev is None or eff_w > prev.weight:
                results[word] = DictEntry(word=word, py_spaced=py_sp, weight=eff_w, src=src)

        # 1. Exact full pinyin match (highest priority!)
        cur = self.conn.execute(
            "SELECT word, py_spaced, weight, src FROM words WHERE py_full = ? ORDER BY weight DESC LIMIT ?",
            (py_clean, limit * 2),
        )
        for word, py_sp, w, src in cur.fetchall():
            # Boost multi-char words slightly over single chars when full pinyin matches
            boost = 2.0 if len(word) >= 2 else 1.0
            _add(word, py_sp, w, src, boost=boost)

        # 2. Exact segmented pinyin (handles apostrophe splits like "xi'an" -> "xi an")
        if "'" in raw_py and segs:
            for seg in segs[:2]:
                if all(not is_p for _, is_p in seg):
                    sp = " ".join(t for t, _ in seg)
                    cur = self.conn.execute(
                        "SELECT word, py_spaced, weight, src FROM words WHERE py_full = ? AND py_spaced = ? ORDER BY weight DESC LIMIT ?",
                        (py_clean, sp, limit),
                    )
                    for word, py_sp, w, src in cur.fetchall():
                        _add(word, py_sp, w, src, boost=2.5)

        # 3. Initials / Mixed Pinyin match via py_init index
        seen_inits = set()
        for seg in segs[:3]:
            if not seg:
                continue
            init_key = "".join(tok[0] for tok, _ in seg)
            if not init_key or init_key in seen_inits:
                continue
            seen_inits.add(init_key)
            # Only use pure-initial lookup if at least 2 chars OR single char
            fetch_n = 120 if any(len(tok) > 1 for tok, _ in seg) else limit * 2
            cur = self.conn.execute(
                "SELECT word, py_spaced, weight, src FROM words WHERE py_init = ? ORDER BY weight DESC LIMIT ?",
                (init_key, fetch_n),
            )
            seg_len = len(seg)
            for word, py_sp, w, src in cur.fetchall():
                syls = py_sp.split(" ")
                if len(syls) != seg_len:
                    continue
                ok = True
                for (tok, is_p), syl in zip(seg, syls):
                    if is_p:
                        if not syl.startswith(tok):
                            ok = False
                            break
                    else:
                        if syl != tok:
                            ok = False
                            break
                if ok:
                    # Slight lower priority than exact full-pinyin unless input itself is 简拼
                    boost = 1.15 if all(is_p for _, is_p in seg) else 1.5
                    _add(word, py_sp, w, src, boost=boost)

        # 3b. Direct pure-initial match for raw_py itself (e.g. 'hshwk' -> 黑神话悟空 even when 'sh' was grouped)
        if 2 <= len(py_clean) <= 8 and py_clean not in seen_inits:
            cur = self.conn.execute(
                "SELECT word, py_spaced, weight, src FROM words WHERE py_init = ? ORDER BY weight DESC LIMIT ?",
                (py_clean, limit),
            )
            for word, py_sp, w, src in cur.fetchall():
                _add(word, py_sp, w, src, boost=1.1)

        # 4. Prefix match on py_full when mid-typing (e.g., 'gongs' -> 'gongsi' 公司, 'xiany' -> 'xianyanbao' 显眼包)
        if len(py_clean) >= 3 and len(results) < limit:
            next_prefix = py_clean[:-1] + chr(ord(py_clean[-1]) + 1)
            cur = self.conn.execute(
                "SELECT word, py_spaced, weight, src FROM words WHERE py_full >= ? AND py_full < ? ORDER BY weight DESC LIMIT ?",
                (py_clean, next_prefix, limit),
            )
            for word, py_sp, w, src in cur.fetchall():
                # Keep prefix completions slightly below exact matches
                _add(word, py_sp, w, src, boost=0.45)

        ranked = sorted(results.values(), key=lambda e: e.weight, reverse=True)
        for e in ranked:
            if e.consumed_len == 0:
                e.consumed_len = len(py_clean)
        return ranked[:limit]

    def _best_word_for_spaced(self, py_spaced: str, expected_len: int) -> Optional[DictEntry]:
        """Return highest-weight exact spaced-pinyin word matching exact syllable count."""
        if not py_spaced:
            return None
        py_full = py_spaced.replace(" ", "")
        row = self.conn.execute(
            "SELECT word, py_spaced, weight, src FROM words WHERE py_full = ? AND py_spaced = ? AND word_len = ? ORDER BY weight DESC LIMIT 1",
            (py_full, py_spaced, expected_len),
        ).fetchone()
        if row:
            return DictEntry(word=row[0], py_spaced=row[1], weight=int(row[2]), src=row[3], consumed_len=len(py_full))
        return None

    def compose_sentence(self, raw_py: str, segs: Sequence[Sequence[Tuple[str, bool]]]) -> Optional[DictEntry]:
        """
        Native lexicon multi-word sentence composition for long pinyin strings (e.g. 8-24 syllables)
        using fast DP over syllables with exact py_spaced matching.
        """
        py_clean = raw_py.replace("'", "").lower()
        if not py_clean or not segs:
            return None
        seg = segs[0]
        n = len(seg)
        if n <= 1:
            return None

        # If more than 40% of tokens are stray single-letter prefixes alongside full syllables,
        # it's likely trailing/interior typos (e.g. 'fanganxxxx') — let prefix recovery handle it cleanly.
        prefix_count = sum(1 for _, is_p in seg if is_p)
        if prefix_count >= 2 and prefix_count < n and (prefix_count / n) >= 0.35:
            return None
        # Also skip composing repeated identical single letters like 'zzzzz'
        if n >= 3 and len(set(t for t, _ in seg)) == 1 and all(is_p for _, is_p in seg):
            return None

        import math

        dp: List[Optional[Tuple[float, str]]] = [None] * (n + 1)
        dp[0] = (0.0, "")

        for i in range(n):
            if dp[i] is None:
                continue
            base_sc, base_txt = dp[i]
            max_span = min(6, n - i)
            matched_any = False
            for span in range(max_span, 0, -1):
                sub_seg = seg[i : i + span]
                all_full = all(not is_p for _, is_p in sub_seg)
                entry: Optional[DictEntry] = None
                if all_full:
                    py_sp = " ".join(t for t, _ in sub_seg)
                    entry = self._best_word_for_spaced(py_sp, span)
                elif span >= 2:
                    init_k = "".join(t[0] for t, _ in sub_seg)
                    cur = self.conn.execute(
                        "SELECT word, py_spaced, weight, src FROM words WHERE py_init = ? AND word_len = ? ORDER BY weight DESC LIMIT 12",
                        (init_k, span),
                    )
                    for row in cur.fetchall():
                        syls = row[1].split(" ")
                        if len(syls) == span and all(
                            (s.startswith(t) if is_p else s == t) for (t, is_p), s in zip(sub_seg, syls)
                        ):
                            entry = DictEntry(word=row[0], py_spaced=row[1], weight=int(row[2]), src=row[3])
                            break
                elif span == 1:
                    t, is_p = sub_seg[0]
                    if is_p:
                        cur = self.conn.execute(
                            "SELECT word, py_spaced, weight, src FROM words WHERE py_init = ? AND word_len = 1 ORDER BY weight DESC LIMIT 12",
                            (t[0],),
                        )
                        for row in cur.fetchall():
                            if row[1].startswith(t):
                                entry = DictEntry(word=row[0], py_spaced=row[1], weight=int(row[2]), src=row[3])
                                break
                if entry is not None:
                    matched_any = True
                    step_sc = math.log10(max(entry.weight, 10)) + (span - 1) * 4.0
                    cand_sc = base_sc + step_sc
                    prev = dp[i + span]
                    if prev is None or cand_sc > prev[0]:
                        dp[i + span] = (cand_sc, base_txt + entry.word)

            if not matched_any:
                cand_sc = base_sc - 8.0
                prev = dp[i + 1]
                if prev is None or cand_sc > prev[0]:
                    dp[i + 1] = (cand_sc, base_txt)

        if dp[n] and dp[n][1]:
            return DictEntry(
                word=dp[n][1],
                py_spaced=" ".join(t for t, _ in seg),
                weight=4000,
                src="dict-compose",
                consumed_len=len(py_clean),
            )
        return None

    def lookup_prefix_recovery(self, raw_py: str, limit: int = 6) -> List[DictEntry]:
        """
        Bulletproof fallback when input is very long or contains typos (e.g. 'fanganxyz', 'xianyanbaou', 'jintianxx'):
        1. Try progressively shorter valid prefixes of raw_py to recover native lexicon words (supporting partial commit!).
        2. Also try stripping stray invalid letters (like stray i/u/v or single typo chars) to recover intended words.
        """
        py_clean = raw_py.replace("'", "").lower()
        if not py_clean:
            return []

        found: Dict[str, DictEntry] = {}

        def _put(e: DictEntry) -> None:
            prev = found.get(e.word)
            if prev is None or (e.consumed_len > prev.consumed_len) or (e.consumed_len == prev.consumed_len and e.weight > prev.weight):
                found[e.word] = e

        # A. Try deleting 1 typo character (handles leading invalid i/u/v like 'vxian', trailing typos like 'fanganu', or interior typos like 'fanxgan')
        if 2 <= len(py_clean) <= 16:
            # 1) Leading invalid vowel/letter (i, u, v cannot start a Mandarin syllable)
            if py_clean[0] in ("i", "u", "v") and len(py_clean) >= 2:
                stripped = py_clean.lstrip("iuv")
                if stripped:
                    cur = self.conn.execute(
                        "SELECT word, py_spaced, weight, src FROM words WHERE py_full = ? ORDER BY weight DESC LIMIT ?",
                        (stripped, limit),
                    )
                    for word, py_sp, w, src in cur.fetchall():
                        _put(DictEntry(word=word, py_spaced=py_sp, weight=int(w), src=f"{src}-typo", consumed_len=len(py_clean)))

            # 2) Trailing-char trims (user pressed extra wrong key(s) at the end)
            for trim in range(1, min(4, len(py_clean))):
                sub = py_clean[:-trim]
                cur = self.conn.execute(
                    "SELECT word, py_spaced, weight, src FROM words WHERE py_full = ? ORDER BY weight DESC LIMIT 3",
                    (sub,),
                )
                for word, py_sp, w, src in cur.fetchall():
                    _put(DictEntry(word=word, py_spaced=py_sp, weight=int(w), src=f"{src}-prefix", consumed_len=len(sub)))
                if len(found) >= limit:
                    break

            # 3) Single interior typo deletion (e.g. 'fanxgan' -> 'fangan')
            if len(found) < 3 and len(py_clean) <= 12:
                for pos in range(1, len(py_clean) - 1):
                    fixed = py_clean[:pos] + py_clean[pos + 1 :]
                    cur = self.conn.execute(
                        "SELECT word, py_spaced, weight, src FROM words WHERE py_full = ? ORDER BY weight DESC LIMIT 2",
                        (fixed,),
                    )
                    rows = cur.fetchall()
                    if rows:
                        for word, py_sp, w, src in rows:
                            _put(DictEntry(word=word, py_spaced=py_sp, weight=int(w), src=f"{src}-typo", consumed_len=len(py_clean)))
                        break

        # B. Longest-prefix native words (lets user commit first word cleanly on long inputs like 'jintiantianqi...'!)
        max_p = min(len(py_clean) - 1, 18)
        for plen in range(max_p, 0, -1):
            sub = py_clean[:plen]
            cur = self.conn.execute(
                "SELECT word, py_spaced, weight, src FROM words WHERE py_full = ? ORDER BY weight DESC LIMIT 3",
                (sub,),
            )
            rows = cur.fetchall()
            if rows:
                for word, py_sp, w, src in rows:
                    _put(DictEntry(word=word, py_spaced=py_sp, weight=int(w), src=f"{src}-prefix", consumed_len=plen))
                if len(found) >= limit:
                    break

        # C. Last-resort single-initial high-frequency characters (never returns empty if any valid initial exists!)
        if len(found) < limit:
            first_ch = py_clean[0]
            cur = self.conn.execute(
                "SELECT word, py_spaced, weight, src FROM words WHERE py_init = ? AND word_len = 1 ORDER BY weight DESC LIMIT ?",
                (first_ch, limit),
            )
            for word, py_sp, w, src in cur.fetchall():
                _put(DictEntry(word=word, py_spaced=py_sp, weight=int(w), src=f"{src}-char", consumed_len=1))

        # Sort by longest consumed prefix first, then weight descending
        ranked = sorted(found.values(), key=lambda e: (e.consumed_len, e.weight), reverse=True)
        return ranked[:limit]


_dict_instance: Optional[WordDictionary] = None


def get_word_dict() -> WordDictionary:
    global _dict_instance
    if _dict_instance is None:
        _dict_instance = WordDictionary(DB_PATH)
    return _dict_instance


if __name__ == "__main__":
    stats = build_sqlite_index()
    print("BUILD STATS:", stats)
    wd = WordDictionary()
    from pinyin_engine import segment_pinyin

    for q in ["fangan", "xianyanbao", "xyb", "ctbz", "qxjz", "dzzc", "fkxqs", "hshwk", "qkl", "hg", "gongsi", "gongs", "hajimi", "yuanshen"]:
        t0 = time.perf_counter()
        segs = segment_pinyin(q)
        hits = wd.lookup(q, segs, limit=6)
        ms = (time.perf_counter() - t0) * 1000
        print(f"[{ms:5.2f}ms] {q:12s} -> {[(h.word, h.src) for h in hits]}")
