import os
from typing import Literal, Protocol

from ..schemas import Document, Extracted, ExtractedCost

Role = Literal["requirement", "offer"]


class Backend(Protocol):
    name: str
    model_revision: str
    prompt_hash: str | None

    def extract(self, doc: Document, role: Role) -> tuple[list[Extracted], dict | None]:
        """Return extracted items (with page + verbatim quote) and usage metadata."""
        ...

    def extract_costs(self, doc: Document) -> tuple[list[ExtractedCost], dict | None]:
        """Return price lines and stated totals, same evidence rules."""
        ...


def get_backend() -> Backend:
    name = os.environ.get("MODEL_BACKEND", "heuristic")
    if name == "heuristic":
        from .heuristic import HeuristicBackend
        return HeuristicBackend()
    if name in ("local", "cloud"):
        from .local import LocalBackend
        return LocalBackend(cloud=name == "cloud")
    # No silent fallback: an unknown or unavailable backend is an error.
    raise ValueError(f"unknown MODEL_BACKEND={name!r}; expected heuristic, local or cloud")
