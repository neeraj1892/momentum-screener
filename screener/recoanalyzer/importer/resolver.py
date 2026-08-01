"""Company-name -> NSE ticker resolution.

Order of authority (first hit wins):
1. exact symbol match (the cell already contains a listed ticker)
2. user-confirmed mapping (MappingStore, source=confirmed)
3. built-in alias database + learned historical resolutions
4. exact normalized-name match against NSE master data (the universe)
5. fuzzy matching (flag-gated) — unique high-confidence match auto-resolves;
   multiple close matches are NEVER guessed: marked for review with the
   candidate list and confidence scores.

Deterministic: candidates sorted, thresholds fixed, same input -> same output.
"""
from __future__ import annotations

from difflib import SequenceMatcher

from .learning import MappingStore, _norm_name

AUTO_THRESHOLD = 0.90      # unique match at/above this resolves automatically
REVIEW_THRESHOLD = 0.72    # matches above this are offered as candidates
AMBIGUITY_GAP = 0.05       # top-2 closer than this => ambiguous, review

# Built-in aliases for names that normalization alone can't bridge.
BUILTIN_ALIASES = {
    "sun pharma": "SUNPHARMA",
    "sun pharmaceutical industries": "SUNPHARMA",
    "reliance industries": "RELIANCE",
    "icici bank": "ICICIBANK",
    "hdfc bank": "HDFCBANK",
    "state bank of india": "SBIN",
    "sbi": "SBIN",
    "tata consultancy services": "TCS",
    "larsen and toubro": "LT",
    "l and t": "LT",
    "maruti suzuki": "MARUTI",
    "maruti suzuki india": "MARUTI",
    "mahindra and mahindra": "M&M",
    "bajaj auto": "BAJAJ-AUTO",
    "avenue supermarts": "DMART",
    "dmart": "DMART",
    "zomato": "ETERNAL",
    "infosys": "INFY",
    "bharti airtel": "BHARTIARTL",
    "airtel": "BHARTIARTL",
    "hindustan unilever": "HINDUNILVR",
    "hul": "HINDUNILVR",
    "asian paints": "ASIANPAINT",
    "kotak mahindra bank": "KOTAKBANK",
    "ultratech cement": "ULTRACEMCO",
    "titan company": "TITAN",
    "titan": "TITAN",
}


def _tokens_match(t: str, bt: str) -> bool:
    if t == bt:
        return True
    if len(t) >= 3 and bt.startswith(t):        # 'fin' -> 'finance'
        return True
    if len(bt) >= 3 and t.startswith(bt):
        return True
    if len(t) >= 4 and len(bt) >= 4 and \
       (bt.startswith(t[:-1]) or t.startswith(bt[:-1])):
        return True                              # 'industry' ~ 'industries'
    return False


def _token_overlap(a_tokens: list[str], b_tokens: list[str]) -> float:
    """Share of input tokens matched in the candidate, prefix- and
    plural-tolerant so 'Industry'/'Industries' and 'Fin'/'Finance' match."""
    if not a_tokens:
        return 0.0
    hits = sum(1 for t in a_tokens
               if any(_tokens_match(t, bt) for bt in b_tokens))
    return hits / len(a_tokens)


class TickerResolver:
    def __init__(self, universe, store: MappingStore | None = None,
                 fuzzy_enabled: bool = True, alias_enabled: bool = True):
        """`universe` = DataFrame[symbol, name, industry] (NSE master data)."""
        self.store = store
        self.fuzzy_enabled = fuzzy_enabled
        self.alias_enabled = alias_enabled
        self.symbols = set(universe["symbol"].str.upper())
        self.by_name = {}
        for row in universe.itertuples(index=False):
            self.by_name.setdefault(_norm_name(row.name), row.symbol)
        self.industry = dict(zip(universe["symbol"], universe["industry"]))
        self._names = sorted(self.by_name)  # deterministic iteration

    def resolve(self, raw: str) -> dict:
        """-> {status: resolved|review|unknown, symbol, confidence,
               method, candidates}"""
        text = str(raw or "").strip()
        if not text:
            return {"status": "unknown", "symbol": None, "confidence": 0,
                    "method": "empty", "candidates": []}

        # 1. already a ticker
        if text.upper() in self.symbols:
            return self._hit(text.upper(), 100, "exact symbol")

        norm = _norm_name(text)

        # 2/3. confirmed + learned + built-in aliases
        if self.store is not None:
            learned = self.store.lookup_alias(text)
            if learned and learned["symbol"] in self.symbols:
                return self._hit(learned["symbol"],
                                 100 if learned["source"] == "confirmed" else 97,
                                 f"{learned['source']} mapping")
        if self.alias_enabled and norm in BUILTIN_ALIASES and \
           BUILTIN_ALIASES[norm] in self.symbols:
            return self._hit(BUILTIN_ALIASES[norm], 98, "alias database")

        # 4. exact normalized name vs NSE master data
        if norm in self.by_name:
            return self._hit(self.by_name[norm], 96, "NSE master data (exact)")

        # 5. fuzzy
        if not self.fuzzy_enabled:
            return {"status": "unknown", "symbol": None, "confidence": 0,
                    "method": "fuzzy disabled", "candidates": []}
        scored = []
        norm_tokens = norm.split()
        for cand_name in self._names:
            ratio = SequenceMatcher(None, norm, cand_name).ratio()
            overlap = _token_overlap(norm_tokens, cand_name.split())
            score = 0.65 * ratio + 0.35 * overlap
            if score >= REVIEW_THRESHOLD:
                scored.append((round(score, 4), self.by_name[cand_name],
                               cand_name))
        scored.sort(key=lambda x: (-x[0], x[1]))
        candidates = [{"symbol": s, "name": n, "confidence": round(sc * 100, 1)}
                      for sc, s, n in scored[:5]]
        if not scored:
            return {"status": "unknown", "symbol": None, "confidence": 0,
                    "method": "no match", "candidates": []}
        top = scored[0]
        unique = len(scored) == 1 or (top[0] - scored[1][0]) >= AMBIGUITY_GAP
        if top[0] >= AUTO_THRESHOLD and unique:
            if self.store is not None:
                self.store.save_alias(text, top[1], confirmed=False)
            return self._hit(top[1], round(top[0] * 100, 1),
                             "fuzzy match (unique, high confidence)",
                             candidates)
        # multiple plausible matches or low confidence: never guess
        return {"status": "review", "symbol": None,
                "confidence": round(top[0] * 100, 1),
                "method": "ambiguous fuzzy match" if not unique
                          else "low-confidence fuzzy match",
                "candidates": candidates}

    def _hit(self, symbol: str, confidence: float, method: str,
             candidates: list | None = None) -> dict:
        return {"status": "resolved", "symbol": symbol,
                "confidence": confidence, "method": method,
                "candidates": candidates or []}
