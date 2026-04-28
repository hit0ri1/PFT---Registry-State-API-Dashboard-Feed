"""Project validator registry state from immutable decision and review events."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ACTIVE_STATUS_BY_DECISION = {
    "promote": "active",
    "maintain": "active",
    "watchlist": "watchlist",
    "probation": "probation",
    "manual_review": "manual_review",
    "suspend": "inactive",
}

DECISION_RANK = {
    "promote": 10,
    "maintain": 20,
    "watchlist": 30,
    "probation": 40,
    "manual_review": 50,
    "suspend": 60,
}

QUEUE_PRIORITY = {
    "invalid_state": 10,
    "conflict": 20,
    "missing_evidence": 30,
    "open_appeal": 40,
    "authorized_override": 50,
    "probation_expired": 60,
}


@dataclass(frozen=True)
class ProjectionInputs:
    decision_events: list[dict[str, Any]]
    review_events: list[dict[str, Any]]
    as_of: str


def load_json_array(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path} must contain a JSON array")
    return data


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def event_sort_key(event: dict[str, Any]) -> tuple[datetime, str]:
    occurred_at = parse_time(event.get("occurred_at"))
    if occurred_at is None:
        occurred_at = datetime.min.replace(tzinfo=timezone.utc)
    return occurred_at, str(event.get("event_id", ""))


def is_expired(value: str | None, as_of: str) -> bool:
    expiry = parse_time(value)
    now = parse_time(as_of)
    return bool(expiry and now and expiry <= now)


def reason_list(*groups: list[str]) -> list[str]:
    ordered: list[str] = []
    for group in groups:
        for code in group:
            if code not in ordered:
                ordered.append(code)
    return ordered


def collect_validator_ids(
    decision_events: list[dict[str, Any]], review_events: list[dict[str, Any]]
) -> list[str]:
    validator_ids = {
        str(event.get("validator_id"))
        for event in decision_events + review_events
        if event.get("validator_id")
    }
    return sorted(validator_ids)


def index_decisions(
    decision_events: list[dict[str, Any]],
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    by_validator: dict[str, list[dict[str, Any]]] = {}
    by_event_id: dict[str, dict[str, Any]] = {}
    for event in sorted(decision_events, key=event_sort_key):
        validator_id = str(event.get("validator_id", ""))
        by_validator.setdefault(validator_id, []).append(event)
        if event.get("event_id"):
            by_event_id[str(event["event_id"])] = event
    return by_validator, by_event_id


def index_reviews(review_events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_validator: dict[str, list[dict[str, Any]]] = {}
    for event in sorted(review_events, key=event_sort_key):
        validator_id = str(event.get("validator_id", ""))
        by_validator.setdefault(validator_id, []).append(event)
    return by_validator


def find_decision_conflicts(events: list[dict[str, Any]]) -> list[str]:
    decisions_by_time: dict[str, set[str]] = {}
    for event in events:
        occurred_at = str(event.get("occurred_at", ""))
        decisions_by_time.setdefault(occurred_at, set()).add(str(event.get("decision", "")))
    return [
        "CONFLICTING_DECISIONS_SAME_TIMESTAMP"
        for decisions in decisions_by_time.values()
        if len(decisions) > 1
    ][:1]


def latest_review(
    reviews: list[dict[str, Any]], review_type: str, states: set[str], as_of: str
) -> dict[str, Any] | None:
    candidates = [
        event
        for event in reviews
        if event.get("review_type") == review_type
        and event.get("state") in states
        and not is_expired(event.get("expires_at"), as_of)
    ]
    if not candidates:
        return None
    return sorted(candidates, key=event_sort_key)[-1]


def build_validator_record(
    validator_id: str,
    decisions: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    decision_by_event_id: dict[str, dict[str, Any]],
    as_of: str,
) -> dict[str, Any]:
    latest = sorted(decisions, key=event_sort_key)[-1] if decisions else None
    latest_decision = str(latest.get("decision")) if latest else "unknown"
    active_status = ACTIVE_STATUS_BY_DECISION.get(latest_decision, "invalid_state")

    evidence_refs = list(latest.get("evidence_refs", [])) if latest else []
    base_reasons = list(latest.get("reason_codes", [])) if latest else ["NO_DECISION_EVENT"]
    flags: list[str] = []

    if not latest:
        flags.append("invalid_state")
    elif latest_decision not in ACTIVE_STATUS_BY_DECISION:
        flags.append("invalid_state")

    flags.extend(find_decision_conflicts(decisions))

    invalid_review_targets = [
        str(event.get("event_id"))
        for event in reviews
        if event.get("target_decision_event_id")
        and str(event["target_decision_event_id"]) not in decision_by_event_id
    ]
    if invalid_review_targets:
        flags.append("invalid_review_target")

    if latest and not evidence_refs:
        flags.append("missing_evidence")

    probation_expires_at = latest.get("probation_expires_at") if latest else None
    if latest_decision == "probation" and not probation_expires_at:
        flags.append("invalid_state")
    if latest_decision == "probation" and is_expired(probation_expires_at, as_of):
        flags.append("probation_expired")

    open_appeal = latest_review(reviews, "appeal", {"open"}, as_of)
    authorized_override = latest_review(reviews, "override", {"authorized"}, as_of)
    if open_appeal:
        flags.append("open_appeal")
    if authorized_override:
        flags.append("authorized_override")

    review_reasons = []
    for review in reviews:
        review_reasons.extend(review.get("reason_codes", []))

    operator_actions = list(latest.get("operator_actions", [])) if latest else []
    if "missing_evidence" in flags and "attach_evidence" not in operator_actions:
        operator_actions.append("attach_evidence")
    if "open_appeal" in flags and "review_appeal" not in operator_actions:
        operator_actions.append("review_appeal")
    if "authorized_override" in flags and "apply_override_review" not in operator_actions:
        operator_actions.append("apply_override_review")
    if any(flag in flags for flag in ["invalid_state", "invalid_review_target", "CONFLICTING_DECISIONS_SAME_TIMESTAMP"]):
        if "manual_registry_review" not in operator_actions:
            operator_actions.append("manual_registry_review")

    return {
        "validator_id": validator_id,
        "active_status": active_status,
        "latest_decision": {
            "event_id": latest.get("event_id") if latest else None,
            "decision": latest_decision,
            "occurred_at": latest.get("occurred_at") if latest else None,
            "reason_codes": base_reasons,
        },
        "evidence_refs": evidence_refs,
        "open_appeal": summarize_review(open_appeal),
        "authorized_override": summarize_review(authorized_override),
        "probation_expires_at": probation_expires_at,
        "operator_action_flags": sorted(operator_actions),
        "state_flags": sorted(set(flags)),
        "reason_codes": reason_list(base_reasons, review_reasons, sorted(set(flags))),
        "source_event_counts": {
            "decision_events": len(decisions),
            "review_events": len(reviews),
        },
    }


def summarize_review(review: dict[str, Any] | None) -> dict[str, Any] | None:
    if not review:
        return None
    return {
        "event_id": review.get("event_id"),
        "review_type": review.get("review_type"),
        "state": review.get("state"),
        "target_decision_event_id": review.get("target_decision_event_id"),
        "reason_codes": review.get("reason_codes", []),
        "evidence_refs": review.get("evidence_refs", []),
        "expires_at": review.get("expires_at"),
    }


def queue_reason(record: dict[str, Any]) -> str | None:
    flags = set(record["state_flags"])
    if "invalid_state" in flags or "invalid_review_target" in flags:
        return "invalid_state"
    if "CONFLICTING_DECISIONS_SAME_TIMESTAMP" in flags:
        return "conflict"
    for reason in ["missing_evidence", "open_appeal", "authorized_override", "probation_expired"]:
        if reason in flags:
            return reason
    return None


def build_queue_row(record: dict[str, Any]) -> dict[str, Any] | None:
    reason = queue_reason(record)
    if not reason:
        return None
    return {
        "validator_id": record["validator_id"],
        "queue_reason": reason,
        "priority": QUEUE_PRIORITY[reason],
        "active_status": record["active_status"],
        "latest_decision": record["latest_decision"]["decision"],
        "latest_decision_event_id": record["latest_decision"]["event_id"],
        "operator_action_flags": record["operator_action_flags"],
        "reason_codes": record["reason_codes"],
    }


def build_dashboard_row(record: dict[str, Any]) -> dict[str, Any]:
    queue = build_queue_row(record)
    return {
        "validator_id": record["validator_id"],
        "status": record["active_status"],
        "decision": record["latest_decision"]["decision"],
        "needs_operator": queue is not None,
        "queue_reason": queue["queue_reason"] if queue else None,
        "open_appeal": record["open_appeal"] is not None,
        "authorized_override": record["authorized_override"] is not None,
        "missing_evidence": "missing_evidence" in record["state_flags"],
        "operator_action_flags": record["operator_action_flags"],
    }


def project_registry_state(inputs: ProjectionInputs) -> dict[str, Any]:
    decisions_by_validator, decision_by_event_id = index_decisions(inputs.decision_events)
    reviews_by_validator = index_reviews(inputs.review_events)
    validator_ids = collect_validator_ids(inputs.decision_events, inputs.review_events)

    validator_records = [
        build_validator_record(
            validator_id,
            decisions_by_validator.get(validator_id, []),
            reviews_by_validator.get(validator_id, []),
            decision_by_event_id,
            inputs.as_of,
        )
        for validator_id in validator_ids
    ]

    current_registry = {
        "generated_at": inputs.as_of,
        "projection_version": "registry-state-feed.v1",
        "source_counts": {
            "decision_events": len(inputs.decision_events),
            "review_events": len(inputs.review_events),
            "validators": len(validator_records),
        },
        "validators": validator_records,
    }
    validator_detail = {record["validator_id"]: record for record in validator_records}
    review_queue = sorted(
        [row for row in (build_queue_row(record) for record in validator_records) if row],
        key=lambda row: (row["priority"], row["validator_id"]),
    )
    dashboard_rows = sorted(
        [build_dashboard_row(record) for record in validator_records],
        key=lambda row: row["validator_id"],
    )
    return {
        "current_registry": current_registry,
        "validator_detail": validator_detail,
        "review_queue": review_queue,
        "dashboard_rows": dashboard_rows,
    }


def write_outputs(outputs: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, payload in outputs.items():
        (output_dir / f"{name}.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Project immutable validator registry events into API and dashboard JSON feeds."
    )
    parser.add_argument("--decisions", required=True, type=Path, help="Decision-ledger events JSON array")
    parser.add_argument("--reviews", type=Path, help="Optional appeal/override review events JSON array")
    parser.add_argument("--output-dir", required=True, type=Path, help="Directory for generated JSON outputs")
    parser.add_argument(
        "--as-of",
        default=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        help="Projection timestamp used for expiry checks",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    inputs = ProjectionInputs(
        decision_events=load_json_array(args.decisions),
        review_events=load_json_array(args.reviews) if args.reviews else [],
        as_of=args.as_of,
    )
    write_outputs(project_registry_state(inputs), args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
