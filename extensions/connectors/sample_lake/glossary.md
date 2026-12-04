# Glossary of the sample lake (synthetic)

What analysts commonly call things in this source, and the name in the data. `kit.py find` reads it. Lines are
`- word, other word: meaning`; anything else is notes. Kept by the kit's administrator.

- Markets, GM, trading: division = Global Markets
- CIB, wholesale: division = Corporate & Investment Banking
- RCB, retail: division = Retail & Commercial Banking
- Treasury, ALM: division = Treasury & ALM
- Europe, Europe and Middle East: region_area = EMEA
- APAC, Asia: region_area = Asia Pacific
- US, America: region_area = Americas
- IRB: component_code IN ('CRD_FND', 'CRD_ADV') (F-IRB and A-IRB)
- standardised credit, SA credit: component_code = 'CRD_STD'
- op risk, OpRisk: risk_type = Operational risk
- flash, preliminary: version = 'EARLY'
- final, closed: version = 'CLOSED'
- limit, allocation, budget: scenario = 'ALLOC'
- actual, usage: scenario = 'USED'
- leverage, LR exposure: resource = 'Leverage exposure'
