"""`opencrane eval`: questions file, scoring, thresholds, report and CLI."""

import json
import logging
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from opencrane import evaluate as ev
from opencrane.cli import main
from opencrane.mcp import server


def _slot(cid, url=None, anchor=None, distance=1.0, source_file="llms-full.txt", **extra):
    metadata = {key: value for key, value in (("source_url", url), ("section_anchor", anchor)) if value}
    return {
        "chunk_id": cid,
        "source_file": source_file,
        "metadata_json": json.dumps(metadata),
        "distance": distance,
        **extra,
    }


def _questions(*items):
    return [ev.Question(query=query, expected=expected) for query, expected in items]


# --- questions file ---------------------------------------------------------


def test_load_yaml_questions(tmp_path):
    path = tmp_path / "q.yaml"
    path.write_text("- query: one\n  expected: [a, b, a]\n- query: two\n  expected: c\n- query: three\n  expected: []\n")
    assert [(q.query, q.expected) for q in ev.load_questions(path)] == [
        ("one", ["a", "b"]), ("two", ["c"]), ("three", []),
    ]


def test_load_jsonl_questions(tmp_path):
    path = tmp_path / "q.jsonl"
    # U+2028 is valid inside a JSON string and does not end the line.
    path.write_text('{"query": "one\u2028line", "expected": ["a"]}\n\n{"query": "two", "expected": "b"}\n',
                    encoding="utf-8")
    assert [q.expected for q in ev.load_questions(path)] == [["a"], ["b"]]


@pytest.mark.parametrize(
    "text, message",
    [
        ("", "must hold a list"),
        ("[]", "must hold a list"),
        ("query: one", "must hold a list"),
        ("- [", "Cannot read"),
        ("- just text", "question 1: item"),
        # A forgotten or misspelled key must not turn into a question without an answer.
        ("- query: one\n", "question 1: expected"),
        ("- query: one\n  expected: []\n- query: two\n  expect: a\n", "question 2: expected"),
        ("- query: ' '\n  expected: a\n", "must not be blank"),
        ("- query: one\n  expected: ['']\n", "blank label"),
        ("- query: one\n  expected: [1]\n", "expected.0"),
    ],
)
def test_invalid_questions_name_the_problem(tmp_path, text, message):
    path = tmp_path / "q.yaml"
    path.write_text(text)
    with pytest.raises(ev.EvalError, match=message):
        ev.load_questions(path)


# --- scoring ----------------------------------------------------------------


@pytest.mark.parametrize(
    "label",
    [
        "c1",
        "docs/page.md",
        "https://d.example.com/page",
        "https://d.example.com/page/",
        "https://d.example.com/page#setup",
        "https://d.example.com/page/#setup",
    ],
)
def test_labels_match_chunk_id_file_url_and_section(label):
    slots = [_slot("x"), _slot("c1", "https://d.example.com/page/", "setup", source_file="docs/page.md")]
    assert ev.recall(slots, [label]) == 1.0
    assert ev.first_hit_rank(slots, [label]) == 2


@pytest.mark.parametrize("label", ["c", "https://d.example.com/pag", "https://d.example.com/page#other"])
def test_labels_do_not_match_partially(label):
    slots = [_slot("c1", "https://d.example.com/page", "setup")]
    assert ev.recall(slots, [label]) == 0.0
    assert ev.first_hit_rank(slots, [label]) is None


def test_a_grouped_slot_matches_by_any_member():
    slot = _slot("m1", "https://d.example.com/a", _grouped=True,
                 _grouped_items=[_slot("m1", "https://d.example.com/a"), _slot("m2", "https://d.example.com/b")])
    assert ev.recall([slot], ["m2", "https://d.example.com/b", "m3"]) == pytest.approx(2 / 3)


def test_unreadable_metadata_still_matches_by_id():
    slot = {"chunk_id": "c1", "source_file": "", "metadata_json": "{", "distance": 1}
    assert ev.recall([slot], ["c1"]) == 1.0


def test_no_slots_is_a_miss():
    assert ev.recall([], ["c1"]) == 0.0


