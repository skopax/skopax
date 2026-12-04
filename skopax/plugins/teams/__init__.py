from collections.abc import Mapping

from skopax import tags
from skopax.contract import Capabilities, Context, Download, Field, HttpError, Inbound, Outbound, Plugin, Setup, ReadError, Setting, TestResult, call
from skopax.kit import connection
from skopax.kit.links import sendable
from skopax.messages import msg
from skopax.plugins.teams import bot, cards, package

ID = 'teams'
TIMEOUT_S = 8
SEVS = ('warn', 'high', 'crit')
METHODS = ('webhook', 'bot')
WEBHOOK = ('method', 'webhook')
BOT = ('method', 'bot')
TOOK = 'Teams took the test post'
BUTTONS_HELP = ('Adds the buttons Take, Resolve, Mark as known noise and Mute 24 h to the bot posts, so the support team can act from Teams. Everyone sees the buttons; only people with an operator account may use them. Needs three steps by your Microsoft 365 admins: '
                'set the messaging endpoint of the Azure Bot to https://<your Skopax address>/api/teams/messages, allow inbound calls from Microsoft to that address, and upload the new app package of this instance. Guests from other tenants and government clouds cannot use the buttons.')


def webhook_of(ctx: Context) -> str:
    return str((ctx.instance.config.get('webhook') if ctx.instance is not None else '') or '').strip()


def send(ctx: Context, message: dict) -> None:
    call(ctx.http(), 'POST', webhook_of(ctx), body=cards.render(message), timeout=TIMEOUT_S)


def post(ctx: Context, message: dict) -> dict:
    if bot.is_bot(bot.config_of(ctx)):
        return bot.post(ctx, message)
    if not sendable(webhook_of(ctx)):
        return {'ok': False, 'status': 0}
    try:
        send(ctx, message)
    except HttpError as e:
        return {'ok': False, 'status': e.code}
    return {'ok': True, 'status': 200}


def update(ctx: Context, ref: dict, message: dict) -> dict:
    if not bot.is_bot(bot.config_of(ctx)):
        return {'ok': False, 'status': 0, 'retry': False, 'reason': msg('teams.bot.webhook_only')}
    return bot.update(ctx, ref, message)


def reply(ctx: Context, ref: dict, text: str, buttons: dict | None = None) -> dict:
    if not bot.is_bot(bot.config_of(ctx)):
        return {'ok': False, 'status': 0, 'retry': False, 'reason': msg('teams.bot.webhook_only')}
    return bot.reply(ctx, ref, text, buttons)


def member(ctx: Context, service: str, conversation: str, person: str) -> dict:
    if not bot.is_bot(bot.config_of(ctx)):
        return {'ok': False, 'status': 0, 'retry': False, 'reason': msg('teams.bot.webhook_only')}
    return bot.member(ctx, service, conversation, person)


def warm(ctx: Context) -> dict:
    if not bot.is_bot(bot.config_of(ctx)):
        return {'ok': False, 'status': 0, 'retry': False, 'reason': msg('teams.bot.webhook_only')}
    return bot.warm(ctx)


def listening(config: Mapping[str, str]) -> bool:
    return bot.is_bot(config) and str(config.get('buttons') or '').strip() == 'true' and bot.problem(config) is None


def render(ctx: Context, message: dict) -> dict:
    return cards.card_of(message)


def ready(ctx: Context) -> str | None:
    config = bot.config_of(ctx)
    return bot.problem(config) if bot.is_bot(config) else None


def bot_step(answer: dict, done: list[str], step: str) -> None:
    if answer.get('ok') is not True:
        reason = str(answer.get('reason') or msg('connection.status', status=answer.get('status') or 0))
        raise ReadError(int(answer.get('status') or 0), msg('teams.bot.test_stopped', done=', '.join(done), reason=reason) if done else reason)
    done.append(step)


