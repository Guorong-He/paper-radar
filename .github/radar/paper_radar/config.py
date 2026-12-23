import json
import os
from pathlib import Path
from typing import Any, Dict


DEFAULT_PROFILE_PATH = Path("config/profile.json")
ISSUE_OVERRIDE_FIELDS = {
    "tier1_target",
    "tier2_min",
    "tier2_max",
    "preprint_min",
    "preprint_max",
}


def load_profile(path: str = str(DEFAULT_PROFILE_PATH)) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        profile = json.load(fh)
    if Path(path).resolve() != DEFAULT_PROFILE_PATH.resolve():
        return profile

    issue_date = (os.getenv("PAPER_RADAR_RUN_DATE") or "").strip()
    if not issue_date or os.getenv("PAPER_RADAR_ENABLE_ISSUE_PROFILE_OVERRIDE") != "1":
        return profile
    override_path = Path("data") / "issues" / issue_date / "profile-override.json"
    if not override_path.is_file():
        return profile
    with open(override_path, "r", encoding="utf-8") as fh:
        override = json.load(fh)
    _apply_issue_tier_override(profile, override, issue_date, override_path)
    return profile


def _apply_issue_tier_override(
    profile: Dict[str, Any],
    override: object,
    issue_date: str,
    override_path: Path,
) -> None:
    """Apply a narrowly scoped, durable tier mix for one approved issue.

    The override intentionally cannot alter venues, relevance, recovery, or
    asset gates. It only permits a user-approved exact Tier 1/Tier 2/preprint
    composition when an issue needs a higher-tier substitution.
    """
    if not isinstance(override, dict):
        raise ValueError(f"Issue profile override must be a JSON object: {override_path}")
    allowed_top_level = {"schema_version", "issue_date", "selection", "reason"}
    unknown_top_level = set(override) - allowed_top_level
    if unknown_top_level:
        raise ValueError(
            f"Issue profile override has unsupported fields: {sorted(unknown_top_level)}"
        )
    if override.get("schema_version") != 1:
        raise ValueError(f"Issue profile override requires schema_version=1: {override_path}")
    if override.get("issue_date") != issue_date:
        raise ValueError(
            f"Issue profile override date does not match {issue_date}: {override_path}"
        )
    selection = override.get("selection")
    if not isinstance(selection, dict) or set(selection) != ISSUE_OVERRIDE_FIELDS:
        raise ValueError(
            "Issue profile override selection must contain exactly "
            f"{sorted(ISSUE_OVERRIDE_FIELDS)}: {override_path}"
        )
    if any(type(value) is not int or value < 0 for value in selection.values()):
        raise ValueError(f"Issue profile override tier values must be non-negative integers: {override_path}")
    if selection["tier2_min"] > selection["tier2_max"]:
        raise ValueError(f"Issue profile override has tier2_min > tier2_max: {override_path}")
    if selection["preprint_min"] > selection["preprint_max"]:
        raise ValueError(f"Issue profile override has preprint_min > preprint_max: {override_path}")

    target_count = profile.get("selection", {}).get("target_count")
    lower_total = selection["tier1_target"] + selection["tier2_min"] + selection["preprint_min"]
    upper_total = selection["tier1_target"] + selection["tier2_max"] + selection["preprint_max"]
    if lower_total != target_count or upper_total != target_count:
        raise ValueError(
            f"Issue profile override must define an exact {target_count}-paper mix: {override_path}"
        )
    profile["selection"].update(selection)

