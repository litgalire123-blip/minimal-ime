"""
Ultra-Fast Local Pinyin-Accurate IME API Server:
  Qwen3-0.6B-Base (Context Disambiguation + Long-Sentence 简拼)
  + Open-Source Lexicon (rime-ice 雾凇拼音 + moegirl 萌娘百科 2026-12 + hot_slang)

Typical latency:
  - Prefetched / cached typing: 0.2 - 3 ms
  - Cold context + word: 20 - 45 ms
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from pinyin_engine import (
    PinyinLexicon,
    build_gbnf,
    format_segmentation,
    get_lexicon,
    segment_pinyin,
)
from word_dict import WordDictionary, get_word_dict

LLAMA_URL = "http://127.0.0.1:8081"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="Minimal Pinyin IME API (Qwen3 + rime-ice + moegirl)")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_client: Optional[httpx.AsyncClient] = None
_lexicon: Optional[PinyinLexicon] = None
_word_dict: Optional[WordDictionary] = None

# Cache 1: prompt -> list of (chinese_token_str, logprob) sorted by logprob desc
_next_tok_cache: OrderedDict[str, List[Tuple[str, float]]] = OrderedDict()
NEXT_TOK_CACHE_MAX = 256
_inflight_fetches: Dict[str, asyncio.Future[List[Tuple[str, float]]]] = {}

# Cache 2: (prompt, raw_py, top_k) -> final PredictResponse payload
_predict_cache: OrderedDict[Tuple[str, str, int], Dict[str, Any]] = OrderedDict()
PREDICT_CACHE_MAX = 512

TOP_N_PROBS = 1024


class PredictRequest(BaseModel):
    context: str = ""
    pinyin: str
    top_k: int = 6


class PrefetchRequest(BaseModel):
    context: str = ""


class Candidate(BaseModel):
    text: str
    score: float
    source: str


class PredictResponse(BaseModel):
    pinyin: str
    segmentations: List[str]
    candidates: List[Candidate]
    latency_ms: float
    llama_ms: float
    gpu_calls: int = 0
    cached: bool = False


@app.on_event("startup")
async def startup() -> None:
    global _client, _lexicon, _word_dict
    _lexicon = get_lexicon()
    _word_dict = get_word_dict()
    _client = httpx.AsyncClient(
        base_url=LLAMA_URL,
        timeout=httpx.Timeout(12.0, connect=2.0),
        limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
    )


@app.on_event("shutdown")
async def shutdown() -> None:
    global _client, _word_dict
    if _client is not None:
        await _client.aclose()
        _client = None
    if _word_dict is not None:
        _word_dict.close()
        _word_dict = None


def _build_prompt(context: str) -> str:
    ctx = context[-120:] if context else ""
    if not ctx:
        return "日常对话：\n"
    return ctx


def _is_pure_cjk(s: str) -> bool:
    if not s or len(s) > 8:
        return False
    for ch in s:
        if not ("\u4e00" <= ch <= "\u9fff"):
            return False
    return True


async def _fetch_next_cjk_tokens(prompt: str) -> Tuple[List[Tuple[str, float]], float, bool]:
    if prompt in _next_tok_cache:
        _next_tok_cache.move_to_end(prompt)
        return _next_tok_cache[prompt], 0.0, True

    if prompt in _inflight_fetches:
        t0 = time.perf_counter()
        toks = await _inflight_fetches[prompt]
        return toks, (time.perf_counter() - t0) * 1000.0, False

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[List[Tuple[str, float]]] = loop.create_future()
    _inflight_fetches[prompt] = fut

    t0 = time.perf_counter()
    try:
        assert _client is not None
        resp = await _client.post(
            "/completion",
            json={
                "prompt": prompt,
                "n_predict": 1,
                "temperature": 0.0,
                "top_k": 1,
                "n_probs": TOP_N_PROBS,
                "cache_prompt": True,
                "seed": 42,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        comp = data.get("completion_probabilities") or []
        raw_probs = (comp[0].get("top_logprobs") or comp[0].get("probs") or []) if comp else []

        cjk_tokens: List[Tuple[str, float]] = []
        seen_tok = set()
        for item in raw_probs:
            tok = item.get("token")
            if not isinstance(tok, str) or tok in seen_tok or not _is_pure_cjk(tok):
                continue
            lp = float(item.get("logprob", -20.0))
            seen_tok.add(tok)
            cjk_tokens.append((tok, lp))

        _next_tok_cache[prompt] = cjk_tokens
        if len(_next_tok_cache) > NEXT_TOK_CACHE_MAX:
            _next_tok_cache.popitem(last=False)

        if not fut.done():
            fut.set_result(cjk_tokens)
        return cjk_tokens, (time.perf_counter() - t0) * 1000.0, False
    except Exception as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        _inflight_fetches.pop(prompt, None)


async def _fallback_single_gbnf(
    prompt: str,
    segs: Sequence[Sequence[Tuple[str, bool]]],
    lex: PinyinLexicon,
) -> Tuple[Optional[str], float]:
    gbnf = build_gbnf(segs, lex)
    if not gbnf:
        return None, 0.0
    assert _client is not None
    max_chars = max(len(s) for s in segs)
    t0 = time.perf_counter()
    resp = await _client.post(
        "/completion",
        json={
            "prompt": prompt,
            "grammar": gbnf,
            "n_predict": max(3, max_chars * 2 + 1),
            "temperature": 0.0,
            "top_k": 1,
            "cache_prompt": True,
            "seed": 42,
            "stop": ["\n", "。", "，", "！", "？"],
        },
    )
    resp.raise_for_status()
    txt = (resp.json().get("content") or "").strip()
    ms = (time.perf_counter() - t0) * 1000.0
    if txt and lex.matches_any_segmentation(txt, segs):
        return txt, ms
    return None, ms


def _match_tokens_at_pos(
    cjk_tokens: Sequence[Tuple[str, float]],
    seg: Sequence[Tuple[str, bool]],
    pos: int,
    lex: PinyinLexicon,
    max_matches: int = 12,
) -> List[Tuple[str, float, int]]:
    rem_len = len(seg) - pos
    matches: List[Tuple[str, float, int]] = []
    allowed_at = [lex.chars_for_token(seg[pos + k][0], seg[pos + k][1]) for k in range(min(rem_len, 8))]
    for tok, lp in cjk_tokens:
        tlen = len(tok)
        if tlen > rem_len:
            continue
        ok = True
        for k in range(tlen):
            if tok[k] not in allowed_at[k]:
                ok = False
                break
        if ok:
            matches.append((tok, lp, pos + tlen))
            if len(matches) >= max_matches:
                break
    return matches


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/health")
async def health() -> Dict[str, Any]:
    assert _client is not None
    try:
        r = await _client.get("/health")
        llama_ok = r.status_code == 200
        llama_data = r.json() if llama_ok else {"status": r.status_code}
    except Exception as exc:
        llama_ok = False
        llama_data = {"error": str(exc)}
    return {
        "ok": llama_ok,
        "llama": llama_data,
        "syllables": len(_lexicon.syllable_to_chars) if _lexicon else 0,
        "dict_entries": _word_dict.total_entries if _word_dict else 0,
        "cached_contexts": len(_next_tok_cache),
    }


@app.post("/api/prefetch")
async def prefetch(req: PrefetchRequest) -> Dict[str, Any]:
    prompt = _build_prompt(req.context)
    _, ms, hit = await _fetch_next_cjk_tokens(prompt)
    return {"ok": True, "cached": hit, "llama_ms": round(ms, 2)}


@app.post("/api/predict", response_model=PredictResponse)
async def predict(req: PredictRequest) -> PredictResponse:
    t0 = time.perf_counter()
    assert _lexicon is not None and _word_dict is not None
    lex = _lexicon
    wd = _word_dict

    raw_py = "".join(ch for ch in req.pinyin.lower() if ("a" <= ch <= "z") or ch == "'")
    top_k = max(1, min(req.top_k, 9))
    if not raw_py:
        return PredictResponse(
            pinyin="",
            segmentations=[],
            candidates=[],
            latency_ms=0.0,
            llama_ms=0.0,
        )

    prompt = _build_prompt(req.context)
    cache_key = (prompt, raw_py, top_k)
    if cache_key in _predict_cache:
        _predict_cache.move_to_end(cache_key)
        cached = _predict_cache[cache_key]
        return PredictResponse(
            pinyin=raw_py,
            segmentations=cached["segmentations"],
            candidates=cached["candidates"],
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            llama_ms=0.0,
            gpu_calls=0,
            cached=True,
        )

    segs = segment_pinyin(raw_py, max_results=4)
    if not segs:
        return PredictResponse(
            pinyin=raw_py,
            segmentations=[],
            candidates=[],
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            llama_ms=0.0,
        )

    # Stage A (<0.5ms): Query open-source dictionary (rime-ice + moegirl + hot_slang)
    dict_hits = wd.lookup(raw_py, segs, limit=16)
    dict_weight_map: Dict[str, Tuple[int, str]] = {e.word: (e.weight, e.src) for e in dict_hits}

    total_llama_ms = 0.0
    gpu_calls = 0

    # Stage B: Qwen3-0.6B-Base No-Grammar Top-1024 Context Beam Search
    qwen_complete: Dict[str, Tuple[float, str]] = {}

    def _record_qwen(text: str, score: float, src: str) -> None:
        prev = qwen_complete.get(text)
        if prev is None or score > prev[0]:
            qwen_complete[text] = (score, src)

    root_tokens, ms0, hit0 = await _fetch_next_cjk_tokens(prompt)
    total_llama_ms += ms0
    if not hit0:
        gpu_calls += 1

    beams: List[Tuple[float, str, int, int]] = []
    for seg_idx, seg in enumerate(segs):
        seg_penalty = -0.35 * seg_idx
        matches = _match_tokens_at_pos(root_tokens, seg, 0, lex, max_matches=16)
        for tok, lp, new_pos in matches:
            sc = lp + seg_penalty
            if new_pos == len(seg):
                _record_qwen(tok, sc, "qwen3")
            else:
                beams.append((sc, tok, seg_idx, new_pos))

    max_depth = max(len(s) for s in segs)
    has_strong_dict = bool(dict_hits) and dict_hits[0].weight >= 1500
    # Only expand multi-step GPU beams when:
    #  - we haven't already found a strong 1-step Qwen3 match, OR
    #  - the input is a multi-word sentence not covered by the dictionary (e.g. wmtqgs, jintiantianqizhenhao)
    for _depth in range(1, max_depth):
        if not beams:
            break
        beams.sort(key=lambda x: x[0], reverse=True)

        # If we already have strong exact dictionary matches AND a strong 1-step Qwen3 match, skip extra GPU calls!
        if qwen_complete and has_strong_dict:
            best_q = max(v[0] for v in qwen_complete.values())
            if best_q > -6.0 or beams[0][0] <= best_q - 1.5:
                break

        # If dictionary already covers this exact word cleanly and top partial beam is weak, stop expanding!
        if has_strong_dict and beams[0][0] < -6.5:
            break

        selected_beams: List[Tuple[float, str, int, int]] = []
        unique_prefixes: List[str] = []
        seen_pref = set()
        uncached_budget = 2 if (not qwen_complete and not has_strong_dict) else 1
        uncached_used = 0

        for b in beams:
            sc, text, sidx, pos = b
            p_key = prompt + text
            is_cached = p_key in _next_tok_cache
            if not is_cached and p_key not in seen_pref:
                if uncached_used >= uncached_budget:
                    continue
                uncached_used += 1
            selected_beams.append(b)
            if p_key not in seen_pref:
                seen_pref.add(p_key)
                unique_prefixes.append(p_key)
            if len(selected_beams) >= 3:
                break

        if not selected_beams:
            break

        fetch_results = await asyncio.gather(*[_fetch_next_cjk_tokens(p) for p in unique_prefixes])
        tok_map: Dict[str, List[Tuple[str, float]]] = {}
        step_max_ms = 0.0
        for p, (toks, ms, hit) in zip(unique_prefixes, fetch_results):
            tok_map[p] = toks
            if not hit:
                gpu_calls += 1
                step_max_ms = max(step_max_ms, ms)
        total_llama_ms += step_max_ms

        next_beams: List[Tuple[float, str, int, int]] = []
        for sc, text, seg_idx, pos in selected_beams:
            seg = segs[seg_idx]
            toks = tok_map.get(prompt + text, [])
            matches = _match_tokens_at_pos(toks, seg, pos, lex, max_matches=8)
            for tok, lp, new_pos in matches:
                new_text = text + tok
                new_sc = sc + lp
                if new_pos == len(seg):
                    _record_qwen(new_text, new_sc, "qwen3-beam")
                else:
                    next_beams.append((new_sc, new_text, seg_idx, new_pos))

        beams = next_beams

    # Rare fallback: ONLY if NEITHER Qwen3 NOR open-source dictionary found anything
    if not qwen_complete and not dict_hits:
        fb_text, fb_ms = await _fallback_single_gbnf(prompt, segs, lex)
        total_llama_ms += fb_ms
        gpu_calls += 1
        if fb_text:
            _record_qwen(fb_text, -12.0, "qwen3-fallback")

    # Stage C: Fuse Qwen3 context scores + rime-ice/moegirl lexicon weights!
    fused: Dict[str, Tuple[float, str]] = {}

    def _put(word: str, score: float, src: str) -> None:
        prev = fused.get(word)
        if prev is None or score > prev[0]:
            fused[word] = (score, src)

    # 1. Score Qwen3 candidates (boost real dict words & multi-word sentences; penalize short non-word stitches)
    for word, (q_lp, q_src) in qwen_complete.items():
        if word in dict_weight_map:
            dw, _ = dict_weight_map[word]
        else:
            dw = wd.word_weight(word)

        if dw > 0:
            # Verified real word + strong Qwen3 context match!
            score = q_lp + 0.30 * math.log10(max(dw, 10)) + 2.8
            _put(word, score, f"{q_src}+dict")
        elif len(word) >= 4:
            # Natural multi-word sentence generated by Qwen3 (e.g., "我明天去公司", "今天天气真好")
            score = q_lp + 2.4
            _put(word, score, q_src)
        else:
            # Short non-dictionary stitch (e.g., "方按", "红高", "树如法") -> demote below real words
            score = q_lp - 6.5
            _put(word, score, f"{q_src}-raw")

    # 2. Score open-source dictionary candidates (rime-ice + moegirl + hot_slang)
    for entry in dict_hits:
        # Dictionary score sits cleanly in [-7.5, -2.0]:
        # - Strong Qwen3 context matches (+0.5 to +4.0) win #1 automatically
        # - Real dictionary words (-5.5 to -2.0) easily beat weak Qwen3 non-word stitches (-13 to -18)
        dict_score = -8.5 + 1.15 * math.log10(max(entry.weight, 10))
        _put(entry.word, dict_score, entry.src)

    ranked = sorted(fused.items(), key=lambda kv: kv[1][0], reverse=True)[:top_k]
    candidates = [
        Candidate(text=text, score=round(score, 3), source=src)
        for text, (score, src) in ranked
    ]

    seg_labels = [format_segmentation(s) for s in segs]
    _predict_cache[cache_key] = {
        "segmentations": seg_labels,
        "candidates": candidates,
    }
    if len(_predict_cache) > PREDICT_CACHE_MAX:
        _predict_cache.popitem(last=False)

    return PredictResponse(
        pinyin=raw_py,
        segmentations=seg_labels,
        candidates=candidates,
        latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        llama_ms=round(total_llama_ms, 2),
        gpu_calls=gpu_calls,
        cached=False,
    )