def bot_tested(ctx: Context) -> str:
    done: list[str] = []
    posted = bot.post(ctx, {'kind': 'test', 'title': msg('routes.test_title'), 'text': msg('routes.test')})
    bot_step(posted, done, msg('teams.bot.step_post'))
    ref = posted.get('ref')
    if ref is None:
        raise ReadError(0, msg('teams.bot.test_no_ref', done=', '.join(done)))
    bot_step(bot.update(ctx, ref, {'kind': 'test', 'title': msg('routes.test_title'), 'text': msg('routes.bot_test_updated')}), done, msg('teams.bot.step_update'))
    bot_step(bot.reply(ctx, ref, msg('routes.bot_test_reply')), done, msg('teams.bot.step_reply'))
    return msg('teams.bot.test_ok')


def app_package(ctx: Context) -> bytes:
    config = bot.config_of(ctx)
    if not bot.is_bot(config):
        raise ReadError(409, msg('teams.bot.package_webhook', instance=ctx.instance.name if ctx.instance is not None else ''))
    app_id = str(config.get('app-id') or '').strip()
    if not bot.GUID.fullmatch(app_id):
        raise ReadError(409, msg('teams.bot.package_none'))
    return package.build(app_id, str(config.get('buttons') or '').strip() == 'true')


def tested(ctx: Context) -> str:
    try:
        send(ctx, {'kind': 'test', 'title': msg('routes.test_title'), 'text': msg('routes.test')})
    except HttpError as e:
        if e.code == 403:
            raise ReadError(403, msg('teams.denied', status=403)) from None
        if e.code == 404:
            raise ReadError(404, msg('teams.gone')) from None
        raise
    return TOOK


def test(ctx: Context) -> TestResult:
    config = bot.config_of(ctx)
    asking = bot.is_bot(config)
    if asking and bot.problem(config) is not None:
        return TestResult(False, str(bot.problem(config)), 0)
    if not asking and not sendable(webhook_of(ctx)):
        return TestResult(False, msg('integrations.route_link'), 0)
    if not str(config.get('tags') or '').strip() and not str(config.get('keys') or '').strip():
        return TestResult(False, msg('integrations.route_empty'), 0)
    return connection.result(lambda: bot_tested(ctx) if asking else tested(ctx))