def test_percentile_is_nearest_rank():
    values = [float(n) for n in range(20, 0, -1)]
    assert ev.percentile(values, 50) == 10
    assert ev.percentile(values, 95) == 19
    assert ev.percentile([7.0], 95) == 7.0


@pytest.mark.parametrize("platform, expected", [("darwin", 2.0), ("linux", 2048.0)])
def test_peak_rss_unit_depends_on_the_platform(monkeypatch, platform, expected):
    monkeypatch.setitem(sys.modules, "resource", SimpleNamespace(
        RUSAGE_SELF=0, getrusage=lambda who: SimpleNamespace(ru_maxrss=2 * 1024 * 1024)))
    monkeypatch.setattr(ev.sys, "platform", platform)
    assert ev.peak_rss_mb() == expected


def test_peak_rss_is_unknown_without_the_resource_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "resource", None)
    assert ev.peak_rss_mb() is None


# --- evaluate ---------------------------------------------------------------


@pytest.fixture
def index(tmp_path, monkeypatch):
    """An index and chunks file that exist, and a fake ranking that records its calls."""
    (tmp_path / "milvus.db").mkdir()
    (tmp_path / "chunks.json").write_text("[{}]")
    monkeypatch.setenv("MILVUS_DB_PATH", str(tmp_path / "milvus.db"))
    monkeypatch.setenv("AI_DOCS_CHUNKS_FILE", str(tmp_path / "chunks.json"))
    monkeypatch.setattr(server, "get_reranker", lambda: None)
    milvus = MagicMock()
    monkeypatch.setattr(server, "get_milvus_service", lambda: milvus)
    monkeypatch.setattr(server, "get_embedding_settings", lambda: SimpleNamespace(
        model="org/model", document_prompt="doc: ", query_prompt="query: "))
    answers = {
        "first": [_slot("a", distance=0.9), _slot("b"), _slot("c")],
        "third": [_slot("a", distance=0.7), _slot("b"), _slot("c")],
        "none": [_slot("a", distance=0.2)],
        "empty": [],
    }
    calls = []

    async def rank_chunks(query, **kwargs):
        calls.append((query, kwargs))
        return answers[query][:kwargs["limit"]]

    monkeypatch.setattr(server, "rank_chunks", rank_chunks)
    return SimpleNamespace(path=tmp_path, calls=calls, milvus=milvus, answers=answers)


QUESTIONS = _questions(("first", ["a"]), ("third", ["c", "zzz"]), ("none", []), ("empty", ["a"]))


def test_scores_of_one_run(index):
    report = ev.evaluate(QUESTIONS, [3, 1], ["semantic"])
    run = report["runs"]["semantic"]
    # first: 1 and 1, third: 0 and 0.5, empty: 0 and 0. "none" has no answer, so it does not count.
    assert run["recall"] == {"1": pytest.approx(1 / 3), "3": pytest.approx(0.5)}
    assert run["mrr"] == pytest.approx((1 + 1 / 3 + 0) / 3)
    assert run["questions"][1]["rank"] == 3
    assert run["questions"][2] == {"query": "none", "expected": [], "top_score": 0.2}
    assert run["questions"][3]["top_score"] is None
    assert run["latency_ms"]["p95"] >= run["latency_ms"]["p50"] >= 0
    assert report["question_count"] == 4


def test_each_k_is_its_own_search_and_errors_are_not_hidden(index):
    ev.evaluate(_questions(("first", ["a"])), [1, 3], ["hybrid"])
    # The first call checks that the index has chunks, the second warms up the models.
    assert [kwargs["limit"] for _, kwargs in index.calls] == [1, 3, 1, 3]
    assert [kwargs["search_mode"] for _, kwargs in index.calls] == ["semantic"] + ["hybrid"] * 3
    assert all(kwargs["raise_on_error"] for _, kwargs in index.calls)


def test_an_empty_index_is_an_error_and_not_a_miss(index):
    with pytest.raises(ev.EvalError, match="holds no chunks"):
        ev.evaluate(_questions(("empty", ["a"])), [1], ["hybrid"])


