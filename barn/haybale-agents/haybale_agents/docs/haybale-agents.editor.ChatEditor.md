# Chat

`haybale-agents:editor:ChatEditor` · kind: editor

Chat with the agents an admin started; they reach the studio through the Farmhand bridge.

## Details

- **default_slot**: `aside`
- **opens**: `OpenBehavior.REQUIRED`
- **order**: `100`

## Notes

The agents an admin started, one sub-tab each; you see those your tier reaches.

An agent counts as its principal's tier, and as at least ``edit`` when its
harness keeps its own tools. *Send* asks the agent; while it works, *Cancel*
asks it to stop. When it asks for permission, a card shows the options it
offers; nothing is answered for you. A profile *only for local users* takes
prompts and answers only from a browser on the studio's machine. Admins start or stop
an agent (▶/■ in the header) or close its chat here. The header's ⋮ menu
copies the conversation to the clipboard as Markdown. The agent's own tools
(shell, files, web) are the harness's: the chat shows what the agent reports,
but cannot stop what it does outside the studio.

Conversations are stored and shared by everyone who sees the agent. Admins pick
one with the history button (a new one, or one to continue, picked up by the
agent where it can, else shown while the agent starts fresh), rename it from the
header's ⋮ menu, and delete one from the picker; the Agents editor lists them under each
agent's row too. Closing a chat keeps its conversation.
