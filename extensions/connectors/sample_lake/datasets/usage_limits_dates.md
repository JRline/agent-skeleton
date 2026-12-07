---
name: usage_limits_dates
description: Dates view of usage_limits: one row per partition, resource, scenario, version, method and as_of_date loaded.
date_column: as_of_date
---
### What it is for
- Which dates are loaded for each resource, scenario, version and method, without scanning usage_limits: `kit profile`
  reads the first and latest date here. Columns: partition_key, resource, scenario, version, method, as_of_date.
