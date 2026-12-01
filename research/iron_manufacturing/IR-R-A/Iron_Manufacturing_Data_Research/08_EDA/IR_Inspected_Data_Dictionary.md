# Data dictionary and provenance

## ALCHIMIA Plants A, B and C

The original field lists are in the depositor records. `ID` identifies the delivered load. `EntryDate` and `ExitDate` describe arrival and departure, while `Difference` is a duration across these two events. A and C provide both times. B provides date-only `ExitDate`. `Warehouse` is the internal storage zone in A and B. `Transport` is present in B and C. `Supplier` and `ScrapType` are coded. `Weight` is documented in kg, with gross/net/tare timing unresolved. `Soil`, `Water` and `Other` are recorded component masses in kg. The depositor description does not establish direct weighing. IDs and codes are local to each deposit. [Plant A](https://zenodo.org/records/17630721) · [Plant B](https://zenodo.org/records/17632122) · [Plant C](https://zenodo.org/records/17633305)

## UCI 851

`date` is the interval timestamp. `Usage_kWh` is interval electricity. Other columns contain leading/lagging reactive power quantities and power factors, `CO2(tCO2)`, seconds since midnight `NSM`, weekday/weekend status, day name and load type. Read the publisher variable table for source units and treat electrical-time aggregates according to their interval availability. [UCI source data dictionary](https://archive.ics.uci.edu/dataset/851/steel+industry+energy+consumption)

## DEPI seven-table mirror

The distinct table grains and parsed columns are in the field-level metrics. `key` is the recurring record linkage. Arc segment start, end, active and reactive fields form the arc table. Additive and wire value/timestamp pairs are split into separate tables. Gas is a single volume-like field by key with unverified unit. Temperature is measured multiple times per key. Use original-provider documentation to confirm units and process boundaries before conversion. [Mirror](https://github.com/shradha289/steel-temperature-prediction)

## DEPI parameter and simulation archives

The blending ZIP includes material, product, source-registry and chemistry reference columns. The flexibility ZIP includes parameter provenance and synthetic schedule/profile columns. The [selected-table audit](depi_archive_audit.json) lists exact member names, headers and rows. [Blending archive](https://zenodo.org/records/22162000) · [Flexibility archive](https://zenodo.org/records/21447633)
