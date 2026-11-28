# Chat

`haybale-agents:state:ChatState` · kind: state

The chats with agents: each agent process, its session and its transcript

## Notes

Holds every chat by id; each chat owns one agent process, started from a profile.

Nothing here belongs to a browser session: a chat lives as long as the studio
(or until the library reloads), and every session that may see it reads the same
transcript. For now there is one chat, shared by everyone, for the one profile
in the profiles file.

```python
chat = state.shared_chat()  # None while the profiles file holds no profile
chat.start(by="admin")
chat.send("List the open graphs", by="admin")
chat.answer(entry_id, option_id, by="admin")  # a permission card
chat.cancel()
```
