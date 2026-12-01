# Collection Revision & Authoritative Record Specification (FB-R-F / FB-RD-F04)

1. **Immutability of Original Measurements:** Never overwrite an actual outcome row when a scale/meter correction occurs.
2. **Revision Fields:** Every actual outcome record carries `measurement_id`, `record_revision` (`>= 1`), `revision_timestamp` (offset-aware `Africa/Cairo`), `correction_reason` (mandatory when `record_revision > 1`), `measurement_validity_status` (`VALID`, `SUPERSEDED`, `INVALID`), and `is_current_authoritative` (`True`/`False`).
3. **Authoritative Selection Rule:** Exactly one `VALID` record with `is_current_authoritative == True` and maximum `record_revision` is eligible per canonical key; prior revisions are marked `SUPERSEDED` and `is_current_authoritative == False`.
