"""What an LLM endpoint supports: the features, how the editor detects them, and the node's check.

Each endpoint keeps a **feature table** (``[endpoints.<name>.features]`` in the profiles
file, ``llm.endpoints``): a feature is *supported* (``true``), *not supported* (``false``)
or *unknown* (left out). A file without the table has every feature unknown.

The endpoint editor fills the table from what costs nothing (:func:`detect_server`, and
an agent program's ``promptCapabilities`` read at its start), and the owner corrects it;
a value the owner set is named in the table's ``owner`` list, and detection never
changes it.

A node checks its settings against its endpoint when the graph opens and whenever its
Endpoint or one of these settings changes: a *not supported* setting left empty is greyed
out, and one that is set carries a warning on the card. When the node runs
(:func:`check_request`), a *not supported* setting is left out of the request, so the
call still runs; an *unknown* one is sent, and if the server refuses the
request the node names it (:func:`refusal_text`). Structured output is the exception:
not supported, the node asks for the *Schema* in the instructions instead
(``llm.structured``).

An agent program cannot get some of them whatever the table says: ACP carries no
sampling settings and no output format (:data:`AGENT_FIXED`).
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import ssl
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit

from haybale_agents.llm.structured import with_instructions

if TYPE_CHECKING:
    from haybale_agents.llm.backend import TextRequest
    from haybale_agents.llm.endpoints import LlmEndpoint

DETECT_TIMEOUT_S = 5.0
"""How long each question to a server's own API may take while detecting."""
_BODY_MAX = 4 * 1024 * 1024


@dataclass(frozen=True)
class Feature:
    """One feature an endpoint may support."""

    key: str
    """Its name in the file."""
    label: str
    """Its name in the editor and on a node's card."""
    field: str | None = None
    """The node setting that controls it, and the :class:`~haybale_agents.llm.backend.TextRequest`
    field of the same name unless :attr:`request_field` names another; ``None`` while no
    node setting uses it."""
    request_field: str | None = None
    """The request's field where the setting's name is not it: *Image input* turns on the
    *Image* inlet, whose picture the request carries as ``image``."""
    setting: str | None = None
    """The node setting's label where it differs from :attr:`label`."""
    wire: str | None = None
    """The request's name for it where it differs from :attr:`key`: a refusal may name it."""
    in_prompt: bool = False
    """Not supported, it is asked for in the instructions instead of left out."""

    @property
    def sent_field(self) -> str | None:
        """The :class:`~haybale_agents.llm.backend.TextRequest` field it controls."""
        return self.request_field or self.field

    @property
    def setting_label(self) -> str:
        """Its name on a node's panel and card."""
        return self.setting or self.label


FEATURES: tuple[Feature, ...] = (
    Feature("temperature", "Temperature", "temperature"),
    Feature("top_p", "Top P", "top_p"),
    Feature("max_tokens", "Max tokens", "max_tokens"),
    Feature("seed", "Seed", "seed"),
    Feature("stop", "Stop sequences", "stop"),
    Feature("reasoning_effort", "Reasoning effort", "reasoning_effort"),
    Feature(
        "structured_output",
        "Structured output",
        "schema",
        setting="Schema",
        wire="response_format",
        in_prompt=True,
    ),
    Feature("image_input", "Image input", "use_image", request_field="image", wire="image_url"),
    Feature("embeddings", "Embeddings"),
)
"""Every feature, in the editor's order."""

FEATURE_KEYS = frozenset(f.key for f in FEATURES)

AGENT_FIXED = frozenset(
    {
        "temperature",
        "top_p",
        "max_tokens",
        "seed",
        "stop",
        "reasoning_effort",
        "structured_output",
        "embeddings",
    }
)
"""What an agent program never supports: the agent protocol cannot carry it."""

AGENT_FIXED_WHY = "the agent protocol cannot carry it"

EDIT_PATH = "Agents editor → LLM endpoints → {label} → Edit → Features"


