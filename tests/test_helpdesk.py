import json
from pathlib import Path
from tempfile import TemporaryDirectory

from service.application import Application
from service.domain import docket, helpdesk, workflow
from service.errors import ServiceError
from service.scenario import load_steps, play
from tests.court_setup import CourtCase, sample

DAY = "2027-01-10"
SIX_NOTICES = [
    ("H-01", "NORTH", "A", DAY + "T09:00:00Z"),
    ("H-02", "EAST", "B", DAY + "T10:00:00Z"),
    ("H-03", "WEST", "C", DAY + "T11:00:00Z"),
    ("H-04", "SOUTH", "A", DAY + "T13:00:00Z"),
    ("H-05", "SOUTH", "B", DAY + "T14:00:00Z"),
    ("H-06", "SOUTH", "C", DAY + "T15:00:00Z"),
]


class HelpdeskCase(CourtCase):
    def setUp(self):
        super().setUp()
        for hearing_id, court, room, start_at in SIX_NOTICES:
            self.add(hearing_id, court=court, room=room, start_at=start_at)
        self.edition = self.publish()


class RecommendationTests(HelpdeskCase):
    def recommendation(self, **data):
        return helpdesk.recommend(self.db, {"edition_id": "E-1", **data})

    def test_matches_the_six_hearing_helpdesk_shape(self):
        result = self.recommendation()
        by_dimension = {option["dimension"]: option for option in result["options"]}
        court, room = by_dimension["court"], by_dimension["room"]
        # Three singleton courts identify three notices outright; SOUTH keeps three.
        self.assertEqual(court["direct_count"], 3)
        self.assertEqual(court["worst_remaining"], 2)
        # Every room holds two notices, so no room answer identifies one directly.
        self.assertEqual(room["direct_count"], 0)
        self.assertEqual(room["worst_remaining"], 1)
        self.assertEqual(result["recommended_dimension"], "court")
        self.assertEqual(result["candidate_count"], 6)

    def test_every_answer_reports_its_candidate_notices(self):
        result = self.recommendation()
        by_dimension = {option["dimension"]: option for option in result["options"]}
        south = next(option for option in by_dimension["court"]["options"] if option["value"] == "SOUTH")
        self.assertEqual(south["hearing_ids"], ["H-04", "H-05", "H-06"])
        self.assertFalse(south["direct"])
        room_a = next(option for option in by_dimension["room"]["options"] if option["value"] == "A")
        self.assertEqual(room_a["hearing_ids"], ["H-01", "H-04"])

    def test_room_wins_when_it_identifies_more_notices(self):
        # Six notices across two courts (3+3) but three rooms (2+2+2): neither
        # identifies directly, and the room tie of two is the smaller worst case.
        for hearing_id, court, room, start_at in SIX_NOTICES:
            self.db.execute("DELETE FROM docket_history WHERE hearing_id=?", (hearing_id,))
        layout = [
            ("H-01", "NORTH", "A"), ("H-02", "NORTH", "B"), ("H-03", "NORTH", "C"),
            ("H-04", "SOUTH", "A"), ("H-05", "SOUTH", "B"), ("H-06", "SOUTH", "C"),
        ]
        for hearing_id, court, room in layout:
            self.add(hearing_id, court=court, room=room, start_at=DAY + "T09:00:00Z")
        self.db.execute("DELETE FROM docket_edition")
        self.publish()
        result = self.recommendation()
        by_dimension = {option["dimension"]: option for option in result["options"]}
        self.assertEqual(by_dimension["court"]["direct_count"], 0)
        self.assertEqual(by_dimension["court"]["worst_remaining"], 2)
        self.assertEqual(by_dimension["room"]["direct_count"], 0)
        self.assertEqual(by_dimension["room"]["worst_remaining"], 1)
        self.assertEqual(result["recommended_dimension"], "room")

    def test_direct_identifications_outrank_a_smaller_worst_case(self):
        # A 2+2+2 split (rooms) has no singleton, while a 1+1+4 court split
        # identifies two notices: direct count must win even though its worst
        # case (3) is larger.
        for hearing_id, court, room, start_at in SIX_NOTICES:
            self.db.execute("DELETE FROM docket_history WHERE hearing_id=?", (hearing_id,))
        layout = [
            ("H-01", "NORTH", "A"), ("H-02", "EAST", "B"), ("H-03", "WEST", "C"),
            ("H-04", "WEST", "A"), ("H-05", "WEST", "B"), ("H-06", "WEST", "C"),
        ]
        for hearing_id, court, room in layout:
            self.add(hearing_id, court=court, room=room, start_at=DAY + "T09:00:00Z")
        self.db.execute("DELETE FROM docket_edition")
        self.publish()
        result = self.recommendation()
        by_dimension = {option["dimension"]: option for option in result["options"]}
        self.assertEqual(by_dimension["court"]["direct_count"], 2)
        self.assertEqual(by_dimension["court"]["worst_remaining"], 3)
        self.assertEqual(by_dimension["room"]["direct_count"], 0)
        self.assertEqual(by_dimension["room"]["worst_remaining"], 1)
        self.assertEqual(result["recommended_dimension"], "court")

    def test_candidate_subset_and_dimension_filter(self):
        result = helpdesk.recommend(self.db, {
            "edition_id": "E-1",
            "candidate_ids": ["H-04", "H-05"],
            "dimensions": ["court"],
        })
        self.assertEqual(result["candidate_count"], 2)
        self.assertEqual([option["dimension"] for option in result["options"]], ["court"])
        self.assertEqual(result["recommended_dimension"], "court")
        self.assertEqual(result["options"][0]["worst_remaining"], 1)

    def test_invalid_inputs_are_rejected(self):
        for payload in (
            {"edition_id": "E-1", "dimensions": ["judge"]},
            {"edition_id": "E-1", "dimensions": ["court", "court"]},
            {"edition_id": "E-1", "candidate_ids": ["H-99"]},
            {"edition_id": "E-1", "candidate_ids": ["H-01", "H-01"]},
            {"edition_id": "MISSING"},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                helpdesk.recommend(self.db, payload)


class ResolutionTests(HelpdeskCase):
    def cancel(self, hearing_id, court, room, start_at):
        payload = sample(hearing_id, court=court, room=room, start_at=start_at,
                         state="canceled", expected_revision=1, reason="Party withdrew.")
        return docket.append(self.db, payload)

    def move_room(self, hearing_id, court, room, start_at):
        payload = sample(hearing_id, court=court, room=room, start_at=start_at,
                         expected_revision=1, reason="Room reassignment published.")
        return docket.append(self.db, payload)

    def test_singleton_answer_is_resolved_on_the_question_edition(self):
        result = helpdesk.resolve(self.db, {
            "edition_id": "E-1", "dimension": "court", "answer": "NORTH",
        })
        self.assertTrue(result["resolved"])
        self.assertEqual(result["candidate_ids"], ["H-01"])
        self.assertEqual(result["remaining_to_check"], 0)
        self.assertEqual(result["head_edition"], "E-1")
        self.assertEqual(result["guidance"], {
            "hearing_id": "H-01", "state": "scheduled", "room": "A",
            "room_changed": False, "canceled": False, "guidance": "A",
        })

    def test_ambiguous_answer_only_returns_candidates(self):
        result = helpdesk.resolve(self.db, {
            "edition_id": "E-1", "dimension": "court", "answer": "SOUTH",
        })
        self.assertFalse(result["resolved"])
        self.assertEqual(result["remaining_to_check"], 2)
        self.assertEqual(result["candidate_ids"], ["H-04", "H-05", "H-06"])
        self.assertIsNone(result["guidance"])

    def test_room_answers_always_leave_one_to_check(self):
        result = helpdesk.resolve(self.db, {
            "edition_id": "E-1", "dimension": "room", "answer": "A",
        })
        self.assertEqual(result["candidate_ids"], ["H-01", "H-04"])
        self.assertEqual(result["remaining_to_check"], 1)

    def test_new_edition_reports_a_moved_room_but_keeps_the_old_candidates(self):
        self.move_room("H-04", "SOUTH", "D", DAY + "T13:00:00Z")
        self.publish("E-2", "E-1")
        result = helpdesk.resolve(self.db, {
            "edition_id": "E-1", "dimension": "room", "answer": "A",
        })
        self.assertEqual(result["question_edition"], "E-1")
        self.assertEqual(result["head_edition"], "E-2")
        # The question is still answered on the E-1 bulletin: room A had H-01 and H-04.
        self.assertEqual(result["candidate_ids"], ["H-01", "H-04"])
        self.assertFalse(result["resolved"])

    def test_canceled_notice_gets_no_room_guidance(self):
        self.cancel("H-02", "EAST", "B", DAY + "T10:00:00Z")
        self.publish("E-2", "E-1")
        result = helpdesk.resolve(self.db, {
            "edition_id": "E-1", "dimension": "court", "answer": "EAST",
        })
        self.assertTrue(result["resolved"])
        self.assertEqual(result["candidate_ids"], ["H-02"])
        guidance = result["guidance"]
        self.assertTrue(guidance["canceled"])
        self.assertIsNone(guidance["room"])
        self.assertIsNone(guidance["guidance"])
        self.assertFalse(guidance["room_changed"])

    def test_moved_room_is_reported_from_the_head_edition(self):
        self.move_room("H-04", "SOUTH", "D", DAY + "T13:00:00Z")
        self.publish("E-2", "E-1")
        result = helpdesk.resolve(self.db, {
            "edition_id": "E-1", "dimension": "court", "answer": "SOUTH",
            "candidate_ids": ["H-04"],
        })
        self.assertTrue(result["resolved"])
        guidance = result["guidance"]
        self.assertEqual(guidance["room"], "D")
        self.assertTrue(guidance["room_changed"])
        self.assertEqual(guidance["guidance"], "D")

    def test_answer_unknown_to_the_question_edition_is_rejected(self):
        self.move_room("H-04", "SOUTH", "D", DAY + "T13:00:00Z")
        self.publish("E-2", "E-1")
        # Room D exists only after E-1, so an E-1 caller could not have answered it.
        with self.assertRaisesRegex(ValueError, "not published"):
            helpdesk.resolve(self.db, {
                "edition_id": "E-1", "dimension": "room", "answer": "D",
            })

    def test_invalid_dimension_and_answer_are_rejected(self):
        with self.assertRaises(ValueError):
            helpdesk.resolve(self.db, {"edition_id": "E-1", "dimension": "judge", "answer": "A"})
        with self.assertRaises(ValueError):
            helpdesk.resolve(self.db, {"edition_id": "E-1", "dimension": "room", "answer": "lower"})


class HelpdeskWorkflowTests(HelpdeskCase):
    def open_application(self, path):
        # Mirror the CLI/HTTP wiring: only declared replay actions use receipts.
        return Application(path, workflow.configure, workflow.ACTIONS,
                           replay_actions=workflow.REPLAY_ACTIONS)

    def test_actions_are_registered_and_reject_extra_fields(self):
        self.assertIn("recommend_helpdesk_question", workflow.ACTIONS)
        self.assertIn("resolve_helpdesk_answer", workflow.ACTIONS)
        self.assertEqual(
            set(workflow.REPLAY_ACTIONS),
            {"recommend_helpdesk_question", "resolve_helpdesk_answer"},
        )
        with TemporaryDirectory() as directory:
            app = self.open_application(Path(directory) / "court.sqlite")
            app.dispatch("record_hearing", {
                "hearing_id": "H-01", "court": "NORTH", "room": "A", "track": "claims",
                "start_at": DAY + "T09:00:00Z", "state": "scheduled", "expected_revision": 0,
            })
            app.dispatch("publish_edition", {"edition_id": "E-1"})
            with self.assertRaises(ServiceError) as raised:
                app.dispatch("recommend_helpdesk_question",
                             {"edition_id": "E-1", "caller_phone": "000"})
            self.assertEqual(raised.exception.status, 422)

    def test_idempotency_replay_keeps_the_first_answer_after_a_new_edition(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "court.sqlite"
            app = self.open_application(path)
            for hearing_id, court, room, start_at in SIX_NOTICES:
                app.dispatch("record_hearing", {
                    "hearing_id": hearing_id, "court": court, "room": room, "track": "claims",
                    "start_at": start_at, "state": "scheduled", "expected_revision": 0,
                })
            app.dispatch("publish_edition", {"edition_id": "E-1"})
            payload = {"edition_id": "E-1", "dimension": "court", "answer": "EAST"}
            first, replayed = app.dispatch("resolve_helpdesk_answer", payload, "call-01")
            self.assertFalse(replayed)
            self.assertEqual(first["head_edition"], "E-1")
            # A later edition cancels the resolved notice.
            app.dispatch("record_hearing", {
                "hearing_id": "H-02", "court": "EAST", "room": "B", "track": "claims",
                "start_at": DAY + "T10:00:00Z", "state": "canceled",
                "expected_revision": 1, "reason": "Party withdrew.",
            })
            app.dispatch("publish_edition", {"edition_id": "E-2", "parent_id": "E-1"})
            retried, was_replay = app.dispatch("resolve_helpdesk_answer", payload, "call-01")
            self.assertTrue(was_replay)
            self.assertEqual(json.loads(json.dumps(retried)), json.loads(json.dumps(first)))
            self.assertEqual(retried["head_edition"], "E-1")
            # A fresh call without the idempotency key observes the new edition.
            fresh, _ = app.dispatch("resolve_helpdesk_answer", payload)
            self.assertEqual(fresh["head_edition"], "E-2")
            self.assertTrue(fresh["guidance"]["canceled"])

    def test_helpdesk_fixture_replays_end_to_end(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "scenario.sqlite"
            app = Application(path, workflow.configure, workflow.ACTIONS)
            summary = play(app, load_steps(
                Path(__file__).parents[1] / "fixtures" / "helpdesk.json"))
            self.assertEqual(summary["passed"], 16)
            # The final fixture step resolves EAST on E-1 while head is E-2:
            # H-02 was canceled, so guidance must withhold the room.
            last = summary["steps"][-1]["result"]
            self.assertEqual(last["head_edition"], "E-2")
            self.assertTrue(last["guidance"]["canceled"])
            self.assertIsNone(last["guidance"]["guidance"])
