from __future__ import annotations

import concurrent.futures
import hashlib
import json
import math
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np

try:
    from pymongo import MongoClient, UpdateOne
except ImportError:  # pragma: no cover
    MongoClient = None  # type: ignore
    UpdateOne = None  # type: ignore

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover
    PdfReader = None  # type: ignore

LOCAL_RAG_CACHE_PATH = (
    Path(os.getenv("LOCALAPPDATA", str(Path(__file__).resolve().parent.parent)))
    / "stealth-meeting-ai-rag-store.json"
)

VECTOR_DIM = 2048

STOP_WORDS = {
    "the", "and", "for", "that", "this", "with", "from", "your", "you", "are",
    "was", "were", "have", "has", "had", "will", "would", "could", "should",
    "can", "what", "when", "where", "which", "who", "whom", "how", "why",
    "into", "onto", "about", "tell", "explain", "describe", "please", "give",
    "does", "did", "been", "being", "than", "then", "them", "they", "their",
    "there", "here", "some", "more", "most", "also", "very", "just", "like",
}

PERSONAL_RESUME_QUERY_RE = re.compile(
    r"(\btell me (?:a little |something )?about (?:yourself|your\b)|"
    r"\bintroduce yourself\b|\bwalk me through your (?:[a-z]+\s+){0,3}(?:resume|background|profile|experience|project)\b|"
    r"\byour (?:[a-z]+\s+){0,3}(?:projects?|experience|background|resume|role|company|recent work)\b|"
    r"\b(in|on) (your|any) (?:[a-z]+\s+){0,2}projects?\b|\bproject you (built|worked on|led|designed)\b|"
    r"\bhave you (ever )?(used|implemented|built|worked|designed|scaled|handled|deployed)\b|"
    r"\b(?:worked with|experience with|experience in)\b|"
    r"\btell me about a (time|challenge|bug|system|feature)\b|"
    r"\bbiggest (challenge|achievement|strength|weakness)\b|"
    r"\bwhy should we hire you\b|"
    r"\b(?:scalepart|cognitivo|omnirag|singularies|troology|rahat\s*sewa|upsdma|monday\.com|paypal|insightrag|webhook\s*engine|delivery\s*engine|ai-rag-project)\b)",
    re.IGNORECASE,
)

BASIC_DEF_NO_RESUME_RE = re.compile(
    r"(?:^\s*(?:what is|what are|what's|whats|define|explain|difference between|diff between|"
    r"how does .* differ|why do we use|when do we use|what does .* do|what do you mean by)\b|"
    r"\bvs\.?\b|\bversus\b)",
    re.IGNORECASE,
)

MEETING_TASK_QUERY_RE = re.compile(
    r"(\b(task|tasks|action item|deadline|sprint|standup|blocker|assigned|deliverable)\b|"
    r"\bwhat did we (decide|discuss|agree)\b|"
    r"\b(last|previous|earlier) (meeting|round|call|discussion|session)\b|"
    r"\bstatus (of|on)\b|\bupdate on\b)",
    re.IGNORECASE,
)

RESUME_SECTION_HEADER_RE = re.compile(
    r"^\s*(?:#+\s*)?(?P<hdr>"
    r"professional\s+summary|summary|profile|about\s+me|objective|"
    r"work\s+experience|professional\s+experience|experience|employment|internships?|"
    r"key\s+projects|technical\s+projects|personal\s+projects|projects|"
    r"technical\s+skills|core\s+skills|skills|technologies|tech\s+stack|"
    r"achievements|awards|certifications|education"
    r")\s*[:\-–—]?\s*$",
    re.IGNORECASE,
)


def _light_stem(token: str) -> str:
    if len(token) > 5:
        for suf in ("ation", "ments", "ment", "ingly", "edly", "izing", "ising", "able"):
            if token.endswith(suf) and len(token) - len(suf) >= 3:
                return token[: -len(suf)]
    if len(token) > 4:
        for suf in ("ing", "ers", "ies", "ied", "ion", "ed", "es"):
            if token.endswith(suf) and len(token) - len(suf) >= 3:
                return token[: -len(suf)]
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "js", "ts", "cs")):
        return token[:-1]
    return token


def _tokenize_for_rag(text: str) -> list[str]:
    raw_tokens = re.findall(r"[a-zA-Z0-9][a-zA-Z0-9\+\#\.\-_]*", text.lower())
    out: list[str] = []
    for tok in raw_tokens:
        clean = tok.strip(".-_")
        if len(clean) < 2 or clean in STOP_WORDS:
            continue
        out.append(clean)
        stemmed = _light_stem(clean)
        if stemmed != clean and len(stemmed) >= 3:
            out.append(stemmed)
    return out


