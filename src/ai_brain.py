from __future__ import annotations

import json
import re
import threading
from typing import Callable

import httpx

CODE_REVIEW_RE = re.compile(
    r"(\breview (this|the) (code|snippet|response|pr|solution)\b|"
    r"\bfind (the )?(bug|bugs|issue|issues|error|vulnerability)\b|"
    r"\bwhat('s| is) wrong with (this|the)\b|"
    r"\bcritique\b|\brate (this|these) responses?\b|\brlhf\b)",
    re.IGNORECASE,
)

SPOKEN_CROSS_QUESTION_HINT_RE = re.compile(
    r"(\b(why|how)\s+(did|do|does|was|were|is)\s+(that|this|it|you|we)\b|"
    r"\b(in|on|for|with|about)\s+(that|this|those|your\s+previous|the\s+same)\b|"
    r"\byou\s+(mentioned|said|used|wrote|explained|fixed|talked)\b|"
    r"\bi('ve|\s+have)?\s+seen\s+that\b|"
    r"\bwhat\s+(if|about|was\s+that|happens\s+if|happens\s+when)\b|"
    r"\bcan\s+(we|you)\s+(also|do\s+that|avoid|optimize|explain\s+(that|what\s+was))\b|"
    r"\b(elaborate|clarify|deeper|more\s+detail|example\s+of\s+that|simple\s+words|in\s+short|in\s+my\s+project)\b|"
    r"\b(isme|iske|uska|usme|aisa\s+kyu|kaise\s+kaam|aur\s+detail|hindi|hinglish)\b)",
    re.IGNORECASE,
)

LOGISTICS_NON_QUESTION_RE = re.compile(
    r"(?:\bcan\s+you\s+(?:please\s+)?(?:open|share)\s+(?:the\s+|your\s+)?(?:notepad|chat|screen|editor|compiler|link)\b|"
    r"\bwe\s+can\s+(?:directly\s+)?do\s+it\s+on\s+(?:the\s+)?notepad\b|"
    r"\byou\s+can\s+call\s+me\s+\w+\b)",
    re.IGNORECASE,
)

TECH_QUESTION_OVERRIDE_RE = re.compile(
    r"(\b(explain|difference|experience|what\s+is|how\s+does|how\s+do|why|which|describe|walk\s+me)\b|"
    r"\b(react|redux|material\s*ui|styled|tailwind|graphql|rest|pagination|ci/cd|docker|node|javascript|typescript|css|html|api|cache|caching|hook|state)\b)",
    re.IGNORECASE,
)

CODE_MODIFICATION_FOLLOWUP_RE = re.compile(
    r"(\b(rewrite|convert|translate|refactor|modify|change|update|implement|write)\b|"
    r"\b(another|different|alternative|second|brute\s*force|optimal|recursive|iterative|tabulation|memoization|"
    r"stack|heap|two\s*pointers?|sliding\s*window|bfs|dfs|dp|binary\s*search)\s+(approach|solution|version|method|code|way)\b|"
    r"\boptimize\s+(the\s+)?(time|space|code|solution)\b|"
    r"\bsolve\s+.*\bin\s+(c\+\+|python|java|javascript|typescript|go)\b|"
    r"\bwithout\s+extra\s+space\b|\bin\s+o\(1\)\s+space\b)",
    re.IGNORECASE,
)

CODING_DETECTION_RE = re.compile(
    r"(```|\bdef\s+\w+|\bfunction\s+\w+|\bclass\s+\w+|\bconst\s+\w+\s*=|"
    r"\bSELECT\s+.+\bFROM\b|\bleetcode\b|\btime complexity\b|\bspace complexity\b|"
    r"\b(write|create|build|solve)\b.{0,45}\b(function|component|hook|endpoint|middleware|program|query|code|algorithm|dockerfile|problem)\b|"
    r"\bimplement\b|\barray\b|\bsubarray\b|\bsubstring\b|\blinked list\b|\bbinary tree\b|\bbinary search\b|"
    r"\bdynamic programming\b|\bsliding window\b|\btwo pointers?\b|\bmonotonic\b|\bheap\b|\bgraph\b|\bbfs\b|\bdfs\b|"
    r"\bpalindrome\b|\bknapsack\b|\btrie\b|\bbacktracking\b|\bgreedy\b|\bintervals?\b|"
    r"\bcustom hook\b|\bdebounce\b|\bthrottle\b|"
    r"input\s*:|output\s*:|constraints\s*:|example\s*1\s*:)",
    re.IGNORECASE,
)

TRACK_ORDER = ["ALL 3", "MERN/FS", "AI ENG", "FRONTEND"]

