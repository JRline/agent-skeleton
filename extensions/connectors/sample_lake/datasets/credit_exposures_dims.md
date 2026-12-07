---
name: credit_exposures_dims
description: Dimension view of credit_exposures: one row per portfolio, approach and rating grade in use (no amounts, no dates).
dimensions: portfolio_code; approach; rating_grade
---
### What it is for
- The dictionary of credit_exposures: `kit lookup` and `kit profile` read names and counts here, so they never scan
  the month-end fact table. Columns as in credit_exposures. Not for amounts.
