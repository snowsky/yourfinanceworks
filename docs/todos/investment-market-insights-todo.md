# Investments: Market Insights

**Status:** hidden, not built. The item was in each position's action menu from the first version of the
investments plugin (2026-02-07) but never did anything, so it was removed from the menu on 2026-12-30.
No earlier plan or design was found.

The label is still translated in all four languages (`holdings.market_insights`). The place to put it back is
marked with a `TODO` in `ui/src/components/investments/HoldingsList.tsx`.

## Options

1. **Link out (small).** Open the symbol's Yahoo Finance page in a new tab. Prices already come from Yahoo by
   symbol (`api/plugins/investments/services/market_data_service.py`). Name it "View on Yahoo Finance" so it is
   clear that it leaves the app.
2. **In-app panel (larger).** Price history, news and key figures for one position. Needs a data source.

## To decide

- [ ] Which option, and whether users want it at all
- [ ] For option 2: the data source, its cost, and its terms for commercial use
- [ ] What to show for cash and for symbols the source doesn't know (option 1: hide the item for cash)
- [ ] Whether viewers get it: it changes nothing, but the action menu is hidden from them today
