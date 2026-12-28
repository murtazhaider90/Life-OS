"""Retrieval quality and speed on the synthetic course: python -m benchmarks.retrieval [--scale]

The questions were written once, mostly in words the source does not use, and are not used
for tuning. The corpus is small and synthetic, so treat this as a regression check and a
comparison between methods, not as an estimate of accuracy on real lecture notes.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("LIFE_OS_DB_URL", "sqlite:///:memory:")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import academic_models, context_models, models, os_models  # noqa: E402, F401
from app.db import Base  # noqa: E402
from app.services import jobs, rag  # noqa: E402
from app.services.course_ingestion import ingest_document_bytes  # noqa: E402
from course_fixture import write_course  # noqa: E402

GOLD = [
    ("why does air stop following the wing surface", "Boundary layers"), ("what makes the flow detach near the wall", "Boundary layers"),
    ("ratio of inertia to viscosity effects", "Fluid properties"), ("when does a flat plate layer go turbulent", "Fluid properties"),
    ("measuring airspeed with a probe", "Bernoulli and pitot tubes"), ("when is Bernoulli allowed", "Bernoulli and pitot tubes"),
    ("drag due to lift on a finite wing", "Finite wings"), ("why do gliders have long thin wings", "Finite wings"),
    ("what happens to total pressure through a shock", "Compressible flow"), ("mass flow cannot increase in a nozzle throat", "Compressible flow"),
    ("where in a beam section is there no stress", "Bending"), ("moment of inertia of a section", "Bending"), ("internal moment in a loaded beam", "Bending"),
    ("slender column collapsing under compression", "Buckling"), ("effective length of a cantilever strut", "Buckling"),
    ("cracks growing from cyclic loading", "Fatigue"), ("why does shot peening help", "Fatigue"), ("circumferential stress in a pipe", "Pressure vessels"),
    ("where must the poles be for stability", "Feedback"), ("removing steady state error with an integrator", "Feedback"), ("how close is the loop to instability", "Feedback"),
    ("why does the response overshoot", "Second order systems"), ("my simulation blows up when dt is big", "Stability of schemes"), ("cfl condition", "Stability of schemes"),
    ("first cell height near wall", "Stability of schemes"), ("which model handles adverse pressure gradients well", "Turbulence models"), ("resolving large eddies only", "Turbulence models"),
    ("how much is coursework 1 worth", "Module handbook"), ("when is the aerodynamics exam", "Module handbook"), ("wing report page limit", "Wing Design Coursework Brief"),
]


def legacy(db, q, limit):
    """0.7.0: any keyword hit, then sorted by document type before relevance."""
    rows = rag.search_course(db, q, limit=33, expand=False)
    ids = rag._ranked_ids(db, rag._fts_query(q), 60)
    order = {c: i for i, c in enumerate(ids)}
    return sorted(rows, key=lambda r: (-rag.source_priority(r["document_type"]), order.get(r["chunk_id"], 999)))[:limit]


METHODS = {
    "0.7.0 (type first)": legacy,
    "BM25 + phrases": lambda db, q, k: rag.search_course(db, q, limit=k, expand=False),
    "1.0 (adds engineering synonyms)": lambda db, q, k: rag.search_course(db, q, limit=k),
}


def build(copies: int = 0):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    db.execute(text("CREATE VIRTUAL TABLE course_chunks_fts USING fts5(chunk_id UNINDEXED,module,topic,title,content,tokenize='porter unicode61')"))
    with tempfile.TemporaryDirectory() as tmp:
        jobs.run_job(db, jobs.enqueue(db, "import_folder", {"path": str(write_course(Path(tmp) / "U"))}))
    for i in range(copies):
        ingest_document_bytes(db, filename=f"filler {i}.txt", data=(f"Filler document {i}. " + " ".join(f"flow{i * j % 997} pressure stress model layer{j}" for j in range(4000))).encode(), analyse=False)
    return db


def run() -> dict:
    db, out = build(), {}
    for name, fn in METHODS.items():
        ranks = []
        for q, gold in GOLD:
            titles = [r["title"] for r in fn(db, q, 5)]
            ranks.append(next((i + 1 for i, t in enumerate(titles) if gold in t and "2025" not in t), None))
        out[name] = {"hit@1": sum(r == 1 for r in ranks) / len(GOLD), "hit@3": sum(bool(r and r <= 3) for r in ranks) / len(GOLD),
                     "MRR@5": sum(1 / r for r in ranks if r) / len(GOLD), "missed": [q for (q, _), r in zip(GOLD, ranks) if r is None]}
    return out


if __name__ == "__main__":
    for name, r in run().items():
        print(f"{name:34} hit@1 {r['hit@1']:.0%}  hit@3 {r['hit@3']:.0%}  MRR@5 {r['MRR@5']:.2f}  missed {len(r['missed'])}")
        if name.startswith("1.0"):
            print("  not in top 5:", r["missed"])
    if "--scale" not in sys.argv:
        raise SystemExit
    t = time.perf_counter()
    db = build(120)
    n = db.execute(text("SELECT COUNT(*) FROM course_chunks")).scalar()
    took = time.perf_counter() - t
    times = []
    for q, _ in GOLD:
        s = time.perf_counter(); rag.search_course(db, q, limit=8); times.append((time.perf_counter() - s) * 1000)
    print(f"library of {n} passages built in {took:.1f} s; search median {sorted(times)[len(times) // 2]:.0f} ms, worst {max(times):.0f} ms")
