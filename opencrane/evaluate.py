"""``opencrane eval``: score retrieval against a file of labeled questions.

Every question runs through ``rank_chunks``, the ranking that ``search_docs``
serves, so the scores describe what MCP clients get.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Callable

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

DEFAULT_KS = (1, 5, 10)
RERANK_SUFFIX = "+rerank"
# Bumped when a report field changes meaning, so --baseline never compares
# numbers that were computed differently.
REPORT_VERSION = 1

_THRESHOLD_RE = re.compile(r"^(?P<run>[a-z+]+)\.(?P<metric>recall@[1-9]\d*|mrr)=(?P<value>\d*\.?\d+)$")


class EvalError(Exception):
    """A problem the user can fix, such as an invalid questions file."""


class Question(BaseModel):
    """One labeled question. An empty ``expected`` means the docs hold no answer."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    expected: list[str]

    @field_validator("query")
    @classmethod
    def _query_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("expected", mode="before")
    @classmethod
    def _one_label_or_many(cls, value):
        return [value] if isinstance(value, str) else value

    @field_validator("expected")
    @classmethod
    def _labels_unique_and_not_blank(cls, value: list[str]) -> list[str]:
        if any(not label.strip() for label in value):
            raise ValueError("must not contain a blank label")
        return list(dict.fromkeys(value))


def load_questions(path: Path) -> list[Question]:
    """Read questions from a YAML list, or from JSONL when the suffix is ``.jsonl``."""
    try:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".jsonl":
            raw = [json.loads(line) for line in text.split("\n") if line.strip()]
        else:
            raw = yaml.safe_load(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, yaml.YAMLError) as exc:
        raise EvalError(f"Cannot read the questions file {path}: {exc}") from exc
    if not isinstance(raw, list) or not raw:
        raise EvalError(f"{path} must hold a list with at least one question")
    questions = []
    for number, item in enumerate(raw, 1):
        try:
            questions.append(Question.model_validate(item))
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(part) for part in error['loc']) or 'item'}: {error['msg']}"
                for error in exc.errors()
            )
            raise EvalError(f"{path}, question {number}: {problems}") from exc
    return questions


def questions_fingerprint(questions: list[Question]) -> str:
    """Hash of the questions and labels, so two reports can be checked for the same set."""
    data = json.dumps([q.model_dump() for q in questions], ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _slot_labels(slot: dict) -> set[str]:
    """Every label that names a result slot: chunk IDs, source files and URLs of its chunks."""
    labels = set()
    for chunk in slot.get("_grouped_items") or [slot]:
        try:
            metadata = json.loads(chunk.get("metadata_json") or "{}")
        except json.JSONDecodeError:
            metadata = {}
        labels.update((chunk.get("chunk_id"), chunk.get("source_file")))
        url = metadata.get("source_url")
        if url:
            url = _normalize_label(url)
            labels.add(url)
            if metadata.get("section_anchor"):
                labels.add(f"{url}#{metadata['section_anchor']}")
    return labels - {None, ""}


def _normalize_label(label: str) -> str:
    """Drop the trailing slash of a page URL, with or without an anchor."""
    page, hash_, anchor = label.strip().partition("#")
    if page.startswith(("http://", "https://")):
        page = page.rstrip("/")
    return f"{page}{hash_}{anchor}"


def recall(slots: list[dict], expected: list[str]) -> float:
    """Share of the expected labels that the result slots contain."""
    found = set().union(*(_slot_labels(slot) for slot in slots))
    return sum(_normalize_label(label) in found for label in expected) / len(expected)


def first_hit_rank(slots: list[dict], expected: list[str]) -> int | None:
    """1-based rank of the first slot with an expected label, or ``None``."""
    wanted = {_normalize_label(label) for label in expected}
    for rank, slot in enumerate(slots, 1):
        if wanted & _slot_labels(slot):
            return rank
    return None


def percentile(values: list[float], percent: float) -> float:
    """Nearest-rank percentile, so the result is always a measured value."""
    ordered = sorted(values)
    return ordered[max(math.ceil(percent / 100 * len(ordered)), 1) - 1]


def peak_rss_mb() -> float | None:
    """Peak resident memory of this process so far, or ``None`` where the OS has no such counter."""
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes, Linux reports KiB.
    return round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)


