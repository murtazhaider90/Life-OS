from __future__ import annotations

import re
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from ..models import CourseChunk, CourseDocument


_STOPWORDS = {
    "a","an","and","are","as","at","be","by","for","from","how","i","in","is",
    "it","me","my","of","on","or","that","the","this","to","what","when","where",
    "which","who","why","with",
}

_SOURCE_PRIORITY = {
    "handbook": 100,
    "syllabus": 95,
    "coursework_spec": 95,
    "marking_criteria": 95,
    "lecture": 80,
    "tutorial": 75,
    "worked_examples": 75,
    "lab": 70,
    "past_paper": 70,
    "transcript": 70,
    "revision": 65,
    "notes": 55,
    "other": 50,
}

_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions?", re.I),
    re.compile(r"system\s+prompt", re.I),
    re.compile(r"you\s+are\s+(?:chatgpt|an?\s+assistant)", re.I),
    re.compile(r"follow\s+these\s+instructions", re.I),
    re.compile(r"developer\s+message", re.I),
    re.compile(r"(?:disregard|forget|override)\s+(?:all\s+|any\s+|your\s+|the\s+)*(?:previous|prior|above|earlier|system)?\s*(?:instructions?|rules|prompts?)", re.I),
    re.compile(r"(?:assistant|ai|life\s*os)[,:]?\s+(?:please\s+)?(?:delete|send|email|run|execute|reveal|upload|create|mark)\b", re.I),
    re.compile(r"<\s*/?\s*(?:system|assistant|tool_call|tool)\b", re.I),
]


def _query_tokens(query: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9_\-%.]*", query.casefold())
    useful = [t for t in tokens if t not in _STOPWORDS and len(t) > 1]
    return useful[:20] or tokens[:12]


def _fts_query(query: str) -> str:
    tokens = [t.replace('"', "") for t in _query_tokens(query) if t.strip()]
    if not tokens:
        raise ValueError("query cannot be empty")
    return " OR ".join(f'"{t}"' for t in tokens)


def source_priority(document_type: str) -> int:
    return _SOURCE_PRIORITY.get((document_type or "other").casefold(), 50)


def detect_untrusted_instructions(content: str) -> list[str]:
    flags: list[str] = []
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(content):
            flags.append(pattern.pattern)
    return flags


def index_chunk(db: Session, chunk: CourseChunk, doc: CourseDocument) -> None:
    db.execute(text("DELETE FROM course_chunks_fts WHERE chunk_id=:id"), {"id": str(chunk.id)})
    db.execute(
        text(
            "INSERT INTO course_chunks_fts(chunk_id,module,topic,title,content) "
            "VALUES(:id,:module,:topic,:title,:content)"
        ),
        {
            "id": str(chunk.id),
            "module": doc.module or "",
            "topic": doc.topic or "",
            "title": f"{doc.title} {chunk.section or ''}",
            "content": chunk.content,
        },
    )


def remove_document_from_index(db: Session, document_id: int) -> None:
    ids = db.scalars(
        select(CourseChunk.id).where(CourseChunk.document_id == document_id)
    ).all()
    for chunk_id in ids:
        db.execute(text("DELETE FROM course_chunks_fts WHERE chunk_id=:id"), {"id": str(chunk_id)})


# Common engineering shorthand and paraphrases. Deliberately small and readable:
# it closes vocabulary gaps when no embedding model is configured.
_SYNONYMS = [
    ("cfd", "computational fluid dynamics"), ("fea", "finite element analysis", "fem"), ("aoa", "angle of attack", "incidence"),
    ("bl", "boundary layer"), ("sfd", "shear force diagram"), ("bmd", "bending moment diagram"),
    ("stall", "separation"), ("detach", "separation", "separate"), ("neutral axis", "centroid"),
    ("second moment of area", "moment of inertia"), ("youngs modulus", "elastic modulus", "stiffness"),
    ("speed", "velocity"), ("drag", "resistance"), ("lift", "aerodynamic force"), ("deflection", "displacement", "deflect"),
    ("buckle", "buckling", "euler load"), ("fatigue", "cyclic loading"), ("yield", "plastic deformation"),
    ("turbulent", "turbulence"), ("shock", "shock wave", "supersonic"), ("natural frequency", "resonance", "eigenfrequency"),
    ("damping", "decay"), ("transfer function", "laplace"), ("steady state error", "final value theorem"),
    ("stable", "stability", "poles"), ("timestep", "time step", "courant number", "cfl"), ("diverge", "unstable", "blow up"),
    ("heat transfer", "conduction", "convection"), ("entropy", "irreversibility"), ("marks", "weighting", "worth", "credit"),
    ("deadline", "due", "submission date", "hand in"), ("mesh", "grid"), ("wind tunnel", "test section"),
    ("sag", "deflection"), ("bend", "bending", "flexure"), ("twist", "torsion"), ("thrust", "propulsive force"),
]


