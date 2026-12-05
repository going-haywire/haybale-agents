# Agents

The agents this studio can start, and as whom

One row per agent profile: what it runs, as which principal, and where it starts.

*Start* starts the agent and opens its chat in the Chat editor; users whose tier
reaches the agent's see it there too. An agent counts as its principal's tier. A
profile whose principal is not in the roster does not start: create the principal in
Accounts first. An open agent needs a principal with `admin`; with less it does not
start either. An edit of a running agent's profile takes effect when it starts again.

The header's add button opens *Add an agent* on the programs Haywire has a recipe for,
each found as the dialog opens (installed, version, signed in, whether its recipe was
checked with that version), and *Other program…*. The search installs nothing: it runs
each program's own version and sign-in commands, with a timeout, off the UI. Picking a
program opens its settings: *Sandboxed* or *Open*, *Starts in* (Open only), the
principal (*Studio tools access level*) and *Who may chat with it*. An Open agent is
added or saved only with an `admin` principal. *Edit* in a row's ⋮ menu opens straight
on the settings; *Delete* there asks first. For an agent that starts in its own folder,
*Make its folder a volume* there opens the Volumes editor's *Add a volume* dialog filled
in (``RevealAddVolume``); the user adds the volume or cancels. Once a volume points at
the folder the menu names it instead, and redraws on ``VolumesChanged``.

The LLM endpoints sit below the agents, under a header bar of their own; the line
between them can be dragged. Their *Add* is a wizard: a server (an OpenAI-compatible
API), or an agent program, so a Claude Code or Codex subscription answers the Ask LLM
and Stream LLM nodes. An agent program's form starts the program once, with no prompt,
to offer its models as a menu. A chat agent never answers a node.

Under each agent's row, `▸ n conversations` unfolds its stored conversations, the
open project's first: continue one, copy its transcript, rename or delete it. A line
after the last agent lists the conversations whose profile is gone, for copy and delete.

## Reference

- default_slot: `action`
- opens: `OpenBehavior.REQUIRED`
- order: `100`
