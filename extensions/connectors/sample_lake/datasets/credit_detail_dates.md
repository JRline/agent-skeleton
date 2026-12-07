---
name: credit_detail_dates
description: Dates view of credit_detail: one row per partition, entity and as_of_date loaded.
date_column: as_of_date
---
### What it is for
- Which dates are loaded in credit_detail, without scanning it: `kit profile` reads the first and latest date here.
