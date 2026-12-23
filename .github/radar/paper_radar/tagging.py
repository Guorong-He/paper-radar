import re
from functools import lru_cache
from typing import Any, Dict, Iterable, List

from .article_type import explicitly_self_described_review
from .models import Paper
from .venues import allowed_publication, conference_name


def enrich_papers(papers: Iterable[Paper], profile: Dict[str, Any]) -> List[Paper]:
    enriched = []
    aliases = {}
    for paper in papers:
        if paper.venue not in aliases:
            aliases[paper.venue] = conference_name(paper.venue, profile.get("conference_tracks", {}))
        track = aliases[paper.venue]
        if track:
            paper.venue = track
        haystack = f"{paper.title} {paper.abstract}".lower()
        paper.robot_type_tags = [
            tag
            for tag, keywords in profile["robot_type_keywords"].items()
            if any(_keyword_in_text(keyword, haystack) for keyword in keywords)
        ]
        paper.signal_groups = [
            group_name
            for group_name, keywords in profile["required_signal_groups"].items()
            if any(_keyword_in_text(keyword, haystack) for keyword in keywords)
        ]
        paper.paper_type = classify_paper_type(paper, profile, haystack)
        if profile.get("conference_tracks"):
            paper.raw = dict(paper.raw or {})
            paper.raw["paper_radar_scope"] = candidate_audit(paper, profile)["category"]
        enriched.append(paper)
    return enriched


def classify_paper_type(paper: Paper, profile: Dict[str, Any], haystack: str = "") -> str:
    """Classify only explicit embodied-system work as direct.

    Topic words such as "swarm", "reinforcement learning", and "bioinspired"
    describe methods or biological inspiration, not an embodied platform.  They
    must never convert a non-robotics paper into a direct recommendation.
    """

    text = _demonstrated_evidence_text(haystack or f"{paper.title} {paper.abstract}".lower())
    if _extended_evidence(profile, text)[0] or (_strict_platform_evidence(profile, text) and _embodied_task_evidence(profile, text)) or _independent_sensor_evidence(profile, text)[0]:
        return "direct"
    return "transferable"


def _extended_evidence(profile, text):
    for kind, model, task in (("biological_navigation", "biological_models", "navigation_mechanisms"),
                              ("device_experiment", "device_models", "device_tests")):
        systems = _matching_keywords(profile.get(model, []), text)
        if not systems:
            continue
        outcomes = _matching_keywords(profile.get(task, []), text)
        evidence = _matching_keywords(profile.get("mechanism_evidence", []), text)
        if outcomes and evidence:
            return kind, systems, outcomes, evidence
    return "", [], [], []


def passes_candidate_filter(paper: Paper, profile: Dict[str, Any]) -> bool:
    return candidate_audit(paper, profile)["accepted"]


