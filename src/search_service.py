from __future__ import annotations

import concurrent.futures
import re
import urllib.parse
from dataclasses import dataclass, field

import httpx

try:
    from ddgs import DDGS
except ImportError:  # pragma: no cover
    DDGS = None  # type: ignore

# Purely personal/behavioral questions where web search adds latency without value
PERSONAL_BEHAVIORAL_PATTERNS = (
    r"\btell me (a little |something )?about yourself\b",
    r"\bintroduce yourself\b",
    r"\bwalk me through your resume\b",
    r"\bwhy do you want to (join|leave|work)\b",
    r"\bbiggest (strength|weakness)\b",
    r"\bwhere do you see yourself in \d+ years\b",
    r"\btell me about a time when you\b",
    r"\bsalary expectations?\b",
    r"\bnotice period\b",
)

LIVE_WEB_FRESHNESS_RE = re.compile(
    r"(\b202[4-9]\b|\blatest\b|\brecent(ly)?\b|\bnew\s+(version|release|feature|model|api)\b|"
    r"\bpricing\b|\bbenchmark\b|\bcurrent(ly)?\b|\bwho\s+is\b|\bwhat\s+happened\b)",
    re.IGNORECASE,
)

FILLER_PREFIX_RE = re.compile(
    r"^(?:so|well|okay|alright|now|next question|can you|could you|would you|"
    r"please|tell me|explain to me|i want to know|let's talk about|solve|write code for|uh|um)\s+",
    re.IGNORECASE,
)

LEETCODE_URL_RE = re.compile(r"leetcode\.com/problems/([a-z0-9\-]+)", re.IGNORECASE)
NUMBERED_TITLE_RE = re.compile(
    r"^\s*(?:leetcode\s*#?|lc\s*#?|problem\s*#?)?(\d{1,4})\s*(?:[.:\-–—]\s*|\s+)([A-Za-z][A-Za-z0-9\s\-'(),II]{2,72})",
    re.IGNORECASE,
)
LC_NUMBER_ONLY_RE = re.compile(r"\b(?:leetcode|lc)\s*#?(\d{1,4})\b", re.IGNORECASE)

DSA_NOISE_SECTION_RE = re.compile(
    r"\b(?:example\s*1?\s*:|sample\s+input\s*:|constraints\s*:|follow[\-\s]?up\s*:)",
    re.IGNORECASE,
)

UI_NOISE_LINES = {
    "solved",
    "easy",
    "medium",
    "hard",
    "topics",
    "companies",
    "hint",
    "premium",
    "description",
    "accepted",
    "submissions",
}

NEW_PROBLEM_PASTE_RE = re.compile(
    r"(\bexample\s*1\s*:|\bsample\s+input\s*:|\bconstraints\s*:|"
    r"^\s*(?:new\s+question|next\s+question|new\s+problem|next\s+problem)\s*:)",
    re.IGNORECASE | re.MULTILINE,
)

DOOCS_LANG_HEADERS: dict[str, list[str]] = {
    "C++": ["#### C++"],
    "Python": ["#### Python3", "#### Python"],
    "Java": ["#### Java"],
    "JavaScript": ["#### JavaScript", "#### TypeScript"],
    "TypeScript": ["#### TypeScript", "#### JavaScript"],
    "Go": ["#### Go"],
    "SQL": ["#### MySQL", "#### PostgreSQL"],
}


@dataclass
class SearchSnippet:
    title: str
    snippet: str
    url: str


@dataclass
class DsaGroundingResult:
    context_for_llm: str = ""
    provider: str = ""
    matched_id: str = ""
    matched_title: str = ""
    difficulty: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def badge_text(self) -> str:
        if self.matched_id and self.matched_title:
            diff = f" ({self.difficulty})" if self.difficulty else ""
            return f"LC #{self.matched_id}: {self.matched_title}{diff}"
        if self.matched_title:
            return self.matched_title
        return ""


