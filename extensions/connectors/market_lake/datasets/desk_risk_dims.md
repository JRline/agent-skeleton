---
name: desk_risk_dims
description: Dimension view of desk_risk: one row per risk class, desk and metric in use (no values, no dates).
dimensions: risk_class > desk_code; metric
---
### What it is for
- The dictionary of desk_risk: `kit lookup` and `kit profile` read names and counts here, so they never scan the
  daily fact table. Columns as in desk_risk. Not for risk values.