def test_an_unreadable_index_stops_the_run(index):
    index.milvus.embedding_metadata.side_effect = RuntimeError("milvus down")
    with pytest.raises(RuntimeError, match="milvus down"):
        ev.evaluate(QUESTIONS, [1], ["semantic"])


def test_a_reranked_result_without_a_score_counts_as_zero(index):
    index.answers["first"] = [{"chunk_id": "a", "metadata_json": "{}"}]
    run = ev.evaluate(QUESTIONS[:1], [1], ["keyword"])["runs"]["keyword"]
    assert run["questions"][0]["top_score"] == 0.0


@pytest.mark.parametrize("name, value", [
    ("HYBRID_ALPHA", "0.1"), ("HYBRID_FUSION", "rrf"), ("HYBRID_RRF_K", "5"), ("HYBRID_CANDIDATE_POOL", "40"),
    ("BM25_TOKENIZER", "identifier"), ("EMBEDDING_DTYPE", "bfloat16"), ("EMBEDDING_DEVICE", "mps"),
    ("EMBEDDING_MAX_SEQ_LENGTH", "128"),
])
def test_every_search_setting_shows_up_as_changed(index, monkeypatch, name, value):
    monkeypatch.delenv(name, raising=False)
    before = ev.evaluate(QUESTIONS[:1], [1], ["semantic"])
    monkeypatch.setenv(name, value)
    text = ev.format_report(ev.evaluate(QUESTIONS[:1], [1], ["semantic"]), before)
    assert f"Changed settings:\n  {name.lower()}: " in text


def test_a_changed_document_prompt_shows_up(index, monkeypatch):
    before = ev.evaluate(QUESTIONS[:1], [1], ["semantic"])
    monkeypatch.setattr(server, "get_embedding_settings", lambda: SimpleNamespace(
        model="org/model", document_prompt="", query_prompt="query: "))
    assert "embedding_document_prompt: 'doc: ' -> ''" in ev.format_report(
        ev.evaluate(QUESTIONS[:1], [1], ["semantic"]), before)


def test_reranked_runs_come_after_every_plain_run(index, monkeypatch):
    reranker = SimpleNamespace(model_name="org/reranker")
    monkeypatch.setattr(server, "get_reranker", lambda: reranker)
    peaks = iter([100.0, 300.0])
    monkeypatch.setattr(ev, "peak_rss_mb", lambda: next(peaks))
    messages = []
    report = ev.evaluate(QUESTIONS[:1], [1], ["semantic", "keyword"], messages.append)
    assert list(report["runs"]) == ["semantic", "keyword", "semantic+rerank", "keyword+rerank"]
    assert [kwargs["reranker"] for _, kwargs in index.calls[1:]] == [None] * 4 + [reranker] * 4
    assert report["peak_rss_mb"] == {"search": 100.0, "rerank": 300.0}
    assert report["settings"]["reranker"] == "org/reranker"
    assert messages[-1] == "Evaluating keyword+rerank..."


def test_a_reranker_without_a_model_is_named_by_function_or_class(index, monkeypatch):
    def my_reranker(query, candidates):
        """Never called: the ranking is faked."""

    monkeypatch.setattr(server, "get_reranker", lambda: my_reranker)
    assert ev.evaluate(QUESTIONS[:1], [1], ["keyword"])["settings"]["reranker"] == "my_reranker"
    monkeypatch.setattr(server, "get_reranker", lambda: SimpleNamespace())
    assert ev.evaluate(QUESTIONS[:1], [1], ["keyword"])["settings"]["reranker"] == "SimpleNamespace"


def test_only_questions_without_an_answer(index):
    run = ev.evaluate(_questions(("none", [])), [1], ["keyword"])["runs"]["keyword"]
    assert run["recall"] == {"1": None} and run["mrr"] is None


def test_a_missing_index_stops_before_milvus_creates_it(index, monkeypatch):
    missing = index.path / "other.db"
    monkeypatch.setenv("MILVUS_DB_PATH", str(missing))
    with pytest.raises(ev.EvalError, match="No index at"):
        ev.evaluate(QUESTIONS, [1], ["semantic"])
    assert not missing.exists() and index.calls == []
    # Keyword search reads the chunks file only.
    assert "embedding_model" not in ev.evaluate(QUESTIONS, [1], ["keyword"])["settings"]


