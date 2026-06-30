from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

CODEX_ROOT = Path(__file__).resolve().parents[1]
PIPELINE_PATH = CODEX_ROOT / "scripts" / "ars_codex_pubmed_pipeline.py"
FIXTURE = CODEX_ROOT / "tests" / "fixtures" / "pubmed_efetch_sample.xml"


def _load_pipeline():
    spec = importlib.util.spec_from_file_location(
        "ars_codex_pubmed_pipeline", PIPELINE_PATH
    )
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    # Register before exec so dataclasses can resolve the module for asdict().
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def pipeline():
    return _load_pipeline()


@pytest.fixture(scope="module")
def xml_text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# parse + extract
# --------------------------------------------------------------------------- #
def test_parse_returns_each_article(pipeline, xml_text):
    elements = pipeline.parse(xml_text)
    assert len(elements) == 3


def test_parse_rejects_empty_payload(pipeline):
    with pytest.raises(pipeline.PipelineError):
        pipeline.parse("   ")


def test_parse_rejects_malformed_xml(pipeline):
    with pytest.raises(pipeline.PipelineError):
        pipeline.parse("<PubmedArticleSet><PubmedArticle></PubmedArticleS")


def test_parse_accepts_single_article_root(pipeline, xml_text):
    single = (
        "<PubmedArticle><MedlineCitation><PMID>1</PMID>"
        "<Article><ArticleTitle>x</ArticleTitle></Article>"
        "</MedlineCitation></PubmedArticle>"
    )
    assert len(pipeline.parse(single)) == 1


def test_extract_normalizes_first_article(pipeline, xml_text):
    articles = pipeline.extract(pipeline.parse(xml_text))
    first = articles[0]
    assert first.pmid == "38000001"
    assert first.title.startswith("Artificial intelligence adoption")
    assert first.journal == "Studies in Higher Education"
    assert first.year == 2024
    assert first.authors == ["Chen Wei", "Garcia Maria"]
    assert first.doi == "10.1080/03075079.2024.0001"
    assert "Universities" in first.mesh_terms
    assert first.has_abstract is True
    # Multi-section abstracts are concatenated.
    assert "Adoption is uneven" in first.abstract


def test_extract_handles_medline_date_and_missing_abstract(pipeline, xml_text):
    articles = pipeline.extract(pipeline.parse(xml_text))
    third = next(a for a in articles if a.pmid == "37000003")
    # "2023 Winter" MedlineDate resolves to 2023.
    assert third.year == 2023
    assert third.has_abstract is False
    assert third.abstract == ""
    assert third.doi is None
    assert third.mesh_terms == []


# --------------------------------------------------------------------------- #
# metrics
# --------------------------------------------------------------------------- #
def test_metrics_counts_and_distributions(pipeline, xml_text):
    computed = pipeline.metrics(pipeline.extract(pipeline.parse(xml_text)))
    assert computed["total_articles"] == 3
    assert computed["year_range"] == {"min": 2023, "max": 2024}
    assert computed["articles_per_year"] == {"2023": 1, "2024": 2}
    # 2 of 3 articles have abstracts.
    assert computed["abstract_coverage"] == {"count": 2, "pct": 66.7}
    assert computed["doi_coverage"] == {"count": 2, "pct": 66.7}
    # Authors: 2 + 3 + 1 = 6, mean 2.0
    assert computed["mean_authors_per_article"] == 2.0


def test_metrics_top_author_ranking_is_deterministic(pipeline, xml_text):
    computed = pipeline.metrics(pipeline.extract(pipeline.parse(xml_text)))
    top = computed["top_authors"]
    # Chen Wei and Garcia Maria both appear twice; tie broken alphabetically.
    assert top[0] == {"name": "Chen Wei", "count": 2}
    assert top[1] == {"name": "Garcia Maria", "count": 2}
    journals = {row["name"]: row["count"] for row in computed["top_journals"]}
    assert journals["Studies in Higher Education"] == 2


def test_metrics_on_empty_corpus(pipeline):
    computed = pipeline.metrics([])
    assert computed["total_articles"] == 0
    assert computed["year_range"] == {"min": None, "max": None}
    assert computed["mean_authors_per_article"] == 0.0
    assert computed["top_authors"] == []


# --------------------------------------------------------------------------- #
# report + analysis
# --------------------------------------------------------------------------- #
def test_report_renders_markdown_sections(pipeline, xml_text):
    articles = pipeline.extract(pipeline.parse(xml_text))
    computed = pipeline.metrics(articles)
    rendered = pipeline.report("AI higher education", articles, computed)
    assert rendered.startswith("# PubMed Corpus Report")
    assert "`AI higher education`" in rendered
    assert "## Top journals" in rendered
    assert "Studies in Higher Education (2)" in rendered
    assert "2024: 2" in rendered


def test_analysis_flags_low_coverage_and_concentration(pipeline, xml_text):
    computed = pipeline.metrics(pipeline.extract(pipeline.parse(xml_text)))
    insights = pipeline.analysis(computed)
    flags = " ".join(insights["data_quality_flags"])
    assert "abstract" in flags  # 66.7% < 80% triggers the flag
    assert "DOI" in flags
    obs = " ".join(insights["observations"])
    # 2/3 articles in one journal -> concentration observation.
    assert "Studies in Higher Education" in obs


def test_analysis_empty_corpus(pipeline):
    insights = pipeline.analysis(pipeline.metrics([]))
    assert insights["recency_trend"] == "n/a"
    assert insights["observations"]


def test_analysis_recency_trend_rising(pipeline):
    computed = {
        "total_articles": 4,
        "articles_per_year": {"2018": 1, "2024": 3},
        "year_range": {"min": 2018, "max": 2024},
        "abstract_coverage": {"count": 4, "pct": 100.0},
        "doi_coverage": {"count": 4, "pct": 100.0},
        "top_journals": [],
        "top_authors": [],
    }
    insights = pipeline.analysis(computed)
    assert insights["recency_trend"] == "rising"


# --------------------------------------------------------------------------- #
# orchestration + CLI
# --------------------------------------------------------------------------- #
def test_run_pipeline_with_injected_fetcher(pipeline, xml_text):
    result = pipeline.run_pipeline(query="demo", fetcher=lambda: xml_text)
    assert result["query"] == "demo"
    assert len(result["articles"]) == 3
    assert result["metrics"]["total_articles"] == 3
    assert result["report_markdown"].startswith("# PubMed Corpus Report")
    assert "recency_trend" in result["analysis"]


def test_run_pipeline_requires_an_input_source(pipeline):
    with pytest.raises(pipeline.PipelineError):
        pipeline.run_pipeline()


def test_cli_json_from_input_xml(tmp_path):
    out = tmp_path / "result.json"
    result = subprocess.run(
        [
            sys.executable,
            str(PIPELINE_PATH),
            "--input-xml",
            str(FIXTURE),
            "--format",
            "json",
            "--output",
            str(out),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["metrics"]["total_articles"] == 3


def test_cli_markdown_to_stdout(xml_text):
    result = subprocess.run(
        [
            sys.executable,
            str(PIPELINE_PATH),
            "--input-xml",
            str(FIXTURE),
            "--format",
            "md",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.startswith("# PubMed Corpus Report")


def test_cli_requires_query_or_input(pipeline):
    result = subprocess.run(
        [sys.executable, str(PIPELINE_PATH)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "provide a query" in result.stderr
