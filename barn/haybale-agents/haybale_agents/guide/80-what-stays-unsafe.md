# What stays unsafe

Read this before you rely on an agent.

- **The principal's tier is the boundary in the studio, and only with authentication on.**
  With authentication off (the default) every caller of the studio is admin, so the agent
  can use every studio tool. Its tier tag then reads *admin*; its tooltip says why.
- **An open agent can do what you can.** It runs as your user and can read
  and write your home folder, `~/.haywire` (with authentication on, `security.json` holds
  every agent principal's token) and run the `haywire` command line. So it can reach
  anything in the studio you can, whatever its principal. The same holds for anyone who may
  edit a Python node. Only the program's own settings or sandbox confine it.
- **A recipe is only as good as the program.** Haywire checks each recipe against the
  versions it names; a newer program may honour it differently, or add a side path the
  recipe does not know of. Codex's conversation titles were one.
- **A sandboxed agent keeps a little.** Claude Code keeps only the studio's tools. OpenCode
  keeps Code Mode, JavaScript that calls only the studio's tools. Codex keeps file edits
  that ask you first and run in a read-only sandbox, viewing image files, and subagents
  sandboxed the same way. goose keeps loading skills, which reads the skills' own files.
- **Another program is not restricted at all.** Haywire starts it as it is; its own
  settings are all that confine it ([Other programs](45-other-programs.md)).
- **A starting folder is where the agent starts, not a fence.** In a project folder, the
  project's settings for the program decide what an open agent may do
  ([Where it starts](50-where-it-starts.md)).
- **Permission cards are the agent's courtesy.** The chat shows each request with the agent's
  own options and never answers one for you, but the agent decides what it asks about.
- **Anything the agent reads can carry instructions**: graphs, component source, library
  documentation, web pages. Prompt injection is not solved. An agent with a low tier, its
  sandboxed and with no web access gives an injected instruction the least to work with.
- **A transcript keeps what the agent read.** Conversations are stored for you alone, but
  they may hold whatever the agent saw.
