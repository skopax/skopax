MARKERS = (b'jiraAuto', b'autoJira', b'"cronJobs"', b'"failedJobs"', b'"via"')
HIDDEN = ('jiraAutoQueue',)
LINE_FLAG = 'autoJira'
JOB_STATES = ('ok', 'forbidden', 'old-agent', 'failed')


def count_of(value: object) -> int:
    return len(value) if isinstance(value, list) else 0


def jobs_count(block: dict) -> dict:
    state = block.get('state') if block.get('state') in JOB_STATES else 'failed'
    at = block.get('at')
    out = {'state': state, 'at': at if isinstance(at, str) else None}
    if state == 'ok':
        total = block.get('jobCount')
        out |= {'cronJobs': count_of(block.get('cronJobs')), 'failedJobs': count_of(block.get('failedJobs')), 'jobCount': total if isinstance(total, int) and not isinstance(total, bool) else 0,
                'capped': block.get('capped') is True, 'partial': block.get('partial') is True}
    return out


def bare_tile(tile: object) -> object:
    if not isinstance(tile, dict) or not isinstance(tile.get('instances'), list):
        return tile
    return {**tile, 'instances': [{k: v for k, v in i.items() if k != 'via'} if isinstance(i, dict) else i for i in tile['instances']]}


def is_jobs(key: str, item: object) -> bool:
    return key == 'jobs' and isinstance(item, dict)


def for_guest(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in HIDDEN:
                continue
            if is_jobs(key, item):
                out[key] = jobs_count(item)
                continue
            if key == 'plugins' and isinstance(item, list):
                out[key] = [for_guest(bare_tile(t)) for t in item]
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