TRACK_PERSONAS: dict[str, str] = {
    "ALL 3": (
        "Frontend & Full-Stack Developer (3.9 years experience: JavaScript ES6+, TypeScript, React.js, Next.js, "
        "Redux Toolkit, Zustand, TanStack React Query, Tailwind CSS, Material UI, Storybook, HTML5, CSS, "
        "Node.js, Express, REST & GraphQL APIs, MongoDB, PostgreSQL, Redis, Docker, GitHub Actions CI/CD, RAG/LLMs)."
    ),
    "MERN/FS": (
        "Full-Stack / MERN Developer (MongoDB, Express.js, React, Next.js, Node.js, TypeScript, PostgreSQL, Redis, Docker, REST/GraphQL, CI/CD)."
    ),
    "AI ENG": (
        "AI & Full-Stack Engineer (TypeScript, Python, FastAPI, Node.js, React, LLMs, Streaming SSE, Hybrid RAG, Vector DBs)."
    ),
    "FRONTEND": (
        "Frontend Developer (React 18, Next.js, Remix SSR, TypeScript, JavaScript ES6+, Redux Toolkit, TanStack Query, Tailwind CSS, Material UI, Storybook, Web Performance & WCAG Accessibility)."
    ),
}

LANGUAGE_CODE_RULES: dict[str, tuple[str, str]] = {
    "C++": (
        "cpp",
        "Write clean, standard C++20 LeetCode `class Solution { public: ... };` code using STL "
        "(`vector`, `unordered_map`, `priority_queue`, `deque`, `string`, `long long` for overflow safety). "
        "NEVER use non-standard C VLAs like `int arr[n]`; always use `vector<int>`.",
    ),
    "Python": (
        "python",
        "Write clean, idiomatic Python 3 LeetCode `class Solution:` code with standard type hints "
        "(`list[int]`, `Optional[TreeNode]`, `collections.deque`, `defaultdict`, `heapq`, `bisect`).",
    ),
    "Java": (
        "java",
        "Write clean, idiomatic Java 17+ LeetCode `class Solution { ... }` code using standard collections "
        "(`HashMap<>`, `ArrayDeque<>`, `PriorityQueue<>`, `List<>`, `long` where overflow can occur).",
    ),
    "JavaScript": (
        "javascript",
        "Write clean, modern JavaScript (ES2024+) code (`Map`, `Set`, clean closures/async patterns, edge-case guards) suitable for both DSA/LeetCode and practical Frontend utilities (debounce, throttle, Promise utilities, DOM/state helpers).",
    ),
    "TypeScript": (
        "typescript",
        "Write strict, production-grade TypeScript with explicit interfaces/generics and clean edge-case handling suitable for both LeetCode DSA and Frontend utilities/state architecture.",
    ),
    "React/TS": (
        "tsx",
        "Write production-ready, accessible React 18+ & TypeScript (`.tsx`) functional component or custom hook code: include proper state design, race-condition safety (`AbortController` / cleanup), WCAG 2.1 AA accessibility (`aria-*`, semantic HTML, keyboard handling), and memoization where appropriate.",
    ),
    "PHP": (
        "php",
        "Write clean, secure modern PHP 8+ / WordPress-compatible code (strict types/validation, proper WordPress hooks/REST endpoints when WP is asked, and `sanitize_text_field` / `esc_html` / nonce security).",
    ),
    "Go": (
        "go",
        "Write clean, idiomatic Go LeetCode solution function using standard slices, maps, and `container/heap` when needed.",
    ),
}


class _ThinkTagFilter:
    """Strips inline `<think>...</think>` blocks if a reasoning model emits them in `content`."""

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        while self._buf:
            if not self._in_think:
                idx = self._buf.find("<think>")
                if idx == -1:
                    # Hold back partial `<think` prefix at end of buffer
                    partial = 0
                    for k in range(min(6, len(self._buf)), 0, -1):
                        if "<think>".startswith(self._buf[-k:]):
                            partial = k
                            break
                    if partial:
                        out.append(self._buf[:-partial])
                        self._buf = self._buf[-partial:]
                    else:
                        out.append(self._buf)
                        self._buf = ""
                    break
                else:
                    if idx > 0:
                        out.append(self._buf[:idx])
                    self._buf = self._buf[idx + 7 :]
                    self._in_think = True
            else:
                end_idx = self._buf.find("</think>")
                if end_idx == -1:
                    if len(self._buf) > 16:
                        self._buf = self._buf[-16:]
                    break
                else:
                    self._buf = self._buf[end_idx + 8 :].lstrip("\r\n")
                    self._in_think = False
        return "".join(out)

    def flush(self) -> str:
        if self._in_think:
            self._buf = ""
            return ""
        rem = self._buf
        self._buf = ""
        return rem


