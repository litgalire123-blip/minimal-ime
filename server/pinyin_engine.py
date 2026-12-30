"""
Pinyin segmentation & GBNF grammar builder for Qwen3-Base Pinyin-Accurate IME.
Supports:
- Full Pinyin (全拼): jintiantianqi -> jin tian tian qi
- Abbreviated Pinyin (简拼): wmtqgs -> w m t q g s
- Mixed Pinyin (混拼): wmtqugs -> w m t qu g s
- Ambiguous splits (切分歧义): fangan -> (fang an) | (fan gan), xian -> (xian) | (xi an)
- Explicit separator: xi'an -> xi an
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Sequence, Set, Tuple

from pypinyin import Style, pinyin

# Standard Mandarin valid syllables (no tone, v = ü)
VALID_SYLLABLES: Set[str] = {
    "a", "ai", "an", "ang", "ao",
    "ba", "bai", "ban", "bang", "bao", "bei", "ben", "beng", "bi", "bian", "biao", "bie", "bin", "bing", "bo", "bu",
    "ca", "cai", "can", "cang", "cao", "ce", "cen", "ceng", "cha", "chai", "chan", "chang", "chao", "che", "chen", "cheng", "chi", "chong", "chou", "chu", "chua", "chuai", "chuan", "chuang", "chui", "chun", "chuo", "ci", "cong", "cou", "cu", "cuan", "cui", "cun", "cuo",
    "da", "dai", "dan", "dang", "dao", "de", "dei", "den", "deng", "di", "dia", "dian", "diao", "die", "ding", "diu", "dong", "dou", "du", "duan", "dui", "dun", "duo",
    "e", "ei", "en", "eng", "er",
    "fa", "fan", "fang", "fei", "fen", "feng", "fiao", "fo", "fou", "fu",
    "ga", "gai", "gan", "gang", "gao", "ge", "gei", "gen", "geng", "gong", "gou", "gu", "gua", "guai", "guan", "guang", "gui", "gun", "guo",
    "ha", "hai", "han", "hang", "hao", "he", "hei", "hen", "heng", "hong", "hou", "hu", "hua", "huai", "huan", "huang", "hui", "hun", "huo",
    "ji", "jia", "jian", "jiang", "jiao", "jie", "jin", "jing", "jiong", "jiu", "ju", "juan", "jue", "jun",
    "ka", "kai", "kan", "kang", "kao", "ke", "kei", "ken", "keng", "kong", "kou", "ku", "kua", "kuai", "kuan", "kuang", "kui", "kun", "kuo",
    "la", "lai", "lan", "lang", "lao", "le", "lei", "leng", "li", "lia", "lian", "liang", "liao", "lie", "lin", "ling", "liu", "lo", "long", "lou", "lu", "luan", "lun", "luo", "lv", "lve",
    "ma", "mai", "man", "mang", "mao", "me", "mei", "men", "meng", "mi", "mian", "miao", "mie", "min", "ming", "miu", "mo", "mou", "mu",
    "na", "nai", "nan", "nang", "nao", "ne", "nei", "nen", "neng", "ni", "nian", "niang", "niao", "nie", "nin", "ning", "niu", "nong", "nou", "nu", "nuan", "nun", "nuo", "nv", "nve",
    "o", "ou",
    "pa", "pai", "pan", "pang", "pao", "pei", "pen", "peng", "pi", "pian", "piao", "pie", "pin", "ping", "po", "pou", "pu",
    "qi", "qia", "qian", "qiang", "qiao", "qie", "qin", "qing", "qiong", "qiu", "qu", "quan", "que", "qun",
    "ran", "rang", "rao", "re", "ren", "reng", "ri", "rong", "rou", "ru", "rua", "ruan", "rui", "run", "ruo",
    "sa", "sai", "san", "sang", "sao", "se", "sen", "seng", "sha", "shai", "shan", "shang", "shao", "she", "shei", "shen", "sheng", "shi", "shou", "shu", "shua", "shuai", "shuan", "shuang", "shui", "shun", "shuo", "si", "song", "sou", "su", "suan", "sui", "sun", "suo",
    "ta", "tai", "tan", "tang", "tao", "te", "tei", "teng", "ti", "tian", "tiao", "tie", "ting", "tong", "tou", "tu", "tuan", "tui", "tun", "tuo",
    "wa", "wai", "wan", "wang", "wei", "wen", "weng", "wo", "wu",
    "xi", "xia", "xian", "xiang", "xiao", "xie", "xin", "xing", "xiong", "xiu", "xu", "xuan", "xue", "xun",
    "ya", "yan", "yang", "yao", "ye", "yi", "yin", "ying", "yo", "yong", "you", "yu", "yuan", "yue", "yun",
    "za", "zai", "zan", "zang", "zao", "ze", "zei", "zen", "zeng", "zha", "zhai", "zhan", "zhang", "zhao", "zhe", "zhei", "zhen", "zheng", "zhi", "zhong", "zhou", "zhu", "zhua", "zhuai", "zhuan", "zhuang", "zhui", "zhun", "zhuo", "zi", "zong", "zou", "zu", "zuan", "zui", "zun", "zuo",
}

INITIALS_SINGLE: Set[str] = set("bpmfdtnlgkhjqxzcsryw")
INITIALS_DOUBLE: Set[str] = {"zh", "ch", "sh"}

# Prefixes of valid syllables (e.g., "zho" is a prefix of "zhong" / "zhou")
VALID_PREFIXES: Set[str] = set()
for _syl in VALID_SYLLABLES:
    for _i in range(1, len(_syl) + 1):
        VALID_PREFIXES.add(_syl[:_i])

# High-frequency modern characters outside GB2312 Level-1
MODERN_EXTRA_CHARS = (
    "嗯哒啰咗囧撸怼飒氪喵咩嘞喔噢呗啥咋咱欸呃唔"
    "炫酷萌宅梗氪肝欧非佛系卷躺润芭比"
    "喆淼鑫焱垚森琪琦璇梓轩宇皓宸睿"
)


def _load_gb2312_chars() -> Tuple[List[str], List[str]]:
    """Return (level1_chars, level2_chars) from GB2312."""
    level1: List[str] = []
    level2: List[str] = []
    # GB2312 Level 1: 0xB0A1 - 0xD7F9 (3,755 most common chars)
    for b1 in range(0xB0, 0xD8):
        for b2 in range(0xA1, 0xFF):
            if b1 == 0xD7 and b2 > 0xF9:
                continue
            try:
                ch = bytes([b1, b2]).decode("gb2312")
                if "\u4e00" <= ch <= "\u9fff":
                    level1.append(ch)
            except UnicodeDecodeError:
                pass
    # GB2312 Level 2: 0xD8A1 - 0xF7FE (~3,008 secondary chars)
    for b1 in range(0xD8, 0xF8):
        for b2 in range(0xA1, 0xFF):
            try:
                ch = bytes([b1, b2]).decode("gb2312")
                if "\u4e00" <= ch <= "\u9fff":
                    level2.append(ch)
            except UnicodeDecodeError:
                pass
    seen = set(level1)
    for ch in MODERN_EXTRA_CHARS:
        if "\u4e00" <= ch <= "\u9fff" and ch not in seen:
            level1.append(ch)
            seen.add(ch)
    return level1, level2


def _normalize_py(raw_py: str) -> str:
    py = raw_py.lower().replace("ü", "v").replace("u:", "v")
    return py


# Curated modern everyday polyphones (avoids archaic classical readings from heteronym=True)
MODERN_POLYPHONES: Dict[str, Tuple[str, ...]] = {
    "行": ("xing", "hang"),
    "长": ("chang", "zhang"),
    "重": ("zhong", "chong"),
    "乐": ("le", "yue"),
    "觉": ("jue", "jiao"),
    "得": ("de", "dei"),
    "地": ("di", "de"),
    "的": ("de", "di"),
    "还": ("hai", "huan"),
    "会": ("hui", "kuai"),
    "着": ("zhe", "zhao", "zhuo"),
    "调": ("tiao", "diao"),
    "都": ("dou", "du"),
    "没": ("mei", "mo"),
    "传": ("chuan", "zhuan"),
    "朝": ("chao", "zhao"),
    "便": ("bian", "pian"),
    "弹": ("dan", "tan"),
    "角": ("jiao", "jue"),
    "露": ("lu", "lou"),
    "落": ("luo", "la"),
    "给": ("gei", "ji"),
    "血": ("xue", "xie"),
    "率": ("lv", "shuai"),
    "说": ("shuo", "shui"),
    "参": ("can", "shen"),
    "差": ("cha", "chai"),
    "单": ("dan", "shan"),
    "藏": ("cang", "zang"),
    "解": ("jie", "xie"),
    "校": ("xiao", "jiao"),
    "降": ("jiang", "xiang"),
    "强": ("qiang", "jiang"),
    "系": ("xi", "ji"),
    "奇": ("qi", "ji"),
    "模": ("mo", "mu"),
    "薄": ("bao", "bo"),
    "剥": ("bao", "bo"),
    "卡": ("ka", "qia"),
    "度": ("du", "duo"),
    "和": ("he", "huo", "hu"),
    "劲": ("jin", "jing"),
    "了": ("le", "liao"),
    "埋": ("mai", "man"),
    "塞": ("sai", "se"),
    "盛": ("sheng", "cheng"),
    "似": ("si", "shi"),
    "宿": ("su", "xiu"),
    "吓": ("xia", "he"),
    "削": ("xue", "xiao"),
    "咽": ("yan", "ye"),
    "折": ("zhe", "she"),
    "曾": ("ceng", "zeng"),
    "秘": ("mi", "bi"),
    "查": ("cha", "zha"),
    "区": ("qu", "ou"),
    "仇": ("chou", "qiu"),
    "任": ("ren",),
    "朴": ("pu", "piao"),
    "咱": ("zan", "za"),
    "啥": ("sha",),
    "嗯": ("en", "ng"),
    "哪": ("na", "nei"),
    "谁": ("shei", "shui"),
    "这": ("zhe", "zhei"),
    "那": ("na", "nei"),
    "什": ("shen", "shi"),
    "么": ("me", "mo"),
}


@dataclass
class PinyinLexicon:
    syllable_to_chars: Dict[str, str]
    prefix_to_chars: Dict[str, str]
    char_to_pinyins: Dict[str, Set[str]]

    @classmethod
    def build(cls) -> "PinyinLexicon":
        level1, level2 = _load_gb2312_chars()
        syl_l1: Dict[str, List[str]] = {}
        syl_l2: Dict[str, List[str]] = {}
        pref_l1: Dict[str, List[str]] = {}
        char_to_pinyins: Dict[str, Set[str]] = {}

        def _index_char(ch: str, is_l1: bool) -> None:
            readings_list = pinyin(ch, style=Style.NORMAL, heteronym=False, strict=False)
            readings: Set[str] = set()
            if readings_list:
                for r in readings_list[0]:
                    nr = _normalize_py(r)
                    if nr in VALID_SYLLABLES:
                        readings.add(nr)
            if ch in MODERN_POLYPHONES:
                for r in MODERN_POLYPHONES[ch]:
                    if r in VALID_SYLLABLES:
                        readings.add(r)
            if not readings:
                return
            char_to_pinyins[ch] = readings
            for r in readings:
                target = syl_l1 if is_l1 else syl_l2
                target.setdefault(r, []).append(ch)
                if is_l1:
                    for i in range(1, len(r) + 1):
                        pref_l1.setdefault(r[:i], []).append(ch)

        for ch in level1:
            _index_char(ch, True)
        for ch in level2:
            _index_char(ch, False)

        # Deduplicate while preserving order (Level-1 before Level-2)
        syllable_to_chars: Dict[str, str] = {}
        for syl in VALID_SYLLABLES:
            chars = list(dict.fromkeys(syl_l1.get(syl, []) + syl_l2.get(syl, [])))
            if chars:
                syllable_to_chars[syl] = "".join(chars)

        prefix_to_chars: Dict[str, str] = {}
        for pref, chs in pref_l1.items():
            dedup = list(dict.fromkeys(chs))
            if dedup:
                prefix_to_chars[pref] = "".join(dedup)
        # Fallback to level-2 if a prefix had no level-1 chars
        for syl, chars in syllable_to_chars.items():
            if syl not in prefix_to_chars:
                prefix_to_chars[syl] = chars

        return cls(
            syllable_to_chars=syllable_to_chars,
            prefix_to_chars=prefix_to_chars,
            char_to_pinyins=char_to_pinyins,
        )

    def chars_for_token(self, token: str, is_prefix: bool) -> str:
        if not is_prefix and token in self.syllable_to_chars:
            return self.syllable_to_chars[token]
        if token in self.prefix_to_chars:
            return self.prefix_to_chars[token]
        return self.syllable_to_chars.get(token, "")

    def matches_segmentation(self, text: str, seg: Sequence[Tuple[str, bool]]) -> bool:
        """Check whether `text` strictly matches the pinyin segmentation."""
        if len(text) != len(seg):
            return False
        for ch, (tok, is_prefix) in zip(text, seg):
            allowed = self.chars_for_token(tok, is_prefix)
            if ch not in allowed:
                return False
        return True

    def matches_any_segmentation(
        self, text: str, segmentations: Sequence[Sequence[Tuple[str, bool]]]
    ) -> bool:
        return any(self.matches_segmentation(text, seg) for seg in segmentations)


@lru_cache(maxsize=1)
def get_lexicon() -> PinyinLexicon:
    return PinyinLexicon.build()


def _segment_chunk(chunk: str, max_results: int = 4) -> List[Tuple[float, List[Tuple[str, bool]]]]:
    """
    Segment a continuous lowercase alpha string into pinyin tokens.
    Each token is `(text, is_prefix)`:
      - is_prefix=False: exact full syllable match (e.g. "ming", "wo")
      - is_prefix=True: prefix/initial match (e.g. "w", "zh", or trailing partial "zho")
    Returns up to `max_results` best (cost, segmentation) pairs.
    """
    n = len(chunk)
    if n == 0:
        return [(0.0, [])]

    # dp[i] holds top K (cost, tokens) covering chunk[:i]
    K = 8
    dp: List[List[Tuple[float, List[Tuple[str, bool]]]]] = [[] for _ in range(n + 1)]
    dp[0] = [(0.0, [])]

    for i in range(n):
        if not dp[i]:
            continue
        dp[i].sort(key=lambda x: x[0])
        dp[i] = dp[i][:K]
        max_len = min(6, n - i)
        for length in range(1, max_len + 1):
            sub = chunk[i : i + length]
            end = i + length
            is_at_end = end == n

            candidates: List[Tuple[float, Tuple[str, bool]]] = []
            # 1. Exact valid full syllable
            if sub in VALID_SYLLABLES:
                cost = 1.0 - 0.03 * length
                candidates.append((cost, (sub, False)))

            # 2. Digraph initial (zh, ch, sh)
            if sub in INITIALS_DOUBLE:
                candidates.append((1.65, (sub, True)))
            # 3. Trailing partial prefix (e.g. user is halfway typing "zhong" -> "zho")
            elif is_at_end and sub in VALID_PREFIXES and sub not in VALID_SYLLABLES and length >= 2:
                candidates.append((1.35, (sub, True)))

            # 4. Single-letter initial (w, m, t, q, g, s...)
            if length == 1 and sub in INITIALS_SINGLE:
                # Slightly cheaper at the very end (mid-typing) than in the middle of a full word
                candidates.append((1.60 if is_at_end else 1.85, (sub, True)))

            if is_at_end and length == 1 and sub in VALID_PREFIXES and sub not in INITIALS_SINGLE and sub not in VALID_SYLLABLES:
                candidates.append((1.95, (sub, True)))

            for step_cost, tok in candidates:
                for base_cost, base_path in dp[i]:
                    dp[end].append((base_cost + step_cost, base_path + [tok]))

    results = dp[n]
    if not results:
        return []
    results.sort(key=lambda x: x[0])

    # Deduplicate identical token sequences and prune noisy mixed splits
    best_cost = results[0][0]
    best_path = results[0][1]
    # Check if the best path is clean (no mid-string prefix tokens)
    best_is_clean = all((not is_p) or (idx == len(best_path) - 1) for idx, (_, is_p) in enumerate(best_path))
    max_delta = 1.15 if best_is_clean else 1.6
    # Special case: 2-letter digraph like "zh"/"ch"/"sh" should also allow 2-char 简拼 ("z* h*")
    if chunk in INITIALS_DOUBLE:
        max_delta = 2.0

    unique: List[Tuple[float, List[Tuple[str, bool]]]] = []
    seen: Set[Tuple[Tuple[str, bool], ...]] = set()
    for cost, path in results:
        key = tuple(path)
        if key in seen:
            continue
        if len(unique) >= 1:
            if cost > best_cost + max_delta:
                continue
            # If best path is pure full syllables, skip alternatives that introduce mid-string initials
            if best_is_clean and chunk not in INITIALS_DOUBLE:
                has_mid_prefix = any(is_p and idx < len(path) - 1 for idx, (_, is_p) in enumerate(path))
                if has_mid_prefix:
                    continue
        seen.add(key)
        unique.append((cost, path))
        if len(unique) >= max_results:
            break
    return unique


def segment_pinyin(raw: str, max_results: int = 4) -> List[List[Tuple[str, bool]]]:
    """Segment raw pinyin string (may contain apostrophe `'` separators)."""
    cleaned = "".join(ch for ch in raw.lower() if ("a" <= ch <= "z") or ch == "'")
    parts = [p for p in cleaned.split("'") if p]
    if not parts:
        return []

    combined: List[Tuple[float, List[Tuple[str, bool]]]] = [(0.0, [])]
    for part in parts:
        part_segs = _segment_chunk(part, max_results=max_results)
        if not part_segs:
            return []
        next_combined: List[Tuple[float, List[Tuple[str, bool]]]] = []
        for c1, p1 in combined:
            for c2, p2 in part_segs:
                next_combined.append((c1 + c2, p1 + p2))
        next_combined.sort(key=lambda x: x[0])
        combined = next_combined[:max_results]

    return [seg for _, seg in combined]


def build_gbnf(
    segmentations: Sequence[Sequence[Tuple[str, bool]]],
    lexicon: PinyinLexicon | None = None,
) -> str:
    """
    Compile one or more pinyin segmentations into a single llama.cpp GBNF grammar.
    Every generated string is guaranteed to strictly match one of the segmentations.
    """
    lex = lexicon or get_lexicon()
    rules: Dict[str, str] = {}
    branches: List[str] = []

    for seg in segmentations:
        branch_refs: List[str] = []
        valid_branch = True
        for tok, is_prefix in seg:
            chars = lex.chars_for_token(tok, is_prefix)
            if not chars:
                valid_branch = False
                break
            rule_name = f"{'p' if is_prefix else 's'}-{tok}"
            if rule_name not in rules:
                rules[rule_name] = f"[{chars}]"
            branch_refs.append(rule_name)
        if valid_branch and branch_refs:
            branches.append("(" + " ".join(branch_refs) + ")")

    if not branches:
        return ""

    # Deduplicate identical branches
    branches = list(dict.fromkeys(branches))
    lines = [f"root ::= {' | '.join(branches)}"]
    for name, expr in rules.items():
        lines.append(f"{name} ::= {expr}")
    return "\n".join(lines) + "\n"


def format_segmentation(seg: Sequence[Tuple[str, bool]]) -> str:
    return " ".join(f"{tok}*" if is_p else tok for tok, is_p in seg)