async def _evaluate_run(questions: list[Question], ks: list[int], mode: str, reranker) -> dict:
    """Score one search mode, with or without the reranker."""
    from opencrane.mcp.server import get_keyword_service, rank_chunks
    from opencrane.shared.config import get_config

    async def search(query: str, limit: int, **kwargs) -> list[dict]:
        return await rank_chunks(
            query, limit=limit, search_mode=mode, reranker=reranker, raise_on_error=True, **kwargs
        )

    # Loads the models and the BM25 index, so the first question's latency
    # does not include them. A rejected question would skip the reranker, and an
    # accepted one the BM25 index that the cutoff uses in semantic mode.
    await search(questions[0].query, max(ks), use_cutoff=False)
    if mode == "semantic" and get_config().semantic_min_score is not None:
        get_keyword_service().matches_every_term(questions[0].query)

    latencies, details = [], []
    for question in questions:
        # One search per k: hybrid fusion normalizes over the candidates that
        # the limit fetches, so the top 5 of a limit-10 search can differ from
        # what a client that asks for 5 gets.
        slots_by_k = {}
        for k in ks:
            start = time.perf_counter()
            slots_by_k[k] = await search(question.query, k)
            elapsed = time.perf_counter() - start
        latencies.append(elapsed * 1000)
        slots = slots_by_k[max(ks)]
        detail = {
            "query": question.query,
            "expected": question.expected,
            "top_score": float(slots[0].get("distance", 0)) if slots else None,
        }
        if question.expected:
            detail["recall"] = {str(k): recall(slots_by_k[k], question.expected) for k in ks}
            detail["rank"] = first_hit_rank(slots, question.expected)
        details.append(detail)

    labeled = [d for d in details if d["expected"]]
    return {
        "mode": mode,
        "rerank": reranker is not None,
        "recall": {
            str(k): statistics.fmean(d["recall"][str(k)] for d in labeled) if labeled else None
            for k in ks
        },
        "mrr": statistics.fmean(1 / d["rank"] if d["rank"] else 0.0 for d in labeled) if labeled else None,
        "latency_ms": {
            "p50": round(percentile(latencies, 50), 2),
            "p95": round(percentile(latencies, 95), 2),
        },
        "questions": details,
    }


def _settings(modes: list[str], reranker) -> dict:
    """The settings that decide the scores, recorded so a report explains itself."""
    from opencrane.mcp import server
    from opencrane.shared.config import get_config

    config = get_config()
    settings = {
        "hybrid_alpha": config.hybrid_alpha,
        "hybrid_fusion": config.hybrid_fusion,
        "hybrid_rrf_k": config.hybrid_rrf_k,
        "hybrid_candidate_pool": config.hybrid_candidate_pool,
        "semantic_min_score": config.semantic_min_score,
        "bm25_tokenizer": config.bm25_tokenizer,
    }
    if set(modes) != {"keyword"}:
        # get_embedding_settings falls back to defaults when it cannot read the
        # index. Reading it here first raises that error, so the report never
        # names a model that the searches did not use.
        server.get_milvus_service().embedding_metadata(raise_on_error=True)
        embedding = server.get_embedding_settings()
        settings["embedding_model"] = embedding.model
        settings["embedding_document_prompt"] = embedding.document_prompt
        settings["embedding_query_prompt"] = embedding.query_prompt
        settings["embedding_dtype"] = config.embedding_dtype
        settings["embedding_device"] = config.embedding_device
        settings["embedding_max_seq_length"] = config.embedding_max_seq_length
    if reranker is not None:
        settings["reranker"] = (
            getattr(reranker, "model_name", None)
            or getattr(reranker, "__name__", None)
            or type(reranker).__name__
        )
        settings["rerank_depth"] = config.rerank_depth
    return settings


def _check_index(modes: list[str]) -> None:
    """Fail when the index or the chunks file is missing, before a search creates an empty Milvus Lite database."""
    from opencrane.mcp.services.milvus_client import milvus_lite_path
    from opencrane.shared.config import get_config

    lite_path = milvus_lite_path()
    if set(modes) != {"keyword"} and lite_path is not None and not os.path.exists(lite_path):
        raise EvalError(f"No index at {lite_path}. Run 'opencrane index' first, or set MILVUS_DB_PATH.")
    chunks_file = os.environ.get("AI_DOCS_CHUNKS_FILE", ".opencrane/chunks.json")
    # The cutoff looks for the query terms in the chunks file, also in semantic mode.
    needs_chunks = set(modes) != {"semantic"} or get_config().semantic_min_score is not None
    if needs_chunks and not os.path.exists(chunks_file):
        raise EvalError(
            f"No chunks file at {chunks_file}. Run 'opencrane chunk' first, or set AI_DOCS_CHUNKS_FILE."
        )
    if needs_chunks and not json.loads(Path(chunks_file).read_text(encoding="utf-8")):
        raise EvalError(f"The chunks file {chunks_file} is empty. Run 'opencrane chunk' first.")
    if set(modes) != {"keyword"}:
        from opencrane.mcp import server

        milvus = server.get_milvus_service()
        if not milvus.client.has_collection(milvus.collection_name):
            raise EvalError(
                f"Milvus has no collection {milvus.collection_name!r}. "
                "Run 'opencrane index' first, or set MILVUS_COLLECTION."
            )


