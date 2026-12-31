# API

The page talks to a JSON API under `/api/`. An API token lets a script, a CI job or another tool call the same API with the role you give it. This page covers getting a token, what each role may call, how to call and what comes back, curl examples for the common jobs, and an index of every `/api/` route.

- [Get a token](#get-a-token)
- [What a token can never do](#what-a-token-can-never-do)
- [Call the API](#call-the-api)
- [Common tasks](#common-tasks)
- [Direct tools](#direct-tools)
- [Free-form bodies](#free-form-bodies)
- [The interactive reference](#the-interactive-reference)
- [Route index](#route-index)

## Get a token

**On the page.** An admin opens Settings > Access > API tokens, fills in Name, Role and Expires, and chooses Create token. The token is shown once, with a note to copy it now: Skopax keeps only a hash, so a lost token cannot be shown again and has to be replaced.

**Through the API.** An admin token (or an admin signed in on the page) calls `POST /api/admin/tokens`:

```bash
curl -s -X POST "$HOST/api/admin/tokens" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"name":"ci-bot","role":"operator","expiresDays":30}'
```

It answers 201 with the token's record and, in `token`, the secret:

```json
{"id":"b11f244e","name":"ci-bot","role":"operator","createdBy":"alice@example.com","createdAt":"2026-12-02T10:17:03Z","lastUsed":null,"revoked":false,"expiresAt":"2027-01-01T10:17:03Z","token":"skopax_<id>_<secret>"}
```

- **Name.** 1 to 80 characters: lowercase letters, digits, dot, dash or underscore, starting with a letter or a digit. It must be unused, and `bootstrap` is reserved. A bad or taken name answers 422 with the reason. The activity log and an action's `requestedBy` record it as `token:<name>`.
- **Role.** `viewer`, `operator` or `admin`; see below.
- **Expiry.** `expiresDays` is a whole number from 1 to 3650; leave it out for a token that never expires. From the expiry on, the token is refused.
- **Fields.** This route refuses a field it does not know with 422.
- **Who made it.** A token made with an admin token counts as made by that token's creator.

**Roles.** A token has the powers of its role, the same as a person with that role (see [Roles](sign-in.md#roles)):

- `viewer` reads the board, cards, runs, deploys, reports and the activity log.
- `operator` also acts on cards and asks the investigator: everything that needs the operator role in the [route index](#route-index), and the routes marked "operator token" that only tokens may call.
- `admin` also calls every `/api/admin/` route, so it can create and revoke tokens and change Settings.

A token never has more access than the person who made it. Each call uses the lower of the token's role and its creator's role as they are now, so lowering or disabling a person reaches their tokens at once, on every pod. A token whose creator is disabled or gone is refused. A token made from a password session is also refused once its creator is turned into a single sign-on only account. A token made from a single sign-on session is refused for good once SSO is switched off (see [Sign in with SSO](sign-in.md#sign-in-with-sso)).

**Revoke.** `DELETE /api/admin/tokens/<id>` (the `id` is in the list), or Revoke on the token's row in Settings. It works at once and cannot be undone: make a new token to replace it. It answers 204, also for a token that was revoked already, and 404 `No such token.` for an id that never existed. `GET /api/admin/tokens` lists every token with its `role`, `createdBy`, `createdAt`, `lastUsed` (written at most once a minute), `revoked`, `expiresAt` and `endedByStop`, never the secret.

**The bootstrap token.** The environment variable `SKOPAX_TOKEN` sets one more token that acts as an admin, never expires and is not in the list. It is for the first setup and for emergencies, such as getting back in when SSO is wrong. It shows as `token:bootstrap`, and a token made with it has no person above it, so only its own role limits that token. Prefer named tokens: they carry their own role, can be revoked and can expire. See [Configuration](configuration.md#settings).

## What a token can never do

- **MCP.** Neither an API token nor `SKOPAX_TOKEN` opens `/mcp`: it takes only access tokens from your identity provider (see [MCP](sign-in.md#mcp)).
- **Page-only routes.** Changing your own password (`POST /api/me/password`), your own name (`PATCH /api/me`) and your own notice e-mail (`/api/me/notice-mail`) need a person signed in on the page; a valid token gets 403 `This route is for the page only; API tokens cannot use it.`, and a call with no sign-in gets 401 `log in first`. The same goes for the Chat page under `/chat` and for `/chat-continue/<id>`.
- **Paging on-call.** An action of type `oncall` answers 403 `Paging on-call is for a person signed in on the page` for a token, and `GET /api/oncall` answers 403 `On-call names are for people signed in on the page`.
- **Inboxes.** A token is not a person, so it has no notifications: those routes answer an empty list.
- **Admin work above its role.** A viewer or operator token on an admin route gets 403 `this token's role is too low`.
- **SSO off.** Settings refuses to switch single sign-on off while no active local admin with a password exists, unless the request carries the bootstrap token or an API token made from a password session; a token made from an SSO session does not count, because it stops working as soon as SSO is off (see [Sign in with SSO](sign-in.md#sign-in-with-sso)).
- **Questions at a higher level.** A question asked with a token counts as `viewer` for outside MCP connections, whatever the token's role (see [Outside MCP servers](plugins.md#outside-mcp-servers)).

`POST /api/teams/messages` is the one route that is open to Microsoft and to nobody else. It takes no Skopax token and no login: every call must carry the bearer token Microsoft's Bot Framework signs for the Azure Bot of a Teams instance with Buttons on (RS256, issuer `https://api.botframework.com`, the instance's application ID as audience, the signing key endorsed for `msteams`, and a `serviceurl` claim equal to the `serviceUrl` of the activity, a public cloud host only). Anything else answers 401 with an empty body and does nothing; a body over 64 KiB answers 413. Buttons from a government cloud or from a guest of another tenant are refused. It is rate limited per address. Set it as the messaging endpoint of the Azure Bot (see [Microsoft Teams](plugins.md#microsoft-teams)).

Some routes work the other way round. The routes marked "operator token" in the index need a token of the operator role or above and refuse a person on the page with 401. `PUT /api/slack-drafts` and `PUT /api/deploy-reports/<id>/slack-draft` work for tokens only and answer a person with 410, and the two `slack-hold` routes answer everyone 410.

## Call the API

**Address.** The same address as the page: the host people open in the browser, behind your proxy or ingress if there is one. The examples below use two shell variables, `HOST` for the address and `TOKEN` for the token:

```bash
HOST=https://skopax.example.com
read -rs TOKEN
```

`read -rs TOKEN` asks for the token without showing it and keeps it out of your shell history. In a CI job, take it from the job's secret store instead.

**Request.** Send the token as `Authorization: Bearer <token>` (the word `Bearer` in any case). Send a body as JSON with `Content-Type: application/json`. Answers are JSON, with times as UTC like `2026-12-02T10:17:03Z`, except the image routes and the 204 answers, which have no body.

**Reads without a token.** When Read without login is on, a GET needs no token, and a GET with no `Authorization` header is answered as a guest: the numbers about spend and some details are left out. A GET that does send a token is judged on that token: a wrong, revoked or expired one gets 401 `missing or wrong token`, as a POST does, so a script with a stale token fails loudly in place of reading less. Leave the header out to read as a guest. Check that you get the answer a token gets. Everything that changes something always needs a token.

**Errors.** An error is a JSON object with `detail`:

| Status | When | `detail` |
| --- | --- | --- |
| 401 | no token on a call that needs one | `log in first` |
| 401 | a wrong, revoked or expired token, or one whose creator is disabled or gone, on any call, also a GET while Read without login is on | `missing or wrong token` |
| 403 | the token's role is too low | `this token's role is too low` |
| 403 | a valid token on a page-only route, or on a page-only action such as paging on-call | a sentence that says so |
| 404 | no such card, run, chat, notice, token or check | a sentence naming it |
| 409 | the call is right but the state is not: a feature is off, the investigator is not set up, a probe is off, a stale `X-Base-Rev` (this one also carries `rev`) | a sentence that says why |
| 410 | a Slack draft or hold call that is gone, or draft calls from a person | a sentence that says so |
| 413 | a question longer than the chat message length (`chat.max-chars`, 1000 by default), or a request body over the app-wide limit: 2 MiB for every route, 4 MiB for `/mcp`, and the smaller limit of a route that has one (forms, icons, Teams). A declared Content-Length over the limit is refused at once and a streamed body is cut at the limit | a sentence with the limit, or `request body too large` |
| 422 | the body or query is wrong, or a body holds a field the route does not know (`POST /api/actions` names it in `loc`) | a list of `{type, loc, msg}`, or one sentence for a check the server makes itself |
| 429 | a limit is reached (below) | a sentence with the limit |
| 502, 503 | Slack or Jira refused or is not set up, or the database is unreachable | a sentence that says so |

A 422 from the body check reads like this, and `loc` names the field:

```json
{"detail":[{"type":"value_error","loc":["body"],"msg":"Value error, kind is one of fixed, handled, duplicate"}]}
```

A card action that is refused after the body was accepted, such as linking a bad ticket key, is not an error status: the call answers 201 with the action's `status` set to `failed` and the reason in `result`.

**Limits that apply to tokens.**

- Asks: `page.ask-cap` (6 an hour by default) counts asks from the page and from tokens together, for everyone; one more answers 429 until the hour has room. `0` refuses every ask.
- Chat: `chat.daily-cap` (30 by default) is per token and day; one more answers 429.
- Search: `GET /api/search` takes 30 calls a minute for each token; one more answers 429 with a `Retry-After` header in seconds.
- Direct tools: `POST /api/direct-tools/{name}` takes 60 calls a minute for each token or person, 8 calls running at once on a server process and 4 for each token or person, and an hourly limit for a tool with a per-run limit; over a limit it answers 429 with a `Retry-After` header in seconds. See [Direct tools](#direct-tools).
- Message length: `chat.max-chars` (1000 by default) caps a question or chat message; a longer one answers 413.
- Re-assessing a deploy report (`assess`) has its own count with the same `page.ask-cap` limit, and answers 429 the same way.
- Admin: sending a test mail from a mail server instance is limited to 5 an hour for each admin, and answers 429.
- These are the limits that apply to tokens' usual calls.

## Common tasks

Every example sends one request and uses the variables above. The role in the heading is the lowest that may call it.

### List open cards

Viewer. `GET /api/state` answers the whole board; the cards are in `anomalies`:

```bash
curl -s "$HOST/api/state" -H "Authorization: Bearer $TOKEN" \
  | jq '.anomalies[] | select(.status == "open") | {num, key, sev, svc, label}'
```

A card has `key`, `num` (its number, assigned once), `sev` (`crit`, `high`, `warn` or `info`), `status` (`open` while it fires, `cleared` after it stopped), `svc`, `label`, `what` and, when they apply, `triage` (`progress` for a taken card, `handled` for a resolved one), `owner`, `ticket` and `muted`. The answer also has `sweptIso`, `nextIso`, `sources`, `history`, `information` and `rev`.

### Get one card

Viewer. By number:

```bash
curl -s "$HOST/api/cards/7" -H "Authorization: Bearer $TOKEN"
```

It answers the card with `live` true and `last`, the latest action on it. A number that was never given answers 404 `no card #7`; a card that is gone answers from its history with `live` false.

There is no route that takes a key alone for a card. Find the key in `GET /api/state`, then read what happened on it, its actions and activity lines:

```bash
curl -s --get "$HOST/api/card-history" -H "Authorization: Bearer $TOKEN" \
  --data-urlencode "key=log|checkout-bff|ERROR|timeout" --data-urlencode "limit=20"
```

### Act on a card

Operator. Every card action is a `POST /api/actions` with a `type` and the card's `key`:

```bash
curl -s -X POST "$HOST/api/actions" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"take","key":"log|checkout-bff|ERROR|timeout","reason":"looking at the last deploy"}'
```

The answer is 201 with the stored action:

```json
{"type":"take","key":"log|checkout-bff|ERROR|timeout","reason":"looking at the last deploy","target":"log|checkout-bff|ERROR|timeout","requestedBy":"token:ci-bot","status":"done","requestedAt":"2026-12-02T10:17:03Z","doneAt":"2026-12-02T10:17:03Z","result":"In progress ...","id":"01a23641f9a8702b8f2918983dedd0a0"}
```

Card actions happen at once, so `status` is `done` and `result` says what happened; `failed` means it was refused, with the reason in `result`. Fields this route does not know are ignored. The fields besides `type` and `key`:

| `type` | Fields | What it does |
| --- | --- | --- |
| `take` | `reason`, `ticket` | Moves the card to In progress, held by the token. |
| `resolve` | `kind` (`fixed`, `handled` or `duplicate`; default `handled`), `ref` (needed for `duplicate`: the other card's number or key), `reason`, `ticket` | Closes the card as Fixed, No action needed or Duplicate. |
| `mute` | `hours` (more than 0, at most 720; default 24), `reason` | Mutes the card for that long. |
| `known` | `reason` | Marks the card as known noise, without an end. |
| `unmute` | | Lifts a mute. |
| `reopen` | | Opens a resolved or muted card again. |
| `keep` | | Keeps the card open against auto-resolve. |
| `link` | `ticket` (a Jira key such as `OPS-123`) | Links the ticket and moves the card to In progress. |
| `severity` | `sev` (`crit`, `high`, `warn`, `info` or `auto`) | Sets the severity by hand, or `auto` to follow the signal again. |
| `group` | `parent` (the key of another open card) | Merges the card under that parent. |
| `ticket` | `title`, `description`, `points`, `project`, `epic`, `scope`, `sprint`, `fields`, `reason` | Creates a Jira ticket for the card; needs Jira set up. |
| `dive`, `ask`, `assess` | see below | Queue work for the investigator; they answer `requested`. |
| `postdeploy` | | Asks the post-deploy check to run. |
| `oncall` | | Pages on-call; never for a token. |

More examples, each a separate call:

```bash
curl -s -X POST "$HOST/api/actions" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"mute","key":"log|checkout-bff|ERROR|timeout","hours":4,"reason":"planned maintenance"}'
curl -s -X POST "$HOST/api/actions" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"known","key":"log|checkout-bff|ERROR|timeout","reason":"expected noise"}'
curl -s -X POST "$HOST/api/actions" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"severity","key":"log|checkout-bff|ERROR|timeout","sev":"crit"}'
curl -s -X POST "$HOST/api/actions" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"link","key":"log|checkout-bff|ERROR|timeout","ticket":"OPS-123"}'
curl -s -X POST "$HOST/api/actions" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"resolve","key":"log|checkout-bff|ERROR|timeout","kind":"fixed","reason":"rolled back checkout-bff"}'
curl -s -X POST "$HOST/api/actions" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"reopen","key":"log|checkout-bff|ERROR|timeout"}'
```

**Unknown fields.** A body with a field this route does not know is refused with 422 and the field is named in `loc`, such as `["body", "hour"]` for `{"type":"mute","key":"...","hour":4}` (the field is `hours`). Nothing is queued, so a typo can no longer turn a mute into the default 24 hours. The same goes for any other misspelled field, such as `tickt` for `ticket`.

**Assign.** Assigning is its own route, not an action type. Operator; `name` and `email` name the person, or send `"me": true` to take the card as the token:

```bash
curl -s -X PUT "$HOST/api/assignee" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"key":"log|checkout-bff|ERROR|timeout","name":"Alice","email":"alice@example.com"}'
```

It answers 200 with `owner`, `assigned` and the state of the person's notice. A key that is a group of planned maintenance or an information row answers 409.

### Ask the investigator

Operator. The AI must be set up and the Investigator switch on, or the call answers 409 with what is missing. Two ways.

**A chat.** `POST /api/chats` sends a message, and `GET /api/chats/<id>` reads the chat back. `cards` (at most 3 card keys) tells the investigator which cards the question is about; send `chatId` to continue a chat:

```bash
curl -s -X POST "$HOST/api/chats" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"text":"Why did checkout-bff 5xx rise?","cards":["log|checkout-bff|ERROR|timeout"]}'
```

It answers 201 with the chat: its `id`, its `messages` and `pending`, true until the answer is there. Poll the chat until `pending` is false; the answer is in `messages[].answer`:

```bash
curl -s "$HOST/api/chats/$CHAT_ID" -H "Authorization: Bearer $TOKEN"
```

While a message is pending, another one in the same chat answers 409. A chat is private to the token that wrote it, unless it is shared with `PUT /api/chats/<id>/share`; anyone else gets 404.

**An ask.** The same question as a queued action, which the page's Ask the investigator uses. `key` is `ask`; `text` is the question and `cards` the card keys:

```bash
curl -s -X POST "$HOST/api/actions" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"ask","key":"ask","text":"Why did checkout-bff 5xx rise?","cards":["log|checkout-bff|ERROR|timeout"]}'
```

It answers 201 with the action, `status` `requested` and `source` `api`, and its `id`. `GET /api/requests` lists the latest asks from the page and the API; the one with that `id` gets a `run` when the investigator took it, and the answer is in `run.recap`:

```bash
curl -s "$HOST/api/requests?limit=20" -H "Authorization: Bearer $TOKEN"
```

### Start an investigation

Operator. `dive` queues an investigation of one card, the same as Investigate on the page. It answers 201 with `status` `requested`, and the investigator takes it from the queue; a 409 says the investigator is off:

```bash
curl -s -X POST "$HOST/api/actions" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"type":"dive","key":"log|checkout-bff|ERROR|timeout"}'
```

`GET /api/actions?status=requested` shows what is queued. Once the run has started, it is in the list of investigations below, with this action's `id` as its `actionId`.

### List investigations

Viewer. The runs of one card, newest first, then one run in full. A run has `id`, `keys`, `startedAt`, `outcome`, `usd`, `recap` (the finding, as text), `trigger`, `actionId` (the action that started it) and `toolCalls`, a count in the list:

```bash
curl -s --get "$HOST/api/investigations" -H "Authorization: Bearer $TOKEN" \
  --data-urlencode "key=log|checkout-bff|ERROR|timeout" --data-urlencode "limit=5"
curl -s "$HOST/api/investigations/$RUN_ID" -H "Authorization: Bearer $TOKEN"
```

### Team notices

Operator. A team notice is something a person told the bot to remember, such as planned work. The list holds the last `days` days (1 to 30; 7 by default), with `active` true for the ones in force now. Forgetting one answers the notice, keeps it in the history and writes an activity line; an id that is not there answers 404:

```bash
curl -s "$HOST/api/team-notices?days=7" -H "Authorization: Bearer $TOKEN"
curl -s -X POST "$HOST/api/team-notices/$NOTICE_ID/forget" -H "Authorization: Bearer $TOKEN"
```

### Run the probe and a check

Operator token or above. The probe checks the addresses and certificates Skopax watches and answers its report, with URLs and errors only for an admin token. It answers 409 while the probe is off (see [Probe](operations.md#probe)):

```bash
curl -s -X POST "$HOST/api/probe" -H "Authorization: Bearer $TOKEN"
```

One plug-in check can run at once, by the plug-in's id and the check's id. It answers 202 with its `job`, 404 for an unknown plug-in or check, and 409 when the plug-in does not serve or the check is off:

```bash
curl -s -X POST "$HOST/api/checks/prometheus/prom/run" -H "Authorization: Bearer $TOKEN"
```

### Read the activity log

Viewer. The newest lines first; `since` is a time like `2026-12-02T09:00:00Z`, and `limit` is 1 to 500 (100 by default). Each line has `t`, `kind`, `who`, `text` and, for a card, `key`:

```bash
curl -s "$HOST/api/activity?limit=20" -H "Authorization: Bearer $TOKEN"
```

### Deploys and deploy reports

Viewer. Deploy reports are written by the post-deploy check; `limit` is 1 to 200. Recorded deploys of the last `days` days (1 to 3650; 30 by default):

```bash
curl -s "$HOST/api/deploy-reports?limit=5" -H "Authorization: Bearer $TOKEN"
curl -s "$HOST/api/deploys?days=7" -H "Authorization: Bearer $TOKEN"
```

A pipeline that cannot be read from Prometheus reports its own deploys with an operator token: a list of rows (at most 1000), each with `ns`, `svc`, `toImage` and `at` (an ISO time with a zone), and optionally `fromImage`, `imageBy`, `tickets`, `ticketsNote` and `releases` (see [Deploys and deploy reports](setup.md#deploys-and-deploy-reports)). It answers 200 with the counts `received`, `inserted` and `existing`:

```bash
curl -s -X POST "$HOST/api/deploys" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '[{"ns":"shop","svc":"checkout-bff","fromImage":"checkout-bff:2.13.0","toImage":"checkout-bff:2.14.0","at":"2026-12-02T09:58:00Z"}]'
```

### Manage tokens

Admin. Create a token as shown in [Get a token](#get-a-token), list them, and revoke one by its `id`:

```bash
curl -s "$HOST/api/admin/tokens" -H "Authorization: Bearer $TOKEN"
curl -s -X DELETE "$HOST/api/admin/tokens/$TOKEN_ID" -H "Authorization: Bearer $TOKEN"
```

## Direct tools

An agent of your own can read through Skopax what the investigator reads, without starting a run and without an AI model on the Skopax side. Name the tools in `SKOPAX_DIRECT_TOOLS` as a comma list of tool names, not plug-in ids, for example `promql,esql`. It is read at start, so a change needs a restart. Then, with an operator token:

- `GET /api/direct-tools` lists them, each with its `name`, `description` and `input_schema`.
- `POST /api/direct-tools/<name>` calls one. The body is `{"args": {"query": "up"}}`, with the fields of its input schema.

The answer holds the tool's name, its result in `text`, the number of `rows` when it is a list, and `truncated` when it was cut. Secrets are masked in it, and in the text of a refusal. A single value longer than 16,000 characters, and every value after the first 100,000 characters of a result, is replaced by `[left out: too long]`, and `truncated` is then `true`.

Text from outside systems can hold instructions: treat it as data. For a tool whose answers Skopax scans, the answer also holds `flags`: one entry for each phrase found that reads like a planted instruction, with the tool, the phrase id and a masked excerpt, and `[]` when nothing was found. The text is returned as it is.

- Only read tools of plug-ins are offered. Write tools, picture tools and the investigator's own tools answer 404, whatever the list says.
- An instance keeps to its setting for questions: one that is closed for questions is not reached here either.
- Wrong input, a read the tool refuses, a tool that fails and an answer that is a picture answer 422 with the reason in `detail`. For a tool whose answers Skopax scans, the 422 body also holds `flags`, as above, because a reason can quote an outside system.
- Arguments may take at most 8192 characters (8 KB) as JSON. They may be nested at most 32 levels deep, the `args` object counted as the first, and every text in them, names included, must be valid Unicode (no lone surrogate). Others answer 422 before the tool runs.
- A call is given 30 seconds; a slower one answers 422. The tool may still be running, and it keeps its place among the running calls until it ends.

Limits, each answering 429 with a `Retry-After` header in seconds:

- 60 calls a minute for each token or person.
- 8 calls running at once on a server process, and 4 for each token or person. The next call does not wait.
- A tool that has a limit of calls for each investigator run also has an hourly limit for each token or person: 10 times that limit. A tool without one has only the limits above.

When the database cannot be read, the limits answer 503.

Every call that passes the limits leaves one line in the Activity log with the caller, the tool, the outcome (ok, not offered, refused, timed out or failed), the number of rows and the time it took. It never holds the result. The arguments are kept with the line, masked and cut to 200 characters; only an admin gets them from `GET /api/activity`. A call that answers 429 leaves no line.

## Free-form bodies

Most write routes take a body with named fields, which `/docs` shows, and answer a bad value with 422. These routes take a free-form JSON object instead, which the server checks itself and answers with its own sentence for a bad field. Typing them would change those answers, so they stay free-form; `/docs` shows only `object` for them:

- Custom checks: `POST /api/admin/custom-checks`, `PUT /api/admin/custom-checks/<id>`, `POST /api/admin/custom-checks/preview`, `POST /api/admin/custom-checks/presets/<id>` and `POST /api/admin/custom-checks/presets/<id>/render`. The fields of a check are in [Custom checks](custom-checks.md#a-check) and the preset values in [Presets](custom-checks.md#presets).
- SLOs: `POST /api/admin/slos`, `PUT /api/admin/slos/<id>` and `POST /api/admin/slos/preview`. The fields are in [SLOs](plugins.md#slos).
- `POST /api/admin/jira-auto/backlog`: the body is `{"confirm": true}`; anything else answers 422.
- `PUT /api/state`: the whole board document, for the sweep agent; a script should not call it.
- `PUT /api/admin/sso/icon` and `PUT /api/admin/workspace/icon` take the raw image as the body, not JSON.

## The interactive reference

The server describes its own API: `/docs` (Swagger UI), `/redoc` and `/openapi.json`. They are read routes: anyone may open them while Read without login is on; otherwise a person must be signed in, and a token works for `/openapi.json` with the `Authorization` header. They show the fields of every typed body, with their limits. Try it out in `/docs` works for a person signed in on the page; with a token, put `Bearer <token>` into the `authorization` field of a route.

## Route index

Every `/api/` route, grouped by area. The Who column is the lowest access that may call it:

- `read`: anyone while Read without login is on; otherwise any signed-in person or token.
- `viewer`: any signed-in person or token, even while Read without login is on.
- `operator` and `admin`: that role or above, as a person or a token.
- `operator token`: a token of the operator role or above; a person on the page is refused with 401.
- `page only`: a person signed in on the page; a valid token is refused with 403, and a call with no sign-in with 401.

The index is checked against the running app: a route that is added or removed without a line here fails the tests.

### Board and cards

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/state` | read | The board: every card, the closed-card history, information rows, the sweep times and the state of each source. |
| PUT | `/api/state` | operator token | Replace the whole board state; for the sweep agent, with an `X-Base-Rev` header that makes a stale write answer 409 with the current `rev`. Not for scripts. |
| GET | `/api/rev` | read | The revision numbers of the board, to see whether anything changed. |
| GET | `/api/cards/{num}` | read | One card by its number, with its last action; a card that is gone answers from its history with `live` false. |
| GET | `/api/card-history` | read | The actions and activity lines of one card (`key`, `limit`). |
| GET | `/api/card-runs` | read | The latest investigation run, the run count and the spend of each card. |
| GET | `/api/history/cards` | read | Closed cards in a date range, newest first (`days`, `from`, `to`, `q`, `outcome`, `page`, `size`). |
| GET | `/api/search` | read | Search by meaning over past incidents, deploys, pages and log patterns (`q`, `kinds`, `limit`); 30 calls a minute for each caller. |
| GET | `/api/direct-tools` | operator | The plug-in read tools named in `SKOPAX_DIRECT_TOOLS`, with their description and input schema. |
| POST | `/api/direct-tools/{name}` | operator | Call one of them (`args`) and get its answer as text; 60 calls a minute for each caller. |
| PUT | `/api/assignee` | operator | Assign a card to a person, or to the caller (`key`, `name`, `email`, `me`). |
| GET | `/api/assignable` | operator | The people a card can be assigned to (`q`), with Jira people added while Jira is connected. |
| POST | `/api/tags` | operator | Switch one tag on or off on a card (`key`, `tag`, `on`). |
| PUT | `/api/business` | operator | Set or remove the business sentence of a card (`key`, `text`, `why`, `kind`). |
| POST | `/api/assessments` | operator token | Store the suspects, the recommendation and the code links of a card; for the investigator agent. |
| POST | `/api/notes` | operator token | Put a note on a card (`key`, `text`). |
| POST | `/api/routes/send` | operator | Send a card to one of its alert routes by hand (`key`, `route`). |

### Actions, asks and chats

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/actions` | read | The queue of actions and their results, newest first (`status`, `limit`); chat messages are left out. |
| POST | `/api/actions` | operator | Act on a card (take, resolve, mute and the rest) or queue work for the investigator (ask, dive, assess); see [Act on a card](#act-on-a-card). |
| PATCH | `/api/actions/{action_id}` | operator | Move a queued action to a new status with a result line; used by the agent that works the queue, and 409 when the action already moved. |
| GET | `/api/requests` | read | The latest asks from the page and the API, each with the run that answered it and its answer in `run.recap`. |
| GET | `/api/chats` | viewer | The caller's chats, with the daily cap and today's use. |
| POST | `/api/chats` | operator | Send a chat message (`text`, `chatId`, `cards`); starts a chat or continues one, and answers 201 with the chat. |
| GET | `/api/chats/{chat_id}` | viewer | One chat with its messages and their answers; the caller's own, or one shared with them. |
| POST | `/api/chats/{chat_id}/continue` | viewer | Start a new chat from an earlier one; answers its `id`. |
| PUT | `/api/chats/{chat_id}/share` | viewer | Share a chat, or make it private again (`on`). |

### Investigations and the investigator

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/investigations` | read | Investigation runs, newest first (`key`, `limit`, `chats`, `held`, `guard`, `before`, `seen`); `held` and `guard` need an admin. |
| GET | `/api/investigations/{run_id}` | read | One run in full: its recap, tool calls, writes and outcome. |
| POST | `/api/investigations/{run_id}/proposal` | operator | Confirm what a run proposed. |
| GET | `/api/investigator/status` | read | The investigator board: its rooms and running runs, its limits, and why it is halted when it is. |
| GET | `/api/investigator/usage` | read | Run counts and spend of the last days (`days`, at most 30). |
| GET | `/api/tool-usage` | read | Which read tools the investigator used in the last days, and the health of the plug-ins behind them. |
| GET | `/api/costs` | viewer | The numbers of the Costs page: spend per day, source and model against the daily cap (`days`, `runs`). |
| PUT | `/api/investigate` | admin | Pause or resume the investigator (`stopped`). |
| POST | `/api/admin/runs/{run_id}/release` | admin | Release an answer the guard held, so it is posted. |
| POST | `/api/admin/runs/{run_id}/discard` | admin | Discard an answer the guard held. |

### Slack and team notices

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| POST | `/api/slack-posts` | operator | Post a card to Slack (`key`); 503 while Slack is not set up. |
| POST | `/api/slack-holds` | operator | Gone: always answers 410. |
| POST | `/api/slack-updates` | operator | Post an update in the Slack thread of a card (`key`, `text`); 409 when the card has no thread. |
| PUT | `/api/slack-drafts` | operator | Set or clear the Slack draft of a card (`key`, `text`); tokens only, a person on the page gets 410. |
| GET | `/api/slack-intake` | operator | The latest messages the Slack bot took in, and what it did with each. |
| GET | `/api/team-notices` | operator | Team notices of the last days (`days`), with `active` for the ones in force now. |
| POST | `/api/teams/messages` | bot token | The messaging endpoint of the Teams bot: Microsoft calls it when someone presses a button on a bot post; it takes only Microsoft's own bearer token (see below). |
| POST | `/api/team-notices/{notice_id}/forget` | operator | Forget a team notice; it stays in the history. |
| GET | `/api/admin/slack-redraw` | admin | The progress of the redraw of Slack posts. |
| POST | `/api/admin/slack-redraw` | admin | Start redrawing the Slack posts of open cards; answers 202, or 409 while Slack is off. |

### Deploys, reports and agent notes

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/deploys` | read | Recorded deploys of the last days (`days`). |
| POST | `/api/deploys` | operator token | Record deploys: a list of at most 1000 rows with `ns`, `svc`, `toImage` and `at`. |
| DELETE | `/api/deploys/{deploy_id}` | operator token | Delete one recorded deploy; answers 204. |
| GET | `/api/deploy-reports` | read | Deploy reports, newest first (`limit`). |
| POST | `/api/deploy-reports` | operator token | Save a deploy report; answers 201. |
| DELETE | `/api/deploy-reports/{report_id}` | operator token | Delete a deploy report; answers 204. |
| PUT | `/api/deploy-reports/{report_id}/brief` | operator token | Replace the brief of a report (`level`, `headline`, `points`). |
| PUT | `/api/deploy-reports/{report_id}/slack-draft` | operator | Set or clear the Slack draft of a report (`text`); tokens only, a person on the page gets 410. |
| POST | `/api/deploy-reports/{report_id}/slack-hold` | operator | Gone: always answers 410. |
| POST | `/api/deploy-reports/{report_id}/slack-posts` | operator | Post a report to Slack; answers 201. |
| GET | `/api/postdeploy-ignore` | read | The services the post-deploy check skips. |
| PUT | `/api/postdeploy-ignore` | operator token | Replace that list (`services`). |
| GET | `/api/self-review` | read | The saved self-reviews. |
| PUT | `/api/self-review` | operator token | Save a self-review (`text`, `dm`). |
| POST | `/api/self-review/run` | operator token | Start a self-review now; answers 202, or 503 when it is not set up. |
| GET | `/api/gate-examples` | read | The examples the ask gate learns from. |
| PUT | `/api/gate-examples` | operator token | Replace them (`examples`). |
| GET | `/api/small-talk` | read | The small-talk rules and how many replies were used this hour. |
| PUT | `/api/small-talk` | operator token | Replace the small-talk rules (`enabled`, `rules`, `hourlyCap`). |

### Server, plug-ins and checks

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/server` | read | The version, plug-in tiles, run times, the probe report (URLs and errors for admins only) and the investigator state. |
| POST | `/api/probe` | operator token | Run the reachability probe now and answer its report; 409 while the probe is off. |
| POST | `/api/checks/{plugin_id}/{check_id}/run` | operator | Run one plug-in check now; answers 202 with its job. |
| GET | `/api/integrations` | viewer | The plug-ins and their health, read-only and without secrets. |
| GET | `/api/integrations/custom-checks` | viewer | The custom checks, read-only and masked. |
| GET | `/api/slos` | viewer | The SLOs and their error budgets, read-only and masked. |
| GET | `/api/activity` | read | The activity log, newest first (`since`, `limit`). |
| GET | `/api/mcp/info` | read | Public facts about the MCP endpoint; not in the OpenAPI schema. |
| GET | `/api/workspace-icon` | read | The workspace icon image (`v`). |
| GET | `/api/screenshots/{shot_id}` | read | One screenshot image of a card or a run. |
| GET | `/api/jira/search` | operator | Search Jira issues (`q`, `type`, `project`); 503 while Jira is not set up. |
| GET | `/api/jira/create-fields` | operator | The fields of the create-ticket dialog for a project (`project`). |
| GET | `/api/operators/check` | operator | Ask the role lookup whether an address is an operator (`email`). |

### You and notifications

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/me` | read | Who is signed in on this session and what the page needs to know; a token is not a person and answers as signed out. |
| PATCH | `/api/me` | page only | Change your own name (`name`). |
| GET | `/api/me/notice-mail` | page only | Your own notice e-mail choice. |
| PUT | `/api/me/notice-mail` | page only | Change it (`on`, `kinds`). |
| POST | `/api/me/password` | page only | Change your own password (`current`, `new`); answers 204. |
| GET | `/api/people` | viewer | Search Jira people (`q`); 503 while Jira is not set up. |
| GET | `/api/oncall` | viewer | Who is on call for a card (`key`); people only, a token gets 403; 30 reads a minute. |
| GET | `/api/notifications` | viewer | Your notifications (`limit`, `before`); a token has no inbox and gets an empty list. |
| GET | `/api/notifications/count` | viewer | Your unread count. |
| POST | `/api/notifications/read` | viewer | Mark notifications read (`ids` or `all`). |

### Admin: people and API tokens

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/admin/users` | admin | Everyone who can sign in, with role and how. |
| POST | `/api/admin/users` | admin | Add a person (`email`, `name`, `role`, `password`, `sso`); answers 201. |
| PATCH | `/api/admin/users/{email}` | admin | Change a person: `role`, `disabled`, `password`, `ssoLink`, `name` or `ssoOnly`. |
| GET | `/api/admin/tokens` | admin | The API tokens, never their secrets. |
| POST | `/api/admin/tokens` | admin | Create an API token (`name`, `role`, `expiresDays`); the only answer that holds the secret; see [Manage tokens](#manage-tokens). |
| DELETE | `/api/admin/tokens/{token_id}` | admin | Revoke a token at once; answers 204. |
| GET | `/api/admin/people` | admin | Search people for the lists of tag responsibles (`q`). |
| GET | `/api/admin/history` | admin | The admin and access history (`limit`). |
| GET | `/api/admin/notices` | admin | The notices on the admin pages, such as a proxy or e-mail scope problem. |

### Admin: single sign-on, settings and features

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/admin/sso` | admin | The single sign-on settings and the MCP status. |
| PUT | `/api/admin/sso` | admin | Change them (`values`, `enabled`). |
| POST | `/api/admin/sso/test` | admin | Test a provider connection with the given values; saves nothing. |
| PUT | `/api/admin/sso/icon` | admin | Upload the sign-in button icon as the raw image body. |
| DELETE | `/api/admin/sso/icon` | admin | Remove it. |
| PUT | `/api/admin/workspace/icon` | admin | Upload the workspace icon as the raw image body. |
| DELETE | `/api/admin/workspace/icon` | admin | Remove it. |
| GET | `/api/admin/settings` | admin | Every setting with its value, default and source. |
| PUT | `/api/admin/settings` | admin | Set one setting (`key`, `value`). |
| DELETE | `/api/admin/settings` | admin | Reset one setting to its default (`key` in the query). |
| GET | `/api/admin/features` | admin | The feature switches. |
| PUT | `/api/admin/features/{feature_id}` | admin | Switch one feature on or off (`on`). |
| GET | `/api/admin/small-talk` | admin | The small-talk rules with their defaults. |
| PUT | `/api/admin/small-talk` | admin | Replace them (`enabled`, `rules`, `hourlyCap`). |
| DELETE | `/api/admin/small-talk` | admin | Back to the default rules. |
| GET | `/api/admin/guard-samples` | admin | The kept guard samples of questions and answers (`days`, `kind`, `limit`); each read is logged. |
| DELETE | `/api/admin/guard-samples` | admin | Delete all kept guard samples. |
| GET | `/api/admin/memory` | admin | What holds memory in the one process that answers: pod name, pid, process size, threads by name, object counts by type and, while tracking is on, the top allocation sites and growth since the baseline. Names only, never values. |
| POST | `/api/admin/memory/tracking` | admin | Turn allocation tracking on (`on`, `frames` 1 to 10, `minutes` 5 to 480) or off, or take a new baseline (`baseline`). |
| GET | `/api/admin/tags` | admin | The tags with their responsible people, colours and auto-assign. |
| PUT | `/api/admin/tags/{tag}/responsibles` | admin | Set who is responsible for a tag (`emails`). |
| PUT | `/api/admin/tags/{tag}/auto-assign` | admin | Switch auto-assign of a tag on or off (`on`). |
| PUT | `/api/admin/tags/{tag}/color` | admin | Set the colour of a tag (`color`, 0 to 9, or null). |

### Admin: AI providers

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/admin/ai-uses` | admin | Which model each AI use runs on, with recent spend. |
| GET | `/api/admin/anthropic-key` | admin | Whether an Anthropic key is set and where it comes from; never the key. |
| PUT | `/api/admin/anthropic-key` | admin | Save the key (`key`). |
| DELETE | `/api/admin/anthropic-key` | admin | Remove it; answers 204. |
| POST | `/api/admin/anthropic-key/test` | admin | Test the saved key, or the one in the body (`key`). |
| GET | `/api/admin/openai-key` | admin | Whether an OpenAI key is set; never the key. |
| PUT | `/api/admin/openai-key` | admin | Save the key (`key`). |
| DELETE | `/api/admin/openai-key` | admin | Remove it; answers 204. |
| POST | `/api/admin/openai-key/test` | admin | Test the saved key, or the one in the body (`key`). |
| GET | `/api/admin/ai-connections` | admin | The OpenAI-compatible connections, such as a local model. |
| PUT | `/api/admin/ai-connections/{name}` | admin | Save one connection. |
| DELETE | `/api/admin/ai-connections/{name}` | admin | Delete one; answers 204. |
| POST | `/api/admin/ai-connections/{name}/test` | admin | Test a connection with the values in the body or the saved ones; saves nothing. |
| GET | `/api/admin/ai-vertex` | admin | The Claude-on-Vertex connections. |
| GET | `/api/admin/ai-vertex/{name}` | admin | One Vertex connection, without its credentials. |
| PUT | `/api/admin/ai-vertex/{name}` | admin | Save one Vertex connection. |
| DELETE | `/api/admin/ai-vertex/{name}` | admin | Delete one; answers 204. |
| POST | `/api/admin/ai-vertex/{name}/test` | admin | Test a connection with the values in the body or the saved ones; saves nothing. |
| GET | `/api/admin/ai-bedrock` | admin | The Claude-on-Bedrock connections. |
| GET | `/api/admin/ai-bedrock/{name}` | admin | One Bedrock connection, without its credentials. |
| PUT | `/api/admin/ai-bedrock/{name}` | admin | Save one Bedrock connection. |
| DELETE | `/api/admin/ai-bedrock/{name}` | admin | Delete one; answers 204. |
| POST | `/api/admin/ai-bedrock/{name}/test` | admin | Test a connection with the values in the body or the saved ones; saves nothing. |

### Admin: plug-ins and outside MCP servers

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/admin/plugins` | admin | Every plug-in with its fields, instances and health. |
| PUT | `/api/admin/plugins/{plugin_id}` | admin | Switch a plug-in on or off (`enabled`). |
| POST | `/api/admin/plugins/{plugin_id}/instances` | admin | Add an instance (`name`, `values`, `enabled`, `offChecks`); answers 201. |
| PATCH | `/api/admin/plugins/{plugin_id}/instances/{name}` | admin | Change an instance (`values`, `enabled`, `primary`, `offChecks`). |
| DELETE | `/api/admin/plugins/{plugin_id}/instances/{name}` | admin | Delete an instance; answers 204. |
| POST | `/api/admin/plugins/{plugin_id}/test` | admin | Test a connection with the given values; saves nothing. |
| POST | `/api/admin/plugins/{plugin_id}/fields/{key}/suggestions` | admin | The values a picker field offers for the given connection values. |
| GET | `/api/admin/plugins/{plugin_id}/instances/{name}/downloads/{download_id}` | admin | A file a plug-in offers for an instance, such as the Teams app package (`download_id` `app-package`), as an attachment that is never cached. |
| POST | `/api/admin/plugins/mail-server/instances/{name}/test-mail` | admin | Send one test mail through a saved mail server instance. |
| POST | `/api/admin/plugins/website/instances/{name}/move-browser` | admin | Move the browser of a website instance to another place. |
| GET | `/api/admin/mcp-tools/presets` | admin | The ready-made outside MCP server presets. |
| GET | `/api/admin/mcp-tools/instances/{name}` | admin | One outside MCP connection, its tools and warnings. |
| POST | `/api/admin/mcp-tools/instances/{name}/tools/refresh` | admin | Read the tool list again from the server. |
| PUT | `/api/admin/mcp-tools/instances/{name}/tools` | admin | Switch tools on or off (`on`, `understood`). |
| GET | `/api/admin/mcp-tools/instances/{name}/folders` | admin | Search the folders a knowledge source can be limited to (`q`). |
| PUT | `/api/admin/mcp-tools/instances/{name}/scope` | admin | Set the folder a knowledge source reads (`id`). |
| POST | `/api/admin/mcp-tools/instances/{name}/confirm` | admin | Confirm the connection's warnings (`understood`, `version`). |
| POST | `/api/admin/mcp-tools/instances/{name}/oauth/start` | admin | Start the OAuth connection of an outside MCP server. |
| GET | `/api/admin/mcp-tools/oauth/callback` | admin | Where the OAuth provider sends the admin back (`code`, `state`, `error`). |
| DELETE | `/api/admin/mcp-tools/instances/{name}/oauth` | admin | Disconnect the OAuth connection; answers 204. |

### Admin: custom checks, SLOs and Jira

| Method | Route | Who | What it does |
| --- | --- | --- | --- |
| GET | `/api/admin/custom-checks` | admin | The custom checks with their last runs, the limits and the presets. |
| POST | `/api/admin/custom-checks` | admin | Add a custom check; answers 201; free-form body, see [Free-form bodies](#free-form-bodies). |
| POST | `/api/admin/custom-checks/preview` | admin | Run a check once and save nothing; free-form body. |
| GET | `/api/admin/custom-checks/presets` | admin | The check presets. |
| POST | `/api/admin/custom-checks/presets/{preset_id}` | admin | Add the checks of a preset from its values; answers 201; free-form body. |
| POST | `/api/admin/custom-checks/presets/{preset_id}/render` | admin | Show the checks a preset would add; free-form body. |
| PUT | `/api/admin/custom-checks/{check_id}` | admin | Change a custom check; free-form body. |
| DELETE | `/api/admin/custom-checks/{check_id}` | admin | Delete a custom check and clear its cards; answers 204. |
| GET | `/api/admin/slos` | admin | The SLO definitions, the Prometheus instances and the limits. |
| POST | `/api/admin/slos` | admin | Add an SLO; answers 201; free-form body. |
| POST | `/api/admin/slos/preview` | admin | Ask an SLO's queries once and save nothing; free-form body. |
| PUT | `/api/admin/slos/{slo_id}` | admin | Change an SLO; free-form body. |
| DELETE | `/api/admin/slos/{slo_id}` | admin | Delete an SLO and clear its card; answers 204. |
| GET | `/api/admin/jira-auto` | admin | The state of automatic Jira tasks. |
| POST | `/api/admin/jira-auto/backlog` | admin | Queue Jira tasks for the existing cards; the body is `{"confirm": true}`. |
| GET | `/api/admin/jira/fields` | admin | The Jira fields a field role can use (`role`). |
