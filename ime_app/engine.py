"""
Lightweight stdlib-only IME Prediction Engine for MinimalIME desktop software.
No FastAPI / Uvicorn / httpx overhead (~25-35 MB RAM total for the app!).

Supports 3 modes:
  - local_qwen3: managed silent llama-server.exe (Qwen3-0.6B-Base Q4_K_M, -lm none, -c 512)
                 + 1,000,000-entry SQLite lexicon (rime-ice + moegirl + hot_slang)
  - custom_api:  user-configured llama.cpp / OpenAI-compatible endpoint + lexicon
  - dict_only:   0 VRAM / 0 model RAM mode, pure <0.5ms lexicon lookup
"""

from __future__ import annotations

import http.client
import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Ensure server modules (pinyin_engine, word_dict) can be imported both in dev and PyInstaller bundle
def get_app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


APP_ROOT = get_app_root()
if not getattr(sys, "frozen", False):
    _srv = str(APP_ROOT / "server")
    if _srv not in sys.path:
        sys.path.insert(0, _srv)

import pinyin_engine as pe
import word_dict as wd
from user_memory import UserMemory

CREATE_NO_WINDOW = 0x08000000
TOP_N_PROBS = 1024


@dataclass
class IMECandidate:
    text: str
    score: float
    source: str
    consumed_len: int = 0  # Letters consumed from raw pinyin (0 = all)


@dataclass
class PredictResult:
    pinyin: str
    seg_display: str
    candidates: List[IMECandidate]
    latency_ms: float
    cached: bool = False


class ConfigManager:
    DEFAULT_CONFIG: Dict[str, Any] = {
        "mode": "local_qwen3",  # local_qwen3 | custom_api | dict_only
        "llama_port": 18081,
        "model_file": "Qwen3-0.6B-Base.Q4_K_M.gguf",
        "custom_api_url": "",
        "custom_api_key": "",
        "custom_api_model": "",
        "top_k": 6,
        "ui_scale": 1.15,
        "show_latency": True,
        "shift_toggle": True,
        "ctrl_space_toggle": True,
        "start_enabled": False,
        "reset_on_sentence_end": True,
    }

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: Dict[str, Any] = dict(self.DEFAULT_CONFIG)
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data.update(raw)
            except Exception:
                pass
        else:
            self.save()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


def _is_pure_cjk(s: str) -> bool:
    if not s or len(s) > 8:
        return False
    for ch in s:
        if not ("\u4e00" <= ch <= "\u9fff"):
            return False
    return True


def _http_post_json(url: str, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None, timeout: float = 4.0) -> Dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Connection": "close"}
    if headers:
        req_headers.update(headers)
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=timeout)
    try:
        conn.request("POST", path, body=body, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status >= 400:
            raise RuntimeError(f"HTTP {resp.status}: {raw[:120]!r}")
        return json.loads(raw.decode("utf-8"))
    finally:
        conn.close()


def _http_get_ok(url: str, timeout: float = 1.0) -> bool:
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    path = parsed.path or "/"
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        resp.read()
        return resp.status == 200
    except Exception:
        return False
    finally:
        conn.close()


class LlamaDaemon:
    """Manages a silent, low-memory local llama-server.exe process."""

    def __init__(self, root: Path, port: int, model_file: str) -> None:
        self.root = root
        self.port = port
        self.model_file = model_file
        self.proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self.ready = False

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start_async(self) -> None:
        threading.Thread(target=self.ensure_started, daemon=True).start()

    def ensure_started(self) -> bool:
        with self._lock:
            if _http_get_ok(f"{self.base_url}/health", timeout=0.4):
                self.ready = True
                return True
            if self.proc is not None and self.proc.poll() is None:
                # Still booting
                pass
            else:
                exe = self.root / "bin" / "llama" / "llama-server.exe"
                model = self.root / "models" / self.model_file
                if not model.exists():
                    # Fallback to any gguf in models/
                    ggufs = list((self.root / "models").glob("*.gguf"))
                    if ggufs:
                        model = ggufs[0]
                if not exe.exists() or not model.exists():
                    self.ready = False
                    return False

                cmd = [
                    str(exe),
                    "-m", str(model),
                    "-ngl", "99",
                    "-lm", "none",
                    "-c", "512",
                    "--parallel", "2",
                    "-ctk", "q8_0",
                    "-ctv", "q8_0",
                    "-b", "128",
                    "-ub", "128",
                    "-t", "4",
                    "--flash-attn", "on",
                    "--host", "127.0.0.1",
                    "--port", str(self.port),
                ]
                self.proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                )

        # Wait up to 8s for model load (~0.8s typical on RTX 4060)
        for _ in range(40):
            if _http_get_ok(f"{self.base_url}/health", timeout=0.3):
                self.ready = True
                return True
            time.sleep(0.2)
        return False

    def stop(self) -> None:
        with self._lock:
            self.ready = False
            if self.proc is not None and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                    self.proc.wait(timeout=2.0)
                except Exception:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
            self.proc = None