def feature(key: str) -> Feature:
    """Return the feature named ``key``.

    Raises:
        KeyError: No feature has that name.
    """
    for item in FEATURES:
        if item.key == key:
            return item
    raise KeyError(key)


# ----------------------------------------------------------------------
# The node's check
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Checked:
    """A request after its endpoint's check."""

    request: TextRequest
    """What is sent: the settings the endpoint does not support are left out."""
    warnings: tuple[str, ...] = ()
    """One line per setting left out, for the node's card."""
    unknown: tuple[str, ...] = ()
    """The keys of the settings sent although the endpoint may not support them."""


def check_request(endpoint: LlmEndpoint, request: TextRequest) -> Checked:
    """Check every setting of ``request`` that is set against ``endpoint``'s features."""
    changes: dict[str, Any] = {}
    warnings: list[str] = []
    unknown: list[str] = []
    for item in FEATURES:
        sent = item.sent_field
        if sent is None or getattr(request, sent) is None:
            continue
        supported = endpoint.supports(item.key)
        if supported is False:
            changes[sent] = None
            if item.in_prompt:
                changes["system"] = with_instructions(request.system, request.schema or {})
            warnings.append(left_out_text(endpoint, item))
        elif supported is None:
            unknown.append(item.key)
    return Checked(dataclasses.replace(request, **changes), tuple(warnings), tuple(unknown))


def left_out_text(endpoint: LlmEndpoint, item: Feature) -> str:
    """Return the card's warning for a setting ``endpoint`` does not support, so it is left out."""
    if item.in_prompt:
        return (
            f"{item.setting_label}: {endpoint.label} does not enforce it, so the node asks for it in "
            "the prompt and checks the answer"
        )
    return f"{item.setting_label}: {endpoint.label} does not support it, so it is not sent"


def refusal_text(endpoint: LlmEndpoint, unknown: Iterable[str], reason: str) -> str | None:
    """Return the error for a request the server refused while it carried ``unknown`` settings.

    Names the settings ``reason`` mentions, or else all of ``unknown``; ``None`` when no
    unknown setting was sent, so the refusal is not about one.
    """
    keys = list(unknown)
    if not keys:
        return None
    lowered = reason.lower()
    named = [k for k in keys if any(n.lower() in lowered for n in _names(feature(k)))] or keys
    labels = [feature(k).setting_label for k in named]
    them = "it" if len(labels) == 1 else "them"
    return (
        f"{', '.join(labels)}: {endpoint.label} refused the request ({reason}). If it does not support "
        f"{them}, remove {them} from the node, or mark {them} Not supported in the "
        f"{EDIT_PATH.format(label=endpoint.label)}"
    )


def _names(item: Feature) -> list[str]:
    """Return the names a server's refusal may call ``item`` by."""
    return [n for n in (item.key, item.label, item.setting, item.wire) if n]


# ----------------------------------------------------------------------
# Detection
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Detection:
    """What a detection found: the source in words, and a value per feature it could read."""

    source: str
    """Where the values come from, such as ``Ollama (qwen3:8b)``; empty when nothing was found."""
    values: Mapping[str, bool] = dataclasses.field(default_factory=dict)


NOTHING = Detection("")


def merged(features: Mapping[str, bool], owner: Iterable[str], detection: Detection) -> dict[str, bool]:
    """Return ``features`` with ``detection``'s values, except where the owner set a value.

    A feature detection cannot read keeps its value; one the owner set keeps theirs.
    """
    kept = set(owner)
    result = dict(features)
    for key, value in detection.values.items():
        if key not in kept:
            result[key] = value
    return result


def from_prompt_capabilities(capabilities: Any) -> Detection:
    """Return what an agent program's ``initialize`` answer says it takes in a prompt."""
    image = bool(getattr(capabilities, "image", False)) if capabilities is not None else False
    return Detection("the agent's start", {"image_input": image})


