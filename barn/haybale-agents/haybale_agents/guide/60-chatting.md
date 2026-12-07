# Chatting

The chat shows the agent's answer as it streams, its thinking, and every tool call with its
input and result. **Cancel** stops the running turn.

Its sub-tab names the agent. Its header names the open conversation, then shows the
agent's tier tag, its status while it is not simply ready (*Starting…*, *Working…*,
*Stopped*, *Failed*), and the buttons: ▶ or ■ to start or stop the agent and the picker
(admins), and ⋮ with *Rename* (admins) and *Copy as Markdown*. Below the header, one line
says which agent version runs, as which principal, and in which folder.

What the agent's start found (its version and folder, whether it is sandboxed or open and
what its recipe turned off, a warning such as a model it no longer offers) shows in a box above the prompt until you
dismiss it (×); it is not kept with the conversation. The lines in italics in the
conversation are Haywire's notes on what happened in it: a stop, an error, a model
switched, a start that does not know what came before. They are kept with the
conversation and copied with it. The agent receives neither.

## The model

When the program offers a choice of models, an admin picks one in the **Model** menu at the
bottom of the chat. It applies from the agent's next turn and is remembered for that agent:
the chat asks for it again each time the agent starts. Without a choice, the program uses
its own default, from your settings for it. The chat offers only the model, never the
program's other modes: a mode such as *full access* could undo the sandbox.

## Permission cards

When the agent asks before acting, the chat shows a card with the agent's own options
(allow once, always, reject). Nothing answers a card for you. The agent decides what it asks
about: a card is a courtesy, not a boundary ([What stays unsafe](80-what-stays-unsafe.md)).

## Conversations

Every conversation is stored from its first prompt, in
`~/.haywire/db/haybale_agents/conversations/<id>.json`: yours alone, kept across projects
and studio runs, and shared by everyone who sees the agent. A chat shows one conversation at
a time.

- **The picker** (the history button in the chat's header, admins only) starts a new
  conversation or continues a stored one, the open project's first. Continuing stops the
  open conversation, which stays stored.
- **The list in the Agents editor.** Under each agent's row, `▸ n conversations` unfolds the
  same list: continue (▶) or stop (■), and in its ⋮ menu copy as Markdown, rename, delete.
  The conversation open in the agent's chat is marked green at its left edge, as is the row
  of an agent that runs.
- **Picking up.** A continued conversation picks up the agent's own session where the agent
  can. When it cannot, the chat shows the transcript, says the agent does not know it, and
  starts a fresh session.
- **Deleting** a conversation removes it for everyone; deleting an agent deletes its
  conversations too. Neither deletes the program's own copy of its sessions.
- **What a transcript holds** is what the chat shows, tool input and output included, so it
  may hold whatever the agent read.

## Who sees a chat

A user sees an agent's tab when their tier is at least the agent's: the tag on the agent's
row in the Agents editor and in its chat's header (`view`, `edit`, `admin`…), its
principal's tier; an open agent's principal has `admin`. With authentication off,
every agent is `admin` and may use every studio tool. A user may write to it (send
prompts, answer permission cards, cancel) unless *Who may chat with it* is users on the
studio's machine and their browser is on another machine: then they read along. Starting, stopping and closing
are an admin's acts.

Next: [When something goes wrong](70-when-something-goes-wrong.md).
