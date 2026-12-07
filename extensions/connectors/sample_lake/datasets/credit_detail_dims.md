---
name: credit_detail_dims
description: Dimension view of credit_detail: one row per counterparty, product, location and component in use (no amounts, no dates).
dimensions: sector > counterparty_name > counterparty_id; product_id; location; component_code
---
### What it is for
- The dictionary of credit_detail: `kit lookup` and `kit profile` read names and counts here, so they never scan
  the daily detail table. Not for amounts.
