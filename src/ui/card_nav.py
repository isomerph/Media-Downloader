"""Arrow-key navigation between sibling cards in a vertical list."""

from PySide6.QtCore import Qt


def focus_sibling_card(card, key) -> bool:
    """Move keyboard focus from ``card`` to the previous/next/first/last
    visible sibling of the same class. Returns True when ``key`` was a
    navigation key (even at either end of the list), so the caller can
    accept the event."""
    if key not in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
        return False
    parent = card.parentWidget()
    if parent is None:
        return True
    siblings = sorted(
        (w for w in parent.findChildren(type(card), options=Qt.FindDirectChildrenOnly)
         if w.isVisible()),
        key=lambda w: (w.y(), w.x()),
    )
    if card not in siblings:
        return True
    index = siblings.index(card)
    if key == Qt.Key_Up:
        index -= 1
    elif key == Qt.Key_Down:
        index += 1
    elif key == Qt.Key_Home:
        index = 0
    else:
        index = len(siblings) - 1
    if 0 <= index < len(siblings) and siblings[index] is not card:
        siblings[index].setFocus(Qt.TabFocusReason)
    return True