def evaluate(
    questions: list[Question],
    ks: list[int],
    modes: list[str],
    progress: Callable[[str], None] = lambda message: None,
) -> dict:
    """Run every question in every mode, then again with the reranker when one is configured."""
    from opencrane.mcp import server

    _check_index(modes)
    ks = sorted(set(ks))
    reranker = server.get_reranker()
    report = {
        "version": REPORT_VERSION,
        "questions_sha256": questions_fingerprint(questions),
        "question_count": len(questions),
        "ks": ks,
        "settings": _settings(modes, reranker),
        "runs": {},
        "peak_rss_mb": {},
    }

    async def run_all() -> None:
        if set(modes) != {"keyword"}:
            # Vector search without filters and cutoff always finds something in a
            # populated index, so an empty answer is no measurement of quality.
            found = await server.rank_chunks(
                questions[0].query, limit=1, search_mode="semantic", use_cutoff=False, raise_on_error=True
            )
            if not found:
                raise EvalError("The index holds no chunks. Run 'opencrane index' first.")
        # All plain runs come first: the peak never goes down, so the memory
        # before the reranker loads can only be read at this point.
        for candidate in (None, reranker) if reranker is not None else (None,):
            for mode in modes:
                name = mode + (RERANK_SUFFIX if candidate is not None else "")
                progress(f"Evaluating {name}...")
                report["runs"][name] = await _evaluate_run(questions, ks, mode, candidate)
            report["peak_rss_mb"]["rerank" if candidate is not None else "search"] = peak_rss_mb()

    asyncio.run(run_all())
    return report


def load_baseline(path: Path, questions: list[Question], ks: list[int]) -> dict:
    """Read an earlier ``--json`` report and check that its scores can be compared."""
    try:
        baseline = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvalError(f"Cannot read the baseline {path}: {exc}") from exc
    if not isinstance(baseline, dict) or baseline.get("version") != REPORT_VERSION:
        raise EvalError(f"{path} is not a report that this version of 'opencrane eval --json' wrote")
    if baseline.get("questions_sha256") != questions_fingerprint(questions):
        raise EvalError(
            f"The baseline {path} was measured with different questions, so the scores cannot "
            "be compared. Run the baseline again with the current questions file."
        )
    # MRR and latency come from the search at the largest k.
    if max(baseline["ks"]) != max(ks):
        raise EvalError(
            f"The baseline {path} was measured with k up to {max(baseline['ks'])}, and this run goes "
            f"up to {max(ks)}, so MRR and latency cannot be compared. Use the same largest --k."
        )
    return baseline


def parse_threshold(text: str) -> tuple[str, str, float]:
    """Split ``hybrid.recall@5=0.8`` into run, metric and minimum."""
    match = _THRESHOLD_RE.match(text)
    if match is None or float(match["value"]) > 1:
        raise EvalError(
            f"Invalid threshold {text!r}. Use RUN.METRIC=VALUE with a value from 0 to 1, "
            "for example hybrid.recall@5=0.8 or semantic+rerank.mrr=0.7"
        )
    return match["run"], match["metric"], float(match["value"])


def check_threshold_names(
    thresholds: list[tuple[str, str, float]], ks: list[int], modes: list[str], questions: list[Question]
) -> None:
    """Reject a threshold that this run cannot measure, before the slow part starts."""
    if thresholds and not any(q.expected for q in questions):
        raise EvalError("A threshold needs at least one question with an expected result")
    for run, metric, _ in thresholds:
        if run.removesuffix(RERANK_SUFFIX) not in modes:
            raise EvalError(f"Threshold for {run!r}, but this run measures only: {', '.join(modes)}")
        if metric != "mrr" and int(metric.removeprefix("recall@")) not in ks:
            raise EvalError(f"Threshold for {metric}, but this run measures only k = {', '.join(map(str, ks))}")