def test_a_missing_collection_says_to_run_index(index):
    index.milvus.client.has_collection.return_value = False
    index.milvus.collection_name = "my_docs"
    with pytest.raises(ev.EvalError, match="Milvus has no collection 'my_docs'. Run 'opencrane index' first"):
        ev.evaluate(QUESTIONS, [1], ["semantic"])
    assert index.calls == []
    # Keyword search reads the chunks file only.
    assert ev.evaluate(QUESTIONS, [1], ["keyword"])["runs"]["keyword"]


def test_a_missing_chunks_file_stops_the_run(index, monkeypatch):
    monkeypatch.setenv("AI_DOCS_CHUNKS_FILE", str(index.path / "missing.json"))
    with pytest.raises(ev.EvalError, match="No chunks file at"):
        ev.evaluate(QUESTIONS, [1], ["hybrid"])
    assert ev.evaluate(QUESTIONS, [1], ["semantic"])["settings"]["embedding_model"] == "org/model"


def test_an_empty_chunks_file_stops_the_run(index):
    (index.path / "chunks.json").write_text("[]")
    with pytest.raises(ev.EvalError, match="is empty"):
        ev.evaluate(QUESTIONS, [1], ["keyword"])


# --- baseline and thresholds ------------------------------------------------


@pytest.mark.parametrize(
    "content, message",
    [
        ("{", "Cannot read the baseline"),
        ("[]", "is not a report"),
        ('{"version": 0}', "is not a report"),
        ('{"version": 1, "questions_sha256": "other"}', "different questions"),
    ],
)
def test_a_baseline_that_cannot_be_compared(tmp_path, content, message):
    path = tmp_path / "b.json"
    path.write_text(content)
    with pytest.raises(ev.EvalError, match=message):
        ev.load_baseline(path, QUESTIONS, [1])


def test_a_baseline_needs_the_same_largest_k(index):
    path = index.path / "b.json"
    path.write_text(json.dumps(ev.evaluate(QUESTIONS, [1, 3], ["keyword"])))
    assert ev.load_baseline(path, QUESTIONS, [2, 3])["ks"] == [1, 3]
    with pytest.raises(ev.EvalError, match="k up to 3, and this run goes up to 5"):
        ev.load_baseline(path, QUESTIONS, [1, 5])


def test_parse_threshold():
    assert ev.parse_threshold("hybrid.recall@5=0.8") == ("hybrid", "recall@5", 0.8)
    assert ev.parse_threshold("semantic+rerank.mrr=1") == ("semantic+rerank", "mrr", 1.0)


@pytest.mark.parametrize("text", ["hybrid.recall=0.8", "recall@5=0.8", "hybrid.p95=0.8", "hybrid.mrr=80", "hybrid.mrr",
                                  "hybrid.recall@05=0.5"])
def test_invalid_thresholds(text):
    with pytest.raises(ev.EvalError, match="Invalid threshold"):
        ev.parse_threshold(text)


@pytest.mark.parametrize(
    "threshold, questions, message",
    [
        (("keyword", "mrr", 0.5), QUESTIONS, "measures only: hybrid"),
        (("hybrid+other", "mrr", 0.5), QUESTIONS, "measures only: hybrid"),
        (("hybrid", "recall@7", 0.5), QUESTIONS, "measures only k = 1, 5"),
        (("hybrid", "mrr", 0.5), _questions(("none", [])), "at least one question"),
    ],
)
def test_thresholds_that_the_run_cannot_measure(threshold, questions, message):
    with pytest.raises(ev.EvalError, match=message):
        ev.check_threshold_names([threshold], [1, 5], ["hybrid"], questions)


def test_measurable_thresholds_pass_the_check():
    ev.check_threshold_names([("hybrid+rerank", "recall@5", 0.5)], [5], ["hybrid"], QUESTIONS)
    ev.check_threshold_names([], [5], ["hybrid"], _questions(("none", [])))