def candidate_audit(paper: Paper, profile: Dict[str, Any]) -> Dict[str, Any]:
    """Return an inspectable, metadata-only semantic admission record.

    Apply the venue list and require platform/task, sensor/measurement or a
    demonstrated biological navigation or actuator mechanism. Final review
    independently checks the experimental evidence in the full paper.
    """

    haystack = f"{paper.title} {paper.abstract}".lower()
    excluded = _matching_keywords(profile.get("exclude_keywords", []), haystack)
    article_type = paper.raw.get("paper_radar_article_type", {}) if isinstance(paper.raw, dict) else {}
    primary_research_ok = (not isinstance(article_type, dict) or article_type.get("accepted", True)) and not explicitly_self_described_review(paper)
    evidence_text = _demonstrated_evidence_text(haystack)
    platform_evidence = _strict_platform_evidence(profile, evidence_text)
    task_evidence = _embodied_task_evidence(profile, evidence_text)
    sensor_ok, sensor_platform, sensor_task = _independent_sensor_evidence(profile, evidence_text)
    embodied_ok = bool(platform_evidence and task_evidence)
    # These domain words previously excluded geoscience records wholesale.
    # A concrete environmental sensor study is now in scope; unrelated domain
    # work sharing generic AI terms remains excluded.
    if sensor_ok:
        excluded = [word for word in excluded if word not in {"seafloor", "geoscience", "tectonic"}]
    venue_ok = allowed_publication(paper.venue, paper.source, profile)
    kind, systems, outcomes, evidence = _extended_evidence(profile, evidence_text)
    if not embodied_ok and kind:
        platform_evidence, task_evidence = systems, outcomes
        embodied_ok = True
    else:
        kind = ""
    accepted = bool(venue_ok and not excluded and primary_research_ok and (embodied_ok or sensor_ok))
    if not primary_research_ok:
        reason = "non_research_article_type"
    elif excluded:
        reason = "excluded_domain"
    elif not venue_ok:
        reason = "venue_not_allowed"
    elif not platform_evidence and not sensor_ok:
        reason = "missing_embodied_platform"
    elif not task_evidence and not sensor_ok:
        reason = "missing_embodied_task"
    elif sensor_ok and not embodied_ok:
        reason = "independent_sensor_and_sensing_task"
    else:
        reason = kind or "explicit_embodied_platform_and_task"
    return {
        "paper_id": f"{paper.source}:{paper.source_id}",
        "title": paper.title,
        "venue": paper.venue,
        "accepted": accepted,
        "category": ("direct_embodied" if embodied_ok else "independent_sensor") if accepted else "rejected",
        "evidence_route": kind or ("platform_task" if embodied_ok else "sensor_task"),
        "experimental_evidence": evidence,
        "platform_evidence": platform_evidence,
        "task_evidence": task_evidence,
        "sensor_platform_evidence": sensor_platform,
        "sensor_task_evidence": sensor_task,
        "excluded_keywords": excluded,
        "article_type": article_type.get("article_type", "") if isinstance(article_type, dict) else "",
        "reason": reason,
    }


def _strict_platform_evidence(profile: Dict[str, Any], haystack: str) -> List[str]:
    keywords = profile.get("strict_platform_keywords")
    if not keywords:
        # Small test/extension profiles written before the strict schema keep
        # the same two-evidence rule by treating their legacy platform group as
        # the explicit platform vocabulary.  The production profile always
        # provides `strict_platform_keywords`.
        keywords = profile.get("required_signal_groups", {}).get("platform", [])
    return _matching_keywords(keywords, haystack)


def _embodied_task_evidence(profile: Dict[str, Any], haystack: str) -> List[str]:
    keywords = profile.get("embodied_task_keywords")
    if not keywords:
        groups = profile.get("required_signal_groups", {})
        keywords = list(groups.get("perception", [])) + list(groups.get("robotics", []))
    return _matching_keywords(keywords, haystack)


def _independent_sensor_evidence(profile: Dict[str, Any], haystack: str) -> tuple[bool, List[str], List[str]]:
    platform = _matching_keywords(profile.get("independent_sensor_platform_keywords", []), haystack)
    task = _matching_keywords(profile.get("independent_sensor_task_keywords", []), haystack)
    return bool(platform and task), platform, task


def _demonstrated_evidence_text(text: str) -> str:
    """Ignore closing application forecasts when requiring a demonstrated system.

    A physical-science paper can mention robotics or sensors only in a final
    list of possible applications.  Those words are not evidence that the
    study built a robot or measured a sensing task.  Earlier concrete methods
    and results remain available for admission.
    """

    forecast = re.compile(
        r"\b(?:suggest(?:s|ed)?|offer(?:s|ed)?|open(?:s|ed)?)\b"
        r"[^.!?]{0,80}\b(?:potential|opportunities|applications)\b"
        r"|\bpotential applications?\s+(?:for|in)\b",
        re.IGNORECASE,
    )
    sentences = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(sentence for sentence in sentences if not forecast.search(sentence))


def _matching_keywords(keywords: Iterable[str], haystack: str) -> List[str]:
    return [keyword for keyword in keywords if _keyword_in_text(keyword, haystack)]


@lru_cache(maxsize=1024)
def _normalized(text: str) -> str:
    return " ".join((text or "").lower().split())


def _keyword_in_text(keyword: str, haystack: str) -> bool:
    needle = _normalized(keyword)
    text = _normalized(haystack)
    if not needle or needle not in text:
        return False
    if len(needle) <= 3 or " " not in needle:
        return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", text) is not None
    return True
