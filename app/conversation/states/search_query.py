"""Backward-compatible name for the finalized product discovery state."""

from app.conversation.states.product_discovery import ProductDiscoveryState


class SearchQueryState(ProductDiscoveryState):
    """Deprecated alias retained for older imports and saved sessions."""
