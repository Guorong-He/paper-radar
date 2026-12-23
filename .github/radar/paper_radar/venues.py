def matches_preferred_venue(venue: str, preferred_venues) -> bool:
    normalized_venue = _normalize_venue(venue)
    venue_tokens = set(normalized_venue.split())
    for preferred in preferred_venues:
        normalized_preferred = _normalize_venue(preferred)
        if not normalized_preferred:
            continue
        if normalized_preferred in {"nature", "science", "cell"}:
            if normalized_venue == normalized_preferred:
                return True
            continue
        if _is_short_acronym(normalized_preferred):
            if normalized_preferred in venue_tokens:
                return True
            continue
        if normalized_preferred in normalized_venue:
            return True
    return False


def _normalize_venue(value: str) -> str:
    return " ".join((value or "").lower().replace("&", "and").split())


def _is_short_acronym(value: str) -> bool:
    return value.isalnum() and len(value) <= 5


def proceedings_link(url, track):
    from urllib.parse import urlsplit
    hosts = {
        "RSS": ("roboticsproceedings.org", "roboticsconference.org"),
        "CoRL": ("proceedings.mlr.press", "openreview.net"),
        "ICRA": ("ieeexplore.ieee.org",),
        "CVPR": ("openaccess.thecvf.com", "ieeexplore.ieee.org"),
        "ICCV": ("openaccess.thecvf.com", "ieeexplore.ieee.org"),
        "ECCV": ("link.springer.com", "eccv.ecva.net", "ecva.net"),
        "NeurIPS": ("proceedings.neurips.cc", "papers.nips.cc", "openreview.net"),
        "ICML": ("proceedings.mlr.press", "openreview.net"),
        "ICLR": ("openreview.net", "iclr.cc"),
    }
    link = urlsplit(url)
    return (link.scheme == "https" and (link.hostname or "").removeprefix("www.") in hosts.get(track, ())
            and len(link.path.strip("/")) >= 3 and "workshop" not in url.lower())


def conference_name(venue, tracks):
    import re
    normalized = re.sub(r"[^a-z0-9]+", " ", (venue or "").casefold()).strip()
    if re.search(r"\b(workshops?|tutorials?|demos?|abstracts?|posters?|companion|symposium|supplement|supplemental|findings|challenge|doctoral|extended abstracts?|short papers?|cvprw|iccvw|eccvw)\b", normalized):
        return ""
    for short, aliases in tracks.items():
        for alias in [short, *aliases]:
            key = re.sub(r"[^a-z0-9]+", " ", alias.casefold()).strip()
            if alias == short:
                rest = re.sub(r"\b(?:19|20)\d{2}\b|\b(?:proceedings|of|the|ieee|acm|main|track|conference)\b", "", normalized)
                if " ".join(rest.split()) == key:
                    return short
                continue
            if re.search(r"\b" + re.escape(key) + r"\b", normalized):
                return short
    return ""


def allowed_publication(venue, source, profile):
    if source == "arxiv":
        return True
    tracks = profile.get("conference_tracks")
    if not tracks:
        return not profile.get("preferred_venues") or matches_preferred_venue(venue or "", profile["preferred_venues"])
    journals = {_normalize_venue(v) for v in profile["preferred_venues"] if v not in tracks}
    return _normalize_venue(venue) in journals or bool(conference_name(venue, tracks))
