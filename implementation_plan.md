# Refactor Main Menu to Replace Catalog with Semantic Search

The Lead explicitly requested:
> *"You are trying to show the whole catalog. That will never work. We have too many products and WhatsApp is not the place to dump a long list. So change the catalog part completely. Do not show everything. Ask the customer what they want first."*

Currently, our Main Menu still shows the old options:
1. Prices
2. Sizes & fit
3. Stock availability

This violates the Lead's instructions. As Dev 4 pointed out, hiding the new semantic search inside a "recommendation" intent is incorrect — the new search *is* the catalog now!

## Proposed Changes

We will remove the old catalog options and replace them with a single, clear "Search for Clothes" option that launches the new `ProductDiscoveryState`.

### `app/data.py`
#### [MODIFY] `data.py`
- Remove `price`, `sizes`, and `stock` from `SEED.menu`, `MENU_ORDER`, and `DEFAULT_LABELS`.
- Remove the old `format_prices()`, `format_sizes()`, and `format_stock()` helper functions since we no longer dump text lists.
- Add a new `"search"` intent to `SEED.menu` with the label `"Search for Clothes"`.
- Update `canonical_intent` to map keywords like "search", "browse", "clothes", "find" to the `"search"` intent.

### `app/conversation/states/main_menu.py`
#### [MODIFY] `main_menu.py`
- Remove the `if intent == "price"`, `sizes`, and `stock` blocks.
- Change the `recommendation` intent check to `if intent == "search"`.

## Open Questions
- Are you okay with completely deleting the old `format_prices`, `format_sizes`, and `format_stock` text dump functions from your code, since the Lead said *"do not show everything"*?

## User Review Required
> [!IMPORTANT]
> Please review this plan. This will permanently remove the old flat-menu catalog options from your Week 1 code and replace them entirely with your new Week 2 Semantic Search flow. Reply with "Yes" or "Proceed" if you agree!
