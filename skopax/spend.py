SPEND_KEY_NAMES = frozenset({'usd', 'spentToday', 'spent', 'budget', 'usage'})


def is_spend_key(name: str) -> bool:
    return name in SPEND_KEY_NAMES or name.endswith('Usd') or name.endswith('_usd')


def without_spend(value):
    if isinstance(value, dict):
        return {k: without_spend(v) for k, v in value.items() if not is_spend_key(k)}
    if isinstance(value, list):
        return [without_spend(v) for v in value]
    return value


def without_budget(value, holders: tuple[str, ...] = ('',)):
    cleaned = without_spend(value)
    if not isinstance(cleaned, dict):
        return cleaned
    for name in holders:
        box = cleaned if name == '' else cleaned.get(name)
        if isinstance(box, dict):
            box.pop('cap', None)
    return cleaned
