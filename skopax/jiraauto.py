import datetime as dt
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from pymongo.errors import PyMongoError

from skopax import clock as zone_clock, information, jirafields, maintenance, severity, tickets, workhours
from skopax.actors import SYSTEM
from skopax.contract import Refused, SourceDown
from skopax.engine import iso, parse_iso
from skopax.errkind import Authored, kind as error_kind, text_of
from skopax.investigator.select import ACCESS_KEY, MAX_FAILURES, NOT_FAILURES, own_findings
from skopax.messages import msg
from skopax.store import NotFound, Store

log = logging.getLogger('skopax.jiraauto')

RUN = 'jira-auto'
PERIOD = 60
OFFSET = 75
STALE_S = 900
BEAT_STALE_S = 3 * PERIOD
PAUSE_S = 900
PAUSE_STATUS = (401,)
PAUSES_MAX = 8
PRUNE_HOURS = 48
INVESTIGATION_CAP_S = 3600
MAX_PER_PASS = 20
SCAN_LIMIT = 500
TRIES_MAX = 5
BACKOFF_S = 300
BACKOFF_MAX_S = 3600
REASON_MAX = 300
QUEUED_NOTES = 500
SEV_OF = {'critical': severity.CRIT, 'high': severity.HIGH, 'warning': severity.WARN}
RISE = ('reopenedAt', 'backAfterResolve')
RETRY_STATUS = (429, 503)
REFUSED_FROM, REFUSED_TO = 400, 500
WORK_HOURS = 'work hours'


class NotReady(Authored, Exception):
    pass


@dataclass(frozen=True)
class Plan:
    project: str
    floor: str
    sevs: tuple[str, ...]
    wait_s: int
    after: bool
    services: frozenset[str]
    skip: frozenset[str]
    issue_type: str
    priorities: dict[str, str]
    labels: tuple[str, ...]
    epic: str
    assignee: str
    components: tuple[str, ...]
    cap: int


def plan_of(settings) -> tuple[Plan | None, list[str]]:
    if not settings.jira_auto:
        return None, []
    problems = []
    project = str(settings.jira_auto_project or '').strip()
    if not project or not jirafields.auto_text_ok('jira.auto-project', project):
        problems.append(msg('jiraauto.project_needed'))
    for key, value in (('jira.auto-epic', settings.jira_auto_epic), ('jira.auto-assignee', settings.jira_auto_assignee), ('jira.auto-issue-type', settings.jira_auto_issue_type)):
        text = str(value or '').strip()
        if (key == 'jira.auto-issue-type' and not text) or not jirafields.auto_text_ok(key, text):
            problems.append(msg('jiraauto.text_invalid', field=key))
    lists = {'jira.auto-services': settings.jira_auto_services, 'jira.auto-skip-services': settings.jira_auto_skip_services, 'jira.auto-labels': settings.jira_auto_labels,
             'jira.auto-components': settings.jira_auto_components}
    for key, entries in lists.items():
        if not jirafields.auto_entries_ok(key, tuple(entries)):
            problems.append(msg('jiraauto.list_invalid', field=key))
    names, bad = jirafields.auto_priorities(tuple(settings.jira_auto_priority))
    if bad:
        problems.append(msg('jiraauto.priority_invalid', field='jira.auto-priority', entry=bad[0][:80]))
    floor = SEV_OF.get(str(settings.jira_auto_min_sev or '').strip().lower())
    if floor is None:
        problems.append(msg('jiraauto.text_invalid', field='jira.auto-min-sev'))
    if problems:
        return None, problems
    return Plan(project.upper(), floor, tuple(s for s in severity.CARD_LEVELS if severity.rank(s) >= severity.rank(floor)), max(0, int(settings.jira_auto_wait_minutes)) * 60,
                bool(settings.jira_auto_after_investigation), frozenset(s.casefold() for s in settings.jira_auto_services), frozenset(s.casefold() for s in settings.jira_auto_skip_services),
                str(settings.jira_auto_issue_type).strip(), names, tuple(settings.jira_auto_labels), str(settings.jira_auto_epic or '').strip().upper(), str(settings.jira_auto_assignee or '').strip(),
                tuple(settings.jira_auto_components), max(1, int(settings.jira_auto_hourly_cap))), []


def stamp(value) -> float:
    try:
        return parse_iso(str(value)) if value else 0.0
    except ValueError:
        return 0.0


