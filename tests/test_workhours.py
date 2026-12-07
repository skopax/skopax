import dataclasses
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from skopax import clock, workhours
from skopax.actors import POD_BY, SYSTEM
from skopax.config import load_settings
from skopax.engine import AUTO_RESOLVED_BY
from skopax.history import INVESTIGATOR_BY
from skopax.jiralinks import SWEEP_BY
from skopax.postdeploy import NUMBERS_BY, SERVER_BY
from skopax.selfreview import BY as SELF_REVIEW_BY
from skopax.settle import SETTLED_BY
from skopax.slack import AUTO_BY
from skopax.tunables import UPGRADE_BY, Invalid, Live, TunableStore

BERLIN = 'Europe/Berlin'
ALICE = 'alice@example.com'
BOB = 'bob@example.com'


def at(text: str, zone: str = BERLIN) -> float:
    shape = '%Y-%m-%d %H:%M:%S' if text.count(':') == 2 else '%Y-%m-%d %H:%M'
    return dt.datetime.strptime(text, shape).replace(tzinfo=ZoneInfo(zone)).timestamp()


def local(t: float, zone: str = BERLIN) -> dt.datetime:
    return dt.datetime.fromtimestamp(t, ZoneInfo(zone))


def hours(**given):
    return dataclasses.replace(load_settings(env={}), work_hours=True, **given)


def card(sev: str = 'high') -> dict:
    return {'key': 'K1', 'sev': sev, 'status': 'open'}


@pytest.fixture
def berlin():
    clock.set_zone(BERLIN)


def test_off_is_always_open(berlin):
    # given
    settings = load_settings(env={})
    night = at('2027-03-27 03:00')

    # then
    assert settings.work_hours is False
    assert workhours.on(settings) is False
    assert workhours.open_now(night, settings) is True
    assert workhours.next_start(night, settings) == night
    assert workhours.holds(card(), night, settings) is False


def test_edges_of_the_day(berlin):
    # given
    settings = hours()

    # when
    seen = {text: workhours.open_now(at(text), settings) for text in ('2027-03-25 09:00:00', '2027-03-25 17:59:59', '2027-03-25 18:00:00', '2027-03-25 08:59:59')}

    # then
    assert seen == {'2027-03-25 09:00:00': True, '2027-03-25 17:59:59': True, '2027-03-25 18:00:00': False, '2027-03-25 08:59:59': False}


def test_weekend_is_closed_with_the_default_work_days_and_business_days_does_not_change_it(berlin):
    # given
    saturday = at('2027-03-27 10:00')

    # when
    seen = [workhours.open_now(saturday, hours(business_days=flag)) for flag in (True, False)]

    # then
    assert seen == [False, False]


def test_a_sunday_to_thursday_week(berlin):
    # given
    settings = hours(work_days=('sun', 'mon', 'tue', 'wed', 'thu'))

    # when
    friday = workhours.open_now(at('2027-03-19 10:00'), settings)
    sunday = workhours.open_now(at('2027-03-21 10:00'), settings)
    after_thursday = workhours.next_start(at('2027-03-18 18:30'), settings)

    # then
    assert (friday, sunday) == (False, True)
    assert after_thursday == at('2027-03-21 09:00')


def test_work_days_setting_is_validated(store):
    # given
    live = Live(load_settings(lambda: {}), TunableStore(store.db))

    # when
    refused = []
    for raw in ('', 'funday', 'mon, funday'):
        with pytest.raises(Invalid) as caught:
            live.set('notify.work-days', raw, ALICE)
        refused.append(str(caught.value))
    live.set('notify.work-days', 'Mon, mon,TUE', ALICE)

    # then
    assert all(refused)
    assert live.current().work_days == ('mon', 'tue')
    assert load_settings(env={'SKOPAX_WORK_DAYS': ''}).work_days == ('mon', 'tue', 'wed', 'thu', 'fri')
    assert load_settings(env={'SKOPAX_WORK_DAYS': 'funday'}).work_days == ('mon', 'tue', 'wed', 'thu', 'fri')
    assert load_settings(env={'SKOPAX_WORK_DAYS': 'Sat, funday, sun, sat'}).work_days == ('sat', 'sun')


