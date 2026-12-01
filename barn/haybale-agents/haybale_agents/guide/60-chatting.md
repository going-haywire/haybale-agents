# Chatting

The chat shows the agent's answer as it streams, its thinking, and every tool call with its
input and result. **Cancel** stops the running turn.

## The model

When the harness offers a choice of models, an admin picks one in the **Model** menu at the
bottom of the chat. It applies from the agent's next turn and is remembered for that agent:
the chat asks for it again each time the agent starts. Without a choice, the harness uses
its own default, from your settings for it. The chat offers only the model, never the
harness's other modes: a mode such as *full access* could undo the lock on its own tools.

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
  same list: continue (▶) or stop (■), and in its ☰ menu copy as Markdown, rename, delete.
  The conversation open in the agent's chat is marked green at its left edge, as is the row
  of an agent that runs.
- **Picking up.** A continued conversation picks up the agent's own session where the agent
  can. When it cannot, the chat shows the transcript, says the agent does not know it, and
  starts a fresh session.
- **Deleting** a conversation removes it for everyone; deleting an agent deletes its
  conversations too. Neither deletes the harness's own copy of its sessions.
- **What a transcript holds** is what the chat shows, tool input and output included, so it
  may hold whatever the agent read.

## Who sees a chat

A user sees an agent's tab when their tier is at least the agent's: the tag on the agent's
row in the Agents editor (`view`, `edit`, `admin`…), its principal's tier, raised to `edit`
while its own tools are open. A user may write to it (send prompts, answer permission
cards, cancel) unless the profile is *local only* (*Write from this machine only* in the
profile) and their browser is on another machine: then they read along. Starting,
stopping and closing are an admin's acts.

Next: [When something goes wrong](70-when-something-goes-wrong.md).
