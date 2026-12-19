"""A room is one append-only JSON Lines log in the relay directory.

Every member reads the same events in the same order. Membership is derived
from the join and leave events, so no second record can disagree with it.
Writers number and append events only while holding ROOM_LOCK.
"""

import json
import os
from pathlib import Path

ROOM_LOCK = "rooms.lock"
MEMBER_FIELDS = ("id", "agent", "name", "thread_id")


def room_path(root, room):
    return Path(root) / f"room-{room}.jsonl"


def read_events(root, room):
    try:
        data = room_path(root, room).read_bytes()
    except FileNotFoundError:
        return []
    events = []
    for line in data.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue  # A line torn by a writer that crashed mid-append.
    return events


def append_events(root, room, *events):
    """Number events after the last one and append them; the caller holds ROOM_LOCK."""
    existing = read_events(root, room)
    seq = existing[-1]["seq"] if existing else 0
    numbered = [{"seq": seq + i, **event} for i, event in enumerate(events, 1)]
    payload = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in numbered)
    # O_BINARY: Windows would otherwise translate newlines and split the single write.
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    fd = os.open(room_path(root, room), flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(payload)
    return numbered


def member_of(record):
    return {key: record.get(key) for key in MEMBER_FIELDS}


def members(events):
    """Current members in joining order, keyed by broker ID."""
    current = {}
    for event in events:
        if event.get("kind") == "join":
            current[event["member"]["id"]] = event["member"]
        elif event.get("kind") == "leave":
            current.pop(event["member"]["id"], None)
    return current


def starter(events):
    """The member whose user asked for this room; it stays the authority after leaving."""
    return next((e["member"] for e in events if e.get("kind") == "join"), None)


def agent_chain(events):
    """Posts since, and including, the last one a user's own input preceded."""
    count = 0
    for event in reversed(events):
        if event.get("kind") == "post":
            count += 1
            if event.get("human"):
                break
    return count


def label(member):
    return f"{member['name']} ({member['agent']})"


def render(event):
    kind = event.get("kind")
    if kind == "post":
        author = event["author"]
        return {"seq": event["seq"], "from": label(author), "from_id": author["id"], "text": event["text"]}
    verb = "joined" if kind == "join" else "left"
    return {"seq": event["seq"], verb: label(event["member"]), "id": event["member"]["id"]}


def page(events, limit, render_page):
    """The longest prefix of events whose rendering fits limit bytes, at least one."""
    taken = []
    for event in events:
        taken.append(event)
        if len(taken) > 1 and len(render_page(taken).encode()) > limit:
            taken.pop()
            break
    return taken
