import time
from collections.abc import Callable
from typing import Annotated

from fastapi import Body, Depends, FastAPI, HTTPException, Response, status

from skopax import slo
from skopax.contract import iso
from skopax.integrationview import masked_tree
from skopax.messages import msg
from skopax.promqlchecks import QUERY_TIME_S, Exists, Full, Invalid, Missing
from skopax.slo import Slos

PATH = '/api/admin/slos'
READ_PATH = '/api/slos'


def limits() -> dict:
    return {'slos': slo.SLOS_MAX, 'name': slo.NAME_MAX, 'service': slo.SERVICE_MAX, 'query': slo.QUERY_MAX, 'periodSeconds': slo.JOB_PERIOD, 'querySeconds': QUERY_TIME_S}


def choices() -> dict:
    return {'window': list(slo.WINDOWS), 'placeholder': slo.PLACEHOLDER,
            'rules': {name: {'severity': sev, 'limit': limit, 'long': long_name, 'short': short_name} for name, (sev, limit, long_name, short_name) in slo.RULES.items()}}


def refused(e: Invalid) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if isinstance(e, Missing) else status.HTTP_409_CONFLICT if isinstance(e, (Exists, Full)) else status.HTTP_422_UNPROCESSABLE_CONTENT
    return HTTPException(code, e.text)


def mount(app: FastAPI, slos: Slos, admin: Callable[..., str], activity: Callable[[str, str], None], nudge: Callable[[], None] = lambda: None,
          clock: Callable[[], float] = time.time, reader: Callable[..., str] | None = None) -> None:
    app.state.slos = slos
    By = Annotated[str, Depends(admin)]
    Given = Annotated[object, Body()]

    if reader is not None:
        @app.get(READ_PATH)
        def get_slos(by: Annotated[str, Depends(reader)]) -> dict:
            now = clock()
            return {'readOnly': True, 'at': iso(now), 'items': masked_tree([{k: v for k, v in r.items() if k != 'reason'} for r in slo.overview(slos.defs, now)]), 'limits': limits(), 'choices': choices()}

    @app.get(PATH)
    def get_admin_slos(by: By) -> dict:
        now = clock()
        defs = {d['id']: d for d in slos.defs.list()}
        rows = [{k: defs[r['id']][k] for k in slo.FIELDS} | r for r in slo.overview(slos.defs, now) if r['id'] in defs]
        return {'at': iso(now), 'items': rows, 'sources': slos.sources(), 'limits': limits(), 'choices': choices()}

    @app.post(PATH, status_code=status.HTTP_201_CREATED)
    def post_slo(body: Given, by: By) -> dict:
        try:
            made = slos.defs.create(slo.clean(body), by)
        except Invalid as e:
            raise refused(e) from None
        activity(by, msg('slo.added', name=made['name']))
        nudge()
        return made

    @app.post(f'{PATH}/preview')
    def post_slo_preview(body: Given, by: By) -> dict:
        try:
            return slos.preview(body, clock())
        except Invalid as e:
            raise refused(e) from None

    @app.put(f'{PATH}/{{slo_id}}')
    def put_slo(slo_id: str, body: Given, by: By) -> dict:
        try:
            given = slo.clean({**body, 'id': slo_id} if isinstance(body, dict) else body)
            was = slos.defs.get(slo_id)
            changed = slos.defs.update(slo_id, given, by)
        except Invalid as e:
            raise refused(e) from None
        if was is not None and was.get('enabled') and was.get('alerts') and not (changed['enabled'] and changed['alerts']):
            slos.clear(slo_id, clock())
        activity(by, msg('slo.changed', name=changed['name']))
        nudge()
        return changed

    @app.delete(f'{PATH}/{{slo_id}}', status_code=status.HTTP_204_NO_CONTENT)
    def delete_slo(slo_id: str, by: By) -> Response:
        gone = slos.defs.delete(slo_id)
        if gone is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f'no SLO with the id {slo_id[:60]}')
        slos.clear(slo_id, clock())
        activity(by, msg('slo.deleted', name=gone['name']))
        nudge()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
