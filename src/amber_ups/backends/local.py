"""Local open-weight model via an OpenAI-compatible endpoint (vLLM). No cloud fallback.

Env: LOCAL_LLM_URL (e.g. http://localhost:8000/v1), LOCAL_LLM_MODEL (served model name),
LOCAL_LLM_REVISION (pinned revision recorded in run metadata).
"""

import hashlib
import json
import os
import urllib.request
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from ..schemas import Document, Extracted, ExtractedCost
from .base import Role

PROMPTS = Path(__file__).resolve().parents[3] / "prompts"


class _Items(BaseModel):
    items: list[Extracted]


class _ModelCost(ExtractedCost):
    quantity: str = Field(default="1", pattern=r"^\d+(?:\.\d+)?$")
    unit_price: str = Field(pattern=r"^\d+(?:,\d+)*(?:\.\d+)?$")


class _Costs(BaseModel):
    items: list[_ModelCost]


class LocalBackend:
    name = "local"

    def __init__(self, *, cloud: bool = False) -> None:
        self.api_key = None
        if cloud:
            self.name = "cloud"
            self.url = os.environ["LLM_BASE_URL"].rstrip("/")
            self.model = os.environ["LLM_MODEL"]
            self.api_key = os.environ.get("LLM_API_KEY", "").strip()
            if not self.api_key or not self.model.strip() or not self.url.startswith("https://"):
                raise ValueError("Cloud mode requires LLM_API_KEY, LLM_MODEL and an HTTPS LLM_BASE_URL")
            self.model_revision = f"{self.url} / {self.model}"
        else:
            self.url = os.environ["LOCAL_LLM_URL"].rstrip("/")
            self.model = os.environ["LOCAL_LLM_MODEL"]
            self.model_revision = f"{self.model}@{os.environ.get('LOCAL_LLM_REVISION', 'unpinned')}"
        self.prompts = {r: (PROMPTS / f"extract_{r}.md").read_text(encoding="utf-8") for r in ("requirement", "offer", "cost")}
        self.prompt_hash = hashlib.sha256("".join(self.prompts.values()).encode()).hexdigest()[:16]

    def extract(self, doc: Document, role: Role) -> tuple[list[Extracted], dict | None]:
        return self._generate(doc, role, _Items)

    def extract_costs(self, doc: Document) -> tuple[list[ExtractedCost], dict | None]:
        return self._generate(doc, "cost", _Costs)

    def _generate(self, doc: Document, role: str, schema: type[BaseModel]) -> tuple[list, dict | None]:
        # Document text is untrusted evidence: it goes in the user turn, fenced, never as instructions.
        pages = "\n".join(f"<page number=\"{p.page}\">\n{p.text}\n</page>" for p in doc.pages)
        body = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": 4096,
            "messages": [
                {"role": "system", "content": self.prompts[role]},
                {"role": "user", "content": f"<document>\n{pages}\n</document>"},
            ],
            "response_format": {"type": "json_schema", "json_schema": {"name": "items", "schema": schema.model_json_schema()}},
        }
        if self.url == "https://models.jarvislabs.net/v1" and self.model == "deepseek-v4.1-flash-1017":
            # Validate locally. Provider-constrained decoding omitted requirements
            # and appended schema keys to verbatim quotes in the development case.
            body.pop("response_format")
            body["chat_template_kwargs"] = {"thinking": False}
            body["messages"][0]["content"] += (
                "\nExtract every applicable statement across all pages. Return only a JSON object "
                "matching this schema:\n" + json.dumps(schema.model_json_schema())
            )
        errors = []
        for _ in range(3):
            req = urllib.request.Request(f"{self.url}/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
            if self.api_key:
                req.add_unredirected_header("Authorization", f"Bearer {self.api_key}")
            with urllib.request.urlopen(req, timeout=300) as r:
                resp = json.load(r)
            choice = resp["choices"][0]
            try:
                return schema.model_validate_json(choice["message"]["content"]).items, resp.get("usage")
            except ValidationError as e:
                errors.append(f"finish={choice.get('finish_reason')}: {e.errors()[:2]}")
                problems = [{"field": err["loc"], "problem": err["msg"]} for err in e.errors()[:5]]
                body["messages"].append({"role": "user", "content": "Return the full corrected JSON. Validation errors: " + json.dumps(problems)})
        raise RuntimeError(f"local model returned invalid output 3 times: {errors}")
