"""Embeddings from a server endpoint: which endpoints may answer, and the errors that say why not.

An embedding comes from a **server** endpoint whose model is an embedding model (Ollama's
``nomic-embed-text``, OpenAI's ``text-embedding-3-small``, …), through its
``/v1/embeddings``. A chat model does not embed, so embeddings usually need an endpoint of
their own beside the chat one. An agent program never embeds: the agent protocol cannot
carry it.

The endpoint's ``embeddings`` feature (``llm.capabilities``) decides: *not supported*
fails before any call; *unknown* is tried, and a refusal names the feature and where to
mark it.
"""

from __future__ import annotations

from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.backend import LlmError
from haybale_agents.llm.capabilities import EDIT_PATH
from haybale_agents.llm.endpoints import LlmEndpoint, load_endpoints

FEATURE = "embeddings"


def embeds(endpoint: LlmEndpoint) -> bool:
    """Return whether ``endpoint`` may give embeddings: a server not marked *not supported*."""
    return not endpoint.is_agent and endpoint.supports(FEATURE) is not False


def why_not(endpoint: LlmEndpoint) -> str | None:
    """Return why ``endpoint`` gives no embeddings, or ``None`` when it may."""
    if endpoint.is_agent:
        return (
            f"{endpoint.label} is an agent program, and an agent program gives no embeddings: pick a "
            "server endpoint whose model is an embedding model"
        )
    if endpoint.supports(FEATURE) is False:
        return (
            f"{endpoint.label}: its model {endpoint.model!r} gives no embeddings. Pick an endpoint whose "
            "model is an embedding model (add one under LLM endpoints in the Agents editor), or, if it "
            f"does embed, mark Embeddings Yes in the {EDIT_PATH.format(label=endpoint.label)}"
        )
    return None


def check(endpoint: LlmEndpoint) -> None:
    """Fail when ``endpoint`` gives no embeddings.

    Raises:
        LlmError: An agent program, or a server whose model is marked *not supported*.
    """
    reason = why_not(endpoint)
    if reason is not None:
        raise LlmError(reason)


def refusal_text(endpoint: LlmEndpoint, reason: str) -> str | None:
    """Return the error for a refused embeddings request, or ``None`` when support was known.

    Only a request whose support was unknown is about the feature: the server may not
    embed with this model.
    """
    if endpoint.supports(FEATURE) is not None:
        return None
    return (
        f"Embeddings: {endpoint.label} refused the request ({reason}). If its model "
        f"{endpoint.model!r} is not an embedding model, pick an endpoint whose model is one, or mark "
        f"Embeddings No in the {EDIT_PATH.format(label=endpoint.label)}"
    )


def endpoint_options(bag: object = None) -> list[str]:
    """Return the names of this machine's endpoints that may give embeddings, for the picker.

    A broken file offers none.
    """
    try:
        return [endpoint.name for endpoint in load_endpoints() if embeds(endpoint)]
    except ProfileError:
        return []
