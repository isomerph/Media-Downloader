"""
Command palette ranking (Part 6). Qt-free.

    Command(id, title, group, keywords, shortcut, icon)
    rank(commands, query, recent=()) -> commands, best first

Matching, best to worst: exact title, title prefix, word prefix, substring,
then in-order letters ("dl" finds "Download"). Keywords count like the title but
a little less. An empty query lists recently used commands first.
"""

from dataclasses import dataclass, field
from typing import Callable, Iterable, List, Optional, Sequence, Tuple


@dataclass
class Command:
    id: str
    title: str
    group: str = ""
    keywords: Tuple[str, ...] = ()
    shortcut: str = ""
    icon: str = ""
    run: Optional[Callable[[], None]] = field(default=None, compare=False, repr=False)
    enabled: Callable[[], bool] = field(default=lambda: True, compare=False, repr=False)


def _subsequence(needle: str, text: str) -> Optional[int]:
    """Spread of an in-order letter match (smaller = tighter), None if absent."""
    pos = -1
    first = -1
    for ch in needle:
        pos = text.find(ch, pos + 1)
        if pos < 0:
            return None
        if first < 0:
            first = pos
    return pos - first - len(needle) + 1


def score_text(query: str, text: str) -> float:
    q, t = query.casefold().strip(), text.casefold()
    if not q:
        return 0.0
    if t == q:
        return 100.0
    if t.startswith(q):
        return 90.0 - min(len(t) - len(q), 20) * 0.1
    words = t.replace("-", " ").replace("/", " ").split()
    if any(w.startswith(q) for w in words):
        return 80.0
    if q in t:
        return 65.0 - min(t.find(q), 20) * 0.2
    if all(w in t for w in q.split()) and " " in q:
        return 60.0
    spread = _subsequence(q.replace(" ", ""), t)
    if spread is not None and len(q) >= 2:
        return max(20.0, 45.0 - spread)
    return 0.0


def command_score(query: str, command: Command) -> float:
    best = score_text(query, command.title)
    for word in command.keywords:
        best = max(best, score_text(query, word) * 0.9)
    if command.group:
        best = max(best, score_text(query, command.group) * 0.5)
    return best


def rank(commands: Iterable[Command], query: str, recent: Sequence[str] = ()) -> List[Command]:
    available = []
    for c in commands:
        try:
            if c.enabled():
                available.append(c)
        except Exception:
            continue
    query = (query or "").strip()
    order = {cid: i for i, cid in enumerate(recent)}
    if not query:
        return sorted(available, key=lambda c: (order.get(c.id, 10 ** 6), c.group, c.title.casefold()))
    scored = [(command_score(query, c), c) for c in available]
    scored = [(s, c) for s, c in scored if s > 0]
    scored.sort(key=lambda sc: (-sc[0], order.get(sc[1].id, 10 ** 6), sc[1].title.casefold()))
    return [c for _, c in scored]