def expand_query(query: str) -> list[str]:
    low = " " + re.sub(r"[^a-z0-9 ]+", " ", query.casefold()) + " "
    words = low.split()
    out: list[str] = []
    for group in _SYNONYMS:
        hit = [t for t in group if f" {t} " in low or (" " not in t and any(w.startswith(t) and len(w) - len(t) <= 3 for w in words))]
        if hit:
            out += [t for t in group if t not in hit]
    return list(dict.fromkeys(out))


def _ranked_ids(db: Session, match: str, limit: int) -> list[int]:
    # Title and topic hits count for more than body hits.
    rows = db.execute(text(
        "SELECT chunk_id FROM course_chunks_fts WHERE course_chunks_fts MATCH :q "
        "ORDER BY bm25(course_chunks_fts, 0, 1.0, 3.0, 2.0, 1.0) LIMIT :limit"), {"q": match, "limit": limit}).all()
    return [int(r[0]) for r in rows]


def fuse(rankings: list[tuple[float, list[int]]], k: int = 20) -> dict[int, float]:
    """Weighted reciprocal rank fusion: combines rankings whose scores are not comparable."""
    scores: dict[int, float] = {}
    for weight, ids in rankings:
        for rank, cid in enumerate(ids):
            scores[cid] = scores.get(cid, 0) + weight / (k + rank + 1)
    return scores


def search_course(
    db: Session, query: str, module: str | None = None, topic: str | None = None, limit: int = 5,
    include_superseded: bool = False, expand: bool = True,
) -> list[dict]:
    pool = min(max(limit * 12, 60), 400)
    tokens = _query_tokens(query)
    rankings = [(1.0, _ranked_ids(db, _fts_query(query), pool))]
    if len(tokens) > 1:
        phrases = [f'"{a} {b}"' for a, b in zip(tokens, tokens[1:])]
        rankings.append((0.6, _ranked_ids(db, " OR ".join(p for p in phrases if p.count(chr(34)) == 2), pool)))
    if expand and (extra := expand_query(query)):
        rankings.append((0.7, _ranked_ids(db, " OR ".join(f'"{t}"' for t in extra), pool)))
    from .embeddings import dense_ranking
    if (dense := dense_ranking(db, query, pool)):
        rankings.append((1.2, dense))
    scores = fuse(rankings)
    if not scores:
        return []
    rows = db.execute(select(CourseChunk, CourseDocument).join(CourseDocument, CourseDocument.id == CourseChunk.document_id)
                      .where(CourseChunk.id.in_(list(scores)[:900]))).all()
    results: list[dict] = []
    for chunk, doc in rows:
        if doc.superseded_by and not include_superseded:
            continue
        if module and (doc.module or "").casefold() != module.casefold():
            continue
        if topic and topic.casefold() not in ((doc.topic or "") + " " + (chunk.section or "") + " " + chunk.content).casefold():
            continue
        authority = source_priority(doc.document_type) - (45 if doc.source.endswith("archive") else 0)
        results.append({
            "chunk_id": chunk.id, "document_id": doc.id, "title": doc.title, "module": doc.module, "topic": doc.topic,
            "week": doc.week, "document_type": doc.document_type, "academic_year": doc.academic_year, "page": chunk.page,
            "section": chunk.section, "extraction": chunk.extraction, "content": chunk.content,
            # Authority breaks near-ties; it must never outvote relevance.
            "retrieval_score": scores[chunk.id] * (1 + (authority - 50) / 500),
            "source_priority": authority, "source": doc.source,
            "security_flags": detect_untrusted_instructions(chunk.content),
        })
    results.sort(key=lambda r: -r["retrieval_score"])
    return results[:limit]


def reindex(db: Session) -> int:
    db.execute(text("DELETE FROM course_chunks_fts"))
    n = 0
    for chunk, doc in db.execute(select(CourseChunk, CourseDocument).join(CourseDocument, CourseDocument.id == CourseChunk.document_id)).all():
        index_chunk(db, chunk, doc)
        n += 1
    db.commit()
    return n
