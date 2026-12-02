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
