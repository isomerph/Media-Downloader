"""Arrow-key navigation between sibling cards in a vertical list (split out of kit.py)."""


from PySide6.QtCore import (
    Qt,
)

from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.




# ============================================================================
# card_nav - Arrow-key navigation between sibling cards in a vertical list.
# ============================================================================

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