class IMEEngine:
    """Thread-safe local Pinyin + Qwen3 prediction engine."""

    def __init__(self, root: Path = APP_ROOT) -> None:
        self.root = root
        self.config = ConfigManager(root / "config.json")
        self.lexicon = pe.get_lexicon()

        db_path = root / "dicts" / "lexicon.sqlite"
        if not db_path.exists():
            wd.build_sqlite_index(root / "dicts", db_path)
        self.word_dict = wd.WordDictionary(db_path)
        self.user_memory = UserMemory(root / "user_memory.sqlite")

        self.daemon = LlamaDaemon(
            root=root,
            port=int(self.config.data.get("llama_port", 18081)),
            model_file=str(self.config.data.get("model_file", "Qwen3-0.6B-Base.Q4_K_M.gguf")),
        )

        self._cache_lock = threading.Lock()
        self._next_tok_cache: OrderedDict[str, List[Tuple[str, float]]] = OrderedDict()
        self._predict_cache: OrderedDict[Tuple[str, str, int, str], PredictResult] = OrderedDict()

        if self.mode == "local_qwen3":
            self.daemon.start_async()

    @property
    def mode(self) -> str:
        return str(self.config.data.get("mode", "local_qwen3"))

    def set_mode(self, new_mode: str) -> None:
        self.config.data["mode"] = new_mode
        self.config.save()
        with self._cache_lock:
            self._predict_cache.clear()
        if new_mode == "local_qwen3":
            self.daemon.start_async()
        else:
            self.daemon.stop()

    def reload_config(self) -> None:
        with self._cache_lock:
            self._predict_cache.clear()
            self._next_tok_cache.clear()
        if self.mode == "local_qwen3":
            self.daemon.start_async()
        else:
            self.daemon.stop()

    def shutdown(self) -> None:
        self.daemon.stop()
        try:
            self.word_dict.close()
        except Exception:
            pass
        try:
            self.user_memory.close()
        except Exception:
            pass

    def record_user_commit(self, raw_py: str, word: str, prev_context: str = "") -> None:
        """Persist user's chosen word so frequently used words automatically rise to #1."""
        self.user_memory.record_commit(raw_py, word, prev_context)
        with self._cache_lock:
            self._predict_cache.clear()

    def _effective_context(self, context: str) -> str:
        """
        Sentence-boundary aware context extraction:
        - Keeps text across commas/colons (，、：；) so intra-sentence semantics guide AI prediction.
        - Truncates at sentence terminators (。？！\\n!?) when `reset_on_sentence_end` is enabled,
          so a new sentence never gets strangely pulled by the previous sentence!
        """
        if not context:
            return ""
        ctx = context[-96:]
        if bool(self.config.data.get("reset_on_sentence_end", True)):
            last_end = -1
            for sep in ("。", "！", "？", "\n", "!", "?"):
                pos = ctx.rfind(sep)
                if pos > last_end:
                    last_end = pos
            if last_end >= 0:
                ctx = ctx[last_end + 1 :].lstrip()
        return ctx

    def _build_prompt(self, context: str) -> Tuple[str, bool]:
        eff = self._effective_context(context)
        if not eff:
            return "日常对话：\n", False
        return eff, True

    def _fetch_next_cjk_tokens(self, prompt: str) -> List[Tuple[str, float]]:
        with self._cache_lock:
            if prompt in self._next_tok_cache:
                self._next_tok_cache.move_to_end(prompt)
                return self._next_tok_cache[prompt]

        if self.mode == "local_qwen3":
            if not self.daemon.ready:
                if not _http_get_ok(f"{self.daemon.base_url}/health", timeout=0.15):
                    return []
                self.daemon.ready = True
            url = f"{self.daemon.base_url}/completion"
            headers = None
            payload: Dict[str, Any] = {
                "prompt": prompt,
                "n_predict": 1,
                "temperature": 0.0,
                "top_k": 1,
                "n_probs": TOP_N_PROBS,
                "cache_prompt": True,
                "seed": 42,
            }
        elif self.mode == "custom_api":
            api_url = str(self.config.data.get("custom_api_url", "")).strip()
            if not api_url:
                return []
            api_key = str(self.config.data.get("custom_api_key", "")).strip()
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
            # Support llama.cpp /completion endpoint directly
            if api_url.rstrip("/").endswith("/completion"):
                url = api_url
                payload = {
                    "prompt": prompt,
                    "n_predict": 1,
                    "temperature": 0.0,
                    "n_probs": 512,
                    "cache_prompt": True,
                }
            else:
                return []
        else:
            return []

        try:
            data = _http_post_json(url, payload, headers=headers, timeout=1.5)
        except Exception:
            return []

        comp = data.get("completion_probabilities") or []
        raw_probs = (comp[0].get("top_logprobs") or comp[0].get("probs") or []) if comp else []
        cjk_tokens: List[Tuple[str, float]] = []
        seen = set()
        for item in raw_probs:
            tok = item.get("token")
            if not isinstance(tok, str) or tok in seen or not _is_pure_cjk(tok):
                continue
            lp = float(item.get("logprob", -20.0))
            seen.add(tok)
            cjk_tokens.append((tok, lp))

        with self._cache_lock:
            self._next_tok_cache[prompt] = cjk_tokens
            if len(self._next_tok_cache) > 160:
                self._next_tok_cache.popitem(last=False)
        return cjk_tokens

    def _custom_openai_predict(self, context: str, raw_py: str) -> List[str]:
        """Optional OpenAI-compatible chat completion fallback when user configures a chat API."""
        api_url = str(self.config.data.get("custom_api_url", "")).strip()
        if not api_url or api_url.rstrip("/").endswith("/completion"):
            return []
        api_key = str(self.config.data.get("custom_api_key", "")).strip()
        model = str(self.config.data.get("custom_api_model", "")).strip() or "gpt-4o-mini"
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
        payload = {
            "model": model,
            "temperature": 0.0,
            "max_tokens": 32,
            "messages": [
                {
                    "role": "system",
                    "content": "你是中文拼音输入法引擎。根据上文语境把拼音精准转为最可能的3个中文词或短句，每行一个，不要解释。",
                },
                {"role": "user", "content": f"上文：{context[-80:]}\n拼音：{raw_py}"},
            ],
        }
        try:
            data = _http_post_json(api_url, payload, headers=headers, timeout=2.5)
            txt = data["choices"][0]["message"]["content"].strip()
            lines = [line.strip(" 0123456789.、-") for line in txt.splitlines() if line.strip()]
            return [x for x in lines if _is_pure_cjk(x)][:3]
        except Exception:
            return []

    def prefetch_async(self, context: str) -> None:
        if self.mode != "local_qwen3" or not self.daemon.ready:
            return
        prompt, has_ctx = self._build_prompt(context)
        if not has_ctx:
            return
        threading.Thread(target=self._fetch_next_cjk_tokens, args=(prompt,), daemon=True).start()

    def _match_tokens_at_pos(
        self,
        cjk_tokens: Sequence[Tuple[str, float]],
        seg: Sequence[Tuple[str, bool]],
        pos: int,
        max_matches: int = 12,
    ) -> List[Tuple[str, float, int]]:
        rem_len = len(seg) - pos
        matches: List[Tuple[str, float, int]] = []
        allowed_at = [self.lexicon.chars_for_token(seg[pos + k][0], seg[pos + k][1]) for k in range(min(rem_len, 8))]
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

    def predict_fast_dict_only(self, raw_py: str, top_k: Optional[int] = None, context: str = "") -> PredictResult:
        """<1.5ms instant native lexicon + personal memory lookup."""
        t0 = time.perf_counter()
        if top_k is None:
            top_k = int(self.config.data.get("top_k", 6))
        cleaned = "".join(ch for ch in raw_py.lower() if ("a" <= ch <= "z") or ch == "'")
        if not cleaned:
            return PredictResult("", "", [], 0.0)
        py_len = len(cleaned.replace("'", ""))
        segs = pe.segment_pinyin(cleaned, max_results=3)
        seg_disp = pe.format_segmentation(segs[0]).replace("*", "") if segs else cleaned

        cands: List[IMECandidate] = []
        seen = set()

        def _add(word: str, sc: float, src: str, clen: int) -> None:
            if not word or word in seen:
                return
            seen.add(word)
            cands.append(IMECandidate(text=word, score=sc, source=src, consumed_len=clen))

        # 0. Personal memory hits come first!
        eff_ctx = self._effective_context(context)
        mem_hits = self.user_memory.lookup(cleaned, eff_ctx, limit=top_k)
        for word, (boost, cnt) in sorted(mem_hits.items(), key=lambda kv: kv[1][0], reverse=True):
            _add(word, 1e9 + boost * 1000.0, f"user({cnt})", py_len)

        if segs:
            for h in self.word_dict.lookup(cleaned, segs, limit=top_k):
                _add(h.word, float(h.weight), h.src, h.consumed_len or py_len)
            if len(cands) < 2 and len(segs[0]) >= 2:
                comp = self.word_dict.compose_sentence(cleaned, segs)
                if comp:
                    _add(comp.word, float(comp.weight), comp.src, comp.consumed_len or py_len)

        if len(cands) < top_k:
            for h in self.word_dict.lookup_prefix_recovery(cleaned, limit=top_k):
                _add(h.word, float(h.weight) * 0.5, h.src, h.consumed_len)
                if len(cands) >= top_k:
                    break

        return PredictResult(
            pinyin=cleaned,
            seg_display=seg_disp,
            candidates=cands[:top_k],
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    def predict(self, context: str, raw_py: str, top_k: Optional[int] = None) -> PredictResult:
        t0 = time.perf_counter()
        if top_k is None:
            top_k = int(self.config.data.get("top_k", 6))
        cleaned = "".join(ch for ch in raw_py.lower() if ("a" <= ch <= "z") or ch == "'")
        if not cleaned:
            return PredictResult("", "", [], 0.0)
        py_len = len(cleaned.replace("'", ""))

        prompt, has_ctx = self._build_prompt(context)
        eff_ctx = prompt if has_ctx else ""
        ckey = (prompt, cleaned, top_k, self.mode)
        with self._cache_lock:
            if ckey in self._predict_cache:
                self._predict_cache.move_to_end(ckey)
                res = self._predict_cache[ckey]
                return PredictResult(
                    pinyin=res.pinyin,
                    seg_display=res.seg_display,
                    candidates=res.candidates,
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                    cached=True,
                )

        mem_hits = self.user_memory.lookup(cleaned, eff_ctx, limit=top_k)

        segs = pe.segment_pinyin(cleaned, max_results=4)
        if not segs:
            rec_hits = self.word_dict.lookup_prefix_recovery(cleaned, limit=top_k)
            cands = [
                IMECandidate(text=w, score=round(boost, 3), source=f"user({cnt})", consumed_len=py_len)
                for w, (boost, cnt) in sorted(mem_hits.items(), key=lambda kv: kv[1][0], reverse=True)
            ]
            seen_w = {c.text for c in cands}
            for h in rec_hits:
                if h.word not in seen_w:
                    cands.append(
                        IMECandidate(text=h.word, score=round(-6.0 + math.log10(max(h.weight, 10)), 3), source=h.src, consumed_len=h.consumed_len)
                    )
            return PredictResult(
                pinyin=cleaned,
                seg_display=cleaned,
                candidates=cands[:top_k],
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )
        seg_disp = pe.format_segmentation(segs[0]).replace("*", "")

        # 1. Instant SQLite dictionary lookup (<0.5ms)
        dict_hits = self.word_dict.lookup(cleaned, segs, limit=16)
        dict_weight_map: Dict[str, Tuple[int, str]] = {e.word: (e.weight, e.src) for e in dict_hits}

        qwen_complete: Dict[str, Tuple[float, str]] = {}

        def _rec(text: str, sc: float, src: str) -> None:
            prev = qwen_complete.get(text)
            if prev is None or sc > prev[0]:
                qwen_complete[text] = (sc, src)

        # At sentence start (no active context), skip AI call when dictionary already has strong common words!
        # This keeps sentence-start predictions natural like commercial IMEs AND drops latency to ~0.5ms!
        should_query_ai = has_ctx or (not dict_hits) or (len(segs[0]) >= 4)

        if should_query_ai and self.mode == "custom_api" and not str(self.config.data.get("custom_api_url", "")).rstrip("/").endswith("/completion"):
            for idx, txt in enumerate(self._custom_openai_predict(eff_ctx, cleaned)):
                if self.lexicon.matches_any_segmentation(txt, segs):
                    _rec(txt, -1.0 - idx * 0.5, "api")
        elif should_query_ai and self.mode in ("local_qwen3", "custom_api"):
            root_tokens = self._fetch_next_cjk_tokens(prompt)
            beams: List[Tuple[float, str, int, int]] = []
            for seg_idx, seg in enumerate(segs):
                pen = -0.35 * seg_idx
                for tok, lp, npos in self._match_tokens_at_pos(root_tokens, seg, 0, max_matches=16):
                    sc = lp + pen
                    if npos == len(seg):
                        _rec(tok, sc, "qwen3")
                    else:
                        beams.append((sc, tok, seg_idx, npos))

            max_depth = min(8, max(len(s) for s in segs))
            has_strong_dict = bool(dict_hits) and dict_hits[0].weight >= 1500
            for _depth in range(1, max_depth):
                if not beams:
                    break
                beams.sort(key=lambda x: x[0], reverse=True)
                if qwen_complete and has_strong_dict:
                    best_q = max(v[0] for v in qwen_complete.values())
                    if best_q > -6.0 or beams[0][0] <= best_q - 1.5:
                        break
                if has_strong_dict and beams[0][0] < -6.5:
                    break

                selected: List[Tuple[float, str, int, int]] = []
                seen_p = set()
                uncached_budget = 2 if (not qwen_complete and not has_strong_dict) else 1
                uncached_used = 0
                for b in beams:
                    pkey = prompt + b[1]
                    with self._cache_lock:
                        is_c = pkey in self._next_tok_cache
                    if not is_c and pkey not in seen_p:
                        if uncached_used >= uncached_budget:
                            continue
                        uncached_used += 1
                    selected.append(b)
                    seen_p.add(pkey)
                    if len(selected) >= 3:
                        break
                if not selected:
                    break

                next_beams: List[Tuple[float, str, int, int]] = []
                tok_cache_local: Dict[str, List[Tuple[str, float]]] = {}
                for sc, text, seg_idx, pos in selected:
                    pkey = prompt + text
                    if pkey not in tok_cache_local:
                        tok_cache_local[pkey] = self._fetch_next_cjk_tokens(pkey)
                    seg = segs[seg_idx]
                    for tok, lp, npos in self._match_tokens_at_pos(tok_cache_local[pkey], seg, pos, max_matches=8):
                        nt = text + tok
                        nsc = sc + lp
                        if npos == len(seg):
                            _rec(nt, nsc, "qwen3-beam")
                        else:
                            next_beams.append((nsc, nt, seg_idx, npos))
                beams = next_beams

        # Fuse Personal Memory + Qwen3 Context + 1M Open-Source Lexicon
        fused: Dict[str, Tuple[float, str, int]] = {}

        def _put(word: str, sc: float, src: str, clen: int) -> None:
            prev = fused.get(word)
            if prev is None or sc > prev[0]:
                fused[word] = (sc, src, clen)

        # 1. Open-source dictionary base scores (natural everyday baseline: [-7.5, -1.5])
        for entry in dict_hits:
            d_sc = -8.5 + 1.25 * math.log10(max(entry.weight, 10))
            _put(entry.word, d_sc, entry.src, entry.consumed_len or py_len)

        # 2. Qwen3 context-aware ranking (only boosts real words strongly when context is active & confident!)
        for word, (q_lp, q_src) in qwen_complete.items():
            dw = dict_weight_map[word][0] if word in dict_weight_map else self.word_dict.word_weight(word)
            if dw > 0:
                if has_ctx:
                    # Confident intra-sentence Qwen3 hit beats generic frequency; weak Qwen3 hit blends gently
                    sc = q_lp + 0.55 * math.log10(max(dw, 10)) + 2.2
                else:
                    sc = 0.25 * q_lp + 1.20 * math.log10(max(dw, 10)) - 7.5
                _put(word, sc, f"{q_src}+dict", py_len)
            elif len(word) >= 4:
                sc = q_lp + (2.6 if has_ctx else 0.5)
                _put(word, sc, q_src, py_len)
            else:
                _put(word, q_lp - 8.0, f"{q_src}-raw", py_len)

        # 3. Personal Memory boost! (Frequently used words rise reliably to #1)
        for word, (mem_boost, cnt) in mem_hits.items():
            if word in fused:
                old_sc, old_src, old_clen = fused[word]
                fused[word] = (max(old_sc, -2.5) + mem_boost, f"user({cnt})+{old_src}", old_clen)
            else:
                _put(word, -2.2 + mem_boost, f"user({cnt})", py_len)

        # 4. Native lexicon recovery for long sentences or typos
        if len(fused) < top_k:
            if len(segs[0]) >= 2:
                comp = self.word_dict.compose_sentence(cleaned, segs)
                if comp and comp.word not in fused:
                    comp_sc = -2.0 if not fused else -5.8
                    _put(comp.word, comp_sc, comp.src, comp.consumed_len or py_len)
            if len(fused) < top_k:
                rec_hits = self.word_dict.lookup_prefix_recovery(cleaned, limit=top_k)
                for idx, entry in enumerate(rec_hits):
                    if entry.word not in fused:
                        rec_sc = -6.5 - idx * 0.25 + 0.4 * math.log10(max(entry.weight, 10))
                        _put(entry.word, rec_sc, entry.src, entry.consumed_len)

        ranked = sorted(fused.items(), key=lambda kv: kv[1][0], reverse=True)[:top_k]
        cands = [IMECandidate(text=w, score=round(sc, 3), source=src, consumed_len=clen) for w, (sc, src, clen) in ranked]

        result = PredictResult(
            pinyin=cleaned,
            seg_display=seg_disp,
            candidates=cands,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )
        with self._cache_lock:
            self._predict_cache[ckey] = result
            if len(self._predict_cache) > 400:
                self._predict_cache.popitem(last=False)
        return result
