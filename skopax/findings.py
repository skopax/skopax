import datetime as dt


def stamp(value: object) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return dt.datetime.fromisoformat(value.strip().replace('Z', '+00:00')).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def before_firing(at: object, card: dict) -> bool:
    then, first = stamp(at), stamp(card.get('firstSeen'))
    return then is not None and first is not None and then < first


def earlier_assessment(card: dict) -> str | None:
    if not isinstance(card, dict) or not (card.get('suspects') or card.get('recommend')):
        return None
    at = card.get('assessedAt')
    return at if before_firing(at, card) else None


def earlier_note(card: dict) -> str | None:
    note = card.get('note') if isinstance(card, dict) else None
    if not isinstance(note, dict) or card.get('noteBy') != 'pod' or not str(note.get('text') or '').strip():
        return None
    at = note.get('at')
    return at if before_firing(at, card) else None
