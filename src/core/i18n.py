"""Plain translation hook. The UI installs a Qt-backed translator at
start-up via core.i18n.set_translator; core code and tests get identity
translation until then."""
from typing import Callable

_Translator = Callable[[str, str], str]
_translator: _Translator = lambda text, context: text


def tr(text: str, context: str = "App") -> str:
    return _translator(text, context)


def set_translator(fn: _Translator) -> None:
    global _translator
    _translator = fn


def reset_translator() -> None:
    global _translator
    _translator = lambda text, context: text