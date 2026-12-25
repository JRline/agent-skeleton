---
name: my_dataset
description: One line: what one row is, what it measures, the unit (e.g. daily sales by store, thousands).
partition_column: period_key
date_column: snapshot_date              # the date each figure is for: `kit profile` reads its first and latest dates
required_filters: `period_key`, `status` (or GROUP BY)
default_filters: period_key = 'Y1' AND status = 'FINAL'
dimensions: category > item_name; owner_name
dictionary: my_dataset_dimensions
---
### Grain and keys
- One row per ... (list every key column). Leaf rows only? Subtotal rows? Say which.
### Filters needed for correct numbers (each one double counts if left out)
- `status`: ... Never add the values together.
### Time and the latest date
- Date column, calendar, how to find the latest date.
### Hierarchies (first level = top)
- ...
### Measures and notes
- Units, how the amount is calculated, what is not in this dataset.
### Columns
- `period_key` (text): the reporting year. Fixed: `Y1`, `Y2`
- `status` (text): how final the row is. Fixed: `FINAL` (checked), `DRAFT` (may still change)
- `category` (text): the main grouping. Fixed: `Alpha`, `Beta`, `Gamma`
- `snapshot_date` (date): the day the figure is for. Scan
- `item_name` (text): one item inside a category. Scan
- `owner_name` (text): who holds the item. Scan, also filter on `category`
- `value` (number): the amount, in thousands
- `load_id` (text): technical key, not for analysis