def test_saturday_counts_when_it_is_a_work_day(berlin):
    # given
    settings = hours(work_days=('mon', 'tue', 'wed', 'thu', 'fri', 'sat'))

    # then
    assert workhours.open_now(at('2027-03-27 09:00'), settings) is True
    assert workhours.next_start(at('2027-03-26 18:30'), settings) == at('2027-03-27 09:00')


def test_start_and_end_are_times_and_the_end_comes_after_the_start(store):
    # given
    live = Live(load_settings(lambda: {}), TunableStore(store.db))

    # when
    refused = []
    for key, raw in (('notify.work-start', ''), ('notify.work-start', '9am'), ('notify.work-end', '24:00'), ('notify.work-end', '09:00'), ('notify.work-end', '08:30'), ('notify.work-start', '18:00')):
        with pytest.raises(Invalid) as caught:
            live.set(key, raw, ALICE)
        refused.append(str(caught.value))
    live.set('notify.work-start', '07:30', ALICE)
    live.set('notify.work-end', '16:00', ALICE)

    # then
    assert all(refused)
    assert (live.current().work_start, live.current().work_end) == ('07:30', '16:00')


def test_resetting_the_start_past_the_saved_end_is_refused(store):
    # given
    live = Live(load_settings(lambda: {}), TunableStore(store.db))
    live.set('notify.work-start', '06:00', ALICE)
    live.set('notify.work-end', '08:00', ALICE)

    # when
    with pytest.raises(Invalid):
        live.set('notify.work-start', None, ALICE)

    # then
    assert (live.current().work_start, live.current().work_end) == ('06:00', '08:00')


def test_a_bad_start_or_end_from_the_config_falls_back_to_the_defaults():
    # when
    bad_time = load_settings(env={'SKOPAX_WORK_START': '9am', 'SKOPAX_WORK_END': '17:00'})
    turned = load_settings(env={'SKOPAX_WORK_START': '18:00', 'SKOPAX_WORK_END': '08:00'})
    good = load_settings(env={'SKOPAX_WORK_HOURS': 'true', 'SKOPAX_WORK_START': '08:00', 'SKOPAX_WORK_END': '17:00'})

    # then
    assert (bad_time.work_start, bad_time.work_end) == ('09:00', '17:00')
    assert (turned.work_start, turned.work_end) == ('09:00', '18:00')
    assert (good.work_hours, good.work_start, good.work_end) == (True, '08:00', '17:00')


def test_next_start_from_friday_evening_is_monday_nine(berlin):
    # given
    settings = hours()

    # when
    found = workhours.next_start(at('2027-03-19 18:30'), settings)

    # then
    assert found == at('2027-03-22 09:00')


def test_next_start_before_the_start_is_the_same_morning(berlin):
    # given
    settings = hours()

    # when
    found = workhours.next_start(at('2027-03-23 06:15'), settings)

    # then
    assert found == at('2027-03-23 09:00')


def test_next_start_over_a_dst_change(berlin):
    # given
    settings = hours()

    # when
    spring = local(workhours.next_start(at('2027-03-27 20:00'), settings))
    autumn = local(workhours.next_start(at('2027-10-30 20:00'), settings))

    # then
    assert (spring.date(), spring.hour, spring.minute, spring.utcoffset()) == (dt.date(2027, 3, 29), 9, 0, dt.timedelta(hours=2))
    assert (autumn.date(), autumn.hour, autumn.minute, autumn.utcoffset()) == (dt.date(2027, 11, 1), 9, 0, dt.timedelta(hours=1))


def test_a_start_missing_or_repeated_on_a_dst_night_takes_the_first_valid_instant(berlin):
    # given
    settings = hours(work_start='02:30', work_end='18:00', work_days=('sun',))

    # when
    missing = workhours.next_start(at('2027-03-27 23:00'), settings)
    repeated = workhours.next_start(at('2027-10-30 23:00'), settings)

    # then
    assert missing == at('2027-03-28 01:00', 'UTC')
    assert workhours.open_now(missing, settings) is True
    assert workhours.open_now(missing - 1, settings) is False
    assert repeated == at('2027-10-31 00:30', 'UTC')


