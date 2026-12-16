"""Preserve full citations and count every omitted record."""

import copy
import json

from ..._mcp.context_budget import measurement


def priority(row):
    if row["kind"] == "risk":
        return {"high": -4, "unknown": -3, "medium": -2, "low": -1}[row["level"]]
    if row.get("status") == "needs_review":
        return 0
    return {
        "decision": 1,
        "error": 2,
        "revert": 3,
        "inverse": 3,
        "manifest": 4,
        "package_context": 4,
        "dependent": 5,
        "related_test": 5,
        "test": 5,
        "ci": 5,
        "package": 5,
        "pair": 6,
        "rename": 4,
        "hotspot": 7,
        "package_edge": 5,
        "recent": 7,
        "missing": 4,
    }.get(row["kind"], 8)


def size(data):
    return len(json.dumps(data, ensure_ascii=False, indent=2).encode())


def _item_bytes(item):
    """Exact UTF-8 byte length of one item indented by 4 spaces inside `items`."""
    text = json.dumps(item, ensure_ascii=False, indent=2)
    return len(text.encode()) + 4 * (text.count("\n") + 1)


def fit(data, budget):
    # Budget-specific rows are copies: normalization below must never edit the
    # caller's items or their nested collections, and repeated calls on the
    # same input must stay deterministic.
    rows = sorted(copy.deepcopy(data["items"]), key=priority)
    if budget is None:
        return dict(data, items=rows, omitted=0)
    if "inventory" in data:
        # Keep a sample of each category before long lists of tests or modules.
        seen = set()
        first, rest = [], []
        for row in rows:
            kind = row["kind"]
            (first if priority(row) < 3 or kind not in seen else rest).append(row)
            seen.add(kind)
        rows = first + rest
    for row in rows:
        if row["kind"] == "decision":
            # Manual link bookkeeping is for the editor. Keep each citation once.
            row.pop("manual_commits", None)
            row["commits"] = [oid for oid in row["commits"] if oid != row.get("git_commit")]
            for field in ("commits", "files", "error_ids"):
                if not row.get(field):
                    row.pop(field, None)
        if row.get("previous") == row.get("path"):
            row.pop("previous", None)
    costs = [_item_bytes(item) for item in rows]
    current = measurement.get()
    if current is not None:
        # Baseline is the full normalized report before budget omissions,
        # with omitted=0. Growing the empty `items` array costs 4 extra
        # bytes for the first record (brackets, newline, closing indent)
        # and 2 for each later record (comma and newline), on top of each
        # record's indented serialization. This stays linear: every record
        # is serialized once, above.
        before = size(dict(data, items=[], omitted=0))
        if costs:
            before += 4 + costs[0] + sum(2 + cost for cost in costs[1:])
        current.before_bytes = before
    report = dict(data, items=[], omitted=len(rows))
    if size(report) > budget:
        report["gaps"] = ["Limited coverage. Inspect the local scan."]
        report.pop("scope", None)
        report.pop("inventory", None)
    current_size = size(report)
    for item, cost in zip(rows, costs):
        # Exact growth of the pretty-printed report if this record is kept,
        # including the omitted counter shrinking across a digit boundary
        # (for example 10 -> 9 frees one byte).
        delta = cost + (4 if not report["items"] else 2)
        delta += len(str(report["omitted"] - 1)) - len(str(report["omitted"]))
        if current_size + delta <= budget:
            report["items"].append(item)
            report["omitted"] -= 1
            current_size += delta
    return report