def failed_thresholds(report: dict, thresholds: list[tuple[str, str, float]]) -> list[str]:
    """One message for each score below its minimum. A run that did not happen fails too."""
    failures = []
    for run, metric, minimum in thresholds:
        if run not in report["runs"]:
            failures.append(f"{run}.{metric}: not measured, because no reranker is configured")
            continue
        value = _metric(report["runs"][run], metric)
        if value < minimum:
            failures.append(f"{run}.{metric}: {value:.3f} is below {minimum:g}")
    return failures


def _metric(run: dict, name: str) -> float | None:
    if name.startswith("recall@"):
        return run["recall"].get(name.removeprefix("recall@"))
    if name in ("p50", "p95"):
        return run["latency_ms"][name]
    return run[name]


def _cell(value: float | None, before: float | None, compare: bool, digits: int) -> str:
    text = "-" if value is None else f"{value:.{digits}f}"
    if not compare:
        return text
    return f"{'-' if before is None else f'{before:.{digits}f}'} -> {text}"


def _score_lines(name: str, run: dict) -> list[str]:
    """Top scores of answerable and unanswerable questions, the input for a score cutoff."""
    # A hybrid score is relative to the other candidates of the same query, so
    # its top score says nothing about whether the docs hold an answer.
    if run["mode"] == "hybrid" and not run["rerank"]:
        return []
    groups = []
    for title, wanted in (("answerable", True), ("no answer", False)):
        scores = [
            q["top_score"] for q in run["questions"]
            if bool(q["expected"]) is wanted and q["top_score"] is not None
        ]
        if scores:
            groups.append(
                f"{title} min {min(scores):.3f}, median {statistics.median(scores):.3f}, max {max(scores):.3f}"
            )
    return [f"  {name}: " + "; ".join(groups)] if groups else []


def _rejected_line(name: str, run: dict) -> str:
    """How many questions got no result at all, which is what a score cutoff changes."""
    groups = []
    for title, wanted in (("answerable", True), ("no answer", False)):
        scores = [q["top_score"] for q in run["questions"] if bool(q["expected"]) is wanted]
        if scores:
            groups.append(f"{title} {scores.count(None)} of {len(scores)}")
    return f"  {name}: " + "; ".join(groups)


def format_report(report: dict, baseline: dict | None = None) -> str:
    """The report as text. With a baseline, each cell reads ``before -> now``."""
    runs = report["runs"]
    before = baseline["runs"] if baseline else {}
    ks = list(next(iter(runs.values()))["recall"])
    columns = [(f"recall@{k}", 3) for k in ks] + [("mrr", 3), ("p50", 1), ("p95", 1)]
    rows = [["run"] + [f"{c} ms" if c in ("p50", "p95") else c for c, _ in columns]]
    for name, run in runs.items():
        old = before.get(name)
        rows.append([name] + [
            _cell(_metric(run, column), _metric(old, column) if old else None, bool(baseline), digits)
            for column, digits in columns
        ])
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]

    lines.append("")
    for key, title in (("search", "Peak RSS"), ("rerank", "Peak RSS with the reranker")):
        if key in report["peak_rss_mb"]:
            old_rss = baseline["peak_rss_mb"].get(key) if baseline else None
            lines.append(f"{title}: {_cell(report['peak_rss_mb'][key], old_rss, bool(baseline), 1)} MB")

    if baseline:
        now, then = report["settings"], baseline["settings"]
        changed = [key for key in sorted(now.keys() | then.keys()) if now.get(key) != then.get(key)]
        lines += ["", "Changed settings:" if changed else "Changed settings: none"]
        lines += [f"  {key}: {then.get(key)!r} -> {now.get(key)!r}" for key in changed]

    if any(not q["expected"] for run in runs.values() for q in run["questions"]):
        scores = [line for name, run in runs.items() for line in _score_lines(name, run)]
        if scores:
            lines += ["", "Top scores:"] + scores

    if report["settings"].get("semantic_min_score") is not None:
        lines += ["", "Questions without results:"]
        lines += [_rejected_line(name, run) for name, run in runs.items()]

    for name, run in runs.items():
        missed = [q for q in run["questions"] if q["expected"] and q["recall"][ks[-1]] < 1]
        if missed:
            lines += ["", f"Missed in the top {ks[-1]} by {name}:"]
            for question in missed:
                part = "" if question["rank"] is None else " (some labels found)"
                lines.append(f"  {question['query']}{part}")
                lines.append(f"    expected: {', '.join(question['expected'])}")
    return "\n".join(lines)
