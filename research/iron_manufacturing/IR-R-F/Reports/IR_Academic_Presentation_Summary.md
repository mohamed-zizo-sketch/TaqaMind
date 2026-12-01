# Graduation committee presentation summary

Suggested committee sequence for the English-language presentation. All performance and deployment claims remain out of scope.

| Slide | Claim and supporting evidence | Presenter note |
| --- | --- | --- |
| 1 · Industrial problem | Six factory-specific tasks for steel waste and active electricity across furnace, rolling and scrap operations. | Introduce heat, rolling lot, receiving receipt and processing lot as different observation grains. |
| 2 · Research question | What to measure, what is genuinely known before production and how independent evidence can be obtained. | Present TaqaMind as a research-driven factory-specific platform, without a universal trained model. |
| 3 · Methodology | A scoped discovery, B deep EDA and timing, C physical/scarcity methods, D acquisition design, F review. | Explain why E is deferred. No supervised results appear in this workstream. |
| 4 · Dataset acquisition | Seven inspected sources in A, zero directly compatible. ALCHIMIA A/C conditional proxy candidates, other sources auxiliary in this evidence. | Mention UCI facility intervals and DEPI event-grain mismatch. D acquired no new factory observations. |
| 5 · Key EDA | ALCHIMIA 40,797 source records. B pooled correlation about 0.718 versus trucks 0.169. The B/C common truck window reverses direction. | Show B's original scatterplots and select labeled mode groups. Association is not causal and transport/weight composition differs. |
| 6 · Measurement and leakage | B repeats unresolved. Weight/tare, grade timing, measured versus deduction label and true zeros require clarification. | Draw the freeze point. The inspected grade, exit tare and release can occur after it. |
| 7 · Feature and data handoff | Crosswalk separates 122 earlier evidence records and 199 acquisition fields. 130 minimal collection rows include provenance/control, not only predictors. | Use one example of how cut-point geometry is conditional on the selected method. |
| 8 · Physics versus ML | Fe conservation, crop geometry and lift work guide measurement; engineering scenarios are explicitly illustrative. | Show why a meter is required to validate Energy outcomes. Do not present hypothetical sensitivity results as factory readings. |
| 9 · Practical acquisition | ALCHIMIA metadata first, plus local event-level plans and actuals from available instrumentation. | Show the D measurement template and introduction routes without implying any partner agreement. |
| 10 · Validation and decision | Separate frozen inputs, grouped forward development, validation-only selection, independent protected Core evidence and governance. | End with collection mode for all six. No winner, invented score, or deployment claim. |

Suggested figure source is [the B EDA evidence](../../IR-R-B/Figures/Weight_by_Transport.png). Cite [ALCHIMIA Plant B](https://zenodo.org/records/17632122), [Plant C](https://zenodo.org/records/17633305) and the accepted B analysis for reported descriptive numbers. Use the [six-task specification](IR_Final_Six_Task_Scientific_Specifications.md) as committee backup.
