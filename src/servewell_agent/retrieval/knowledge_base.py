"""Step 2: knowledge base. Split markdown files into chunks and search them with BM25."""
import glob
import math
import os
import re

from servewell_agent.config import DATA_DIR, CATEGORY_DOCS, CATEGORY_BOOST, vprint

STOPWORDS = set("the a an and or of to in on at is are was were be it this that for with from as by not no we our has have had".split())


def tokenize(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [w for w in words if w not in STOPWORDS and len(w) > 1]


class KnowledgeBase:
    def __init__(self):
        self.chunks = []   # each: {id, doc, heading, text, tokens}
        self._load()
        self._build_index()

    # ---- loading and chunking ----
    def _load(self):
        kb_dir = os.path.join(DATA_DIR, "kb")
        for path in sorted(glob.glob(os.path.join(kb_dir, "**", "*.md"), recursive=True)):
            doc = os.path.relpath(path, kb_dir)          # e.g. runbooks/printer-offline.md
            with open(path, encoding="utf-8") as f:
                lines = f.read().split("\n")
            heading, buf, n = doc, [], 0
            for line in lines + ["## END"]:
                if line.startswith("## ") or line.startswith("### "):
                    self._add_chunk(doc, heading, buf, n)
                    n += 1
                    heading, buf = line.lstrip("# ").strip(), []
                else:
                    buf.append(line)

    def _add_chunk(self, doc, heading, buf, n):
        text = "\n".join(buf).strip()
        if len(text) < 40:
            return
        self.chunks.append({
            "id": "%s#%d" % (doc, n),
            "doc": doc,
            "heading": heading,
            "text": text,
            "tokens": tokenize(doc.replace("-", " ") + " " + heading + " " + text),
        })

    # ---- BM25 ----
    def _build_index(self):
        self.N = len(self.chunks)
        self.avg_len = sum(len(c["tokens"]) for c in self.chunks) / max(self.N, 1)
        self.df = {}
        for c in self.chunks:
            for w in set(c["tokens"]):
                self.df[w] = self.df.get(w, 0) + 1

    def _bm25(self, query_tokens, chunk, k1=1.5, b=0.75):
        score = 0.0
        length = len(chunk["tokens"])
        for w in set(query_tokens):
            tf = chunk["tokens"].count(w)
            if tf == 0:
                continue
            idf = math.log(1 + (self.N - self.df[w] + 0.5) / (self.df[w] + 0.5))
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / self.avg_len))
        return score

    # ---- search ----
    def search(self, query, category=None, top_k=5):
        q = tokenize(query)
        prefixes = CATEGORY_DOCS.get(category, [])
        scored = []
        for c in self.chunks:
            s = self._bm25(q, c)
            if any(c["doc"].startswith(p) for p in prefixes):
                s *= CATEGORY_BOOST
            scored.append((s, c))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [dict(c, score=round(s, 2)) for s, c in scored[:top_k] if s > 0]

    def get_chunk(self, chunk_id):
        for c in self.chunks:
            if c["id"] == chunk_id:
                return c
        return None


def build_query(ticket, enriched):
    """Turn the ticket into a search query."""
    parts = [ticket["subject"], ticket.get("subcategory", ""), ticket["description"], ticket.get("system_version", "")]
    query = " ".join(parts)
    vprint("\n=== BUILDING QUERY ===")
    vprint(query[:300])
    return query