def test_holds_only_below_critical_and_not_for_the_actor_themselves(berlin):
    # given
    settings = hours()
    night = at('2027-03-24 23:00')

    # when
    seen = [workhours.holds(card('crit'), night, settings, by='server', to=ALICE),
            workhours.holds(card('high'), night, settings, by='server', to=ALICE),
            workhours.holds(card('high'), night, settings, by=ALICE, to=ALICE),
            workhours.holds(card('high'), night, settings, by=ALICE, to=BOB),
            workhours.holds(None, night, settings, by='server', to=ALICE),
            workhours.holds(card('warn'), night, settings),
            workhours.holds(card('info'), night, settings, by='server', to='server'),
            workhours.holds(card('high'), at('2027-03-24 10:00'), settings, by='server', to=ALICE)]

    # then
    assert seen == [False, True, False, True, False, True, True, False]


def test_an_api_token_counts_as_the_server_even_for_its_own_action(berlin):
    # given
    settings = hours()
    night = at('2027-03-24 23:00')

    # when
    seen = [workhours.holds(card('high'), night, settings, by='token:nightly', to='token:nightly'),
            workhours.holds(card('high'), night, settings, by='token', to='token'),
            workhours.drops('resolved', card('warn'), night, settings, by='token:nightly', to='token:nightly'),
            workhours.holds(card('crit'), night, settings, by='token:nightly', to='token:nightly')]

    # then
    assert seen == [True, True, True, False]


def test_server_actors_name_the_actors_the_code_uses():
    # given
    used = {SERVER_BY, SYSTEM, POD_BY, AUTO_RESOLVED_BY, SWEEP_BY, UPGRADE_BY, AUTO_BY, NUMBERS_BY, SETTLED_BY, SELF_REVIEW_BY, *INVESTIGATOR_BY}

    # then
    assert used <= workhours.SERVER_ACTORS
    assert ALICE not in workhours.SERVER_ACTORS


def test_closing_kinds_are_dropped_not_held(berlin):
    # given
    settings = hours()
    night = at('2027-03-24 23:00')

    # when
    closing = {kind: workhours.drops(kind, card('high'), night, settings, by='server', to=ALICE) for kind in ('auto-resolved', 'stopped', 'closing', 'resolved', 'cleared')}
    other = workhours.drops('assigned', card('high'), night, settings, by='server', to=ALICE)
    critical = workhours.drops('resolved', card('crit'), night, settings, by='server', to=ALICE)
    day = workhours.drops('resolved', card('high'), at('2027-03-24 10:00'), settings, by='server', to=ALICE)

    # then
    assert set(closing.values()) == {True}
    assert workhours.CLOSING == frozenset(closing)
    assert (other, critical, day) == (False, False, False)


def test_turning_it_off_opens_at_once(berlin):
    # given
    settings = hours()
    night = at('2027-03-27 03:00')
    held = workhours.holds(card(), night, settings, by='server', to=ALICE)

    # when
    off = dataclasses.replace(settings, work_hours=False)

    # then
    assert held is True
    assert workhours.open_now(night, off) is True
    assert workhours.next_start(night, off) == night
    assert workhours.holds(card(), night, off, by='server', to=ALICE) is False


def test_a_zone_change_is_read_at_each_call():
    # given
    settings = hours()
    instant = at('2027-03-24 08:30', 'UTC')
    clock.set_zone('UTC')
    before = (workhours.open_now(instant, settings), workhours.next_start(instant, settings))

    # when
    clock.set_zone(BERLIN)
    after = (workhours.open_now(instant, settings), workhours.next_start(instant, settings))
    clock.set_zone('America/New_York')
    west = (workhours.open_now(instant, settings), workhours.next_start(instant, settings))

    # then
    assert before == (False, at('2027-03-24 09:00', 'UTC'))
    assert after == (True, instant)
    assert west == (False, at('2027-03-24 09:00', 'America/New_York'))
