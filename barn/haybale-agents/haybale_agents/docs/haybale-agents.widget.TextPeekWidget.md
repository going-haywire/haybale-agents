# TextPeekWidget

Shows a long read-only text as one line, and the whole text in a dialog

Shows a long text the node writes, such as a model's reasoning, without taking room.

The row shows the start of the text on one line, cut with an ellipsis, and its length
(`3.2k chars`); the node keeps its height however long the text gets. The expand button
opens the whole text in a dialog, read-only and scrollable, with a Copy button. An empty
text shows a dimmed `—` and no button. Nothing in it edits the value.

Options (in `properties`):

- `title`: the dialog's title (default: `Text`).

```python
thinking = setting[STRING](
    "",
    label="Thinking",
    widget=TextPeekWidget.config(properties={"title": "Thinking"}),
    promotable=Promotable.OUTLET | Promotable.CONFIG,
    store=StoreStrategy.NEVER,
)
```

## Reference

- min_width: `120`
