# REM-06 / WP01-E: Safe Declarative SQRT (`SqrtExpr`)

## 1. Architecture & Serialization
- Added `SqrtExpr` as a frozen Pydantic model (`extra="forbid"`, `kind: Literal["sqrt"] = "sqrt"`, `operand: RowLocalExpr`) in `src/taqamind/core/feature_engineering/row_local.py` and re-exported it in `src/taqamind/core/feature_engineering/__init__.py`.
- Integrated `SqrtExpr` into the `RowLocalExpr` discriminated union (`Field(discriminator="kind")`), rebuilt the model schema (`SqrtExpr.model_rebuild()`), added `SqrtExpr` to `_ALLOWED_EXPR_TYPES`, and extended `validate_row_local_transform` recursively to validate `expr.operand`.
- JSON serialization/deserialization via `model_dump(mode="json")` and `TypeAdapter(RowLocalExpr)` is deterministic and preserves all existing expression schemas and configuration fingerprints unchanged (verified against `010dcda`).

## 2. Numerical Semantics & Type Guards
- **Valid inputs:** Finite non-negative integers, floats, `Decimal` values, `0`, `-0.0`, subnormal positives, nullable `Int64`/`Float64` series, and numeric strings accepted by `pd.to_numeric(..., errors="raise")` without silent coercion.
- **Missing values:** Preserved as `pd.NA` in a nullable `Float64` output `pd.Series` (`pd.arrays.FloatingArray`) with exact input index and row order (including non-default and duplicate index labels). No missing-to-zero coercion or imputation occurs inside `SqrtExpr`.
- **Negative values:** Non-null negative operands fail closed with `ValueError("Square root requires non-negative operands.")`. Negative string or `Decimal` underflow (e.g. `"-1e-400"` or `Decimal("-1e-400")` rounding to `-0.0` in float64) is rejected via `_reject_negative_lexical_underflow`, while genuine `-0.0` (including `Decimal("-0.0")`) remains accepted.
- **Non-finite values:** Positive/negative infinity (`+inf`, `-inf`) and unmasked non-finite payloads in `FloatingArray` fail closed via `_ensure_finite_non_null` (`OverflowError`). Masked non-finite payloads (`mask=True`) remain genuinely missing (`pd.NA`). Plain floating-point `NaN` cannot be distinguished from missing data without upstream provenance and follows canonical missing-value semantics.
- **Unsupported types & F01/F02/F03 hardening:** `_to_numeric_preserving_na` (shared across `SqrtExpr`, `BinaryExpr`, and `UnitScaleExpr`) validates semantic dtypes and object/categorical payloads *before* coercion (`_validate_semantic_dtype_and_objects`) and validates converted representations *after* coercion:
  - Rejects `bool`/`boolean`, `complex`, and `datetime64`/`timedelta64`/`Period` dtypes, `Categorical` columns with bool/mixed-bool/complex/temporal categories, and `object` columns containing `bool`/`np.bool_`/`complex`/`np.complexfloating`/temporal elements (scanning all elements so `complex(nan, nan)` is never skipped by `dropna()`).
  - Compares pre-conversion vs post-conversion missing masks (`post_na & ~pre_na`) so empty strings (`""`) and other non-missing inputs coerced to `NaN` by `pd.to_numeric` fail closed instead of silently becoming missing.
  - Validates converted output dtypes are numeric and non-boolean/non-complex.
- **Output type & precision limits:** Always returns `Float64`. Signed 64-bit integers above $2^{53}$ convert to `float64` prior to `np.sqrt` (at most 0.5 ULP input rounding).

## 3. Security & Row-Locality
- Pure row-local vectorized evaluation (`np.sqrt` over valid elements) with zero cross-row state, zero external I/O, no input `DataFrame` mutation, and no `eval`/`exec`/arbitrary callbacks.
- `validate_row_local_transform` uses exact `type(expr) in _ALLOWED_EXPR_TYPES` checking recursively, rejecting `SqrtExpr` subclasses or malicious nested nodes (including at the `DerivedFeatureSpec` registration boundary).

## 4. Performance Evidence
- **Environment:** Python `3.13.17`, pandas `2.3.3`, NumPy `2.5.5`, `Windows-11-10.0.26300-SP0`.
- **Method:** `rem06_benchmark.py` compares `SqrtExpr.evaluate` vs direct `np.sqrt` (wall-clock via `time.perf_counter()` without `tracemalloc`, plus a separate `tracemalloc` pass for peak memory) across uniform `[0, 10000]` `float64`, `Float64` (10% missing), and `[0, 100000)` `Int64` inputs:

| Rows (`n`) | Dtype | `SqrtExpr` (s) | `np.sqrt` (s) | Peak `tracemalloc` (MiB) |
|---:|---|---:|---:|---:|
| 1,000 | `float64` | 0.00156 | 0.00002 | 0.04 |
| 1,000 | `Float64_nullable` | 0.00162 | 0.00004 | 0.04 |
| 1,000 | `Int64` | 0.00100 | 0.00003 | 0.04 |
| 10,000 | `float64` | 0.00111 | 0.00003 | 0.36 |
| 10,000 | `Float64_nullable` | 0.00107 | 0.00006 | 0.33 |
| 10,000 | `Int64` | 0.00146 | 0.00004 | 0.36 |
| 100,000 | `float64` | 0.00311 | 0.00014 | 3.53 |
| 100,000 | `Float64_nullable` | 0.00362 | 0.00031 | 3.28 |
| 100,000 | `Int64` | 0.00491 | 0.00037 | 3.53 |
| 1,000,000 | `float64` | 0.03617 | 0.00249 | 35.29 |
| 1,000,000 | `Float64_nullable` | 0.04333 | 0.00599 | 32.81 |
| 1,000,000 | `Int64` | 0.04420 | 0.00473 | 35.29 |

Scaling is linear $O(n)$ in both runtime and memory (~35 bytes/row peak at 1M rows).

## 5. Textile Integration Readiness
- **Representative declarative expression** for Munden knitting tightness factor $K = \sqrt{\text{tex}} / (l_{\text{mm}} / 10)$ (`tex^0.5/cm`):
  `BinaryExpr(op=BinaryOperator.SAFE_DIV_POSITIVE, left=SqrtExpr(operand=ColumnRef(name="yarn_count_tex_1")), right=UnitScaleExpr(operand=ColumnRef(name="stitch_length_mm"), factor=0.1))`
- **Valid-input equivalence:** Matches `compute_knitting_tightness_factor` within $10^{-15}$ relative tolerance on valid inputs (`(25, 5) -> 10.0`, `(36, 3) -> 20.0`, `(16, 4) -> 10.0`).
- **Invalid-input & domain semantics:**
  - Missing inputs and `stitch_length_mm <= 0` yield `<NA>` (matching `NaN` in `compute_knitting_tightness_factor`).
  - Mathematical `SqrtExpr` allows `0` (`K = 0.0`), whereas the Textile formula requires strictly positive `yarn_count_tex_1 > 0` (`NaN` on `0`).
  - `WhereExpr` evaluates both branches eagerly, so wrapping `SqrtExpr` in `WhereExpr` does not prevent `ValueError` on negative `yarn_count_tex_1`. In the Textile pipeline, `yarn_count_tex_1` enforces `FeatureConstraints(minimum=1.0)` and `MissingValuePolicy.REJECT` upstream.
- **Remaining confirmation:** Full Textile migration of `build_knitting_derived_specs()` and independent domain/unit sign-off remain deferred to WP10 / Textile integration.
