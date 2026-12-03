# What you get

The **Chat** tab in the studio's aside lets you talk to an AI agent that works in the studio
with you: it can read your graphs, add and connect nodes, check errors, start a graph. You
watch every step it takes in the chat.

Haywire does not contain the agent. It starts an agent program that is already on your
machine, a **harness**, and talks to it over the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP). A harness is the body around
an AI model: it sends your message to the model and carries out what the model decides.
Haywire has a recipe for four programs, OpenCode, Claude Code, Codex and goose, and can
sandbox them; any other program that speaks ACP can be added too
([Other programs](45-other-programs.md)).

## Two kinds of rights

An agent has two sets of rights, and this guide keeps coming back to them:

1. **In the studio**, it acts as an **agent principal**, an account you create for it. The
   principal's tier (`view`, `operate`, `edit`, `admin`) caps what it may do there, exactly
   as for a person. It reaches the studio only through the Farmhand bridge, which enforces
   that tier.
2. **On your machine**, the harness has **its own tools**: a shell, reading and writing
   files, fetching web pages. These run as your user, outside the studio, whatever the
   principal may do. A **sandboxed** agent has them turned off; an **open** one keeps them,
   as its settings allow: [Where it starts and what it may do](50-where-it-starts.md).

## The steps

1. [Choose a harness](20-choose-a-harness.md).
2. [Install it and sign in](30-install-and-sign-in.md), in a terminal.
3. [Add the agent in the studio](40-add-the-agent.md), or
   [another program](45-other-programs.md).
4. Decide whether it is [sandboxed or open](50-where-it-starts.md).
5. [Chat with it](60-chatting.md).

If something does not work, [When something goes wrong](70-when-something-goes-wrong.md)
lists the usual causes. Before you rely on an agent, read
[What stays unsafe](80-what-stays-unsafe.md).
