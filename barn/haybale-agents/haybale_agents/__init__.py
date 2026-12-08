"""Agents: chat in the studio with AI agents, and LLM nodes for graphs.

The studio starts an agent program already on this machine (OpenCode, Claude Code, Codex,
goose and other ACP agents), talks to it over the Agent Client Protocol and shows the chat;
the agent reaches the studio through the Farmhand bridge as its own principal.

- chat/     — agent profiles, programs, recipes, sessions and stored conversations
- editors/  — the Agents, Chat and Agents guide editors
- states/   — the chats, each session's view of them, the LLM endpoints
- llm/      — the OpenAI-compatible client the LLM nodes call
- nodes/    — Ask LLM, Stream LLM, LLM Conversation, LLM Chunk Event
- types/    — the chunk callback Stream LLM and LLM Conversation send
- guide/    — the Agents guide, as Markdown pages
"""

from pathlib import Path

from haywire.api import (
    AdapterRegistry,
    BaseLibrary,
    MacroRegistry,
    NodeRegistry,
    SettingsRegistry,
    SkinRegistry,
    ThemeRegistry,
    TypeRegistry,
    WidgetRegistry,
    library,
)
from haywire.api.workbench import EditorRegistry, StateRegistry, PanelRegistry


@library(
    file_watcher=True,
)
class Library(BaseLibrary):
    """The Agents library: its editors, states, nodes and types, registered by folder."""

    def register_components(self):
        """Register all components with the global registries."""
        base_path = Path(__file__).parent

        self.add_folder_to_registry(
            folder_path=str(base_path / "settings"),
            registry_cls=SettingsRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "states"),
            registry_cls=StateRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "themes"),
            registry_cls=ThemeRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "types"),
            registry_cls=TypeRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "adapters"),
            registry_cls=AdapterRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "widgets"),
            registry_cls=WidgetRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "skins"),
            registry_cls=SkinRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "nodes"),
            registry_cls=NodeRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "macros"),
            registry_cls=MacroRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "panels"),
            registry_cls=PanelRegistry,
        )

        self.add_folder_to_registry(
            folder_path=str(base_path / "editors"),
            registry_cls=EditorRegistry,
        )

    def validate(self) -> bool:
        """Validate library structure."""
        return True
