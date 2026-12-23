"""Safe, publisher-owned links used in exported reader-facing artifacts."""

import re

from .models import Paper


_DOI_URL_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)", re.IGNORECASE)
_SPRINGER_NATURE_ARTICLE = re.compile(r"^10\.1038/(s\d{4,}-\d{3}-\d{3,}-[a-z0-9]+)$", re.IGNORECASE)


def official_pdf_url(paper: Paper) -> str:
    """Return an explicit PDF link or a conservative official Nature fallback.

    A Crossref record can legitimately omit its ``link`` array even when a
    selected Nature-family paper was already validated from its public PDF.
    The fallback is restricted to the stable Springer Nature article DOI
    pattern, so it never substitutes an unapproved mirror or a guessed URL for
    an unrelated publisher.
    """

    if (paper.pdf_url or "").strip():
        return paper.pdf_url.strip()

    doi = _DOI_URL_PREFIX.sub("", (paper.doi or "").strip())
    match = _SPRINGER_NATURE_ARTICLE.fullmatch(doi)
    if not match:
        return ""
    return f"https://www.nature.com/articles/{match.group(1).lower()}.pdf"