def compute_hybrid_vector(text: str) -> np.ndarray:
    """
    Deterministic, zero-API-latency 2048-dim L2-normalized semantic hashing vector
    combining technical tokens, stemmed roots, bigrams, and character 4-grams
    (handles Whisper STT spelling variations & morphological differences in <0.3ms).
    """
    vec = np.zeros(VECTOR_DIM, dtype=np.float32)
    tokens = _tokenize_for_rag(text)
    if not tokens:
        return vec

    def _accumulate(feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=4).digest()
        h = int.from_bytes(digest, "little")
        idx = h % VECTOR_DIM
        sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
        vec[idx] += sign * weight

    # 1. Unigrams & technical tokens (highest weight)
    for tok in tokens:
        w = 1.6 if any(c in tok for c in "+#.") or len(tok) >= 6 else 1.15
        _accumulate(f"u:{tok}", w)
        # 2. Subword character 4-grams for typo / STT resilience
        if len(tok) >= 5:
            padded = f"<{tok}>"
            for i in range(len(padded) - 3):
                _accumulate(f"c:{padded[i:i+4]}", 0.28)

    # 3. Word bigrams for phrase precision ("event loop", "rate limiter", "refresh token")
    for i in range(len(tokens) - 1):
        _accumulate(f"b:{tokens[i]}_{tokens[i+1]}", 0.95)

    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    return vec


