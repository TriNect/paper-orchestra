# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import warnings
import os
import json
import re
import threading
import requests
import time
from typing import List, Dict, Union, Optional
from thefuzz import fuzz  # type: ignore
import datetime

from dotenv import load_dotenv  # type: ignore

cur_dir = os.path.dirname(os.path.realpath(__file__))
load_dotenv(os.path.join(cur_dir, "../.env"))
S2_API_KEY = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
# LabSpace change: never print the key; say only whether one is set.
print(f"Semantic Scholar API key: {'set' if S2_API_KEY else 'not set (shared public pool)'}")

S2_BASE = "https://api.semanticscholar.org/graph/v1"
S2_FIELDS = "paperId,externalIds,title,authors,venue,year,abstract,citationCount,journal,publicationDate,url"

# --- LabSpace change: one rate-limited, cached client -----------------------
# Semantic Scholar allows 1 request per second across all endpoints for a
# key, so every call in the process goes through one lock that spaces
# requests PO_S2_MIN_INTERVAL seconds apart (default 1.1) and retries 429s.

_s2_lock = threading.Lock()
_s2_last = [0.0]
_s2_cache: Dict[str, object] = {}
_s2_cache_lock = threading.Lock()
_s2_papers_by_title: Dict[str, Dict] = {}


def _s2_count():
    path = os.environ.get("PO_USAGE_FILE")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"s2_request": 1, "at": time.time()}) + "\n")
    except Exception:
        pass


def s2_get(path: str, params: Dict, timeout: float = 20.0, retries: int = 4) -> Optional[Dict]:
    key = path + "?" + json.dumps(params, sort_keys=True)
    with _s2_cache_lock:
        if key in _s2_cache:
            return _s2_cache[key]
    headers = {"x-api-key": S2_API_KEY} if S2_API_KEY else {}
    interval = float(os.environ.get("PO_S2_MIN_INTERVAL", "1.1"))
    for attempt in range(retries):
        with _s2_lock:
            wait = _s2_last[0] + interval - time.time()
            if wait > 0:
                time.sleep(wait)
            try:
                rsp = requests.get(S2_BASE + path, headers=headers, params=params, timeout=timeout)
            except Exception as e:
                rsp = None
                print(f"      S2 request error: {e}")
            finally:
                _s2_last[0] = time.time()
                _s2_count()
        if rsp is not None and rsp.status_code == 200:
            data = rsp.json()
            with _s2_cache_lock:
                _s2_cache[key] = data
            return data
        if rsp is not None and rsp.status_code not in (429, 500, 502, 503, 504):
            return None
        time.sleep(2 * (2 ** attempt))
    return None


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def remember_papers(papers: List[Dict]):
    """Keeps search results so a later title lookup needs no extra request."""
    for p in papers or []:
        if p and p.get("title"):
            _s2_papers_by_title[_norm_title(p["title"])] = p


def s2_keyword_search(query: str, limit: int = 15) -> List[Dict]:
    data = s2_get("/paper/search", {"query": query[:300], "limit": limit, "fields": S2_FIELDS})
    papers = (data or {}).get("data", []) or []
    remember_papers(papers)
    return papers


_STOP = set("""a an and are as at be by for from has have how in into is it its of on or that the their this to was were what when which while with within across using use used between among over under about does do than then also more most less least each per year years data study studies analysis analyses research paper papers""".split())


def bulk_query(text: str, words: int = 4) -> str:
    """Turns a task description into a Semantic Scholar bulk-search query:
    the first few content words, all required (bulk search is boolean)."""
    seen, terms = set(), []
    for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", text or ""):
        lw = w.lower()
        if lw in _STOP or lw in seen:
            continue
        seen.add(lw)
        terms.append(lw)
        if len(terms) == words:
            break
    return " + ".join(terms)


def s2_candidates(queries: List[str], relevant: int = 15, most_cited: int = 10) -> List[Dict]:
    """LabSpace change: candidates for one literature task. Runs each short
    keyword query (up to 40 results), then keeps the most relevant papers
    plus the most-cited ones in the pool, so related work includes the
    field's foundational studies, not only what relevance ranks first."""
    pool, seen = [], set()
    for q in [q for q in queries if q][:3]:
        for p in s2_keyword_search(q, limit=40):
            key = _norm_title(p.get("title", ""))
            if key and key not in seen:
                seen.add(key)
                pool.append(p)
    top = pool[:relevant]
    picked = {_norm_title(p["title"]) for p in top}
    cited = sorted(pool, key=lambda p: p.get("citationCount") or 0, reverse=True)
    for p in cited:
        if len(top) >= relevant + most_cited:
            break
        if _norm_title(p["title"]) not in picked:
            top.append(p)
            picked.add(_norm_title(p["title"]))
    return top


# --- SEMANTIC SCHOLAR UTILS ---


def s2_title_search(
    title_query: str, year_hint: int = None, cutoff_date: str = None
) -> Optional[Dict]:
    def is_date_valid(p_date, p_year, cutoff_str):
        if not cutoff_str:
            return True
        try:
            c_year, c_month = map(int, cutoff_str.split("-"))
            cutoff_dt = datetime.datetime(c_year, c_month, 1)
            if p_date:
                try:
                    p_dt = datetime.datetime.strptime(p_date, "%Y-%m-%d")
                    return p_dt < cutoff_dt
                except ValueError:
                    pass
            if p_year:
                if p_year < c_year:
                    return True
                if p_year == c_year and c_month > 1:
                    return True
                return False
            return True
        except Exception:
            return True

    try:
        cached = _s2_papers_by_title.get(_norm_title(title_query))
        if cached and is_date_valid(cached.get("publicationDate"), cached.get("year"), cutoff_date):
            return cached
        data = s2_get("/paper/search", {"query": title_query[:300], "limit": 3, "fields": S2_FIELDS})
        if not data:
            return None
        results = data.get("data", [])
        if not results:
            return None
        remember_papers(results)

        best_match = None
        highest_ratio = 0

        for r in results:
            if not r.get("title"):
                continue
            if not is_date_valid(r.get("publicationDate"), r.get("year"), cutoff_date):
                continue

            ratio = fuzz.ratio(title_query.lower(), r["title"].lower())
            if year_hint and r.get("year") == year_hint:
                ratio += 10

            if ratio > highest_ratio:
                highest_ratio = ratio
                best_match = r

        if highest_ratio > 70:
            return best_match
        return None
    except Exception as e:
        print(f"      ⚠️ S2 Error for '{title_query}': {e}")
        return None
