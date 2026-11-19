# Real VLM validation

Validation date: 2026-11-19

## Scope

The live vision run used the two official picture books already rendered under
`artifacts/official/{zh,en}/pages/` and the OCR text in
`artifacts/official/official_ocr.json`.

The generated states are isolated under
`artifacts/official/real_vlm_reviewed/`; the reviewed annotation states remain
the default demo data until a human checks every page.

## Result

| Book | Pages | VLM failures | Mean VLM latency | Max VLM latency | Mean confidence |
| --- | ---: | ---: | ---: | ---: | ---: |
| Chinese: ?????? | 12 | 0 | 3461.03 ms | 6714.43 ms | 0.9075 |
| English: Going to the Cinema | 28 | 0 | 2835.18 ms | 5302.06 ms | 0.8382 |

Every page returned a summary and scene. Character evidence was present on
12/12 Chinese pages and 27/28 English pages; the remaining page is retained
for review rather than inferred.

## Reliability changes

- Local page images are downscaled to a 1200 px long edge and encoded as JPEG
  before the VLM request when they exceed the safe request size. OCR always
  uses the original page image.
- Vision requests use `max_tokens=8192` so DeepSeek Flash has enough output
  budget when the provider emits reasoning tokens.
- Vision and story-normalization requests explicitly disable the provider's
  thinking mode through `extra_body`. The tested provider returned structured
  content in roughly 3-4 seconds per page instead of spending the full token
  budget on hidden reasoning.
- A page-level failure becomes a marked `needs_human_review` page with a
  `vlm_call_failed` flag; one bad page no longer aborts the whole book.

## Boundary

The metrics in this report are for the two official books, not a hidden test
set. The run proves the live visual path and failure recovery; it does not
claim universal accuracy on unseen books. Pages whose VLM-visible text differs
from the OCR text remain marked for human review.