def test_failed_thresholds(index):
    report = ev.evaluate(QUESTIONS[:1], [1], ["keyword"])
    assert ev.failed_thresholds(report, [("keyword", "recall@1", 1.0), ("keyword", "mrr", 1.0)]) == []
    report["runs"]["keyword"]["mrr"] = 0.5
    failures = ev.failed_thresholds(report, [("keyword", "mrr", 0.6), ("keyword+rerank", "mrr", 0.1)])
    assert failures == [
        "keyword.mrr: 0.500 is below 0.6",
        "keyword+rerank.mrr: not measured, because no reranker is configured",
    ]


# --- text report ------------------------------------------------------------


def test_text_report(index):
    text = ev.format_report(ev.evaluate(QUESTIONS, [1, 3], ["semantic", "hybrid"]))
    assert text.splitlines()[0].split() == ["run", "recall@1", "recall@3", "mrr", "p50", "ms", "p95", "ms"]
    assert "Missed in the top 3 by semantic:" in text
    assert "  third (some labels found)\n    expected: c, zzz" in text
    assert "  empty\n    expected: a" in text
    # Hybrid scores are relative to one query, so they are no input for a cutoff.
    assert "  semantic: answerable min 0.700, median 0.800, max 0.900; no answer min 0.200" in text
    assert "  hybrid: answerable" not in text
    assert "->" not in text


def test_text_report_without_misses_or_unanswerable_questions(index):
    text = ev.format_report(ev.evaluate(QUESTIONS[:1], [1], ["semantic"]))
    assert "Missed" not in text and "Top scores" not in text


def test_text_report_when_no_result_has_a_score(index):
    text = ev.format_report(ev.evaluate(_questions(("empty", [])), [1], ["keyword"]))
    assert "Top scores" not in text
    assert text.splitlines()[1].split()[:3] == ["keyword", "-", "-"]


@pytest.fixture
def cutoff(index, monkeypatch):
    """A cutoff of 0.7 that the fake ranking applies. Returns the fake keyword service."""
    ranking = server.rank_chunks

    async def rank_chunks(query, use_cutoff=True, **kwargs):
        slots = await ranking(query, **kwargs)
        return [] if use_cutoff and slots and slots[0]["distance"] < 0.7 else slots

    keyword = MagicMock()
    monkeypatch.setattr(server, "rank_chunks", rank_chunks)
    monkeypatch.setattr(server, "get_keyword_service", lambda: keyword)
    monkeypatch.setenv("SEMANTIC_MIN_SCORE", "0.7")
    return keyword


def test_a_rejected_first_question_is_not_an_empty_index(cutoff):
    report = ev.evaluate(_questions(("none", []), ("first", ["a"])), [1], ["semantic"])
    assert [q["top_score"] for q in report["runs"]["semantic"]["questions"]] == [None, 0.9]
    cutoff.matches_every_term.assert_called_once()  # builds the BM25 index before the timing starts


def test_a_cutoff_needs_the_chunks_file_in_semantic_mode(index, cutoff, monkeypatch):
    monkeypatch.setenv("AI_DOCS_CHUNKS_FILE", str(index.path / "missing.json"))
    with pytest.raises(ev.EvalError, match="No chunks file at"):
        ev.evaluate(QUESTIONS, [1], ["semantic"])


def test_text_report_counts_questions_without_results_when_a_cutoff_is_set(index, monkeypatch):
    questions = _questions(("first", ["a"]), ("empty", ["a"]), ("empty", []))
    title = "Questions without results:"
    assert title not in ev.format_report(ev.evaluate(questions, [1], ["semantic"]))
    monkeypatch.setattr(server, "get_keyword_service", MagicMock)
    monkeypatch.setenv("SEMANTIC_MIN_SCORE", "0.7")
    text = ev.format_report(ev.evaluate(questions, [1], ["semantic", "hybrid"]))
    assert f"{title}\n  semantic: answerable 1 of 2; no answer 1 of 1\n  hybrid: answerable 1 of 2" in text
    assert "no answer" not in ev.format_report(ev.evaluate(questions[:2], [1], ["semantic"]))


