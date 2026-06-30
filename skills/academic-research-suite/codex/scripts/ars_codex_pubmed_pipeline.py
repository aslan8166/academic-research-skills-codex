#!/usr/bin/env python3
"""PubMed corpus pipeline for the ARS Codex package.

Runs a deterministic six-stage pipeline over a PubMed query:

    fetch -> parse -> extract -> metrics -> report -> analysis

Each stage is a pure function with explicit inputs and outputs so that the
stages can be tested in isolation against XML fixtures. Only the ``fetch``
stage touches the network; it talks to the public NCBI E-utilities API using
the Python standard library (no third-party dependencies). Tests and offline
runs bypass the network by supplying raw efetch XML directly.

The pipeline is read-only with respect to PubMed and writes output only when an
explicit ``--output`` path is given.

CLI examples::

    # Live query against PubMed
    python3 ars_codex_pubmed_pipeline.py "AI governance higher education" --retmax 50

    # Offline run from a saved efetch XML payload
    python3 ars_codex_pubmed_pipeline.py --input-xml corpus.xml --format md
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
DEFAULT_TOOL = "ars-codex-pubmed-pipeline"
USER_AGENT = f"{DEFAULT_TOOL}/1.0 (+https://github.com/Imbad0202/academic-research-skills-codex)"

# How many top-ranked entries each "top N" metric keeps.
TOP_N = 10


class PipelineError(RuntimeError):
    """Raised when a stage cannot complete (network, empty input, bad XML)."""


@dataclass
class Article:
    """A single normalized PubMed record produced by the extract stage."""

    pmid: str
    title: str
    journal: str
    year: int | None
    authors: list[str] = field(default_factory=list)
    doi: str | None = None
    publication_types: list[str] = field(default_factory=list)
    mesh_terms: list[str] = field(default_factory=list)
    has_abstract: bool = False
    abstract: str = ""


# --------------------------------------------------------------------------- #
# Stage 1: fetch
# --------------------------------------------------------------------------- #
def _eutils_get(endpoint: str, params: dict[str, str], timeout: float) -> bytes:
    query = urllib.parse.urlencode(params)
    url = f"{EUTILS_BASE}/{endpoint}?{query}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except OSError as exc:  # URLError, timeouts, connection resets, etc.
        raise PipelineError(f"PubMed request failed for {endpoint}: {exc}") from exc


def _common_params(api_key: str | None, email: str | None) -> dict[str, str]:
    params = {"tool": DEFAULT_TOOL}
    if api_key:
        params["api_key"] = api_key
    if email:
        params["email"] = email
    return params


def search_pmids(
    query: str,
    retmax: int,
    *,
    api_key: str | None = None,
    email: str | None = None,
    timeout: float = 30.0,
) -> list[str]:
    """Resolve a query string to a list of PMIDs via esearch."""
    if not query.strip():
        raise PipelineError("query must be a non-empty string")
    params = _common_params(api_key, email)
    params.update(
        {
            "db": "pubmed",
            "term": query,
            "retmax": str(max(0, retmax)),
            "retmode": "json",
        }
    )
    raw = _eutils_get("esearch.fcgi", params, timeout)
    try:
        payload = json.loads(raw.decode("utf-8"))
        return list(payload["esearchresult"]["idlist"])
    except (ValueError, KeyError) as exc:
        raise PipelineError(f"could not parse esearch response: {exc}") from exc


def fetch(
    query: str,
    retmax: int = 20,
    *,
    api_key: str | None = None,
    email: str | None = None,
    timeout: float = 30.0,
) -> str:
    """Fetch efetch XML for a query. Returns the raw XML payload as text.

    This is the only stage that performs network I/O. It is split from
    ``search_pmids`` so that callers can supply their own PMID list, and from
    ``parse`` so that offline runs can skip it entirely.
    """
    pmids = search_pmids(
        query, retmax, api_key=api_key, email=email, timeout=timeout
    )
    if not pmids:
        # Empty efetch input would be ambiguous; return an empty article set.
        return "<PubmedArticleSet></PubmedArticleSet>"
    params = _common_params(api_key, email)
    params.update(
        {
            "db": "pubmed",
            "id": ",".join(pmids),
            "rettype": "abstract",
            "retmode": "xml",
        }
    )
    raw = _eutils_get("efetch.fcgi", params, timeout)
    return raw.decode("utf-8")


# --------------------------------------------------------------------------- #
# Stage 2: parse
# --------------------------------------------------------------------------- #
def parse(xml_text: str) -> list[ET.Element]:
    """Parse efetch XML into a list of ``<PubmedArticle>`` elements."""
    if not xml_text or not xml_text.strip():
        raise PipelineError("empty XML payload")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise PipelineError(f"malformed efetch XML: {exc}") from exc
    # efetch may return <PubmedArticleSet> as the root or be handed a single
    # <PubmedArticle>; support both.
    if root.tag == "PubmedArticle":
        return [root]
    return list(root.findall("PubmedArticle"))


# --------------------------------------------------------------------------- #
# Stage 3: extract
# --------------------------------------------------------------------------- #
def _text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return "".join(element.itertext()).strip()


def _extract_year(article: ET.Element) -> int | None:
    pub_date = article.find(".//Journal/JournalIssue/PubDate")
    if pub_date is None:
        return None
    year_el = pub_date.find("Year")
    if year_el is not None and (year_el.text or "").strip().isdigit():
        return int(year_el.text.strip())
    # MedlineDate carries free-form strings such as "2023 Winter" or
    # "2019-2020"; take the first four-digit run as the publication year.
    medline = _text(pub_date.find("MedlineDate"))
    digits = ""
    for char in medline:
        if char.isdigit():
            digits += char
            if len(digits) == 4:
                return int(digits)
        else:
            digits = ""
    return None


def _extract_authors(article: ET.Element) -> list[str]:
    authors: list[str] = []
    for author in article.findall(".//AuthorList/Author"):
        last = _text(author.find("LastName"))
        fore = _text(author.find("ForeName"))
        collective = _text(author.find("CollectiveName"))
        if last and fore:
            authors.append(f"{last} {fore}")
        elif last:
            authors.append(last)
        elif collective:
            authors.append(collective)
    return authors


def _extract_doi(article: ET.Element) -> str | None:
    for eloc in article.findall(".//ELocationID"):
        if eloc.get("EIdType") == "doi" and (eloc.text or "").strip():
            return eloc.text.strip()
    return None


def extract(elements: Iterable[ET.Element]) -> list[Article]:
    """Normalize parsed elements into :class:`Article` records."""
    articles: list[Article] = []
    for element in elements:
        citation = element.find("MedlineCitation")
        if citation is None:
            continue
        art = citation.find("Article")
        if art is None:
            continue
        abstract_parts = [
            _text(node) for node in art.findall(".//Abstract/AbstractText")
        ]
        abstract = " ".join(part for part in abstract_parts if part)
        articles.append(
            Article(
                pmid=_text(citation.find("PMID")),
                title=_text(art.find("ArticleTitle")),
                journal=_text(art.find(".//Journal/Title")),
                year=_extract_year(art),
                authors=_extract_authors(art),
                doi=_extract_doi(art),
                publication_types=[
                    _text(node)
                    for node in art.findall(".//PublicationTypeList/PublicationType")
                    if _text(node)
                ],
                mesh_terms=[
                    _text(node)
                    for node in citation.findall(".//MeshHeadingList/MeshHeading/DescriptorName")
                    if _text(node)
                ],
                has_abstract=bool(abstract),
                abstract=abstract,
            )
        )
    return articles


# --------------------------------------------------------------------------- #
# Stage 4: metrics
# --------------------------------------------------------------------------- #
def _ranked(counter: Counter[str], limit: int = TOP_N) -> list[dict[str, Any]]:
    # Sort by descending count, then by label for stable, deterministic output.
    items = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"name": name, "count": count} for name, count in items[:limit]]


def metrics(articles: list[Article]) -> dict[str, Any]:
    """Compute descriptive metrics over the extracted corpus."""
    total = len(articles)
    years = [a.year for a in articles if a.year is not None]
    author_counts: Counter[str] = Counter()
    journal_counts: Counter[str] = Counter()
    mesh_counts: Counter[str] = Counter()
    type_counts: Counter[str] = Counter()
    year_counts: Counter[str] = Counter()
    authors_per_paper: list[int] = []
    with_abstract = 0
    with_doi = 0

    for article in articles:
        authors_per_paper.append(len(article.authors))
        author_counts.update(article.authors)
        if article.journal:
            journal_counts.update([article.journal])
        mesh_counts.update(article.mesh_terms)
        type_counts.update(article.publication_types)
        if article.year is not None:
            year_counts.update([str(article.year)])
        if article.has_abstract:
            with_abstract += 1
        if article.doi:
            with_doi += 1

    mean_authors = (
        round(sum(authors_per_paper) / total, 2) if total else 0.0
    )
    return {
        "total_articles": total,
        "year_range": {
            "min": min(years) if years else None,
            "max": max(years) if years else None,
        },
        "articles_per_year": dict(sorted(year_counts.items())),
        "abstract_coverage": {
            "count": with_abstract,
            "pct": round(100 * with_abstract / total, 1) if total else 0.0,
        },
        "doi_coverage": {
            "count": with_doi,
            "pct": round(100 * with_doi / total, 1) if total else 0.0,
        },
        "mean_authors_per_article": mean_authors,
        "unique_authors": len(author_counts),
        "unique_journals": len(journal_counts),
        "top_authors": _ranked(author_counts),
        "top_journals": _ranked(journal_counts),
        "top_mesh_terms": _ranked(mesh_counts),
        "publication_types": _ranked(type_counts),
    }


# --------------------------------------------------------------------------- #
# Stage 5: report
# --------------------------------------------------------------------------- #
def _format_ranked(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "  _(none)_"
    return "\n".join(f"  - {row['name']} ({row['count']})" for row in rows)


def report(query: str, articles: list[Article], computed: dict[str, Any]) -> str:
    """Render a human-readable Markdown report from metrics."""
    yr = computed["year_range"]
    span = (
        f"{yr['min']}–{yr['max']}"
        if yr["min"] is not None and yr["max"] is not None
        else "n/a"
    )
    lines = [
        "# PubMed Corpus Report",
        "",
        f"- **Query:** `{query}`" if query else "- **Query:** _(offline XML input)_",
        f"- **Articles:** {computed['total_articles']}",
        f"- **Year range:** {span}",
        f"- **Abstract coverage:** {computed['abstract_coverage']['count']} "
        f"({computed['abstract_coverage']['pct']}%)",
        f"- **DOI coverage:** {computed['doi_coverage']['count']} "
        f"({computed['doi_coverage']['pct']}%)",
        f"- **Mean authors/article:** {computed['mean_authors_per_article']}",
        f"- **Unique authors:** {computed['unique_authors']}",
        f"- **Unique journals:** {computed['unique_journals']}",
        "",
        "## Articles per year",
        "",
    ]
    if computed["articles_per_year"]:
        for year, count in computed["articles_per_year"].items():
            lines.append(f"- {year}: {count}")
    else:
        lines.append("- _(no dated articles)_")
    lines += [
        "",
        "## Top journals",
        _format_ranked(computed["top_journals"]),
        "",
        "## Top authors",
        _format_ranked(computed["top_authors"]),
        "",
        "## Top MeSH terms",
        _format_ranked(computed["top_mesh_terms"]),
        "",
        "## Publication types",
        _format_ranked(computed["publication_types"]),
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Stage 6: analysis
# --------------------------------------------------------------------------- #
def analysis(computed: dict[str, Any]) -> dict[str, Any]:
    """Derive qualitative observations and data-quality flags from metrics.

    The analysis stage is intentionally conservative: it surfaces patterns and
    gaps that a researcher should verify, and never invents support that the
    metrics do not contain.
    """
    observations: list[str] = []
    gaps: list[str] = []
    total = computed["total_articles"]

    if total == 0:
        return {
            "observations": ["The corpus is empty; nothing to analyze."],
            "data_quality_flags": ["No articles were returned for this query."],
            "recency_trend": "n/a",
        }

    per_year = {int(y): c for y, c in computed["articles_per_year"].items()}
    recency_trend = "n/a"
    if len(per_year) >= 2:
        ordered = sorted(per_year.items())
        first_half = ordered[: len(ordered) // 2]
        second_half = ordered[len(ordered) // 2:]
        early = sum(c for _, c in first_half)
        late = sum(c for _, c in second_half)
        if late > early:
            recency_trend = "rising"
            observations.append(
                "Publication volume is concentrated in more recent years, "
                "suggesting a growing or emerging literature."
            )
        elif late < early:
            recency_trend = "declining"
            observations.append(
                "Publication volume is concentrated in earlier years, "
                "suggesting a maturing or cooling literature."
            )
        else:
            recency_trend = "flat"

    top_journals = computed["top_journals"]
    if top_journals:
        lead = top_journals[0]
        concentration = lead["count"] / total
        if concentration >= 0.5:
            observations.append(
                f"Coverage is concentrated in '{lead['name']}' "
                f"({lead['count']}/{total} articles); consider broadening sources."
            )

    top_authors = computed["top_authors"]
    if top_authors and top_authors[0]["count"] >= 3:
        observations.append(
            f"'{top_authors[0]['name']}' is a recurring author "
            f"({top_authors[0]['count']} articles) and may anchor this subfield."
        )

    abstract_pct = computed["abstract_coverage"]["pct"]
    if abstract_pct < 80:
        gaps.append(
            f"Only {abstract_pct}% of articles carry an abstract; "
            "screening on title alone may be required for the remainder."
        )
    doi_pct = computed["doi_coverage"]["pct"]
    if doi_pct < 80:
        gaps.append(
            f"Only {doi_pct}% of articles expose a DOI; "
            "linking to full text may need manual resolution."
        )
    if computed["year_range"]["min"] is None:
        gaps.append("No publication years could be parsed for any article.")

    if not observations:
        observations.append(
            "No dominant journal, author, or temporal pattern stands out; "
            "the corpus looks evenly distributed."
        )
    return {
        "observations": observations,
        "data_quality_flags": gaps,
        "recency_trend": recency_trend,
    }


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def run_pipeline(
    *,
    query: str = "",
    retmax: int = 20,
    xml_text: str | None = None,
    fetcher: Callable[[], str] | None = None,
    api_key: str | None = None,
    email: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Run the full fetch -> ... -> analysis pipeline.

    Provide exactly one input source: a live ``query``, pre-fetched
    ``xml_text``, or a ``fetcher`` callable (used by tests to inject fixtures).
    """
    if fetcher is not None:
        xml_text = fetcher()
    elif xml_text is None:
        if not query.strip():
            raise PipelineError("provide a query, xml_text, or fetcher")
        xml_text = fetch(
            query, retmax, api_key=api_key, email=email, timeout=timeout
        )

    elements = parse(xml_text)
    articles = extract(elements)
    computed = metrics(articles)
    rendered = report(query, articles, computed)
    insights = analysis(computed)
    return {
        "query": query,
        "articles": [asdict(article) for article in articles],
        "metrics": computed,
        "report_markdown": rendered,
        "analysis": insights,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "query", nargs="?", default="", help="PubMed query string"
    )
    parser.add_argument(
        "--retmax", type=int, default=20, help="Maximum records to fetch (default 20)"
    )
    parser.add_argument(
        "--input-xml",
        type=Path,
        help="Read efetch XML from this file instead of querying PubMed",
    )
    parser.add_argument(
        "--format",
        choices=("json", "md"),
        default="json",
        help="Output format: full JSON result or the Markdown report (default json)",
    )
    parser.add_argument(
        "--output", type=Path, help="Write output to this path instead of stdout"
    )
    parser.add_argument("--api-key", help="NCBI E-utilities API key (optional)")
    parser.add_argument("--email", help="Contact email for NCBI etiquette (optional)")
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="Network timeout in seconds"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    if not args.query and not args.input_xml:
        print("error: provide a query or --input-xml", file=sys.stderr)
        return 2
    try:
        xml_text = (
            args.input_xml.read_text(encoding="utf-8") if args.input_xml else None
        )
        result = run_pipeline(
            query=args.query,
            retmax=args.retmax,
            xml_text=xml_text,
            api_key=args.api_key,
            email=args.email,
            timeout=args.timeout,
        )
    except PipelineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    payload = (
        result["report_markdown"]
        if args.format == "md"
        else json.dumps(result, indent=2, sort_keys=True)
    )
    if args.output:
        args.output.write_text(payload + "\n", encoding="utf-8")
        print(f"wrote {args.format} output to {args.output}", file=sys.stderr)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
