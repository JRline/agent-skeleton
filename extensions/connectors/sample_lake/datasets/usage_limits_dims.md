---
name: usage_limits_dims
description: Dimension view of usage_limits: one row per book, region and measure path in use (no amounts, no dates).
dimensions: book_total > division > business_line > product > product_id; region_global > region_area > location; resource > risk_type > component > component_code
---
### What it is for
- The dictionary of usage_limits: `kit lookup` and `kit profile` read names and counts here, so they never scan the
  daily fact table. Columns as in usage_limits. Not for amounts: query usage_limits for those.
