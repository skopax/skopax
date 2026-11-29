from collections.abc import Callable
from typing import Annotated

from fastapi import Body, Depends, FastAPI, HTTPException, status

from skopax.jiraauto import JiraAuto, NotReady
from skopax.messages import msg

PATH = '/api/admin/jira-auto'


def mount(app: FastAPI, auto: JiraAuto, admin: Callable[..., str], activity: Callable[[str, str], None]) -> None:
    By = Annotated[str, Depends(admin)]
    Given = Annotated[object, Body()]

    @app.get(PATH)
    def get_jira_auto(by: By) -> dict:
        return auto.status()

    @app.post(f'{PATH}/backlog')
    def post_backlog(body: Given, by: By) -> dict:
        if not isinstance(body, dict) or body.get('confirm') is not True:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, msg('jiraauto.confirm'))
        try:
            queued = auto.queue_backlog(by)
        except NotReady as e:
            raise HTTPException(status.HTTP_409_CONFLICT, e.text) from None
        activity(by, f'Jira tasks queued for {queued} existing cards')
        return {'queued': queued}
