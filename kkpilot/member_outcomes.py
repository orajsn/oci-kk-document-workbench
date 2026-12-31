"""Map review events to the exact source row and keep original values intact."""
import re


def member_nik_outcomes(job, members, cases, routed_members, routed_cases):
    """Project stored case decisions onto unique source members without editing snapshots."""
    from collections import Counter, defaultdict

    def digits(value):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:[ .-]+[0-9]+)*", value):
            return None
        return re.sub(r"[ .-]", "", value)

    def same_name(left, right):
        return bool(isinstance(left, str) and left.strip() and isinstance(right, str)
                    and " ".join(left.split()).casefold() == " ".join(right.split()).casefold())

    row_counts = Counter(member.get("row_number") for member in members)
    by_row = defaultdict(list)
    for case in cases:
        by_row[case["row"]].append(case)
    complete = (routed_members == len(members) and routed_cases == len(cases)
                and all(type(row) is int and row > 0 and count == 1 for row, count in row_counts.items())
                and all(row in row_counts and len(items) == 1 for row, items in by_row.items()))
    indexed = {member.get("row_number"): member for member in members}
    identities = Counter((" ".join(str(member.get("full_name") or "").split()).casefold(), digits(member.get("nik_raw")))
                         for member in members)

    def bound_to_member(case):
        member = indexed[case["row"]]
        value = member.get("nik_raw")
        identity = (" ".join(str(member.get("full_name") or "").split()).casefold(), digits(value))
        decision = case.get("decision") or {}
        permitted = [case.get("stored")]
        if decision.get("action") == "correct":
            permitted.append(decision.get("value"))
        printed_matches = any(value == other or
                              (identity[1] is not None and identity[1] == digits(other)) for other in permitted)
        return (case["job"] == job["id"] and re.fullmatch("[0-9a-f]{64}", job.get("sha256") or "")
                and case["source_sha256"] == job["sha256"] and identities[identity] == 1
                and same_name(member.get("full_name"), case.get("member_name")) and printed_matches)

    mapping_complete = complete and all(bound_to_member(case) for case in cases)
    rows = []
    for member in members:
        row = member.get("row_number")
        entry = {"row_number": row, "status": "routing_incomplete", "effective_nik": None, "decision_revision": None}
        rows.append(entry)
        if not complete:
            continue
        if not mapping_complete:
            # An unbound case might belong to a different row on this card.
            entry["status"] = "source_conflict"
            continue
        if row not in by_row:
            entry.update(status="stored_without_case", effective_nik=member.get("nik_raw"))
            continue
        case = by_row[row][0]
        current = digits(member.get("nik_raw"))
        original = digits(case.get("stored"))
        decision = case.get("decision") or {}
        correction = decision.get("value") if decision.get("action") == "correct" else None
        if not decision:
            entry["status"] = "awaiting_review"
            continue
        entry["decision_revision"] = case["revision"]
        if decision.get("action") == "unreadable":
            entry["status"] = "needs_clearer_photo"
        elif decision.get("action") == "confirm" and original is not None and original == current:
            entry.update(status="confirmed_as_printed", effective_nik=case["stored"])
        elif (correction is not None and digits(correction) is not None
              and (case.get("legacy") or len(digits(correction)) == 16)):
            entry.update(status="corrected_by_reviewer", effective_nik=correction)
        else:
            entry["status"] = "source_conflict"
    return {"format": "kk-member-nik-outcomes-v1", "routing_complete": complete, "member_mapping_complete": bool(mapping_complete), "members": rows}
