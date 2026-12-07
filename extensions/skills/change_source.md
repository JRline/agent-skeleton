---
name: change_source
description: Find when a resource (RWA or leverage exposure) changed most over a period, then what drove that change - which products and, for credit RWA, which counterparties - from the daily series and the linked detail views.
datasets: usage_limits, credit_detail
when_to_use: The user asks when a figure jumped or dropped, which day or period a change came from, or which products, counterparties or books drove a change ("find when, then who").
---
## Steps
1. Settle the parameters: the resource (RWA unless leverage is asked), the slice (division, business line, region, risk type), the period, version CLOSED and method BOOKED, and whether the largest increase, decrease or absolute move is wanted. All dates come from the profile, as literals.
2. One sql_query on usage_limits: the daily series over the period for the slice, one row per as_of_date with SUM(amount), every required filter. save_as daily.
3. run_python on daily: the day-on-day change; the date of the largest move and the business day before it; that move's size. save_as source_day. Run steps 1-3 first (step by step) and read the date from the report.
4. One sql_query on usage_limits for those two dates (as literals): the slice by product_id, product and location. Then run_python: the change per product and location, sorted by absolute change, with a Total row equal to the move in step 3. save_as by_product.
5. Only for credit risk RWA: one sql_query on credit_detail for the same two dates and the products that drove most of the move (product_id and location from step 4, the credit component codes of the slice): rwa by counterparty_name and sector. Then run_python: the change per counterparty, sorted by absolute change. save_as by_counterparty.
6. Final answer, listing daily, by_product and by_counterparty in "tables"; a line chart of the daily series in page.json.

## Checks
- "Drove" means the change between the two dates, never the level on one date.
- The product changes add up to the move found in step 3; the counterparty changes add up to the change of the products they cover (credit_detail sums to usage_limits on the same keys).
- The two dates are consecutive business days of the series, both CLOSED.

## Output
A headline: when (the date and the day before), how much (JPY millions, with sign) and for which slice. Then the products that drove it (change each), and for credit RWA the counterparties (change each, with sector). Say what share of the move the top items explain only if it is in a table.