PLUGIN = Plugin(
    id=ID, name='Microsoft Teams', version='0.3.0', category='chat',
    description='Posts the cards a route takes to a Microsoft Teams channel, either through the Workflows URL configured for it or as an Azure Bot that can update and answer its posts.', icon='icon.svg',
    author='Skopax', licence='AGPL-3.0-only', core='>=0.1,<0.10', edition='community', capabilities=Capabilities(hosts=('login.microsoftonline.com', '@service-url', bot.SERVICE_HOSTS[0]), secrets=('webhook', 'client-secret')),
    fields=(Field('method', 'Send with', 'choice', default='webhook', choices=METHODS, choice_labels={'webhook': 'Workflows webhook', 'bot': 'Azure Bot'},
                  help='A Workflows webhook posts a card and cannot change it later. An Azure Bot posts as a bot in one channel and keeps the card current: it can redraw the card and reply in its thread.'),
            Field('webhook', 'Webhook', 'secret', required=True, show_if=WEBHOOK, help='The https address Teams Workflows gives for posting to the channel; it is kept secret.'),
            Field('app-id', 'Application (client) ID', 'text', required=True, show_if=BOT, check=bot.guid_problem('Application (client) ID'), help='The application (client) ID of the Azure Bot, a GUID shown on the bot\'s Configuration page.'),
            Field('tenant-id', 'Directory (tenant) ID', 'text', required=True, show_if=BOT, check=bot.guid_problem('Directory (tenant) ID'), help='The directory (tenant) ID of your Microsoft 365 organisation, a GUID; the Azure Bot is single tenant in it.'),
            Field('client-secret', 'Client secret', 'secret', required=True, show_if=BOT, help='A client secret of the Azure Bot app registration; it is kept secret and expires on the date Azure shows.'),
            Field('channel-link', 'Channel link', 'text', required=True, show_if=BOT, check=bot.channel_problem, help='In Teams choose More options on the channel, then Get link to channel, and paste the address. The bot must be added to that team.'),
            Field('buttons', 'Buttons', 'bool', show_if=BOT, help=BUTTONS_HELP),
            Field('tags', 'Card tags', 'text', check=tags.terms_problem, suggest=tags.suggested, separator=',', help='Comma list of card tag ids or names this route takes, such as infra, developer. A route needs card tags or card keys.'),
            Field('mentions', 'Mentions', 'text', help='Comma list of email addresses mentioned in each post.'),
            Field('keys', 'Card keys', 'text', help='Comma list of card key patterns this route takes, with * and ?, such as log|checkout-*|*.'),
            Field('min-sev', 'Lowest severity', 'choice', choices=SEVS, choice_labels={'warn': 'Warning', 'high': 'High', 'crit': 'Critical'}, help='Cards below it are not posted on their own; empty uses the Teams lowest severity setting. Typo cards reach business tag routes at any severity.'),
            Field('service-url', 'Service URL', 'url', show_if=BOT, group='advanced', check=bot.service_problem,
                  help='The Microsoft bot service address; empty uses https://smba.trafficmanager.net/teams/. Change it only for a regional or government cloud, such as https://smba.trafficmanager.net/emea/. Only https addresses of Microsoft bot service hosts are accepted.')),
    settings=(Setting('repeat-days', 'Teams repeat days', 'Days before a card already posted to a channel is posted there again when it fires again or gets another tag; 0 posts every time',
                      'float', '7', low=0, high=365),
              Setting('min-sev', 'Teams lowest severity', 'Cards below this severity are not posted to a Teams channel on their own; it is also the default of a key route with no lowest severity of its own, and a key route\'s own lowest severity replaces it, higher or lower. While it is not set, tag routes take cards from Warning up and key routes from High up. Typo cards reach business tag routes at any severity',
                      'choice', 'high', choices=SEVS),
              Setting('fixed-posts', 'Teams fixed posts', 'Posts a fixed message to a business channel when a card it was told about as info closes after that post', 'bool', 'false')),
    test=test, test_posts=True, downloads=(Download('app-package', 'teams-app-package.zip', 'application/zip', app_package),),
    outbound=Outbound(post, 'tags', 'mentions', link_field='webhook', keys_field='keys', sev_field='min-sev', ready=ready, link=bot.link_of, update=update, reply=reply,
                      inbound=Inbound('app-id', 'tenant-id', listening, bot.service_of, member, render, warm)),
    setup=Setup(steps=(
        'Choose how Skopax sends. A Workflows webhook is the simplest; an Azure Bot also keeps each card current and replies in its thread, and needs an Azure admin once.',
        "Workflows webhook: in Teams open Workflows and create a flow that receives a webhook request and posts to a channel. Pick the team and channel, then Save. Pick a flow type that lets the Skopax server post.",
        "Workflows webhook: copy the flow's HTTP POST URL into Webhook. It is a secret: anyone who has it can post to the channel. The workflow owner must be allowed to post in that channel.",
        'Azure Bot: in the Azure portal create an Azure Bot, single tenant, add its Microsoft Teams channel, and create a client secret. Copy the application ID, the directory (tenant) ID and the secret into the fields.',
        'Azure Bot: in Teams choose More options on the channel, then Get link to channel, and paste it into Channel link. Save the instance, then download its app package from /api/admin/plugins/teams/instances/NAME/downloads/app-package (admins only).',
        'Azure Bot: in Teams choose Apps, Manage your apps, Upload an app, and upload the package. Add it to the team that owns the channel; without that the bot is refused with HTTP 403.',
        'Azure Bot buttons: to let the support team act from Teams, switch Buttons on, set the messaging endpoint of the Azure Bot to https://<your Skopax address>/api/teams/messages, allow inbound calls from Microsoft, and upload the new app package again.',
        'Fill in Card tags or Card keys, since a route needs one of them, then choose Test connection. A bot instance posts a test card, updates it and replies in its thread, and says which step failed.',
    ), docs='https://support.microsoft.com/en-us/teams/apps-service/create-incoming-webhooks-with-workflows-for-microsoft-teams', docs_label='Microsoft Teams: webhooks with Workflows'),
)
