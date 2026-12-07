"""Help-desk question planning and answer resolution over published editions.

The operator may ask the caller exactly one question, either about the court or
about the room.  Answers are always read from the bulletin that was public when
the question was asked (the question edition).  Guidance, however, is given from
the edition that is current when the caller replies:

* a notice moved to another room is reported at its new room;
* a canceled notice is not given any room guidance;
* an answer that still matches several notices only returns the candidate list.

Both actions are read-only.  They pin every answer to a concrete edition so that
a disconnect/retry reads the same snapshot as the first reply.
"""
from . import docket, editions

DIMENSIONS = ("court", "room")
_ORDER = ("start_at", "hearing_id")
# Prefer the question that identifies the most notices outright; break ties with
# the question whose least helpful answer leaves the fewest notices to verify.
_RANK = (("direct_count", True), ("worst_remaining", False), ("dimension", False))


def _dimensions(value):
    if not isinstance(value, list) or not value or len(value) > len(DIMENSIONS):
        raise ValueError("dimensions must be a nonempty list chosen from court and room.")
    if any(not isinstance(name, str) or name not in DIMENSIONS for name in value):
        raise ValueError("Help-desk dimensions must be court or room.")
    if len(set(value)) != len(value):
        raise ValueError("Help-desk dimensions must be unique.")
    return tuple(value)


def _candidate_ids(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        raise ValueError("candidate_ids must have between 1 and 100 notice codes.")
    cleaned = [docket.code(item, "candidate_ids") for item in value]
    if len(set(cleaned)) != len(cleaned):
        raise ValueError("candidate_ids must be unique.")
    return cleaned


def _question_rows(db, edition, candidate_ids):
    placeholders = ",".join(["?"] * len(candidate_ids))
    rows = db.execute(
        "SELECT hearing_id, court, room, state, start_at FROM (" + editions.VIEW + ")"
        " WHERE hearing_id IN (" + placeholders + ") ORDER BY start_at, hearing_id",
        (edition["watermark"], *candidate_ids),
    ).fetchall()
    found = {row["hearing_id"] for row in rows}
    missing = [identifier for identifier in candidate_ids if identifier not in found]
    if missing:
        raise ValueError("Each candidate must be published in the question edition.")
    return [dict(row) for row in rows]


def _group(rows, dimension):
    groups = {}
    for row in rows:
        groups.setdefault(row[dimension], []).append(row)
    options = []
    for value in sorted(groups, key=lambda item: (-len(groups[item]), item)):
        members = sorted(groups[value], key=lambda row: tuple(row[key] for key in _ORDER))
        count = len(members)
        options.append({
            "value": value,
            "count": count,
            "direct": count == 1,
            "hearing_ids": [row["hearing_id"] for row in members],
        })
    largest = max((option["count"] for option in options), default=0)
    return {
        "dimension": dimension,
        "direct_count": sum(1 for option in options if option["direct"]),
        "worst_remaining": largest - 1,
        "options": options,
    }


def _rank_key(option):
    key = []
    for field, descending in _RANK:
        value = option[field]
        key.append(-value if descending else value)
    return tuple(key)


def recommend(db, data):
    edition = editions.load(db, data.get("edition_id"))
    names = _dimensions(data["dimensions"]) if "dimensions" in data else DIMENSIONS
    if "candidate_ids" in data:
        wanted = _candidate_ids(data["candidate_ids"])
    else:
        wanted = [row["hearing_id"] for row in db.execute(
            "SELECT hearing_id FROM (" + editions.VIEW + ") ORDER BY start_at, hearing_id",
            (edition["watermark"],),
        )]
        if not wanted:
            raise ValueError("The question edition has no published notices.")
    rows = _question_rows(db, edition, wanted)
    questions = sorted((_group(rows, name) for name in names), key=_rank_key)
    recommended = questions[0]
    return {
        "question_edition": edition["edition_id"],
        "candidate_count": len(rows),
        "recommended_dimension": recommended["dimension"],
        "ranking_rule": ["direct_count desc", "worst_remaining asc", "dimension asc"],
        "options": questions,
    }


def _current_guidance(db, head, question_row):
    current = editions.visible_hearing(db, head, question_row["hearing_id"])
    moved = current["room"] != question_row["room"]
    if current["state"] == "canceled":
        return {
            "hearing_id": current["hearing_id"],
            "state": current["state"],
            "room": None,
            "room_changed": moved,
            "canceled": True,
            "guidance": None,
        }
    return {
        "hearing_id": current["hearing_id"],
        "state": current["state"],
        "room": current["room"],
        "room_changed": moved,
        "canceled": False,
        "guidance": current["room"],
    }


def resolve(db, data):
    edition = editions.load(db, data.get("edition_id"))
    dimension = data.get("dimension")
    if dimension not in DIMENSIONS:
        raise ValueError("The question dimension must be court or room.")
    answer = docket.code(data.get("answer"), "answer")
    if "candidate_ids" in data:
        rows = _question_rows(db, edition, _candidate_ids(data["candidate_ids"]))
    else:
        rows = [dict(row) for row in db.execute(
            "SELECT hearing_id, court, room, state, start_at FROM (" + editions.VIEW + ")"
            " ORDER BY start_at, hearing_id", (edition["watermark"],),
        )]
    matches = sorted(
        (row for row in rows if row[dimension] == answer),
        key=lambda row: tuple(row[key] for key in _ORDER),
    )
    if not matches:
        raise ValueError("The answer is not published for that dimension in the question edition.")
    head = editions.head(db)
    candidate_ids = [row["hearing_id"] for row in matches]
    response = {
        "question_edition": edition["edition_id"],
        "head_edition": head["edition_id"],
        "dimension": dimension,
        "answer": answer,
        "candidate_ids": candidate_ids,
        "resolved": len(matches) == 1,
        "remaining_to_check": max(0, len(matches) - 1),
        "guidance": None,
    }
    if response["resolved"]:
        response["guidance"] = _current_guidance(db, head, matches[0])
    return response
