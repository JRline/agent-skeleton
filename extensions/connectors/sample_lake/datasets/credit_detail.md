---
name: credit_detail
description: Daily credit RWA of DemoBank Group by counterparty, product, location and credit component, in JPY millions (CLOSED figures).
partition_column: partition_key
date_column: as_of_date
required_filters: `partition_key`, `entity` (or GROUP BY).
default_filters: partition_key = 'FY2025' AND entity = 'DemoBank Group'
dimensions: sector > counterparty_name > counterparty_id; product_id; location; component_code
dictionary: credit_detail_dims
dates: credit_detail_dates by entity
---
### Grain and keys
- One row per `partition_key` x `as_of_date` x `entity` x `product_id` x `location` x `component_code` x
  `counterparty_id`. One value column, `rwa` (JPY millions); `currency` is JPY. Rows exist only where rwa is
  non-zero. CLOSED figures only (there is no version column).
- `counterparty_name` and `sector` describe the counterparty; `counterparty_id` (e.g. CP1003) is its key.
- `product_id` and `location` are the usage_limits keys (product names and the book hierarchy are in usage_limits);
  `component_code` is the credit component: `CRD_STD` (SA), `CRD_FND` (F-IRB), `CRD_ADV` (A-IRB), `CRD_SLT`.
### Linked to usage_limits (the summary view)
- Summed over counterparties, `rwa` equals usage_limits USED, CLOSED, BOOKED `amount` for the same `as_of_date`,
  `product_id`, `location` and `component_code`. So: find *when* and *where* a credit change happened in
  usage_limits (a daily series), then *who* here, on the dates found, for the same keys.
- Counterparty credit risk, CVA and other RWA are not here.
### Time
- `as_of_date`: the CLOSED business days of usage_limits. Balances: never add them across dates.
### Columns
- `partition_key` (text): the fiscal year, the partition. Fixed: `FY2025`
- `as_of_date` (date): the business day. Scan
- `entity` (text): the reporting entity. Fixed: `DemoBank Group`
- `currency` (text): the currency of `rwa`. Fixed: `JPY`
- `sector` (text): the counterparty's sector. Fixed: `Manufacturing`, `Real estate`, `Retail`, `Shipping`, `Technology`,
  `Utilities`
- `counterparty_name` (text): the counterparty. Scan
- `counterparty_id` (text): its key, e.g. CP1003. Scan
- `product_id` (text): the product key of usage_limits. Scan
- `location` (text): the region leaf. Fixed: `Hong Kong`, `London`, `New York`, `Osaka`, `Singapore`, `Tokyo`
- `component_code` (text): the credit component. Fixed: `CRD_STD` (SA), `CRD_FND` (F-IRB), `CRD_ADV` (A-IRB),
  `CRD_SLT` (supervisory slotting)
- `rwa` (number): risk-weighted assets, JPY millions
