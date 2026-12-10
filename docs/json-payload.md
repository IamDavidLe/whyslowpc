# JSON payload v2

`whyslowpc --json` and `whyslowpc report --format json` produce payload version 2.
The payload is intentionally privacy-filtered: it contains no paths, process IDs, command
lines, usernames, raw collector errors, or volume names.

- `findings` contains detected local rule findings, including their `metric_refs`.
- `evaluated_rules` lists rules that completed without finding a problem or that detected one.
- `not_checked` lists rules that could not complete, with a scrubbed reason and missing metric
  identifiers.
- `observation_duration_s` is the actual interval covered by collected samples.
- `data_quality` contains the number of samples and de-identified unavailable probe labels.
- `healthy` is true only when no finding was detected and every rule completed.
- `snapshot` is a privacy-filtered collector projection. Per-process entries have stable
  per-payload `process_ref` values instead of PIDs, and disk identifiers use `system` or opaque
  `disk-N` labels instead of mount paths.

Consumers must treat a missing finding as only "not detected". Check `not_checked` before
concluding that a rule was evaluated.
