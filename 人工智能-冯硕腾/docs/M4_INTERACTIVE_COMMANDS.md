# M4 interactive commands

`POST /api/m4/command` returns a structured player action for official interaction tasks:

- `highlight_text`: target text, page, OCR rectangles, shot time range and pause flag;
- `find_text`: text and page-level OCR rectangles;
- `find_frame`: ranked page candidates and shot time range;
- `click_object`: target, page and bbox when available;
- `pause`, `resume`, `end`: playback-state actions.

The same command routing is also applied to text and voice QA requests. The action payload can be consumed by the video player without changing the QA answer path.

The curated official command baseline is `8/8` with mean routing latency
`0.30 ms`; see `artifacts/official/interactive_command_benchmark.json`.
