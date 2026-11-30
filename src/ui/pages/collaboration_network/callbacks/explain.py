"""Collaboration Network explain-modal callback registration."""

from ui.components.collaboration_explain import register_explain_modal_callbacks
from .filter import _org_config_from_search

register_explain_modal_callbacks("collab", _org_config_from_search)