@dataclass
class MemoryChunk:
    doc_id: str
    category: str  # "resume" | "meeting_task" | "custom_note" | "qa_history"
    section: str
    content: str
    updated_at: float = field(default_factory=time.time)
    tokens: set[str] = field(default_factory=set, repr=False)
    vector: np.ndarray = field(
        default_factory=lambda: np.zeros(VECTOR_DIM, dtype=np.float32), repr=False
    )

    def to_storage_dict(self) -> dict[str, object]:
        return {
            "doc_id": self.doc_id,
            "category": self.category,
            "section": self.section,
            "content": self.content,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_storage_dict(cls, d: dict[str, object]) -> "MemoryChunk":
        content = str(d.get("content") or "").strip()
        section = str(d.get("section") or "General").strip()
        category = str(d.get("category") or "custom_note").strip()
        doc_id = str(
            d.get("doc_id")
            or hashlib.sha1(f"{category}:{section}:{content}".encode("utf-8")).hexdigest()[:16]
        )
        updated_at = float(d.get("updated_at") or time.time())
        full_index_text = f"{section} {content}"
        return cls(
            doc_id=doc_id,
            category=category,
            section=section,
            content=content,
            updated_at=updated_at,
            tokens=set(_tokenize_for_rag(full_index_text)),
            vector=compute_hybrid_vector(full_index_text),
        )


@dataclass
class RagRetrievalResult:
    formatted_context: str = ""
    badge_label: str = ""
    hit_count: int = 0
    kb_strong_match: bool = False


class MongoHybridRagEngine:
    """
    Production Hybrid RAG & Persistent Memory Engine backed by MongoDB Atlas + Hot RAM Index:
      - Stores & chunks your Resume (PDF / Text), Real Projects, Meeting Tasks, and Past Golden Q&As
      - Syncs bi-directionally with MongoDB Atlas (`mongodb+srv://...`) across multiple PCs
      - Retrieves top relevant chunks from Hot RAM in <3ms during live calls (zero cloud lag!)
      - Writes new Q&As and meeting memories asynchronously in the background (0ms stream delay)
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        mongodb_uri: str = "",
        db_name: str = "stealth_meeting_ai",
        local_cache_path: Path | None = None,
    ) -> None:
        self.enabled = enabled
        self.mongodb_uri = mongodb_uri.strip()
        self.db_name = (db_name or "stealth_meeting_ai").strip()
        self._cache_path = local_cache_path or LOCAL_RAG_CACHE_PATH

        self._lock = threading.RLock()
        self._chunks: dict[str, MemoryChunk] = {}
        self._idf_cache: dict[str, float] = {}

        self._mongo_client = None
        self._mongo_db = None
        self._mongo_connected = False
        self._mongo_status_note = "Local RAG Ready (Add MONGODB_URI to sync cloud)"

        self._bg_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="MongoRagSync"
        )

        self._load_local_cache()
        if self._is_valid_uri(self.mongodb_uri):
            self._bg_executor.submit(self.connect_mongodb, self.mongodb_uri, self.db_name)

    @staticmethod
    def _is_valid_uri(uri: str) -> bool:
        return bool(
            uri
            and uri.startswith(("mongodb://", "mongodb+srv://"))
            and "<password>" not in uri
            and "your-mongodb-uri" not in uri
        )

    @property
    def is_mongo_connected(self) -> bool:
        with self._lock:
            return self._mongo_connected

    def get_stats(self) -> dict[str, object]:
        with self._lock:
            resume_cnt = sum(1 for c in self._chunks.values() if c.category == "resume")
            kb_cnt = sum(1 for c in self._chunks.values() if c.category == "kb_doc")
            task_cnt = sum(
                1 for c in self._chunks.values() if c.category in {"meeting_task", "custom_note"}
            )
            qa_cnt = sum(1 for c in self._chunks.values() if c.category == "qa_history")
            return {
                "mongo_connected": self._mongo_connected,
                "status_note": self._mongo_status_note,
                "resume_chunks": resume_cnt,
                "kb_docs": kb_cnt,
                "task_notes": task_cnt,
                "qa_memories": qa_cnt,
                "total_chunks": len(self._chunks),
            }

    def get_short_badge(self) -> str:
        stats = self.get_stats()
        rc = int(stats["resume_chunks"])  # type: ignore[arg-type]
        kc = int(stats["kb_docs"])  # type: ignore[arg-type]
        tc = int(stats["task_notes"])  # type: ignore[arg-type]
        qc = int(stats["qa_memories"])  # type: ignore[arg-type]
        mem_cnt = kc + tc + qc
        total = rc + mem_cnt
        prefix = "🟢 Mongo RAG" if stats["mongo_connected"] else "🧠 Local RAG"
        if rc > 0:
            return f"{prefix} ({rc} Resume • {mem_cnt} KB/Mem)"
        if total > 0:
            return f"{prefix} ({total} KB/Mem)"
        return f"{prefix}"

    # ---- Local Cache Persistence & IDF Index ----

    def _rebuild_idf_unlocked(self) -> None:
        n_docs = max(1, len(self._chunks))
        df: dict[str, int] = {}
        for ch in self._chunks.values():
            for tok in ch.tokens:
                df[tok] = df.get(tok, 0) + 1
        self._idf_cache = {
            tok: math.log(1.6 + (n_docs + 1.0) / (freq + 0.5))
            for tok, freq in df.items()
        }

    def _load_local_cache(self) -> None:
        try:
            if not self._cache_path.exists():
                return
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
            items = raw.get("chunks", []) if isinstance(raw, dict) else []
            with self._lock:
                for item in items:
                    if isinstance(item, dict) and item.get("content"):
                        ch = MemoryChunk.from_storage_dict(item)
                        self._chunks[ch.doc_id] = ch
                self._rebuild_idf_unlocked()
        except Exception:
            pass

    def _save_local_cache(self) -> None:
        try:
            with self._lock:
                payload = {
                    "updated_at": time.time(),
                    "chunks": [c.to_storage_dict() for c in self._chunks.values()],
                }
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    # ---- MongoDB Atlas Connection & Bi-Directional Cloud Sync ----

    def connect_mongodb(self, uri: str, db_name: str | None = None) -> tuple[bool, str]:
        """
        Connects/reconnects to MongoDB Atlas (`mongodb+srv://...`) or local MongoDB,
        verifies ping, creates indexes, and bi-directionally syncs all RAG chunks!
        """
        clean_uri = uri.strip()
        if db_name:
            self.db_name = db_name.strip() or self.db_name
        self.mongodb_uri = clean_uri

        if MongoClient is None:
            msg = "pymongo not installed — run start.bat to install dependencies."
            with self._lock:
                self._mongo_connected = False
                self._mongo_status_note = msg
            return False, msg

        if not self._is_valid_uri(clean_uri):
            msg = "Invalid MongoDB URI (must start with mongodb+srv:// or mongodb://)"
            with self._lock:
                self._mongo_connected = False
                self._mongo_status_note = msg
            return False, msg

        try:
            client = MongoClient(
                clean_uri,
                serverSelectionTimeoutMS=4500,
                connectTimeoutMS=4500,
                socketTimeoutMS=6000,
                retryWrites=True,
            )
            client.admin.command("ping")
            db = client[self.db_name]

            col = db["knowledge_chunks"]
            col.create_index("doc_id", unique=True)
            col.create_index("category")
            col.create_index("updated_at")

            with self._lock:
                if self._mongo_client is not None:
                    try:
                        self._mongo_client.close()
                    except Exception:
                        pass
                self._mongo_client = client
                self._mongo_db = db
                self._mongo_connected = True

            self._sync_bidirectional_with_mongo()
            stats = self.get_stats()
            msg = (
                f"Connected to MongoDB ({self.db_name}) — "
                f"{stats['resume_chunks']} Resume chunks, {stats['task_notes']} Tasks, {stats['qa_memories']} Q&As synced!"
            )
            with self._lock:
                self._mongo_status_note = msg
            return True, msg

        except Exception as exc:
            short_err = str(exc)
            if len(short_err) > 130:
                short_err = short_err[:127] + "..."
            msg = f"MongoDB connection failed: {short_err}"
            with self._lock:
                self._mongo_connected = False
                self._mongo_status_note = msg
            return False, msg

    def _sync_bidirectional_with_mongo(self) -> None:
        with self._lock:
            db = self._mongo_db
            connected = self._mongo_connected
            local_snapshot = list(self._chunks.values())

        if not connected or db is None:
            return

        col = db["knowledge_chunks"]

        # 1. Push any local chunks up to MongoDB
        if local_snapshot and UpdateOne is not None:
            ops = [
                UpdateOne(
                    {"doc_id": ch.doc_id},
                    {"$set": ch.to_storage_dict()},
                    upsert=True,
                )
                for ch in local_snapshot
            ]
            if ops:
                try:
                    col.bulk_write(ops, ordered=False)
                except Exception:
                    pass

        # 2. Pull latest chunks from MongoDB into Hot RAM
        try:
            cursor = col.find({}, {"_id": 0}).sort("updated_at", -1).limit(450)
            remote_docs = list(cursor)
            with self._lock:
                for doc in remote_docs:
                    if isinstance(doc, dict) and doc.get("content"):
                        ch = MemoryChunk.from_storage_dict(doc)
                        existing = self._chunks.get(ch.doc_id)
                        if existing is None or ch.updated_at >= existing.updated_at:
                            self._chunks[ch.doc_id] = ch
                self._prune_old_qa_unlocked(max_qa=220)
                self._rebuild_idf_unlocked()
            self._save_local_cache()
        except Exception:
            pass

    def _upsert_chunks_to_mongo_async(
        self, chunks: list[MemoryChunk], delete_category_first: str = ""
    ) -> None:
        def _worker() -> None:
            with self._lock:
                db = self._mongo_db
                connected = self._mongo_connected
            if not connected or db is None:
                return
            try:
                col = db["knowledge_chunks"]
                if delete_category_first:
                    col.delete_many({"category": delete_category_first})
                if chunks and UpdateOne is not None:
                    ops = [
                        UpdateOne(
                            {"doc_id": c.doc_id},
                            {"$set": c.to_storage_dict()},
                            upsert=True,
                        )
                        for c in chunks
                    ]
                    col.bulk_write(ops, ordered=False)
            except Exception:
                pass

        self._bg_executor.submit(_worker)

    def sync_custom_context_to_cloud(self, context_text: str) -> None:
        def _worker() -> None:
            with self._lock:
                db = self._mongo_db
                connected = self._mongo_connected
            if not connected or db is None:
                return
            try:
                db["user_profile"].update_one(
                    {"key": "pinned_custom_context"},
                    {"$set": {"key": "pinned_custom_context", "value": context_text, "updated_at": time.time()}},
                    upsert=True,
                )
            except Exception:
                pass

        self._bg_executor.submit(_worker)

    def fetch_cloud_custom_context(self) -> str:
        with self._lock:
            db = self._mongo_db
            connected = self._mongo_connected
        if not connected or db is None:
            return ""
        try:
            doc = db["user_profile"].find_one({"key": "pinned_custom_context"})
            if isinstance(doc, dict):
                return str(doc.get("value") or "").strip()
        except Exception:
            pass
        return ""

    # ---- Resume & Project Knowledge Base Ingestion ----

    @staticmethod
    def extract_text_from_file(file_path: str | Path) -> str:
        p = Path(file_path)
        if not p.exists():
            raise FileNotFoundError(f"File not found: {p}")

        if p.suffix.lower() == ".pdf":
            if PdfReader is None:
                raise RuntimeError("pypdf is not installed.")
            reader = PdfReader(str(p))
            pages = [page.extract_text() or "" for page in reader.pages]
            return "\n".join(pages).strip()

        return p.read_text(encoding="utf-8", errors="ignore").strip()

    @classmethod
    def split_resume_into_chunks(cls, resume_text: str) -> list[MemoryChunk]:
        cleaned = re.sub(r"\r\n?", "\n", resume_text).strip()
        if not cleaned:
            return []

        sections: list[tuple[str, list[str]]] = []
        current_sec = "Profile & Overview"
        current_lines: list[str] = []

        for raw_ln in cleaned.splitlines():
            ln = raw_ln.strip()
            if not ln:
                if current_lines and current_lines[-1] != "":
                    current_lines.append("")
                continue

            m = RESUME_SECTION_HEADER_RE.match(ln)
            # Also detect ALL-CAPS short headings like "WORK EXPERIENCE" or "PROJECTS"
            is_caps_hdr = (
                len(ln) <= 36
                and len(ln.split()) <= 4
                and ln.isupper()
                and any(c.isalpha() for c in ln)
            )
            if m or is_caps_hdr:
                if any(x.strip() for x in current_lines):
                    sections.append((current_sec, current_lines))
                current_sec = (m.group("hdr").title() if m else ln.title()).strip(" :-–—")
                current_lines = []
            else:
                current_lines.append(ln)

        if any(x.strip() for x in current_lines):
            sections.append((current_sec, current_lines))

        now = time.time()
        chunks: list[MemoryChunk] = []

        for sec_name, lines in sections:
            paragraphs: list[str] = []
            buf: list[str] = []
            for ln in lines:
                if not ln:
                    if buf:
                        paragraphs.append("\n".join(buf))
                        buf = []
                else:
                    buf.append(ln)
            if buf:
                paragraphs.append("\n".join(buf))

            cur_block = ""
            for para in paragraphs:
                if not cur_block:
                    cur_block = para
                elif len(cur_block) + len(para) + 2 <= 680:
                    cur_block = f"{cur_block}\n{para}"
                else:
                    chunks.append(cls._make_chunk("resume", sec_name, cur_block, now))
                    cur_block = para

            if cur_block:
                # Split extra-long single paragraphs (>850 chars) cleanly by line
                if len(cur_block) <= 850:
                    chunks.append(cls._make_chunk("resume", sec_name, cur_block, now))
                else:
                    sub_buf = ""
                    for sub_ln in cur_block.splitlines():
                        if len(sub_buf) + len(sub_ln) + 1 <= 680:
                            sub_buf = f"{sub_buf}\n{sub_ln}".strip()
                        else:
                            if sub_buf:
                                chunks.append(cls._make_chunk("resume", sec_name, sub_buf, now))
                            sub_buf = sub_ln
                    if sub_buf:
                        chunks.append(cls._make_chunk("resume", sec_name, sub_buf, now))

        return chunks

    @staticmethod
    def _make_chunk(
        category: str, section: str, content: str, ts: float | None = None
    ) -> MemoryChunk:
        norm_content = content.strip()
        doc_id = hashlib.sha1(
            f"{category}:{section}:{norm_content}".encode("utf-8")
        ).hexdigest()[:18]
        return MemoryChunk.from_storage_dict(
            {
                "doc_id": doc_id,
                "category": category,
                "section": section,
                "content": norm_content,
                "updated_at": ts or time.time(),
            }
        )

    def ingest_resume_text(
        self, resume_text: str, replace_existing: bool = True
    ) -> int:
        new_chunks = self.split_resume_into_chunks(resume_text)
        if not new_chunks:
            return 0

        with self._lock:
            if replace_existing:
                self._chunks = {
                    k: v for k, v in self._chunks.items() if v.category != "resume"
                }
            for ch in new_chunks:
                self._chunks[ch.doc_id] = ch
            self._rebuild_idf_unlocked()

        self._save_local_cache()
        self._upsert_chunks_to_mongo_async(
            new_chunks,
            delete_category_first="resume" if replace_existing else "",
        )
        return len(new_chunks)

    def ingest_resume_file(
        self, file_path: str | Path, replace_existing: bool = True
    ) -> int:
        text = self.extract_text_from_file(file_path)
        return self.ingest_resume_text(text, replace_existing=replace_existing)

    @classmethod
    def split_knowledge_doc_into_chunks(
        cls,
        doc_text: str,
        doc_label: str = "Project Q&A",
    ) -> list[MemoryChunk]:
        """
        Smart Q&A / Project Documentation chunker:
          - Splits strictly on Q&A headers (`### Q1. ...`, `**Q1. ...**`) and Markdown sections (`## `, `### `)
          - Keeps complete `Definition + In My Project` blocks intact inside a single chunk (up to ~1350 chars)
          - Never touches or overwrites `resume` chunks!
        """
        cleaned = re.sub(r"\r\n?", "\n", doc_text).strip()
        if not cleaned:
            return []

        label = (doc_label or "Project Q&A").strip()
        q_header_re = re.compile(
            r"^\s*(?:(?:#{1,4}\s+(.+))|(\*\*Q\d+\..+?\*\*))$",
            re.IGNORECASE,
        )

        sections: list[tuple[str, list[str]]] = []
        cur_heading = f"{label}: Overview"
        cur_lines: list[str] = []

        for raw_ln in cleaned.splitlines():
            ln_s = raw_ln.strip()
            m = q_header_re.match(ln_s)
            if m:
                if any(x.strip() for x in cur_lines):
                    sections.append((cur_heading, cur_lines))
                hdr_txt = (m.group(1) or m.group(2) or "").strip(" *#-–—")
                # Strip markdown bold wrappers inside question titles
                hdr_txt = hdr_txt.replace("**", "").strip()
                cur_heading = f"{label}: {hdr_txt}"[:130]
                cur_lines = [raw_ln.rstrip()]
            else:
                cur_lines.append(raw_ln.rstrip())

        if any(x.strip() for x in cur_lines):
            sections.append((cur_heading, cur_lines))

        now = time.time()
        chunks: list[MemoryChunk] = []
        max_chunk_chars = 2400

        for sec_name, lines in sections:
            body = "\n".join(lines).strip()
            if not body or body == "---":
                continue
            if len(body) <= max_chunk_chars:
                chunks.append(cls._make_chunk("kb_doc", sec_name, body, now))
                continue

            # Split oversized sections cleanly at paragraph / blank line / table boundaries
            paragraphs = re.split(r"\n\s*\n", body)
            buf = ""
            part_no = 1
            for para in paragraphs:
                p_s = para.strip()
                if not p_s:
                    continue
                if not buf:
                    buf = p_s
                elif len(buf) + len(p_s) + 2 <= max_chunk_chars:
                    buf = f"{buf}\n\n{p_s}"
                else:
                    sec_part = sec_name if part_no == 1 else f"{sec_name} (Part {part_no})"
                    chunks.append(cls._make_chunk("kb_doc", sec_part, buf, now))
                    part_no += 1
                    buf = p_s
            if buf:
                sec_part = sec_name if part_no == 1 else f"{sec_name} (Part {part_no})"
                chunks.append(cls._make_chunk("kb_doc", sec_part, buf, now))

        return chunks

    def ingest_knowledge_doc_text(
        self,
        doc_text: str,
        *,
        doc_label: str = "Project Q&A",
        replace_doc_label: bool = False,
    ) -> int:
        label = (doc_label or "Project Q&A").strip()
        new_chunks = self.split_knowledge_doc_into_chunks(doc_text, doc_label=label)
        if not new_chunks:
            return 0

        prefix = f"{label}:"
        with self._lock:
            if replace_doc_label:
                self._chunks = {
                    k: v
                    for k, v in self._chunks.items()
                    if not (v.category == "kb_doc" and v.section.startswith(prefix))
                }
            for ch in new_chunks:
                self._chunks[ch.doc_id] = ch
            self._rebuild_idf_unlocked()

        self._save_local_cache()
        self._upsert_chunks_to_mongo_async(new_chunks)
        return len(new_chunks)

    def ingest_knowledge_doc_file(
        self,
        file_path: str | Path,
        *,
        doc_label: str = "",
        replace_doc_label: bool = False,
    ) -> int:
        p = Path(file_path)
        text = self.extract_text_from_file(p)
        label = doc_label.strip() or p.stem.replace("_", " ").replace("-", " ").title()
        return self.ingest_knowledge_doc_text(
            text, doc_label=label, replace_doc_label=replace_doc_label
        )

    def add_task_or_note(
        self, note_text: str, section: str = "Meeting Task / Note"
    ) -> MemoryChunk | None:
        cleaned = note_text.strip()
        if not cleaned:
            return None
        ch = self._make_chunk("meeting_task", section, cleaned)
        with self._lock:
            self._chunks[ch.doc_id] = ch
            self._rebuild_idf_unlocked()
        self._save_local_cache()
        self._upsert_chunks_to_mongo_async([ch])
        return ch

    def clear_category(self, category: str) -> None:
        with self._lock:
            self._chunks = {
                k: v for k, v in self._chunks.items() if v.category != category
            }
            self._rebuild_idf_unlocked()
        self._save_local_cache()
        self._upsert_chunks_to_mongo_async([], delete_category_first=category)

    def get_resume_preview_markdown(self) -> str:
        with self._lock:
            res_chunks = [c for c in self._chunks.values() if c.category == "resume"]
            kb_chunks = sorted(
                [c for c in self._chunks.values() if c.category == "kb_doc"],
                key=lambda x: x.section,
            )
            task_chunks = sorted(
                [c for c in self._chunks.values() if c.category in {"meeting_task", "custom_note"}],
                key=lambda x: x.updated_at,
                reverse=True,
            )

        lines: list[str] = []
        stats = self.get_stats()
        lines.append(f"**Status:** {stats['status_note']}")
        if res_chunks:
            lines.append(f"\n**📄 Indexed Resume Knowledge ({len(res_chunks)} semantic chunks):**")
            for c in res_chunks[:6]:
                snippet = c.content.replace("\n", " ")
                if len(snippet) > 135:
                    snippet = snippet[:132] + "..."
                lines.append(f"- **{c.section}:** {snippet}")
        else:
            lines.append("\n- *No Resume indexed yet — paste your Resume or click `[📄 Upload PDF/TXT]`!*")

        if kb_chunks:
            lines.append(f"\n**📚 Indexed Project Docs & Question Banks ({len(kb_chunks)} Q&A/section chunks):**")
            for k in kb_chunks[:8]:
                snippet = k.content.replace("\n", " ")
                if len(snippet) > 115:
                    snippet = snippet[:112] + "..."
                lines.append(f"- **{k.section}:** {snippet}")

        if task_chunks:
            lines.append(f"\n**📌 Saved Meeting Tasks & Notes ({len(task_chunks)}):**")
            for t in task_chunks[:5]:
                snippet = t.content.replace("\n", " ")
                if len(snippet) > 135:
                    snippet = snippet[:132] + "..."
                lines.append(f"- {snippet}")

        return "\n".join(lines)

    # ---- Automatic Past Interview / Meeting Q&A Memory ----

    def _prune_old_qa_unlocked(self, max_qa: int = 220) -> None:
        qa_items = [c for c in self._chunks.values() if c.category == "qa_history"]
        if len(qa_items) <= max_qa:
            return
        qa_items.sort(key=lambda x: x.updated_at, reverse=True)
        for stale in qa_items[max_qa:]:
            self._chunks.pop(stale.doc_id, None)

    def record_qa_turn_async(
        self,
        *,
        question: str,
        answer: str,
        mode: str,
        matched_badge: str = "",
    ) -> None:
        """
        Asynchronously saves completed high-signal Q&As & meeting answers into
        Hot RAM + MongoDB Atlas without adding 1ms to live streaming!
        """
        if not self.enabled:
            return
        q_clean = question.strip()
        a_clean = answer.strip()
        if len(q_clean) < 8 or len(a_clean) < 40 or a_clean.startswith("**AI Error"):
            return

        def _worker() -> None:
            # Keep concise high-signal summary (up to 950 chars) for RAG recall
            q_short = re.sub(r"\s+", " ", q_clean)[:260]
            a_compact = a_clean[:950] + ("..." if len(a_clean) > 950 else "")
            sec = f"Past DSA ({matched_badge})" if matched_badge else f"Past {mode.upper()} Q&A"
            # Key doc_id on normalized question so improved re-answers overwrite duplicates
            q_key = re.sub(r"[^a-z0-9]+", " ", q_short.lower()).strip()[:110]
            doc_id = "qa_" + hashlib.sha1(q_key.encode("utf-8")).hexdigest()[:15]
            content = f"Q: {q_short}\nKey Answer: {a_compact}"

            ch = MemoryChunk.from_storage_dict(
                {
                    "doc_id": doc_id,
                    "category": "qa_history",
                    "section": sec,
                    "content": content,
                    "updated_at": time.time(),
                }
            )
            with self._lock:
                self._chunks[ch.doc_id] = ch
                self._prune_old_qa_unlocked()
                self._rebuild_idf_unlocked()
                db = self._mongo_db
                connected = self._mongo_connected

            self._save_local_cache()
            if connected and db is not None and UpdateOne is not None:
                try:
                    db["knowledge_chunks"].update_one(
                        {"doc_id": ch.doc_id},
                        {"$set": ch.to_storage_dict()},
                        upsert=True,
                    )
                except Exception:
                    pass

        self._bg_executor.submit(_worker)

    # ---- <3ms Hybrid Vector + BM25 + Intent-Aware Retrieval ----

    def retrieve_relevant_context(
        self,
        question: str,
        *,
        is_dsa: bool = False,
        top_k: int = 5,
    ) -> RagRetrievalResult:
        if not self.enabled or not question.strip():
            return RagRetrievalResult()

        with self._lock:
            if not self._chunks:
                return RagRetrievalResult()
            all_chunks = list(self._chunks.values())
            idf_map = dict(self._idf_cache)
            mongo_live = self._mongo_connected

        q_vec = compute_hybrid_vector(question)
        q_tokens = set(_tokenize_for_rag(question))
        is_personal_q = bool(PERSONAL_RESUME_QUERY_RE.search(question))
        is_task_q = bool(MEETING_TASK_QUERY_RE.search(question))
        is_basic_conceptual = bool(BASIC_DEF_NO_RESUME_RE.search(question)) and not is_personal_q

        scored: list[tuple[float, MemoryChunk]] = []
        now = time.time()

        for ch in all_chunks:
            # Never feed auto-recorded AI qa_history back into live retrieval (prevents echo-chamber pollution!)
            if ch.category == "qa_history":
                continue
            # Skip heavy resume chunks on pure basic concept questions ("What is X?" / "X vs Y") and DSA problems
            # so answers stay simple, human, and never shoehorn unrelated project bragging!
            # NOTE: `kb_doc` is intentionally kept active on BOTH basic definitions and project questions!
            if ch.category == "resume" and ((is_dsa and not is_personal_q) or is_basic_conceptual):
                continue

            # 1. Dense hashed cosine similarity
            cos_sim = float(np.dot(q_vec, ch.vector))

            # 2. IDF-weighted exact technical token overlap (normalized for long spoken questions)
            overlap = q_tokens & ch.tokens
            if overlap and q_tokens:
                overlap_weight = sum(idf_map.get(t, 1.2) for t in overlap)
                denom_tokens = sorted((idf_map.get(t, 1.0) for t in q_tokens), reverse=True)[:5]
                max_possible = max(1.5, sum(denom_tokens))
                kw_score = min(1.0, overlap_weight / max_possible)
            else:
                kw_score = 0.0

            hybrid_score = 0.52 * cos_sim + 0.48 * kw_score

            # 3. Intent-Aware Category Boosting
            if ch.category == "kb_doc":
                sec_tokens = set(_tokenize_for_rag(ch.section))
                if sec_tokens and q_tokens:
                    title_overlap = q_tokens & sec_tokens
                    if title_overlap:
                        title_weight = sum(idf_map.get(t, 1.3) for t in title_overlap)
                        title_denom = max(1.5, sum(sorted((idf_map.get(t, 1.0) for t in q_tokens), reverse=True)[:4]))
                        title_ratio = min(1.0, title_weight / title_denom)
                        hybrid_score += 0.36 * title_ratio
                # Extra boost if user specifically references their project docs
                if is_personal_q and ("overview" in ch.section.lower() or "pitch" in ch.section.lower() or "lifecycle" in ch.section.lower()):
                    hybrid_score += 0.12

            elif ch.category == "resume":
                if is_personal_q:
                    # Guarantee core Resume Profile/Projects surface on "Tell me about yourself" / project questions!
                    sec_low = ch.section.lower()
                    base_boost = 0.34 if ("summary" in sec_low or "profile" in sec_low or "project" in sec_low or "experience" in sec_low) else 0.22
                    hybrid_score += base_boost
                elif not is_dsa and kw_score >= 0.18:
                    # Technical interview question overlaps candidate's real stack/project!
                    hybrid_score += 0.10

            elif ch.category in {"meeting_task", "custom_note"}:
                if is_task_q:
                    hybrid_score += 0.30
                else:
                    hybrid_score += 0.08

            elif ch.category == "qa_history":
                age_hours = max(0.0, (now - ch.updated_at) / 3600.0)
                recency_bonus = 0.07 if age_hours <= 48 else 0.0
                if is_task_q:
                    hybrid_score += 0.16 + recency_bonus
                else:
                    hybrid_score += recency_bonus

            threshold = 0.30 if is_dsa else (0.12 if (is_personal_q or is_task_q) else 0.15)
            if hybrid_score >= threshold:
                scored.append((hybrid_score, ch))

        if not scored:
            return RagRetrievalResult()

        scored.sort(key=lambda pair: pair[0], reverse=True)
        top_score = scored[0][0]
        top_is_kb = scored[0][1].category == "kb_doc"
        kb_strong_match = bool(top_is_kb and top_score >= 0.48)

        chosen = [ch for _, ch in scored[:top_k]]

        kb_blocks: list[str] = []
        resume_blocks: list[str] = []
        memory_blocks: list[str] = []
        for ch in chosen:
            if ch.category == "kb_doc":
                kb_blocks.append(f"• [{ch.section}]:\n{ch.content}")
            elif ch.category == "resume":
                resume_blocks.append(f"• [{ch.section}]: {ch.content}")
            elif ch.category in {"meeting_task", "custom_note"}:
                memory_blocks.append(f"• [Saved Task / Meeting Note — {ch.section}]: {ch.content}")
            else:
                memory_blocks.append(f"• [{ch.section}]: {ch.content}")

        sections_out: list[str] = []
        if kb_blocks:
            sections_out.append(
                "[Matched Project Deep-Dive & Question Bank (EXACT REFERENCE FROM USER'S PDF — Use its exact definitions, format, project details, file paths & metrics!)]:\n"
                + "\n\n".join(kb_blocks)
            )
        if resume_blocks:
            sections_out.append(
                "[Candidate's Real Resume & Project Knowledge (MongoDB RAG — Use these real projects, stack & metrics naturally in first-person when relevant!)]:\n"
                + "\n".join(resume_blocks)
            )
        if memory_blocks:
            sections_out.append(
                "[Relevant Meeting Tasks & Past Session Memory (MongoDB RAG)]:\n"
                + "\n".join(memory_blocks)
            )

        src_name = "MongoDB RAG" if mongo_live else "Local RAG"
        return RagRetrievalResult(
            formatted_context="\n\n".join(sections_out),
            badge_label=f"{src_name} ({len(chosen)} hits)",
            hit_count=len(chosen),
            kb_strong_match=kb_strong_match,
        )
