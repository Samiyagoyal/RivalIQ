# Adversarial / live tests (Phase 2 stretch)

Marked `@pytest.mark.live` — skipped by default.

Planned cases (from eval plan):
- Planted unique fact → must cite only that source if claimed
- Removed source → claims citing it disappear
- Fake PII in source → scrubbed downstream
- Stale source → freshness reflects age

```bash
pytest evals/tests -m live
```
