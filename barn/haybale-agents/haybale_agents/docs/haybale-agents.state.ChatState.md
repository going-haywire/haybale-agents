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

```python
chat = state.start("opencode", by="admin")  # ChatRefused if it may not start
chat.send("List the open graphs", by="ada")
state.visible_chats("ada", read_principals())
state.close("opencode")
```
