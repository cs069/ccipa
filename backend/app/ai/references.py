"""Validate fact-check references: they must be real, reachable, reasonably reliable URLs.

The AI is asked to cite sources, but a citation is only trusted after CCIPA itself has
confirmed that the URL resolves (through the SSRF-safe fetcher) and scored the publisher.
A SUPPORTED / PARTIALLY_SUPPORTED verdict with no reachable reference is downgraded to
UNCERTAIN, so it can never count towards passing the fact-check.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from app.ai.content import ClaimVerdict
from app.discovery.http import FetchError, SafeFetcher
from app.models.enums import FactCheckVerdict

# Higher is more reliable. Suffix match on the host name.
TRUSTED_SUFFIXES: dict[str, float] = {
    ".gov": 0.95,
    ".gov.uk": 0.95,
    ".gov.in": 0.95,
    ".gov.cn": 0.85,
    ".mil": 0.9,
    ".edu": 0.9,
    ".ac.uk": 0.9,
    ".ac.in": 0.9,
    ".edu.cn": 0.85,
    ".ac.cn": 0.85,
    ".int": 0.9,
    "who.int": 0.95,
    "un.org": 0.9,
    "nasa.gov": 0.98,
    "esa.int": 0.97,
    "noaa.gov": 0.97,
    "nih.gov": 0.97,
    "cdc.gov": 0.97,
    "nist.gov": 0.97,
    "nature.com": 0.95,
    "science.org": 0.95,
    "cell.com": 0.93,
    "pnas.org": 0.95,
    "sciencedirect.com": 0.88,
    "springer.com": 0.88,
    "wiley.com": 0.88,
    "arxiv.org": 0.75,
    "pubmed.ncbi.nlm.nih.gov": 0.95,
    "doi.org": 0.9,
    "britannica.com": 0.85,
    "wikipedia.org": 0.6,
    "nationalgeographic.com": 0.8,
    "smithsonianmag.com": 0.8,
    "si.edu": 0.9,
    "nhm.ac.uk": 0.9,
    "royalsociety.org": 0.92,
    "iop.org": 0.9,
    "bbc.co.uk": 0.7,
    "bbc.com": 0.7,
    "reuters.com": 0.72,
    "apnews.com": 0.72,
    "cas.cn": 0.85,
    "cma.gov.cn": 0.85,
}
DEFAULT_SCORE = 0.4
MIN_REFERENCE_SCORE = 0.6


def domain_score(url: str) -> float:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    best = DEFAULT_SCORE
    for suffix, score in TRUSTED_SUFFIXES.items():
        bare = suffix.lstrip(".")
        if host == bare or host.endswith("." + bare):
            best = max(best, score)
    return best


@dataclass
class ValidationReport:
    checked: int = 0
    reachable: int = 0
    downgraded: int = 0


def validate(
    verdicts: list[ClaimVerdict], fetcher: SafeFetcher | None, *, demo: bool = False
) -> ValidationReport:
    """Annotate each reference with reachable/score and downgrade unsupported positives."""
    report = ValidationReport()
    cache: dict[str, int | None] = {}
    for v in verdicts:
        good = 0
        for ref in v.references:
            url = str(ref.get("url") or "")
            report.checked += 1
            if demo or ref.get("demo"):
                ref.update(reachable=False, status=None, score=0.0, demo=True)
                continue
            if urlsplit(url).scheme not in ("http", "https"):
                ref.update(reachable=False, status=None, score=0.0, error="not an http(s) URL")
                continue
            if url not in cache:
                try:
                    cache[url] = fetcher.probe(url) if fetcher else None
                except FetchError as exc:
                    cache[url] = None
                    ref["error"] = str(exc)[:200]
            status = cache[url]
            ok = status is not None and status < 400
            score = domain_score(url)
            ref.update(reachable=ok, status=status, score=score)
            if ok:
                report.reachable += 1
                if score >= MIN_REFERENCE_SCORE:
                    good += 1
        positive = v.verdict in (FactCheckVerdict.SUPPORTED, FactCheckVerdict.PARTIALLY_SUPPORTED)
        if positive and good == 0 and not demo:
            v.explanation = (
                f"{v.explanation} [Downgraded by CCIPA: no reachable reference from a reliable "
                "publisher was found.]"
            )
            v.verdict = FactCheckVerdict.UNCERTAIN
            v.confidence = min(v.confidence, 0.5)
            report.downgraded += 1
    return report