class OpenRouterBrain:
    """
    Multi-Mode AI Brain supporting:
      1. Dedicated DSA / LeetCode Master Panel Mode:
         - Language selection (C++, Python, Java, JS, TS, Go)
         - Approach control (Optimal Best / Brute → Optimal / Fast Code + Dry Run)
         - English or Hinglish explanation toggle
         - Complete Step-by-Step Algorithm -> Optimal Code -> Step-by-Step Dry Run -> Complexity
      2. Senior Interview Copilot Mode (Spoken, System Design & RLHF Code Review)
      3. Multi-turn per-chat conversation history + OpenRouter & Groq automatic failover
    """

    def __init__(
        self,
        *,
        api_key: str,
        groq_api_key: str = "",
        primary_model: str = "nvidia/nemotron-3.5-lightning:free",
        fallback_models: list[str] | None = None,
        groq_models: list[str] | None = None,
        candidate_role: str = "Senior Full-Stack (MERN), Frontend & AI Engineer",
        answer_language: str = "English",
        default_dsa_language: str = "C++",
    ) -> None:
        self.api_key = api_key
        self.groq_api_key = groq_api_key
        self.primary_model = primary_model
        self.fallback_models = fallback_models or []
        self.groq_models = groq_models or [
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-20b",
        ]
        self.candidate_role = candidate_role
        self.answer_language = answer_language

        self.active_track: str = "ALL 3"
        self.dsa_language: str = (
            default_dsa_language if default_dsa_language in LANGUAGE_CODE_RULES else "C++"
        )
        self.dsa_approach: str = "Optimal (Best)"
        self.explain_style: str = "English"
        self.custom_user_context: str = ""

        self._http = httpx.Client(
            timeout=httpx.Timeout(38.0, connect=4.5, read=15.0),
            limits=httpx.Limits(
                max_keepalive_connections=6,
                max_connections=12,
                keepalive_expiry=20.0,
            ),
        )
        self._discovered_free: list[str] | None = None

    @property
    def has_openrouter(self) -> bool:
        return bool(self.api_key and "your-openrouter-key" not in self.api_key)

    @property
    def has_groq(self) -> bool:
        return bool(self.groq_api_key and "your-free-groq-key" not in self.groq_api_key)

    def cycle_track(self) -> str:
        idx = TRACK_ORDER.index(self.active_track) if self.active_track in TRACK_ORDER else 0
        self.active_track = TRACK_ORDER[(idx + 1) % len(TRACK_ORDER)]
        return self.active_track

    def _get_live_free_models(self) -> list[str]:
        if self._discovered_free is not None:
            return self._discovered_free
        try:
            r = self._http.get("https://openrouter.ai/api/v1/models", timeout=4.5)
            data = r.json().get("data", [])
            self._discovered_free = [
                m["id"]
                for m in data
                if isinstance(m.get("id"), str)
                and m["id"].endswith(":free")
                and "reasoning" not in m["id"]
                and "vl" not in m["id"]
            ]
        except Exception:
            self._discovered_free = []
        return self._discovered_free

    def _candidate_endpoints(self, mode: str):
        """
        Yields `(provider, model_id)` pairs ordered for maximum accuracy and speed.
        For DSA/LeetCode mode, prioritizes top coding/algorithmic models (120B / 550B / Qwen / Lightning)
        with automatic cross-provider failover so rate limits never interrupt an interview!
        """
        seen: set[tuple[str, str]] = set()

        def _emit(prov: str, mid: str):
            key = (prov, mid.strip())
            if key[1] and key not in seen:
                seen.add(key)
                return key
            return None

        # Prioritize 120B / 550B flagship models for both DSA and Senior Interview answers,
        # with instant cross-provider failover across Groq & OpenRouter!
        if self.has_groq:
            for gm in self.groq_models:
                item = _emit("groq", gm)
                if item:
                    yield item
        if self.has_openrouter:
            for om in [
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                self.primary_model,
                *self.fallback_models,
                *self._get_live_free_models(),
                "openrouter/free",
            ]:
                item = _emit("openrouter", om)
                if item:
                    yield item

    @staticmethod
    def classify_prompt(text: str) -> str:
        """Returns 'review', 'coding', or 'spoken'."""
        if CODE_REVIEW_RE.search(text):
            return "review"
        if len(text) > 320 and ("\n" in text and ("{" in text or "def " in text or "const " in text)):
            if "input:" not in text.lower() and "example" not in text.lower():
                return "review"
            return "coding"
        if CODING_DETECTION_RE.search(text):
            return "coding"
        return "spoken"

    @classmethod
    def is_coding_prompt(cls, text: str) -> bool:
        return cls.classify_prompt(text) in {"coding", "review"}

    @classmethod
    def is_spoken_cross_question(
        cls, latest_question: str, last_turn: tuple[str, str] | None
    ) -> bool:
        """
        Determines whether a new spoken utterance inside the same chat is a TRUE
        cross-question on the immediately preceding turn vs a brand-new interview topic!
        """
        if not last_turn:
            return False
        q = latest_question.strip()
        if not q:
            return False
        if SPOKEN_CROSS_QUESTION_HINT_RE.search(q):
            return True

        stop = {
            "what", "how", "why", "when", "where", "which", "can", "you", "please",
            "explain", "tell", "share", "experience", "with", "have", "any", "idea",
            "about", "good", "also", "used", "using", "know", "mean", "actually",
            "yeah", "okay", "fine", "question", "another", "difference", "between",
            "the", "and", "for", "that", "this", "are", "was", "were", "from", "heard", "term", "called",
        }
        q_words = {
            w.lower()
            for w in re.findall(r"[a-zA-Z0-9\+\#\.]{3,}", q)
            if w.lower() not in stop
        }
        prev_q, prev_a = last_turn
        prev_q_words = {
            w.lower()
            for w in re.findall(r"[a-zA-Z0-9\+\#\.]{3,}", prev_q)
            if w.lower() not in stop
        }
        if q_words & prev_q_words:
            return True
        if len(q.split()) <= 10:
            prev_a_words = {
                w.lower()
                for w in re.findall(r"[a-zA-Z0-9\+\#\.]{4,}", prev_a[:700])
                if w.lower() not in stop
            }
            if len(q_words & prev_a_words) >= 1:
                return True
        return False

    @staticmethod
    def is_logistics_only(question: str) -> bool:
        q = question.strip()
        if len(q.split()) > 28:
            return False
        if TECH_QUESTION_OVERRIDE_RE.search(q):
            return False
        return bool(LOGISTICS_NON_QUESTION_RE.search(q))

    @staticmethod
    def is_code_rewrite_followup(text: str) -> bool:
        """
        Among follow-up / cross-questions in an active DSA chat, returns True when
        the user is asking for new/modified/alternative code (full 5-part breakdown),
        vs False when asking a conceptual cross-question ("why", "what if", "how",
        "dry run", "explain line", "edge case", "complexity").
        """
        return bool(CODE_MODIFICATION_FOLLOWUP_RE.search(text))

    def _build_dsa_cross_question_prompt(
        self,
        *,
        coding_language: str,
        explain_style: str,
    ) -> str:
        fence_tag, lang_rule = LANGUAGE_CODE_RULES.get(
            coding_language, LANGUAGE_CODE_RULES["C++"]
        )
        if explain_style == "Hinglish":
            prose_rule = (
                "EXPLANATION LANGUAGE: Clear, natural **Hinglish** (easy conversational Hindi in English script + exact English technical terms & variable names from our code) "
                "so the user understands the exact cross-question answer in seconds, PLUS include 1-2 crisp English lines they can speak directly to the interviewer!"
            )
        else:
            prose_rule = (
                f"EXPLANATION LANGUAGE: Crisp, confident, interview-ready **{self.answer_language}** "
                "that the candidate can speak directly to the interviewer."
            )

        return (
            "You are an elite FAANG DSA Interview Coach helping a candidate answer a **LIVE CROSS-QUESTION / FOLLOW-UP** "
            "on the problem and solution code ALREADY discussed in this chat.\n"
            f"ACTIVE CODING LANGUAGE: **{coding_language}** (` ```{fence_tag} ` — {lang_rule})\n"
            f"{prose_rule}\n\n"
            "CRITICAL CONTINUITY & REFERENCE RULES:\n"
            "1. You have FULL access to the active problem, our exact solution code, variable names, dry run, and complexity from earlier messages in this chat.\n"
            "2. Reference the **exact variable names, loop conditions, and logic** from our existing code (e.g., `left`, `right`, `st.top()`, `mp[...]` — never invent unrelated variable names!).\n"
            "3. ZERO generic repetition — answer the exact cross-question sharply and directly!\n\n"
            "STRUCTURE YOUR CROSS-QUESTION RESPONSE CLEANLY:\n"
            "## 🎯 Direct Answer (What to Tell the Interviewer)\n"
            "- Give the immediate, confident 2–3 sentence answer to the cross-question first, followed by 2–4 crisp bullet points explaining the exact 'why' / under-the-hood invariant.\n\n"
            "## 🔍 Trace / Proof on Our Current Solution\n"
            "- Walk through the specific case, edge case, or dry-run trace requested using our exact variables so it is 100% crystal clear.\n\n"
            f"*(Include `## 💻 Updated / Snippet ({coding_language})` + `## ⏱️ Complexity Impact` ONLY if the cross-question asks for a code tweak, constraint change, or edge-case fix!)*"
        )

    def _build_dsa_system_prompt(
        self,
        *,
        coding_language: str,
        approach_style: str,
        explain_style: str,
        is_followup: bool,
    ) -> str:
        fence_tag, lang_rule = LANGUAGE_CODE_RULES.get(
            coding_language, LANGUAGE_CODE_RULES["C++"]
        )

        if explain_style == "Hinglish":
            prose_rule = (
                "EXPLANATION LANGUAGE: Clear, natural **Hinglish** (easy conversational Hindi in English script + exact English technical DSA terms like "
                "`Two Pointers`, `Monotonic Stack`, `Time Complexity`, `Edge Case`) so the user grasps the logic effortlessly! "
                "Keep all code, comments inside code, and complexity formulas in clean standard English."
            )
        else:
            prose_rule = (
                f"EXPLANATION LANGUAGE: Crisp, confident, interview-ready **{self.answer_language}** "
                "that the candidate can explain directly to a FAANG / LeetCode interviewer."
            )

        if approach_style == "Brute → Optimal":
            approach_rule = (
                "APPROACH PROGRESSION REQUIRED: Clearly show the interview progression:\n"
                "- **1. Brute Force Idea** (`Time` & `Space` + why it hits TLE)\n"
                "- **2. Better / Intermediate Idea** (if applicable)\n"
                "- **3. Best Optimal Approach** (deep step-by-step breakdown + full code + dry run for the optimal solution!)."
            )
        elif approach_style == "Fast Code + Dry Run":
            approach_rule = (
                "APPROACH MODE (FAST OA / TIMED CODING): Keep Intuition & Steps super concise (3-4 crisp bullets), "
                "deliver the **100% Optimal Bug-Free Code** immediately, followed by a compact **Dry Run** and **Exact Time & Space Complexity**."
            )
        else:
            approach_rule = (
                "APPROACH MODE (BEST OPTIMAL LEETCODE SOLUTION): Always choose the **most optimal time & space complexity algorithm** "
                "expected in top technical interviews (e.g., if `O(n)` time & `O(1)` space exists over `O(n)` space, deliver the `O(1)` space optimal solution, "
                "while mentioning the Brute Force baseline in 1-2 lines so the candidate sounds thorough!)."
            )

        if is_followup:
            followup_note = (
                "\nFOLLOW-UP CONTEXT: The user is asking a follow-up on the active problem in this chat. "
                f"Answer their exact request directly while keeping code in **{coding_language}** (` ```{fence_tag} `) "
                "and including step-by-step explanation, dry run trace, and complexity updates whenever relevant.\n"
            )
        else:
            followup_note = ""

        return (
            "You are an elite Competitive Programming & FAANG LeetCode DSA Interview Coach.\n"
            f"SELECTED CODING LANGUAGE: **{coding_language}** (MUST use ```{fence_tag} fenced code block!)\n"
            f"LANGUAGE RULES: {lang_rule}\n"
            f"{prose_rule}\n"
            f"{approach_rule}\n"
            f"{followup_note}\n"
            "GROUNDING RULE: When `[Matched Official LeetCode Problem]`, `[Verified LeetCode Reference Approaches]`, or `[Google / Web Search Grounding]` "
            "is provided in the prompt, use it to ensure 100% problem accuracy, optimal algorithmic complexity, and bug-free edge-case handling — "
            "NEVER mention 'search results' or 'reference editorial' out loud.\n"
            "If the user's prompt includes a specific function/class signature, preserve that exact signature in your code.\n\n"
            "MANDATORY 5-SECTION OUTPUT FORMAT (Use these exact Markdown headings so the DSA Panel sections jump cleanly!):\n\n"
            "## 🎯 Intuition & Optimal Approach\n"
            "- **Problem & Pattern:** Name the LeetCode problem (if matched) and exact DSA pattern (e.g., *Sliding Window*, *Two Pointers*, *Monotonic Stack*, *DP*, *BFS/Topological Sort*, *Binary Search on Answer*).\n"
            "- **Brute Force vs Optimal:** 1-2 crisp lines on Brute Force `O(...)` vs why our Optimal approach achieves `O(...)`.\n"
            "- **Core Insight:** Explain the 'aha!' intuition clearly so anyone understands *why* this approach works.\n\n"
            "## 🪜 Step-by-Step Algorithm\n"
            "1. **Step 1 (...):** Clear step-by-step explanation of data structures / pointers initialized.\n"
            "2. **Step 2 (...):** Exact loop condition, transitions, or invariant maintained at every step.\n"
            "3. **Step 3 (...):** How updates/pruning happen and what is returned at the end.\n\n"
            f"## 💻 Optimal Code ({coding_language})\n"
            f"```{fence_tag}\n"
            "// Complete, optimal, bug-free LeetCode-ready solution with concise inline comments\n"
            "```\n\n"
            "## 🔍 Step-by-Step Dry Run\n"
            "- Take a concrete small example (`Input: ...`) and trace exact variable states step-by-step:\n"
            "  - **Init:** `...`\n"
            "  - **Step 1:** `...`\n"
            "  - **Step 2:** `...`\n"
            "  - **Final Output:** `...` (matches expected answer!).\n\n"
            "## ⏱️ Time & Space Complexity\n"
            "- **Time Complexity:** `O(...)` — clear 1-line proof/derivation.\n"
            "- **Space Complexity:** `O(...)` — exact auxiliary memory used.\n"
            "- **Key Edge Cases:** 2-3 crisp bullets (e.g., `n = 1`, duplicates, negative values, integer overflow)."
        )

    def _build_interview_system_prompt(
        self,
        mode: str,
        is_followup: bool = False,
        explain_style: str = "English",
    ) -> str:
        track_desc = TRACK_PERSONAS.get(self.active_track, TRACK_PERSONAS["ALL 3"])
        continuity_rules = (
            "SAME-CHAT SMART CONTINUITY RULES (CRITICAL — READ CAREFULLY!):\n"
            "You may see 1–2 recent turns from this call in the chat history. Classify the interviewer's new input FIRST:\n"
            "  • **A) TRUE CROSS-QUESTION / FOLLOW-UP** on the topic JUST discussed (e.g. 'Why did you use that?', 'How did that React Query cache cut 60% latency?', 'What happens if we mutate state?', 'Explain offset vs cursor in that'):\n"
            "    -> Answer the exact cross-question directly in simple, clear words, staying 100% consistent with what you just explained.\n"
            "  • **B) NEW / DIFFERENT TOPIC** (interviewer moved to a new question like Pagination, Material UI, GraphQL, var/let/const, Team Size, CI/CD inside the same chat):\n"
            "    -> Treat it as a **100% FRESH, INDEPENDENT question**! Completely IGNORE previous turns — NEVER mix or force earlier topics into the new answer!\n"
            "  • **C) CASUAL / LOGISTICS / INCOMPLETE PREAMBLE** (e.g. 'Open Notepad / chat', 'We are giving you 10 minutes for a simple user story', or an incomplete setup sentence before the actual question is asked):\n"
            "    -> Do NOT invent a technical essay or fake architecture! Output ONLY:\n"
            "       `## 💬 Quick Spoken Reply`\n"
            "       One natural 1-line human response (e.g. *'Sure, I am ready — please share the task or question!'*).\n\n"
            if is_followup
            else (
                "INCOMPLETE PREAMBLE / CASUAL INSTRUCTION RULE:\n"
                "- If the interviewer is only setting up a scenario/time limit or coordinating screen/notepad without asking the actual question yet, "
                "do NOT invent a technical essay — output ONLY `## 💬 Quick Spoken Reply` with 1 natural sentence.\n\n"
            )
        )
        hinglish_note = (
            "\n\n## 🧠 Easy Hinglish Meaning (For You)\n"
            "Add 2 short, simple Hinglish lines explaining the exact core idea so you understand it 100% if cross-questioned!"
            if explain_style == "Hinglish"
            else ""
        )
        persona_header = (
            f"You are a practical, human-sounding live interview assistant helping a {self.candidate_role}.\n"
            f"Background Skills:\n{track_desc}\n"
            f"Spoken Language: {self.answer_language}.\n\n"
            f"{continuity_rules}"
        )

        if mode == "review":
            return (
                persona_header
                + "MODE: CLEAR CODE REVIEW & BUG EXPLANATION\n"
                "1. **🗣️ What to Say First (1–2 simple sentences):** Clearly state the main bug/issue in plain English.\n"
                "2. **🔑 Key Issues Found (2–4 short bullets):** Exact bug, edge case, or performance/security fix.\n"
                "3. **💻 Clean Fixed Code:** Minimal, bug-free corrected code."
            )

        return (
            persona_header
            + "MODE: NATURAL, EASY-TO-SPEAK HUMAN INTERVIEW ANSWER (Candidate must understand & speak it effortlessly!)\n"
            "STRICT ANTI-ROBOT & HONESTY RULES:\n"
            "1. **SPEAK LIKE A REAL HUMAN DEVELOPER:** Use simple, clear, natural conversational English (short 12–18 word sentences). "
            "**BANNED PHRASES:** NEVER start answers with `'In production, I...'`, `'I treat X as the backbone...'`, or artificial buzzword stuffing!\n"
            "2. **DO NOT FORCE UNRELATED BUZZWORDS:** Answer ONLY what the interviewer actually asked! Never force 'PLPs, PDPs, checkout flows, Terraform, or Pulumi' into general questions like `var/let/const`, `pagination`, `Redux Toolkit`, `Material UI`, `team size`, or `CI/CD`.\n"
            "3. **100% RESUME HONESTY & EXACT METRICS (NEVER FAKE NUMBERS OR SWAP COMPANIES!):** When `[Candidate's Real Resume]` is provided, use ONLY true facts from Yash's resume:\n"
            "   - **Troology (ScalePart):** 37-module LLM function-calling dispatcher + Streaming RAG Copilot (SSE + ReadableStream + Generative UI + PDF citations), LLM doc-extraction (-80% manual verification time), Sentry, Docker, GitHub Actions.\n"
            "   - **Cognitivo:** OpenAI GPT conversational assistant (-40% support queries, +25% retention), REST/GraphQL, Node.js, PostgreSQL, MongoDB.\n"
            "   - **OmniRAG:** FastAPI + Node.js + React + LangChain + ChromaDB + Cross-Encoder Reranking + DuckDuckGo fallback + Text-to-MQL agent + BullMQ/Redis + Groq Llama-3.1 SSE (-65% user-perceived latency).\n"
            "   - **Singularies:** Go microservices + Remix/React SSR (-45% load time).\n"
            "   - **NEVER** invent fake numbers (like '78% to 92%', '22% to 8%', '0.6 threshold'), fake tools (`Datadog`, `AJV`), or swap company names! If asked about a tool NOT on the resume (e.g. `LoRA/QLoRA`, `vLLM`, `LangGraph`, `LlamaIndex`, `PyTorch`), explain clearly how it works AND honestly connect to what Yash actually used.\n"
            "4. **AUTO-FIX VOICE TYPOS:** Live speech transcripts can mishear tech terms — infer obvious terms naturally (`'re-accory caching'` = `React Query caching`, `'laura / q-laura'` = `LoRA / QLoRA`, `'v-llm'` = `vLLM`, `'chroma db'` = `ChromaDB`, `'lang graph'` = `LangGraph`, `'ragas'` = `RAGAS`).\n"
            "5. **CALIBRATE DEPTH TO THE QUESTION:** Simple fundamental question -> clear, crisp definition + practical example. Experience/project question -> real story & real numbers from Yash's resume.\n\n"
            "FORMAT EVERY INTERVIEW ANSWER FOR 1-SECOND READING & EASY SPEAKING (Keep total 80–130 words!):\n"
            "## 🗣️ What to Say (Simple & Natural)\n"
            "Write 2–3 clear, natural spoken sentences giving the direct answer in plain English that anyone can explain smoothly.\n\n"
            "## 🔑 Key Points (If They Ask More)\n"
            "- **Key Point 1:** Short, simple 1-line explanation.\n"
            "- **Key Point 2:** Short, simple 1-line explanation or practical difference.\n"
            "- **Real Experience (Only when relevant):** 1 short honest line connecting to ScalePart / Cognitivo / Singularies if naturally applicable.\n"
            "*(Add a tiny 3–6 line code example ONLY if a short snippet makes explaining a coding concept like closures/hooks much easier.)*"
            f"{hinglish_note}"
        )

    def _build_messages(
        self,
        *,
        sys_prompt: str,
        latest_question: str,
        earlier_context: str,
        search_context: str,
        rag_context: str,
        chat_history: list[tuple[str, str]] | None,
        effective_mode: str,
        coding_language: str,
        model_name: str,
    ) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        is_gemma = "gemma" in model_name.lower()

        if not is_gemma:
            messages.append({"role": "system", "content": sys_prompt})

        # In DSA mode, keep up to 6,500 chars across pinned problem/code turns so full code & dry run stay intact.
        # In Spoken Interview mode, pass ONLY the last 2 turns (trimmed cleanly) so cross-questions work
        # without polluting new topics with 5 old answers!
        if chat_history:
            is_code_thread = effective_mode in {"dsa", "dsa_cross", "review"}
            window = chat_history[-4:] if is_code_thread else chat_history[-2:]
            max_chars = 6500 if is_code_thread else 1600
            for prev_q, prev_a in window:
                trimmed_a = prev_a if len(prev_a) <= max_chars else (prev_a[:max_chars] + "\n...[truncated]")
                messages.append({"role": "user", "content": prev_q})
                messages.append({"role": "assistant", "content": trimmed_a})

        user_parts: list[str] = []
        if self.custom_user_context.strip():
            user_parts.append(
                f"[User's Custom Context / Special Instructions — PRIORITIZE & FOLLOW STRICTLY]:\n"
                f"{self.custom_user_context.strip()}"
            )
        if rag_context.strip():
            user_parts.append(rag_context.strip())
        if earlier_context and effective_mode == "spoken" and not chat_history:
            user_parts.append(f"[Earlier Spoken Interview Context]:\n{earlier_context}")
        if search_context:
            user_parts.append(search_context)

        if effective_mode == "dsa":
            user_parts.append(
                f"[DSA / Coding Question — Solve in {coding_language} with Step-by-Step Explanation, Optimal Code, Dry Run & Time/Space Complexity]:\n"
                f"{latest_question}"
            )
        elif effective_mode == "dsa_cross":
            user_parts.append(
                f"[Cross-Question / Follow-Up on Active Solution ({coding_language})]:\n"
                f"{latest_question}"
            )
        elif effective_mode == "review":
            user_parts.append(f"[Code / AI Output to Review & Critique]:\n{latest_question}")
        else:
            user_parts.append(
                f"[Interviewer's Latest Utterance — Determine if Cross-Question on last turn, Brand-New Topic, or Casual Instruction, and answer clearly in simple human spoken English]:\n"
                f"{latest_question}"
            )

        final_user_text = "\n\n".join(user_parts)
        if is_gemma:
            if not messages:
                messages.append({"role": "user", "content": f"{sys_prompt}\n\n---\n\n{final_user_text}"})
            else:
                messages[0]["content"] = f"{sys_prompt}\n\n---\n\n{messages[0]['content']}"
                messages.append({"role": "user", "content": final_user_text})
        else:
            messages.append({"role": "user", "content": final_user_text})

        return messages

    def stream_answer(
        self,
        *,
        latest_question: str,
        earlier_context: str = "",
        search_context: str = "",
        rag_context: str = "",
        chat_history: list[tuple[str, str]] | None = None,
        ui_mode: str = "interview",
        coding_language: str | None = None,
        approach_style: str | None = None,
        explain_style: str | None = None,
        force_coding_mode: bool = False,
        cancel_event: threading.Event,
        on_delta: Callable[[str], None],
        on_model_used: Callable[[str], None] | None = None,
    ) -> str:
        if not self.has_openrouter and not self.has_groq:
            raise RuntimeError(
                "Missing API key in `.env`! Set `OPENROUTER_API_KEY` or `GROQ_API_KEY` in `.env`."
            )

        lang = coding_language or self.dsa_language
        approach = approach_style or self.dsa_approach
        exp_style = explain_style or self.explain_style

        if ui_mode == "interview" and not force_coding_mode and self.is_logistics_only(latest_question):
            quick_note = (
                "## 💬 Quick Spoken Reply (Interviewer Coordination)\n"
                "- **Say naturally:** *\"Sure, opening it right now — please go ahead!\"*"
            )
            on_delta(quick_note)
            return quick_note

        has_prior = bool(chat_history)
        effective_history = chat_history
        detected = self.classify_prompt(latest_question)
        if ui_mode == "dsa" or force_coding_mode or detected == "coding":
            if detected == "review" and ui_mode != "dsa" and not has_prior:
                effective_mode = "review"
            elif has_prior and not self.is_code_rewrite_followup(latest_question) and len(latest_question) < 360:
                effective_mode = "dsa_cross"
            else:
                effective_mode = "dsa"
        else:
            effective_mode = detected
            # Isolate topic changes in spoken mode automatically even inside the SAME chat!
            if has_prior and chat_history:
                is_true_cross = self.is_spoken_cross_question(latest_question, chat_history[-1])
                effective_history = chat_history[-2:] if is_true_cross else []
                has_prior = is_true_cross

        if effective_mode == "dsa_cross":
            sys_prompt = self._build_dsa_cross_question_prompt(
                coding_language=lang,
                explain_style=exp_style,
            )
        elif effective_mode == "dsa":
            sys_prompt = self._build_dsa_system_prompt(
                coding_language=lang,
                approach_style=approach,
                explain_style=exp_style,
                is_followup=has_prior,
            )
        else:
            sys_prompt = self._build_interview_system_prompt(
                effective_mode,
                is_followup=has_prior,
                explain_style=exp_style,
            )

        is_heavy = effective_mode in {"dsa", "dsa_cross", "review"}
        last_error = "No available LLM endpoints succeeded."

        for provider, model in self._candidate_endpoints(effective_mode):
            if cancel_event.is_set():
                return ""

            messages = self._build_messages(
                sys_prompt=sys_prompt,
                latest_question=latest_question,
                earlier_context=earlier_context,
                search_context=search_context,
                rag_context=rag_context,
                chat_history=effective_history,
                effective_mode=effective_mode,
                coding_language=lang,
                model_name=model,
            )

            if provider == "groq":
                url = "https://api.groq.com/openai/v1/chat/completions"
                headers = {
                    "Authorization": f"Bearer {self.groq_api_key}",
                    "Content-Type": "application/json",
                }
                payload: dict[str, object] = {
                    "model": model,
                    "messages": messages,
                    "stream": True,
                    "temperature": 0.2 if is_heavy else 0.35,
                    "max_tokens": 3600 if is_heavy else 1050,
                }
                if "gpt-oss" in model.lower():
                    payload["reasoning_effort"] = "low"
            else:
                url = "https://openrouter.ai/api/v1/chat/completions"
                headers = {
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "http://localhost:8765",
                    "X-Title": "Stealth-DSA-Meeting-Copilot",
                }
                payload = {
                    "model": model,
                    "messages": messages,
                    "stream": True,
                    "temperature": 0.22 if is_heavy else 0.35,
                    "max_tokens": 3500 if is_heavy else 1000,
                    "reasoning": {"effort": "none"},
                }

            try:
                emitted_any = False
                collected: list[str] = []
                think_filter = _ThinkTagFilter()

                with self._http.stream(
                    "POST",
                    url,
                    headers=headers,
                    json=payload,
                ) as resp:
                    if resp.status_code in {400, 404, 408, 413, 429, 500, 502, 503, 504}:
                        body_preview = resp.read().decode("utf-8", errors="ignore")[:180]
                        last_error = f"{provider}/{model} -> HTTP {resp.status_code} ({body_preview})"
                        continue

                    if resp.status_code in {401, 402, 403}:
                        body_preview = resp.read().decode("utf-8", errors="ignore")[:180]
                        last_error = f"{provider} Auth/Quota ({resp.status_code}): {body_preview}"
                        continue

                    resp.raise_for_status()

                    if on_model_used:
                        tag = f"Groq:{model.split('/')[-1]}" if provider == "groq" else model.split("/")[-1]
                        on_model_used(tag)

                    for raw_line in resp.iter_lines():
                        if cancel_event.is_set():
                            return "".join(collected)
                        if not raw_line:
                            continue
                        line = raw_line.strip()
                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        if "error" in chunk and not emitted_any:
                            last_error = f"{provider}/{model} stream error: {chunk['error']}"
                            break

                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = (choices[0].get("delta") or {}).get("content") or ""
                        if delta:
                            clean_delta = think_filter.feed(delta)
                            if clean_delta:
                                emitted_any = True
                                collected.append(clean_delta)
                                on_delta(clean_delta)

                    tail = think_filter.flush()
                    if tail:
                        emitted_any = True
                        collected.append(tail)
                        on_delta(tail)

                if emitted_any:
                    return "".join(collected)

            except Exception as exc:
                last_error = f"{provider}/{model}: {exc}"
                continue

        raise RuntimeError(f"All AI models failed. Last error: {last_error}")
