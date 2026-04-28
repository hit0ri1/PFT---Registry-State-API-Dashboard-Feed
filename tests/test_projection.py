from pathlib import Path
import unittest

from registry_state_feed.projector import ProjectionInputs, load_json_array, project_registry_state


ROOT = Path(__file__).resolve().parents[1]


class ProjectionFixtureTest(unittest.TestCase):
    def test_fixture_projection_contains_required_demo_cases(self):
        outputs = project_registry_state(
            ProjectionInputs(
                decision_events=load_json_array(ROOT / "fixtures" / "decision_ledger_events.json"),
                review_events=load_json_array(ROOT / "fixtures" / "review_events.json"),
                as_of="2026-04-28T00:00:00Z",
            )
        )

        detail = outputs["validator_detail"]
        self.assertEqual(detail["val-promote-001"]["latest_decision"]["decision"], "promote")
        self.assertEqual(detail["val-maintain-001"]["latest_decision"]["decision"], "maintain")
        self.assertEqual(detail["val-watchlist-appeal-001"]["open_appeal"]["state"], "open")
        self.assertEqual(detail["val-probation-override-001"]["authorized_override"]["state"], "authorized")
        self.assertIn("missing_evidence", detail["val-manual-missing-001"]["state_flags"])
        self.assertIn("CONFLICTING_DECISIONS_SAME_TIMESTAMP", detail["val-conflict-001"]["state_flags"])
        self.assertIn("invalid_review_target", detail["val-invalid-review-001"]["state_flags"])

        queue_reasons = {row["validator_id"]: row["queue_reason"] for row in outputs["review_queue"]}
        self.assertEqual(queue_reasons["val-watchlist-appeal-001"], "open_appeal")
        self.assertEqual(queue_reasons["val-probation-override-001"], "authorized_override")
        self.assertEqual(queue_reasons["val-manual-missing-001"], "missing_evidence")
        self.assertEqual(queue_reasons["val-conflict-001"], "conflict")
        self.assertEqual(queue_reasons["val-invalid-review-001"], "invalid_state")

        dashboard_ids = {row["validator_id"] for row in outputs["dashboard_rows"]}
        self.assertTrue(
            {
                "val-promote-001",
                "val-maintain-001",
                "val-watchlist-appeal-001",
                "val-probation-override-001",
                "val-manual-missing-001",
                "val-conflict-001",
                "val-invalid-review-001",
            }.issubset(dashboard_ids)
        )


if __name__ == "__main__":
    unittest.main()