def detect_server(endpoint: LlmEndpoint, key: str | None = None) -> Detection:
    """Ask a server's own API what its model supports; it costs no tokens.

    OpenRouter (by its host) lists each model's parameters and input kinds; Ollama
    (``/api/show``) lists a model's abilities; LM Studio (``/api/v0/models``) gives its
    type. Any other server tells nothing: :data:`NOTHING`. ``key`` is sent as a bearer
    token, as the calls send it.
    """
    parts = urlsplit(endpoint.base_url)
    host = (parts.hostname or "").lower()
    headers = {"Accept": "application/json", "User-Agent": "haybale-agents"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if host == "openrouter.ai" or host.endswith(".openrouter.ai"):
        return _openrouter(endpoint, headers)
    root = endpoint.base_url
    if root.endswith("/v1"):
        root = root[: -len("/v1")]
    for detect in (_ollama, _lmstudio):
        found = detect(endpoint, root, headers)
        if found is not None:
            return found
    return NOTHING


def _openrouter(endpoint: LlmEndpoint, headers: dict[str, str]) -> Detection:
    listing = _json("GET", f"{endpoint.base_url}/models", headers)
    models = listing.get("data") if isinstance(listing, dict) else None
    for model in models or []:
        if not isinstance(model, dict) or model.get("id") != endpoint.model:
            continue
        params = {p for p in model.get("supported_parameters") or [] if isinstance(p, str)}
        modalities = (model.get("architecture") or {}).get("input_modalities") or []
        values = {
            "temperature": "temperature" in params,
            "top_p": "top_p" in params,
            "max_tokens": "max_tokens" in params,
            "seed": "seed" in params,
            "stop": "stop" in params,
            "reasoning_effort": "reasoning" in params,
            "structured_output": bool(params & {"structured_outputs", "response_format"}),
            "image_input": "image" in modalities,
        }
        return Detection(f"OpenRouter ({endpoint.model})", values)
    return NOTHING


def _ollama(endpoint: LlmEndpoint, root: str, headers: dict[str, str]) -> Detection | None:
    shown = _json("POST", f"{root}/api/show", headers, {"model": endpoint.model})
    if not isinstance(shown, dict) or not isinstance(shown.get("capabilities"), list):
        return None
    abilities = set(shown["capabilities"])
    values = {
        "image_input": "vision" in abilities,
        "reasoning_effort": "thinking" in abilities,
        "embeddings": "embedding" in abilities,
    }
    return Detection(f"Ollama ({endpoint.model})", values)


def _lmstudio(endpoint: LlmEndpoint, root: str, headers: dict[str, str]) -> Detection | None:
    shown = _json("GET", f"{root}/api/v0/models/{quote(endpoint.model, safe='')}", headers)
    kind = shown.get("type") if isinstance(shown, dict) else None
    if kind not in ("llm", "vlm", "embeddings"):
        return None
    values = {"image_input": kind == "vlm", "embeddings": kind == "embeddings"}
    return Detection(f"LM Studio ({endpoint.model})", values)


def _json(method: str, url: str, headers: dict[str, str], body: Any = None) -> Any:
    """Return the JSON a URL answers, or ``None`` for anything else: a detection never fails."""
    parts = urlsplit(url)
    if parts.scheme == "https":
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(
            parts.hostname or "", parts.port, timeout=DETECT_TIMEOUT_S, context=ssl.create_default_context()
        )
    else:
        conn = http.client.HTTPConnection(parts.hostname or "", parts.port, timeout=DETECT_TIMEOUT_S)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    sent = dict(headers)
    if data is not None:
        sent["Content-Type"] = "application/json"
    try:
        conn.request(
            method, parts.path + (f"?{parts.query}" if parts.query else ""), body=data, headers=sent
        )
        response = conn.getresponse()
        raw = response.read(_BODY_MAX)  # read before closing, so the server sees no reset
        if response.status != 200:
            return None
        return json.loads(raw.decode("utf-8", errors="replace"))
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        conn.close()
