# Chat

`haybale-agents:state:ChatState` · kind: state

The chats with agents: each agent process, its session and its transcript

## Notes

Holds the chats, one per agent profile; each owns one agent process.

Nothing here belongs to a browser session: a chat lives as long as the studio
(or until the library reloads, or an admin closes it), and every session that
may see its agent reads the same transcript. Several chats run at once, so
agents can be tried side by side. Starting, stopping and closing are an
admin's acts (the Agents editor); who may see and write is in ``chat.access``.

A chat shows one conversation at a time, stored in ``chat.history`` from its first
prompt: within a second of a change, at once when a turn ends or the agent stops,
and when the studio exits. An agent's stored conversations stay when its chat
closes and go with its profile. A chat opened while the agent has stored
conversations shows none until an admin picks one (the picker); only admins see
such a chat.

```python
chat = state.open("opencode", by="admin")   # the picker, or a new conversation
state.start("opencode", by="admin", new=True)            # a new conversation
state.start("opencode", by="admin", conversation=conv_id)  # continue a stored one
chat.send("List the open graphs", by="ada")
state.visible_chats("ada", read_principals())
state.close("opencode")                     # its conversation stays stored
```
