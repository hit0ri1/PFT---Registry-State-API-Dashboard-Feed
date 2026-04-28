# PFT - Registry State API Dashboard Feed

Compact Python projector for validator registry state. It consumes immutable
decision-ledger events plus optional appeal or override review events, then emits
API-shaped JSON snapshots and dashboard-ready queue rows.

This is a projection and visibility tool. It does not score validators, analyze
incidents, mutate ledger history, or record new appeals.

## CLI Usage

```powershell
python -m registry_state_feed `
  --decisions fixtures\decision_ledger_events.json `
  --reviews fixtures\review_events.json `
  --output-dir outputs `
  --as-of 2026-04-28T00:00:00Z
```

Generated files:

- `outputs/current_registry.json`: full current registry snapshot with all validator API records.
- `outputs/validator_detail.json`: object keyed by `validator_id` for direct API lookup.
- `outputs/review_queue.json`: prioritized operator queue rows.
- `outputs/dashboard_rows.json`: compact dashboard feed rows.

## Contracts

Input contracts live in `contracts/`:

- `decision_ledger_event.schema.json`
- `review_event.schema.json`

Output contracts live in `contracts/`:

- `current_registry.schema.json`
- `validator_record.schema.json`
- `review_queue_row.schema.json`
- `dashboard_row.schema.json`

## Reconciliation Order

1. Load decision and review event arrays without changing the source files.
2. Sort events by `occurred_at`, then `event_id` for deterministic replay.
3. Select the latest decision per validator.
4. Map latest decision to current status:
   - `promote` and `maintain` -> `active`
   - `watchlist` -> `watchlist`
   - `probation` -> `probation`
   - `manual_review` -> `manual_review`
   - `suspend` -> `inactive`
5. Attach latest active open appeal and authorized override review events.
6. Derive state flags and queue reasons for missing evidence, open appeal,
   authorized override, probation expiry, invalid review target, invalid state,
   and conflicting decisions at the same timestamp.
7. Emit API snapshots and dashboard rows under the requested output directory.

## Field Meanings

- `active_status`: current projected registry status derived from the latest decision.
- `latest_decision`: latest immutable decision event summary.
- `evidence_refs`: evidence references attached to the latest decision.
- `open_appeal`: active appeal review event summary, when present.
- `authorized_override`: active override review event summary, when present.
- `probation_expires_at`: expiry timestamp from the latest probation decision.
- `operator_action_flags`: operator-facing actions derived from event data and state flags.
- `state_flags`: reason-coded projection flags such as `missing_evidence` or `open_appeal`.
- `reason_codes`: combined latest-decision, review, and derived reason codes.
- `queue_reason`: single dashboard queue bucket selected by priority.

## Demo Cases

The checked-in fixtures and generated outputs include:

- `val-promote-001`: current promote.
- `val-maintain-001`: current maintain.
- `val-watchlist-appeal-001`: watchlist with open appeal.
- `val-probation-override-001`: probation with authorized override.
- `val-manual-missing-001`: manual review with missing evidence.
- `val-conflict-001`: conflict queue item from same-timestamp decisions.
- `val-invalid-review-001`: invalid-state queue item from a review targeting an unknown decision event.

## Development Check

```powershell
python -m unittest discover -s tests
```

The test suite replays the fixtures and checks that the required demo cases are
present in both API and dashboard feeds.
