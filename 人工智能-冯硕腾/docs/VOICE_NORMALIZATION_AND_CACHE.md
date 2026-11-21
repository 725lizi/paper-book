# Voice normalization and cache metrics

## Normalization

Voice text correction is now a domain alias layer, not a question-to-answer mapping. The router preserves the original ASR text and records every correction:

- Near-homophone aliases are defined in `backend/voice/normalization.py`.
- The table covers the observed rain-stop, Duoduo, squirrel, page and block building errors.
- Every correction records its original and normalized values.
- Unknown or unrelated phrases are left unchanged.
- Aliases never contain a full answer.

The only grammar rewrite is book-context constrained for the building-block book. It does not inject the answer.

## Latency evidence

`artifacts/official/voice_baseline_by_cache.json` reclassifies the historical raw runs:

- pipeline warm/cache-hit runs: 5/5 under 2 s, mean 619.87 ms;
- pipeline cold/cache-miss run: 3231.70 ms, not under 2 s;
- HTTP warm/cache-hit runs: 5/5 under 2 s, mean 668.42 ms;
- HTTP cold/cache-miss run: 3953.59 ms, not under 2 s.

The warm figures are valid cache-hit measurements, not a general cold-start result. New runs must report cold start, cache hit and cache miss separately.

## Stack boundary

The online path is `backend.voice` (`VoiceService` + streaming ASR/TTS cache instrumentation). `ai_book_engine/speech.py` remains the offline evaluation helper and must not be presented as the online production path.
