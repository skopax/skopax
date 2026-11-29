MARKERS = (b'jiraAuto', b'autoJira')
HIDDEN = ('jiraAutoQueue',)
LINE_FLAG = 'autoJira'


def for_guest(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in HIDDEN:
                continue
            if key == 'jiraAuto':
                if isinstance(item, dict) and item.get('state') == 'done' and item.get('issue'):
                    out[key] = {'state': 'done', 'issue': item['issue']}
                continue
            out[key] = for_guest(item)
        return out
    if isinstance(value, list):
        return [for_guest(item) for item in value if not (isinstance(item, dict) and item.get(LINE_FLAG))]
    return value