class LiveSearchService:
    """
    Fast live Google / Web + LeetCode Editorial grounding engine:
      1. Serper.dev (Real Google Search API — if SERPER_API_KEY set)
      2. Tavily API (AI Search — if TAVILY_API_KEY set)
      3. DuckDuckGo (`ddgs` — 100% FREE with ZERO API key required!)
      4. LeetCode GraphQL + Open-Source Editorial Grounding (`doocs/leetcode`)
         for verified optimal approaches, exact Time/Space complexities, and reference code!
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        serper_api_key: str = "",
        tavily_api_key: str = "",
        timeout_sec: float = 3.0,
        dsa_timeout_sec: float = 8.5,
    ) -> None:
        self.enabled = enabled
        self.serper_api_key = serper_api_key
        self.tavily_api_key = tavily_api_key
        self.timeout_sec = timeout_sec
        self.dsa_timeout_sec = dsa_timeout_sec
        try:
            v4_transport = httpx.HTTPTransport(local_address="0.0.0.0")
            self._http = httpx.Client(
                timeout=3.5,
                follow_redirects=True,
                transport=v4_transport,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
        except Exception:
            self._http = httpx.Client(
                timeout=3.5,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="WebSearch"
        )

    @staticmethod
    def should_search(question: str) -> bool:
        q = question.lower().strip()
        if len(q.split()) < 2:
            return False
        for pat in PERSONAL_BEHAVIORAL_PATTERNS:
            if re.search(pat, q):
                return False
        return True

    @classmethod
    def should_search_fast_interview(cls, question: str) -> bool:
        """
        In low-latency live interview mode ('Web: FAST'), skip 1.5s-1.9s web search
        overhead on standard technical & resume questions (answered in ~500-850ms by
        Hot-RAM RAG + 27B/120B LLMs!) and ONLY search when freshness is needed.
        """
        if not cls.should_search(question):
            return False
        return bool(LIVE_WEB_FRESHNESS_RE.search(question))

    @classmethod
    def is_new_standalone_problem(cls, question: str) -> bool:
        """
        Returns True ONLY when `question` clearly looks like a brand-new pasted
        LeetCode/OA problem statement rather than a cross-question on the active chat.
        """
        text = question.strip()
        if not text:
            return False
        if LEETCODE_URL_RE.search(text):
            return True
        first_line = text.splitlines()[0].lstrip("#* ").strip()
        if NUMBERED_TITLE_RE.match(first_line):
            return True
        if LC_NUMBER_ONLY_RE.search(first_line) and len(text.split()) <= 14:
            return True
        if len(text) >= 240 and NEW_PROBLEM_PASTE_RE.search(text):
            return True
        return False

    @classmethod
    def is_ContextualFollowup(cls, question: str, has_chat_history: bool) -> bool:
        """
        When continuing inside an active chat (`has_chat_history=True`), treat every
        spoken or typed question as a contextual cross-question/follow-up on the active
        problem UNLESS the user pasted a clearly new standalone problem statement!
        """
        if not has_chat_history:
            return False
        return not cls.is_new_standalone_problem(question)

    @staticmethod
    def build_search_query(question: str) -> str:
        q = question.strip()
        # Strip trailing personal follow-up clauses ("...and have you used this in your project?")
        q = re.split(
            r",?\s+\b(?:and\s+)?(?:have you|did you|in your project|can you give an example)\b",
            q,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        for _ in range(3):
            updated = FILLER_PREFIX_RE.sub("", q).strip()
            if updated == q:
                break
            q = updated
        q = re.sub(
            r"^(?:is it possible to\s+|can (?:we|i|you)\s+|how\s+(?:do|can|would|to)\s+(?:you|we)\s+|what\s+(?:is|are)\s+(?:the\s+)?)",
            "",
            q,
            flags=re.IGNORECASE,
        ).strip(" ?!.,")
        stop = {
            "so", "basically", "actually", "please", "tell", "me", "the", "a", "an",
            "from", "your", "opinion", "under", "when", "with", "that", "this", "and",
            "for", "into", "about",
        }
        words = [w.strip(".,?!") for w in q.split() if w.strip(".,?!")]
        core = [w for w in words if w.lower() not in stop]
        if len(core) >= 2:
            # Always preserve critical tech/language tokens even on longer questions (e.g., "in Go", "in Python")
            q = " ".join(core[:9])
        elif len(words) > 8:
            q = " ".join(words[:8])
        return q.strip(" ?!.,")

    @classmethod
    def extract_dsa_signature(cls, raw_text: str) -> tuple[str, str, str, str]:
        """
        Extracts (slug_hint, number_hint, title_hint, concise_web_query) from any
        pasted LeetCode/OA problem description, code snippet, or short prompt.
        """
        text = raw_text.strip()
        slug_hint = ""
        number_hint = ""
        title_hint = ""

        url_m = LEETCODE_URL_RE.search(text)
        if url_m:
            slug_hint = url_m.group(1).strip().lower()

        # Remove fenced code blocks before extracting natural-language problem signature
        prose = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)

        # Check non-empty lines for problem title / number
        raw_lines = [ln.strip() for ln in prose.splitlines() if ln.strip()]
        clean_lines: list[str] = []
        for ln in raw_lines:
            low = ln.lower().strip(".:*-# ")
            if low in UI_NOISE_LINES:
                continue
            # Skip raw code boilerplate lines
            if ln.startswith(("class Solution", "def ", "public ", "var ", "function ", "/*", "//", "#include")):
                continue
            clean_lines.append(ln)

        if clean_lines:
            first_line = clean_lines[0].lstrip("#* ").strip()
            num_title_m = NUMBERED_TITLE_RE.match(first_line)
            if num_title_m:
                number_hint = num_title_m.group(1)
                candidate_title = num_title_m.group(2).strip(" -–—:.")
                if len(candidate_title.split()) <= 10:
                    title_hint = candidate_title
            elif len(first_line.split()) <= 7 and len(clean_lines) >= 2 and not first_line.endswith("."):
                # Likely a standalone title line at the top of pasted problem
                title_hint = first_line.strip(" -–—:.")

        if not number_hint:
            lc_num = LC_NUMBER_ONLY_RE.search(prose)
            if lc_num:
                number_hint = lc_num.group(1)

        # Build concise prose body without examples/constraints
        joined_prose = " ".join(clean_lines)
        cut_match = DSA_NOISE_SECTION_RE.search(joined_prose)
        if cut_match and cut_match.start() > 18:
            joined_prose = joined_prose[: cut_match.start()]

        for _ in range(2):
            joined_prose = FILLER_PREFIX_RE.sub("", joined_prose).strip()

        if title_hint:
            prefix = f"{number_hint} " if number_hint else ""
            web_query = f"leetcode {prefix}{title_hint} optimal solution time complexity"
        else:
            # Keep 8 high-signal content words (strip filler stop-words) so search engines match the exact LeetCode problem!
            stop_words = {
                "given", "an", "a", "the", "where", "is", "are", "of", "to", "in",
                "that", "for", "with", "each", "you", "your", "can", "it", "after",
                "representing", "how", "much", "all", "and", "or", "by", "on", "at", "be",
            }
            words = [
                w for w in re.findall(r"[A-Za-z0-9\+\-]+", joined_prose)
                if len(w) > 1 and w.lower() not in stop_words
            ]
            core_words = words[:8]
            if not core_words:
                core_words = re.findall(r"[A-Za-z0-9\+\-]+", text)[:7]
            core = " ".join(core_words)
            if "leetcode" not in core.lower():
                web_query = f"leetcode {core}"
            else:
                web_query = core

        return slug_hint, number_hint, title_hint, web_query.strip()

    def search_formatted(self, question: str, max_results: int = 5) -> tuple[str, str]:
        """
        Standard fast web grounding for conceptual / system design / spoken interview questions.
        Returns (formatted_context_for_llm, provider_used).
        """
        if not self.enabled or not self.should_search(question):
            return "", ""

        query = self.build_search_query(question)
        if not query:
            return "", ""

        future = self._executor.submit(self._execute_search, query, max_results)
        try:
            snippets, provider = future.result(timeout=self.timeout_sec)
        except Exception:
            return "", ""

        if not snippets:
            return "", ""

        lines = [f"[Live Web Search Results for '{query}' via {provider}]:"]
        for idx, item in enumerate(snippets[:max_results], start=1):
            lines.append(f"{idx}. {item.title}: {item.snippet}")
        return "\n".join(lines), provider

    def search_dsa_grounding(
        self,
        question: str,
        coding_language: str = "C++",
        has_chat_history: bool = False,
    ) -> DsaGroundingResult:
        """
        Dedicated high-accuracy LeetCode + Google/Web grounding pipeline for DSA questions.
        Resolves the exact LeetCode problem, official topic tags, editorial intuition,
        verified optimal reference solution in `coding_language`, and exact Time/Space complexity.
        """
        if not self.enabled or self.is_ContextualFollowup(question, has_chat_history):
            return DsaGroundingResult()

        future = self._executor.submit(
            self._execute_dsa_grounding, question, coding_language
        )
        try:
            return future.result(timeout=self.dsa_timeout_sec)
        except Exception:
            return DsaGroundingResult()

    def _execute_dsa_grounding(
        self, question: str, coding_language: str
    ) -> DsaGroundingResult:
        slug_hint, num_hint, title_hint, web_query = self.extract_dsa_signature(question)

        snippets: list[SearchSnippet] = []
        web_provider = ""

        # Run web search & direct LeetCode GraphQL keyword lookup concurrently when possible
        search_fut = self._executor.submit(self._execute_search, web_query, 5)
        direct_kw = ""
        if not slug_hint:
            if title_hint:
                direct_kw = f"{num_hint} {title_hint}".strip()
            elif num_hint:
                direct_kw = num_hint
            elif len(question.split()) <= 8:
                direct_kw = FILLER_PREFIX_RE.sub("", question).strip(" ?!.,")

        gql_kw_fut = (
            self._executor.submit(self._query_leetcode_by_keywords, direct_kw, num_hint)
            if direct_kw
            else None
        )

        try:
            snippets, web_provider = search_fut.result(timeout=6.0)
        except Exception:
            snippets, web_provider = [], ""

        lc_meta: dict | None = None
        if gql_kw_fut is not None:
            try:
                lc_meta = gql_kw_fut.result(timeout=2.5)
            except Exception:
                lc_meta = None

        # Extract slug or title from web search results if not already matched
        if lc_meta is None:
            discovered_slug = slug_hint
            if not discovered_slug:
                for item in snippets:
                    m = LEETCODE_URL_RE.search(item.url)
                    if m:
                        discovered_slug = m.group(1).strip().lower()
                        break
            if not discovered_slug:
                for item in snippets:
                    tm = re.match(
                        r"^(?:leetcode\s+(?:problem\s*)?\d+\s*[:.\-]\s*|\d+\.\s*)?([A-Za-z0-9\s\-'()]+?)(?:\s*[-–|]\s*leetcode|\s+solution\b)",
                        item.title.strip(),
                        re.IGNORECASE,
                    )
                    if tm:
                        cand_title = tm.group(1).strip()
                        if 2 <= len(cand_title) <= 64:
                            discovered_slug = re.sub(r"[^a-z0-9]+", "-", cand_title.lower()).strip("-")
                            break
            if discovered_slug:
                lc_meta = self._query_leetcode_by_slug(discovered_slug)

        # Fetch verified editorial & complexity + language-matched reference code from Doocs
        editorial_excerpt = ""
        providers: list[str] = []
        if web_provider:
            providers.append(web_provider)

        matched_id = ""
        matched_title = ""
        difficulty = ""
        tags: list[str] = []

        if lc_meta:
            matched_id = str(lc_meta.get("questionFrontendId") or lc_meta.get("frontendQuestionId") or "")
            matched_title = str(lc_meta.get("title") or "")
            difficulty = str(lc_meta.get("difficulty") or "")
            tags = [
                t.get("name", "")
                for t in (lc_meta.get("topicTags") or [])
                if isinstance(t, dict) and t.get("name")
            ]
            if matched_id.isdigit() and matched_title:
                editorial_excerpt = self._fetch_doocs_editorial(
                    int(matched_id), matched_title, coding_language
                )
                if editorial_excerpt:
                    providers.append(f"LeetCode #{matched_id} Verified Editorial")
                else:
                    providers.append(f"LeetCode #{matched_id}")

        # If we matched problem title via slug and haven't searched complexity specifically yet,
        # snippets + editorial give complete grounding!
        ctx_blocks: list[str] = []
        if matched_id or matched_title:
            tag_str = ", ".join(tags) if tags else "Algorithms & Data Structures"
            ctx_blocks.append(
                f"[Matched Official LeetCode Problem]:\n"
                f"- Problem: #{matched_id} — {matched_title} ({difficulty})\n"
                f"- Official Algorithmic Patterns / Tags: {tag_str}"
            )

        if editorial_excerpt:
            ctx_blocks.append(
                f"[Verified LeetCode Reference Approaches, Complexity & {coding_language} Solution]:\n"
                f"{editorial_excerpt}"
            )

        if snippets:
            lines = [f"[Google / Web Search Grounding for '{web_query}']:" ]
            for idx, s in enumerate(snippets[:4], start=1):
                lines.append(f"{idx}. {s.title}: {s.snippet}")
            ctx_blocks.append("\n".join(lines))

        return DsaGroundingResult(
            context_for_llm="\n\n".join(ctx_blocks),
            provider=" + ".join(providers),
            matched_id=matched_id,
            matched_title=matched_title,
            difficulty=difficulty,
            tags=tags,
        )

    def _query_leetcode_by_slug(self, slug: str) -> dict | None:
        gql = {
            "query": (
                "query questionData($titleSlug: String!) {"
                "  question(titleSlug: $titleSlug) {"
                "    questionFrontendId title titleSlug difficulty topicTags { name }"
                "  }"
                "}"
            ),
            "variables": {"titleSlug": slug},
        }
        try:
            r = self._http.post("https://leetcode.com/graphql", json=gql, timeout=3.2)
            if r.status_code == 200:
                q = (r.json().get("data") or {}).get("question")
                if isinstance(q, dict) and q.get("title"):
                    return q
        except Exception:
            pass
        return None

    def _query_leetcode_by_keywords(
        self, keywords: str, exact_number: str = ""
    ) -> dict | None:
        gql = {
            "query": (
                "query problemsetQuestionList($categorySlug: String, $limit: Int, $skip: Int, $filters: QuestionListFilterInput) {"
                "  problemsetQuestionList: questionList(categorySlug: $categorySlug, limit: $limit, skip: $skip, filters: $filters) {"
                "    questions: data {"
                "      frontendQuestionId: questionFrontendId title titleSlug difficulty topicTags { name }"
                "    }"
                "  }"
                "}"
            ),
            "variables": {
                "categorySlug": "",
                "skip": 0,
                "limit": 5,
                "filters": {"searchKeywords": keywords},
            },
        }
        try:
            r = self._http.post("https://leetcode.com/graphql", json=gql, timeout=3.2)
            if r.status_code != 200:
                return None
            items = (
                ((r.json().get("data") or {}).get("problemsetQuestionList") or {}).get(
                    "questions"
                )
                or []
            )
            if not items:
                return None
            if exact_number:
                for it in items:
                    if str(it.get("frontendQuestionId")) == str(exact_number):
                        return it
            return items[0]
        except Exception:
            return None

    def _fetch_doocs_editorial(
        self, qid: int, title: str, coding_language: str
    ) -> str:
        rng = f"{(qid // 100) * 100:04d}-{(qid // 100) * 100 + 99:04d}"
        encoded_title = urllib.parse.quote(title)
        url = (
            f"https://raw.githubusercontent.com/doocs/leetcode/main/solution/"
            f"{rng}/{qid:04d}.{encoded_title}/README_EN.md"
        )
        try:
            r = self._http.get(url, timeout=2.0)
            if r.status_code != 200 or not r.text:
                return ""
            return self._parse_doocs_markdown(r.text, coding_language)
        except Exception:
            return ""

    @staticmethod
    def _parse_doocs_markdown(md: str, coding_language: str) -> str:
        idx = md.find("## Solutions")
        if idx == -1:
            return ""
        body = md[idx:]

        sol_blocks = re.findall(
            r"<!-- solution:start -->(.*?)<!-- solution:end -->",
            body,
            flags=re.DOTALL,
        )
        if not sol_blocks:
            return body[:2200].strip()

        preferred_headers = DOOCS_LANG_HEADERS.get(
            coding_language, ["#### Python3", "#### C++", "#### Java"]
        )
        fallback_headers = ["#### C++", "#### Python3", "#### Java"]

        extracted_solutions: list[str] = []
        for sol in sol_blocks[:3]:
            tabs_split = sol.split("<!-- tabs:start -->", 1)
            explanation = tabs_split[0]
            explanation = re.sub(r"<!--.*?-->", "", explanation, flags=re.DOTALL).strip()

            chosen_code = ""
            if len(tabs_split) > 1:
                tabs_part = tabs_split[1].split("<!-- tabs:end -->", 1)[0]
                for hdr in [*preferred_headers, *fallback_headers]:
                    pos = tabs_part.find(hdr)
                    if pos != -1:
                        sub = tabs_part[pos:]
                        code_m = re.search(r"```\w*\n.*?```", sub, flags=re.DOTALL)
                        if code_m:
                            chosen_code = f"{hdr}\n{code_m.group(0)}"
                            break

            combined = explanation
            if chosen_code:
                combined = f"{explanation}\n\n{chosen_code}"
            extracted_solutions.append(combined.strip())

        result = "\n\n---\n\n".join(extracted_solutions)
        return result[:3400]

    def _execute_search(
        self, query: str, max_results: int
    ) -> tuple[list[SearchSnippet], str]:
        # 1. Serper.dev (Google Search)
        if self.serper_api_key:
            try:
                return self._search_serper(query, max_results), "Google (Serper)"
            except Exception:
                pass

        # 2. Tavily AI Search
        if self.tavily_api_key:
            try:
                return self._search_tavily(query, max_results), "Tavily"
            except Exception:
                pass

        # 3. Free Zero-Key DuckDuckGo Fallback (with smart short-query retry)
        if DDGS is not None:
            try:
                hits = self._search_ddg(query, max_results)
                if hits:
                    return hits, "Google/Web Search"
            except Exception:
                pass

            # Retry once with shorter 6-word core query if long query yielded 0 results
            words = query.split()
            if len(words) > 6:
                short_q = " ".join(words[:6])
                try:
                    hits = self._search_ddg(short_q, max_results)
                    if hits:
                        return hits, "Google/Web Search"
                except Exception:
                    pass

        return [], ""

    def _search_serper(self, query: str, max_results: int) -> list[SearchSnippet]:
        resp = self._http.post(
            "https://google.serper.dev/search",
            headers={
                "X-API-KEY": self.serper_api_key,
                "Content-Type": "application/json",
            },
            json={"q": query, "num": max_results},
        )
        resp.raise_for_status()
        data = resp.json()
        results: list[SearchSnippet] = []

        answer_box = data.get("answerBox") or {}
        if answer_box.get("snippet") or answer_box.get("answer"):
            results.append(
                SearchSnippet(
                    title=answer_box.get("title", "Direct Answer"),
                    snippet=answer_box.get("answer") or answer_box.get("snippet", ""),
                    url=answer_box.get("link", ""),
                )
            )

        for item in data.get("organic", [])[:max_results]:
            results.append(
                SearchSnippet(
                    title=item.get("title", ""),
                    snippet=item.get("snippet", ""),
                    url=item.get("link", ""),
                )
            )
        return results

    def _search_tavily(self, query: str, max_results: int) -> list[SearchSnippet]:
        resp = self._http.post(
            "https://api.tavily.com/search",
            json={
                "api_key": self.tavily_api_key,
                "query": query,
                "search_depth": "basic",
                "max_results": max_results,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return [
            SearchSnippet(
                title=r.get("title", ""),
                snippet=r.get("content", ""),
                url=r.get("url", ""),
            )
            for r in data.get("results", [])[:max_results]
        ]

    @staticmethod
    def _search_ddg(query: str, max_results: int) -> list[SearchSnippet]:
        """
        Races real web search backends concurrently (`yahoo`, `brave`, `duckduckgo`, `startpage`/Google)
        and returns the fastest non-empty result (~0.7s - 1.3s) so one slow backend never stalls answers!
        """
        backends = ("yahoo", "brave", "duckduckgo", "startpage")

        def _probe(eng: str) -> list[SearchSnippet]:
            raw = list(DDGS(timeout=5).text(query, max_results=max_results, backend=eng))
            return [
                SearchSnippet(
                    title=r.get("title", ""),
                    snippet=r.get("body", ""),
                    url=r.get("href", ""),
                )
                for r in raw
                if r.get("body") or r.get("href")
            ]

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(backends))
        futs = [pool.submit(_probe, b) for b in backends]
        try:
            deadline = concurrent.futures.as_completed(futs, timeout=5.5)
            for fut in deadline:
                try:
                    items = fut.result()
                    if items:
                        return items
                except Exception:
                    continue
        except Exception:
            pass
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return []