def test_side_by_side_report(index):
    baseline = ev.evaluate(QUESTIONS, [3], ["keyword"])
    baseline["runs"]["keyword"]["mrr"] = 0.123
    baseline["settings"]["bm25_tokenizer"] = "identifier"
    baseline["peak_rss_mb"] = {"search": None}
    text = ev.format_report(ev.evaluate(QUESTIONS, [1, 3], ["keyword", "semantic"]), baseline)
    keyword, semantic = text.splitlines()[1:3]
    assert "0.123 -> 0.444" in keyword and "- -> 0.333" in keyword
    assert "- -> 0.333" in semantic
    assert "  bm25_tokenizer: 'identifier' -> 'simple'" in text
    assert "Peak RSS: - -> " in text


def test_side_by_side_report_with_the_same_settings(index):
    report = ev.evaluate(QUESTIONS, [1], ["keyword"])
    assert "Changed settings: none" in ev.format_report(report, report)


# --- command ----------------------------------------------------------------


@pytest.fixture
def run_eval(index, monkeypatch):
    monkeypatch.chdir(index.path)
    # setenv first, so monkeypatch also restores a value the command sets.
    monkeypatch.setenv("OPENCRANE_CONFIG", "")
    monkeypatch.delenv("OPENCRANE_CONFIG")
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    level = logging.getLogger().level
    questions = index.path / "q.yaml"
    questions.write_text("- query: first\n  expected: a\n- query: third\n  expected: c\n")
    yield lambda *args: CliRunner().invoke(main, ["eval", str(questions), *args])
    logging.getLogger().setLevel(level)


def test_command_measures_every_mode_by_default(run_eval, index):
    result = run_eval()
    assert result.exit_code == 0, result.output
    rows = [line.split()[0] for line in result.stdout.splitlines()[1:4]]
    assert rows == ["semantic", "keyword", "hybrid"]
    assert {kwargs["limit"] for _, kwargs in index.calls} == {1, 5, 10}
    assert logging.getLogger().level == logging.WARNING


def test_command_keeps_an_explicit_log_level(run_eval, monkeypatch):
    logging.getLogger().setLevel(logging.INFO)
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    assert run_eval("--mode", "keyword").exit_code == 0
    assert logging.getLogger().level == logging.INFO


def test_command_writes_json_and_compares_with_it(run_eval, index):
    report = index.path / "report.json"
    assert run_eval("--mode", "keyword", "--k", "1", "--json", str(report)).exit_code == 0
    assert list(json.loads(report.read_text())["runs"]) == ["keyword"]
    result = run_eval("--mode", "keyword", "--k", "1", "--baseline", str(report))
    assert result.exit_code == 0 and "0.500 -> 0.500" in result.stdout


def test_command_prints_only_json_to_stdout(run_eval):
    result = run_eval("--mode", "keyword", "--json", "-")
    assert json.loads(result.stdout)["question_count"] == 2


def test_command_rejects_a_baseline_without_a_text_report(run_eval, index):
    report = index.path / "report.json"
    report.write_text("{}")
    result = run_eval("--json", "-", "--baseline", str(report))
    assert result.exit_code == 1 and "Write the JSON to a file" in result.stderr


def test_command_checks_the_json_directory_before_it_searches(run_eval, index):
    result = run_eval("--json", str(index.path / "missing" / "report.json"))
    assert result.exit_code == 1 and "does not exist" in result.stderr
    assert index.calls == []


def test_command_fails_below_a_minimum(run_eval):
    assert run_eval("--mode", "keyword", "--min", "keyword.recall@5=1").exit_code == 0
    result = run_eval("--mode", "keyword", "--min", "keyword.recall@1=0.9")
    assert result.exit_code == 1
    assert "Below the minimum: keyword.recall@1: 0.500 is below 0.9" in result.stderr


def test_command_reports_an_error_before_it_searches(run_eval, index):
    result = run_eval("--min", "nonsense")
    assert result.exit_code == 1 and "Invalid threshold" in result.stderr
    assert index.calls == []


def test_command_passes_the_config_to_the_server(run_eval):
    import os

    assert run_eval("--mode", "keyword", "--config", "opencrane.config:OpenCraneConfig").exit_code == 0
    assert os.environ["OPENCRANE_CONFIG"] == "opencrane.config:OpenCraneConfig"
