"""A citation is accepted only if its quote is on the cited page of the cited document,
and any value the backend claims is actually written in that quote."""

import re

from .schemas import Document, SourceRef


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def _numbers(s: str) -> set[float]:
    return {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}


def verify(ref: SourceRef, docs: dict[str, Document], claimed_value: str | None = None) -> SourceRef:
    ref = ref.model_copy(update={"verified": False, "problem": None})  # a failed check never inherits "verified"
    doc = docs.get(ref.document_id)
    if doc is None:
        return ref.model_copy(update={"problem": "unknown document"})
    if not 1 <= ref.page <= len(doc.pages):
        return ref.model_copy(update={"problem": f"page {ref.page} out of range 1..{len(doc.pages)}"})
    quote = _norm(ref.quote)
    if not quote:
        return ref.model_copy(update={"problem": "empty quote"})
    if quote not in _norm(doc.pages[ref.page - 1].text):
        on = [p.page for p in doc.pages if quote in _norm(p.text)]
        why = f"quote is on page {on[0]}, not {ref.page}" if on else "quote not found in document"
        return ref.model_copy(update={"problem": why})
    if claimed_value and re.fullmatch(r"[\d.,]+", claimed_value):
        if float(claimed_value.replace(",", "")) not in _numbers(ref.quote):
            return ref.model_copy(update={"problem": f"value {claimed_value} not present in quote"})
    elif claimed_value and claimed_value.casefold() not in ("included", "excluded") and _norm(claimed_value) not in quote:
        return ref.model_copy(update={"problem": f"value {claimed_value!r} not present in quote"})
    return ref.model_copy(update={"verified": True, "problem": None})
