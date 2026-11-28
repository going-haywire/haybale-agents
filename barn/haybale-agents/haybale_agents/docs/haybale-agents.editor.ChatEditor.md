# Chat

`haybale-agents:editor:ChatEditor` · kind: editor

Chat with an agent; it reaches the studio through the Farmhand bridge.

## Details

- **default_slot**: `aside`
- **opens**: `OpenBehavior.REQUIRED`
- **order**: `100`

## Notes

Talk to the agent of the profiles file; it acts in the studio as its own agent principal.

*Send* starts the agent if it is not running. While it works, *Cancel* asks it
to stop. When it asks for permission, a card shows the options it offers;
nothing is answered for you. The agent's own tools (shell, files, web) are the
harness's: the chat shows what the agent reports, but cannot stop what it does
outside the studio.
