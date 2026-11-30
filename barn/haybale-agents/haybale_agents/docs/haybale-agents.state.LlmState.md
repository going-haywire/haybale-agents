# LLM endpoints

`haybale-agents:state:LlmState` · kind: state

The LLM endpoints the LLM nodes call: the profiles file's [endpoints] tables

## Notes

The LLM endpoints in the profiles file, beside the agent profiles.

The Agents editor writes them through this state, which tells every session
(``ProfilesChanged``). The nodes do not need it: Ask LLM and Stream LLM resolve
their endpoint's name from the file at each call (``llm.backend.open_backend``),
so a graph runs the same with or without a studio.

```python
state.save_endpoint(LlmEndpoint("qwen", "Qwen", "http://localhost:11434/v1", "qwen3:8b"), new=True)
await state.try_endpoint("qwen")  # "reachable; qwen3:8b is listed"
```
