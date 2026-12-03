# Add the agent in the studio

Adding an agent is an admin's job, in the **Agents** editor (the robot in the left bar).

## Create its principal

The agent acts in the studio as an agent principal. Create one in **Accounts** (the account
menu), kind *agent*, with the tier the agent should have, or in a terminal:

```sh
haywire user add chat-opencode --agent --tier edit
```

Start with the lowest tier that does the job: `view` to look, `operate` to start and stop
graphs, `edit` to change them. While authentication is off (the default), every caller of
the studio is admin, the agent included, and the principal is only checked once it is on.

## Find it and add it

1. In the Agents editor, press **Find agents** (the search button). It lists the harnesses it
   knows: whether each is installed and signed in, whether it can start, and where its model
   runs. It installs nothing and changes nothing.
2. Press **Use** on the harness you want. *Add an agent* opens, filled in: its command, a
   principal named `chat-<name>`, the key variables the studio has, where its model runs,
   and, for OpenCode, Claude Code, Codex and goose, Haywire's recipe with its own tools
   locked.
3. Check the principal (pick the one you created) and press **Add**.

You can also add an agent by hand with the **+** button, for a harness *Find agents* does
not know: give the command that starts it in ACP mode (its documentation says which).

## Start it

Press **Start** (▶) on its row. The chat opens in the aside, on a new conversation, and says
what its own tools are. The agent is ready when the chat says so; type your first message.

Next: [Where it starts and what it may do](50-where-it-starts.md).
