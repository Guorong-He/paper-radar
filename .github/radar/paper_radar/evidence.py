"""Identity checks shared by intake, reserves, and release."""
import re
import unicodedata
from difflib import SequenceMatcher


def title_on_first_page(title: str, text: str) -> bool:
    """Require the ordered title near the start. Scattered words in body text do not count."""
    def compact(s):
        return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", s).casefold())

    needle, head = compact(title), compact(text[:2600])
    if not needle or not head:
        return False
    if needle in head:
        return True
    if len(needle) < 24:
        return False
    # Tolerate PDF ligatures, superscripts, line numbers and OCR noise.
    match = SequenceMatcher(None, needle, head, autojunk=False).find_longest_match()
    start = max(0, match.b - match.a)
    span = head[start:start + len(needle)]
    return SequenceMatcher(None, needle, span, autojunk=False).ratio() >= .90
