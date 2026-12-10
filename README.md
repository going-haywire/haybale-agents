# Agents for Haywire

A [Haywire](https://github.com/going-haywire/haywire) library (`haybale-agents`). Chat in the
studio with AI agents that work in it with you: OpenCode, Claude Code, Codex, goose and other
agents that speak the [Agent Client Protocol](https://agentclientprotocol.com). Each reaches
the studio through the Farmhand bridge, as a principal of its own. The library also has LLM
nodes that call an OpenAI-compatible endpoint from a graph.

What it adds, what an agent may do and how to start:
[the library's README](barn/haybale-agents/README.md) and its
[guide](barn/haybale-agents/haybale_agents/guide/10-what-you-get.md).

## Subscribe

<!-- marketstall:share-url:start -->
Always the latest (tracks the current branch):

```sh
https://github.com/going-haywire/haybale-agents/blob/master/marketstall.toml
```

Frozen to this version:

```sh
https://github.com/going-haywire/haybale-agents/blob/v0.0.12/marketstall.toml
```
<!-- marketstall:share-url:end -->

## Getting started

```sh
uv sync
uv run haywire
```
## Share your library

`haywire share` releases the project: it bumps every file to the version, writes
`marketstall.toml`, updates the subscribe link above, then **commits, tags and
pushes by itself**. Run it from the project root with a clean working tree
(`git checkout uv.lock` first if `uv` re-locked it). The version is an explicit
`x.y.z` or `major`/`minor`/`patch`. Look first, then release:
```sh
uv run --frozen haywire share --dry-run
uv run --frozen haywire share --bump patch
```

See [CLAUDE.md](CLAUDE.md) for the release rules.