def entered_at(card: dict, floor: str) -> float:
    marks = [stamp(card.get('firstSeen'))] + [stamp(card.get(field)) for field in RISE]
    for rise in card.get('sevRises') or []:
        if isinstance(rise, dict) and rise.get('from') in severity.RANK and severity.rank(rise['from']) < severity.rank(floor) <= severity.rank(rise.get('to')):
            marks.append(stamp(rise.get('at')))
    return max(marks)


def hour_of(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime('%Y%m%d%H')


def hour_start(now: float) -> float:
    return now - now % 3600


def day_start(now: float) -> float:
    return zone_clock.local(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def backoff(tries: int) -> int:
    return min(BACKOFF_S * 2 ** max(tries - 1, 0), BACKOFF_MAX_S)


def verdict(e: BaseException) -> str:
    status = getattr(e, 'status', None)
    if isinstance(status, int):
        if status in RETRY_STATUS:
            return 'retry'
        return 'refused' if REFUSED_FROM <= status < REFUSED_TO else 'unsure'
    if getattr(e, 'unsure', False):
        return 'unsure'
    if isinstance(e, SourceDown):
        return 'retry'
    return 'refused' if isinstance(e, Refused) else 'unsure'


class JiraAuto:
    def __init__(self, store: Store, jira: object, settings: Callable[[], object], base_url: str, backlinks: object | None = None, investigating: Callable[[], str | None] = lambda: None,
                 clock: Callable[[], float] = time.time, pod: str = ''):
        self.store = store
        self.jira = jira
        self.settings = settings
        self.base_url = base_url
        self.backlinks = backlinks
        self.investigating = investigating
        self.clock = clock
        self.pod = pod or uuid.uuid4().hex[:12]
        self._seen: bool | None = None
        self._parents: dict[str, dict | None] = {}
        self._told = False
        self._pruned = ''
        self._stop = False
        self._noted: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.settings().jira_auto)

    def observe(self, settings, now: float | None = None) -> None:
        on = bool(settings.jira_auto)
        if on == self._seen:
            return
        try:
            self.store.jira_auto_observe(on, iso(self.clock() if now is None else now))
        except PyMongoError as e:
            log.warning('the automatic Jira task switch was not recorded, it is tried again: %s', error_kind(e))
            return
        first = self._seen is None
        self._seen = on
        if on and first:
            self.guard(self.clock() if now is None else now)

    def guard(self, now: float) -> None:
        try:
            if self.store.jira_auto_restart(iso(now), iso(now - BEAT_STALE_S)):
                log.warning('no automatic Jira task pass ran for a while, so the start moment moved to now: cards that opened meanwhile are not ticketed')
        except PyMongoError as e:
            log.warning('the automatic Jira task heartbeat was not checked: %s', error_kind(e))

    def beat(self) -> None:
        try:
            self.store.jira_auto_beat(iso(self.clock()))
        except PyMongoError as e:
            log.warning('the automatic Jira task heartbeat was not kept: %s', error_kind(e))

    def ready(self) -> bool:
        try:
            return bool(self.jira is not None and self.jira.enabled)
        except Exception as e:
            log.warning('Jira could not be asked for automatic tasks: %s', error_kind(e))
            return False

    def note(self, key: str, text: str) -> None:
        try:
            self.store.add_activity('jira', SYSTEM, text, key=key, autoJira=True)
        except Exception as e:
            log.warning('the automatic Jira task line of %s was not written: %s', key, error_kind(e))

    def host_of(self, card: dict) -> dict | None:
        parent = card.get('parent')
        if not parent or parent == card.get('key'):
            return None
        if parent not in self._parents:
            try:
                self._parents[parent] = self.store.anomaly(parent)
            except NotFound:
                self._parents[parent] = None
        return self._parents[parent]

    def merged(self, card: dict) -> bool:
        host = self.host_of(card)
        return bool(host) and information.is_card(host) and host.get('status') == 'open'

    def pending(self, card: dict, entered: float) -> bool:
        mode = self.investigating()
        if mode != 'live':
            return False
        if card.get('triage') == 'investigating':
            return True
        if card.get('triage') or card.get('src') in own_findings() or ACCESS_KEY in str(card.get('ranKey') or ''):
            return False
        tried = [r for r in self.store.recent_investigations(mode, iso(entered)) if card['key'] in (r.get('keys') or []) and r.get('trigger') != 'slack']
        if any(r.get('outcome') == 'done' for r in tried):
            return False
        return sum(1 for r in tried if r.get('outcome') not in NOT_FAILURES) < MAX_FAILURES

    def judge(self, card: dict, plan: Plan, since: float | None, now: float, backlog: bool = False, settings=None) -> str | None:
        if not information.is_card(card) or maintenance.is_parent(card) or card.get('sev') not in plan.sevs:
            return 'severity'
        if card.get('status') != 'open' or card.get('muted'):
            return 'closed'
        if card.get('ticket'):
            return 'ticket'
        if self.merged(card):
            return 'merged'
        svc = str(card.get('svc') or '').casefold()
        if (plan.services and svc not in plan.services) or svc in plan.skip:
            return 'service'
        entered = entered_at(card, plan.floor)
        if backlog:
            return 'new' if since is not None and entered >= since else None
        if not card.get('jiraAutoQueue'):
            if since is None or entered < since:
                return 'old'
            if now < entered + plan.wait_s:
                return 'wait'
            if plan.after and now < entered + plan.wait_s + INVESTIGATION_CAP_S and self.pending(card, entered):
                return 'investigating'
        return WORK_HOURS if workhours.holds(card, now, self.settings() if settings is None else settings) else None

    def waiting(self, cards: list[dict], now: float, settings) -> None:
        until = workhours.next_start(now, settings) if cards else 0.0
        noted = {}
        for card in cards:
            if self._noted.get(card['key']) != until:
                workhours.note_held(self.store, card['key'], until)
            noted[card['key']] = until
        self._noted = noted

    def run_once(self, now: float) -> int:
        settings = self.settings()
        self.observe(settings, now)
        plan, problems = plan_of(settings)
        if plan is None:
            if problems and not self._told:
                self._told = True
                log.warning('automatic Jira tasks are on but not set up right, nothing is created: %s', '; '.join(problems))
            return 0
        self._told = False
        if not self.ready():
            return 0
        for key in self.store.stop_stale_jira_auto(iso(now - STALE_S), iso(now), msg('jiraauto.stopped')):
            self.note(key, msg('jiraauto.stopped'))
            log.warning('the automatic Jira task of %s was left by a server that stopped; it is not tried again', key)
        self.guard(now)
        self.beat()
        state = self.store.jira_auto_state()
        paused = state.get('paused') if isinstance(state.get('paused'), dict) else None
        if paused and now < stamp(paused.get('retryAt')):
            return 0
        self._stop = False
        since = stamp(state.get('since')) if state.get('on') and state.get('since') else None
        if since is None:
            return 0
        self._parents = {}
        found = self.store.jira_auto_candidates(list(plan.sevs), iso(since), SCAN_LIMIT)
        self._parents = self.store.jira_auto_parents({c['parent'] for c in found if c.get('parent') and c.get('parent') != c.get('key')})
        judged = [(c, self.judge(c, plan, since, now, settings=settings)) for c in found]
        self.waiting([c for c, why in judged if why == WORK_HOURS], now, settings)
        ready = [c for c, why in judged if why is None]
        ready.sort(key=lambda c: (entered_at(c, plan.floor), c.get('key') or ''))
        made = 0
        for card in ready[:MAX_PER_PASS]:
            if self._stop:
                break
            try:
                made += self.create(card, plan, now, settings)
            except Exception as e:
                log.warning('the automatic Jira task of %s was not created: %s', card.get('key'), error_kind(e))
            self.beat()
        return made

    def held_back(self, card: dict, plan: Plan, hour: str, now: float) -> None:
        held = card.get('jiraAuto') if isinstance(card.get('jiraAuto'), dict) else {}
        if held.get('state') == 'capped' and held.get('hour') == hour:
            return
        reason = msg('jiraauto.capped', cap=plan.cap)
        said = held.get('state') == 'capped'
        if self.store.mark_jira_auto(card['key'], {'state': 'capped', 'at': iso(now), 'hour': hour, 'reason': reason, 'tries': int(held.get('tries') or 0)}, was='free') and not said:
            self.note(card['key'], reason)
        log.info('the automatic Jira task of %s waits for a later hour: the limit of %d is reached', card['key'], plan.cap)

    def create(self, card: dict, plan: Plan, now: float, settings) -> int:
        key, hour = card['key'], hour_of(now)
        self.prune(now, hour)
        try:
            roomy = self.store.reserve_jira_auto_slot(hour, plan.cap)
        except Exception as e:
            log.warning('the hourly count of automatic Jira tasks could not be kept, nothing is created: %s', error_kind(e))
            return 0
        if not roomy:
            self.held_back(card, plan, hour, now)
            return 0
        claimed = None
        try:
            claimed = self.store.claim_jira_auto(key, self.pod, iso(now), iso(now))
        finally:
            if claimed is None:
                self.store.release_jira_auto_slot(hour)
        if claimed is None:
            return 0
        return self.file(card, plan, now, settings, hour, int(claimed.get('tries') or 0))

    def prune(self, now: float, hour: str) -> None:
        if self._pruned == hour:
            return
        try:
            self.store.prune_jira_auto_hours(hour_of(now - PRUNE_HOURS * 3600))
        except PyMongoError as e:
            log.warning('old hourly counts of automatic Jira tasks were not pruned: %s', error_kind(e))
            return
        self._pruned = hour

    def fields(self, card: dict, plan: Plan, settings) -> dict:
        fields = tickets.issue_body(card, card['key'], settings, plan.project, plan.issue_type, None, '', None, self.base_url)
        if plan.labels:
            fields['labels'] = list(plan.labels)
        if plan.priorities.get(card.get('sev')):
            fields['priority'] = {'name': plan.priorities[card['sev']]}
        if plan.epic:
            fields['parent'] = {'key': plan.epic}
        if plan.assignee:
            fields['assignee'] = {'accountId': plan.assignee}
        if plan.components:
            fields['components'] = [{'name': name} for name in plan.components]
        if settings.jira_points_field:
            fields[settings.jira_points_field] = settings.jira_points
        if settings.jira_sprint_field and settings.jira_sprint_default:
            active = tickets.looked_up(lambda: self.jira.active_sprint(plan.project, settings.jira_sprint_field), [])
            if active:
                fields[settings.jira_sprint_field] = active
        return fields

    def release(self, hour: str) -> None:
        try:
            self.store.release_jira_auto_slot(hour)
        except Exception as e:
            log.warning('an hourly slot of automatic Jira tasks was not given back: %s', error_kind(e))

    def file(self, card: dict, plan: Plan, now: float, settings, hour: str, tries: int) -> int:
        key = card['key']
        try:
            fields = self.fields(card, plan, settings)
        except Exception as e:
            self.failed(key, e, now, tries, hour, 'retry' if isinstance(e, SourceDown) else 'refused')
            return 0
        left_out = None
        while True:
            try:
                issue = self.jira.create_issue(fields)
            except Exception as e:
                if left_out is None and 'priority' in fields and 'priority' in (getattr(e, 'fields', None) or []) and verdict(e) == 'refused':
                    left_out = (fields.pop('priority')['name'], text_of(e))
                    continue
                self.failed(key, e, now, tries, hour)
                return 0
            break
        self.done(card, issue, now, tries + 1, left_out)
        return 1

    def stop(self, key: str, now: float, tries: int, reason: str, state: str) -> None:
        reason = reason[:REASON_MAX]
        self.store.mark_jira_auto(key, {'state': state, 'at': iso(now), 'reason': reason, 'tries': tries})
        self.note(key, msg({'refused': 'jiraauto.refused', 'unsure': 'jiraauto.unsure'}[state], reason=reason))
        try:
            self.store.jira_auto_error(reason, key, iso(now))
        except PyMongoError as e:
            log.warning('the last automatic Jira error was not kept: %s', error_kind(e))
        log.warning('the automatic Jira task of %s was %s: %s', key, 'refused' if state == 'refused' else 'sent but not confirmed, it is not tried again', reason)

    def failed(self, key: str, e: Exception, now: float, tries: int, hour: str, how: str | None = None) -> None:
        how, reason = how or verdict(e), text_of(e)[:REASON_MAX]
        if how == 'refused' and getattr(e, 'status', None) in PAUSE_STATUS:
            self.pause(key, e, reason, now, tries, hour)
            return
        if how == 'unsure':
            self.stop(key, now, tries, reason, 'unsure')
            return
        self.release(hour)
        if how == 'refused':
            self.stop(key, now, tries, reason, 'refused')
            return
        tries += 1
        try:
            self.store.jira_auto_error(reason, key, iso(now))
        except PyMongoError:
            pass
        if tries >= TRIES_MAX:
            text = msg('jiraauto.failed', tries=tries, reason=reason)
            self.store.mark_jira_auto(key, {'state': 'failed', 'at': iso(now), 'reason': text, 'tries': tries})
            self.note(key, text)
            log.warning('the automatic Jira task of %s gave up after %d tries: %s', key, tries, reason)
            return
        self.store.mark_jira_auto(key, {'state': 'retry', 'at': iso(now), 'next': iso(now + backoff(tries)), 'reason': reason, 'tries': tries})
        log.info('the automatic Jira task of %s did not reach Jira (%s), it is tried again later', key, reason)

    def pause(self, key: str, e: Exception, reason: str, now: float, tries: int, hour: str) -> None:
        self.release(hour)
        try:
            held = self.store.anomaly(key).get('jiraAuto')
        except NotFound:
            held = None
        pauses = int((held or {}).get('pauses') or 0) + 1
        if pauses >= PAUSES_MAX:
            self.stop(key, now, tries, msg('jiraauto.credentials_repeated'), 'refused')
            return
        retry = iso(now + PAUSE_S)
        self.store.mark_jira_auto(key, {'state': 'retry', 'at': iso(now), 'next': retry, 'reason': reason, 'tries': tries, 'pauses': pauses})
        try:
            self.store.jira_auto_pause({'status': e.status, 'text': reason, 'at': iso(now), 'retryAt': retry})
            self.store.jira_auto_error(msg('jiraauto.paused', status=e.status, when=retry), key, iso(now))
        except PyMongoError as err:
            log.warning('the pause of automatic Jira tasks was not kept: %s', error_kind(err))
        self._stop = True
        log.warning('Jira refused the credentials (HTTP %s): automatic tasks are paused until %s', e.status, retry)

    def done(self, card: dict, issue: str, now: float, tries: int, left_out: tuple[str, str] | None) -> None:
        key = card['key']
        if not self.store.finish_jira_auto(key, issue, iso(now), tries):
            try:
                held = self.store.anomaly(key).get('ticket')
            except NotFound:
                held = None
                log.warning('the card %s is gone, its automatic Jira task %s needs a look in Jira', key, issue)
            text = msg('jiraauto.orphan', issue=issue, ticket=held or '-')
            self.store.mark_jira_auto(key, {'state': 'orphan', 'issue': issue, 'at': iso(now), 'tries': tries, 'reason': text})
            self.note(key, text)
            log.warning('the automatic Jira task %s for %s was created but the card has the ticket %s already', issue, key, held)
            return
        self.resume()
        self.note(key, msg('jiraauto.created', issue=issue))
        if left_out:
            self.note(key, msg('jiraauto.priority_left', priority=left_out[0], reason=left_out[1]))
        log.info('automatic Jira task %s created for %s', issue, key)
        if self.backlinks is not None:
            try:
                self.backlinks.ticket_set(key, issue, SYSTEM, True)
            except Exception as e:
                log.warning('the back-link of %s on %s was not queued: %s', key, issue, error_kind(e))

    def resume(self) -> None:
        try:
            if self.store.jira_auto_state().get('paused'):
                self.store.jira_auto_pause(None)
                log.info('Jira took the credentials again: automatic tasks run again')
        except PyMongoError as e:
            log.warning('the pause of automatic Jira tasks was not lifted: %s', error_kind(e))

    def backlog(self, plan: Plan, now: float) -> list[dict]:
        state = self.store.jira_auto_state()
        since = stamp(state.get('since')) if state.get('on') and state.get('since') else None
        cards = self.store.jira_auto_open_cards(list(plan.sevs))
        self._parents = self.store.jira_auto_parents({c['parent'] for c in cards if c.get('parent') and c.get('parent') != c.get('key')})
        return [c for c in cards if self.judge(c, plan, since, now, backlog=True) is None]

    def status(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        settings = self.settings()
        plan, problems = plan_of(settings)
        state = self.store.jira_auto_state()
        pause = state.get('paused') if isinstance(state.get('paused'), dict) and settings.jira_auto else None
        if pause and not now < stamp(pause.get('retryAt')):
            pause = None
        paused_text = [msg('jiraauto.paused', status=pause.get('status'), when=pause.get('retryAt'))] if pause else []
        hour, today = self.store.jira_auto_counts(iso(hour_start(now)), iso(day_start(now)))
        return {'on': bool(settings.jira_auto), 'project': plan.project if plan else str(settings.jira_auto_project or ''), 'problem': ' '.join(problems + paused_text) or None, 'since': state.get('since') if settings.jira_auto else None,
                'createdHour': hour, 'createdToday': today, 'cap': plan.cap if plan else int(settings.jira_auto_hourly_cap), 'lastError': state.get('lastError') or None,
                'backlog': len(self.backlog(plan, now)) if plan else 0}

    def queue_backlog(self, by: str, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        plan, problems = plan_of(self.settings())
        if plan is None:
            raise NotReady(' '.join(problems) if problems else msg('jiraauto.off'))
        if not self.ready():
            raise NotReady(msg('jiraauto.jira_off'))
        keys = [c['key'] for c in self.backlog(plan, now)]
        queued = self.store.queue_jira_auto(keys, by, iso(now))
        for key in keys[:QUEUED_NOTES]:
            self.note(key, msg('jiraauto.queued', by=by))
        log.info('%s asked for automatic Jira tasks for %d existing cards', by, queued)
        return queued
