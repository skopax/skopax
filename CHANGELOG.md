# Changelog

Skopax follows semantic versioning. Releases are listed newest first.

## 0.9.10 (2026-12-31)

### Added

- **Direct tools.** Another program, such as an agent of your own, can call plug-in read tools through Skopax without starting an investigator run: `GET /api/direct-tools` lists them and `POST /api/direct-tools/{name}` calls one. Off by default; `SKOPAX_DIRECT_TOOLS` names the tools (tool names such as `promql,esql`, read at start). It needs an operator token, keeps to each instance's questions setting and masks secrets in the answer. An answer or refusal that reads like a planted instruction is flagged in `flags`. Arguments over 8 KB, nested more than 32 levels deep, or holding invalid text, are refused, and in an answer a value over 16,000 characters, or past 100,000 characters in all, is left out. A call is given 30 seconds. Limits: 60 calls a minute for each caller, 8 running at once and 4 for each caller, and an hourly limit for a tool with a per-run limit. Every call leaves an Activity line without the result. Write and picture tools are never offered.

### Fixed

- **Masking long digit runs.** Masking a long token made of digit runs and hex letters no longer takes seconds.
- **Refused choices with long values.** A refused choice argument with a very long value no longer takes seconds to answer.
- **Secrets in tool errors.** The text of a refused read is now masked like a result (instance secrets, passwords, keys and credentials in addresses), for the investigator too.

## 0.9.9 (2026-12-23)

### Fixed

- A business route posted a card that fired again with the business sentence written for an earlier firing, old dates included, as if it told of the new one. Such a card now waits for the investigator to write a new sentence while a run for it is pending or running, for at most `routes.wait-minutes`, Critical cards too. With no new sentence it is posted with a "Fired again" line that says when it fired again and when the text below was written; so is a post with a sentence a person wrote for an earlier firing, at once, and a fixed post. A card held by this wait that stops firing before anyone resolved, muted or handled it is still posted, at once. Sentences written by a plug-in's card text are unchanged.

## 0.9.8 (2026-12-15)

### Fixed

- A card that fired again after an investigation, with another card posted on its business route in the last hour, started a loop of empty runs: the plan picked it but the claim refused it, so every pass recorded a skipped run with no cards and started the next one at once (hundreds of runs in seconds), and the business route held the card for its whole wait. The claim now takes an investigated card that nobody has taken or resolved, so the card is investigated once as intended and put back as investigated when the run ends or fails, unless it was pushed again meanwhile (escalated, or reopened and pushed), when it is released as untriaged like any card the system resets. Such a card, Critical ones too, is run at most once in 60 minutes. A run that claims no card is no longer recorded, writes no activity and starts no further run.
- The daily self-review no longer counts skipped runs among the runs it reads: they are counted apart (`runs.skipped`), so old skipped rows do not hide real runs from its 2000-run read limit, and the review is told when the numbers cover only the newest runs.

### Changed

- The card tool opens a card from a key prefix when exactly one open or closed card starts with it, and the answer names the key it opened (`openedKey`); when several do, the error lists up to 3 of them, each marked open or closed, before the guidance. The self-review keeps 400 characters of a tool error instead of 220.
- The crashes tool names the fields Google lists in a 400 answer (error details, field violations, at most 3), after `Crashlytics HTTP 400`. Without any, it says that Google did not name the argument and lists the values sent and the window that failed, never the Firebase app id, project number or URL (they are masked in every error of the tool).
- The group tool names every child that is not open in one error, with when it stopped firing and whether it was resolved; a parent that is not open is described the same way.

## 0.9.7 (2026-12-14)

0.9.6 was tagged but never released: its image failed the vulnerability scan because the base still carried libc6 2.41-12+deb13u5. 0.9.7 holds the same changes on a base with the fixed libc6.

### Changed

- The image and the example plug-in images are built on the current distroless and Python base images, which carry the fixed libc6 (2.41-12+deb13u6).
- The text of a Grafana alert card names every affected node, not only one, and no longer says the alert is firing: it reads "Prometheus alert NAME in SOURCE (read through Grafana), active from DATE: labels", with the distinct values of each label (the first 5, then "and N more"). The exporter's own labels (container, endpoint, job, namespace, pod, service) are left out only for node-exporter alerts that still have an instance or node label. The Prometheus plug-in card reads "Prometheus alert NAME, active from DATE: text". The card key does not change.
- Findings from an earlier firing are marked "From an earlier firing, investigated DATE" under What to do, Suspects and the investigation note on the page, in the Jira task text and in the MCP get_card answer, when they were written before the card's current firing started. A person's own note is never marked. Slack posts and the finding line of Teams and Email route posts leave out a note or a next step from an earlier firing instead of showing it as current; a Slack post with no text stays open for the finding of the new firing. Drafts keep their rule: one from before a resolve is not used, one from before a short flap is.
- The investigator's written rules: a note, a suspect or a next step holds no query text and no names of people and says nothing about the investigator's own rules or limits, and a card is marked handled only when it is a Warning card (never a High or Critical card). The note tool text says the same; what the tools accept is unchanged.

## 0.9.5 (2026-12-07)

### Added

- A new setting, Only Critical outside work hours (`notify.work-hours`, `SKOPAX_WORK_HOURS`, off by default), with Work hours start (`notify.work-start`, default `09:00`), Work hours end (`notify.work-end`, default `18:00`) and Work days (`notify.work-days`, default `mon,tue,wed,thu,fri`), in Settings > Slack & Chat > Slack > Work hours. Work hours follow the install time zone and keep their local time across daylight saving changes; Work days are their own setting and do not follow Business days only. Settings refuses an end that is not after the start, an unknown day and an empty list of days.
- A shared store of held notifications (`held_notices`) and a job that sends them at the next work start, at most 10 per kind of notification a minute, oldest first and once across pods. The job checks work hours before each notification; one that cannot be sent is tried again after 2 minutes, doubling up to an hour, without holding back the others, and a hold that changes while it is being sent is sent again with its newest content on the next pass. A card's activity says once until when a notification is held, and each pass that sends held notifications adds one activity line with how many went out.
- With Only Critical outside work hours on, route posts (Teams webhook, Teams bot and Email; key, untagged and tagged routes, fixed posts included) about a card below Critical wait outside work hours as a held retry row (reason `work hours`, due at the next work start) and go out once at work start, across pods, through the route's usual checks. Held cards go out oldest first, at most 10 a pass for each route (a key route sends them as one post of at most 10 cards), and the rest wait for the next pass. A held row is not counted as a failed try, editing the route meanwhile keeps it, and a card that stopped firing while its post waited for the investigation is posted at work start as it would have been during the day. A card that turns Critical is posted at once. Teams bot thread replies below Critical wait too, before the one-day give-up starts: the post is redrawn at once (once for each change) and at work start one reply tells the card's state then; a reply that a card was resolved or stopped firing is dropped outside work hours, and its post is still redrawn.
- With Only Critical outside work hours on, Slack thread notes, assignee messages, reminders and task notices about a card below Critical wait for the next work start. Status notes the server or an API token causes (investigator triage, a Jira ticket linked) are held, one per card and kind of note, and at the work start each is written from the card as it is then, or dropped when the card no longer shows that state or a person's note of the same kind went out meanwhile. The assignee's direct message and thread mention are held when the server or another person assigned the card; assigning yourself is told at once. Reminders are not sent outside work hours and come at the work start if still due. A task notice in the thread is held only for a ticket the server filed. Closing notes are dropped, not held: the auto-resolve, Jira-closed and follow-up close notes and the stopped-firing (cleared) note. The follow-up close announcement (the card closes in some hours unless kept open) is not made outside work hours and the card does not close then: the announcement goes to the thread and the assignee at the next work start, and the card closes the usual close hours after that. A note caused by a person's own action and every note about a Critical card go at once.
- With Only Critical outside work hours on, notification mail about a card below Critical that the server or another person caused waits in the outbox until the next work start; several held mails about one card to one person go out as one mail about the card as it is then, and none goes out if the card was resolved, cleared, muted or merged meanwhile. A held mail that cannot be delivered is tried again after each release; its 24 hour give-up counts only work-hours time after each release, and the 3-day clean-up of the outbox starts only after those 24 work hours could have been used, so a weekend or a stopped server never removes it. A mail about a card that goes out at once (for example because the card became Critical) replaces the one held for that card. Auto-resolved, Stopped firing and server-made Resolved mails are dropped outside work hours; a Closes soon mail comes with the follow-up close announcement at the work start, and one that would go out outside work hours is held like other mail and sent at the next work start while the close is still pending. A person's own results (their investigation, their chat answer, an answer held for their review) and mail about Critical cards go out at once.
- With Only Critical outside work hours on, automatic Jira tasks for cards below Critical are filed at the next work start instead of at night, together with their back-link; tasks for Critical cards are filed at once. The job keeps running at night, so cards that open at night still get their task in the morning.
- With Only Critical outside work hours on, Slack main-channel posts about a card below Critical wait for the next work start: automatic drafts and the posts made at once when a card opens, the line that tells a card's thread a route was posted, the investigator's own thread updates and suggested fixes, and plugin group posts, picture replies, digests and digest mails. At the work start each held card is posted once for its current state, at most 10 drafts each 30 s; a card resolved, muted or merged meanwhile is not posted, and a card that turns Critical is posted at once. A held draft survives restarts and the start-up sweep, and its hour to go out, like the route line's day, counts from the work start. Only the newest held thread update of a card goes out, and one that goes out at once (a Critical card, a person's own update) replaces the held one; plugin picture replies work the same way. A held post opened at once is drawn again at the work start with the card's numbers then, a draft the investigator writes at night replaces it and keeps the hold (not from a run that read planted text), and a card taken to in progress overnight is still posted. A person's own page ask, page update or Send to Slack is never held.

### Fixed

- A suggested fix written by an investigation that read planted text is no longer posted in the card's Slack thread, also not when the card's first main-channel post goes out by day or at the next work start, and it is no longer written into a Jira task description, for automatic tasks and tasks a person creates. The card page still shows it. A later investigation that writes the code again without planted text makes it postable again.

## 0.9.4 (2026-12-06)

0.9.3 was tagged but never published: its image failed the vulnerability scan because the base still carried OpenSSL 3.5.9. 0.9.4 holds the same changes on a base with the fixed OpenSSL.

### Changed

- The image is built on the current distroless base, which carries the fixed OpenSSL (3.5.10-1~deb13u1) and the patched zstd library (1.5.7+dfsg-1+deb13u1). The build stage now brings any package the base ships at a newer Debian version up to exactly that version before it checks that every shared library matches the base; it never downgrades, and a version it cannot fetch still stops the build.
- Updated the Anthropic client library to 2.12.0.

### Fixed

- An Amazon Bedrock error raised to the rest of Skopax no longer keeps the signed request (with the session token and signature) or the provider's raw answer; it carries only the status, the provider's response headers and the scrubbed message. If such an error cannot be rebuilt, a plain error that holds nothing of the original is raised instead.

## 0.9.2 (2026-12-04)

### Changed

- A card merged into a business post of a Teams bot now keeps that post current: when it is taken, resolved, muted, stops firing or fires again on its own, the post is redrawn (its row shows the status) and one reply in the post's thread names the merged card, once per change even with several pods. Joining or leaving the post is not announced.
- Every request to the web app is now limited to 2 MiB. A declared Content-Length over the limit is refused with 413 at once, and a streamed or chunked body that grows past it is cut with 413; nothing is processed. API routes answer with a JSON detail, pages with the usual error page. The MCP endpoint (`/mcp`) takes up to 4 MiB; routes with a smaller limit of their own (forms, icons, Teams) keep it. WebSockets and streamed responses are not affected.
- Updated the OpenAI (3.57.0), Anthropic (2.11.0) and Slack (3.48.0) client libraries.

### Fixed

- The signing-key fetch for a Teams button press now stops at the time the press has left, even when the Bot Framework host hangs; after such a stop no new fetch starts for 30 seconds, and a fetch that really fails is counted as failed.
- The warm-up of a Teams bot instance starts its backoff over as soon as the instance's configuration changes, so a corrected secret, application ID or tenant ID is tried at the next loop.
- A card's history record no longer keeps the references of its Teams posts or the marks the bot posts keep.
- A card on a timed mute is settled once the mute is told and picked up again only when the mute ends, instead of being read every minute.
- Amazon Bedrock errors are still mapped (credential error codes to a plain code) and scrubbed of the connection's secrets, now without overriding a method the Anthropic SDK marks as final, so SDK updates cannot break it.

## 0.9.1 (2026-12-04)

### Added

- Teams bot posts can carry buttons, the same as Slack: Take, Resolve (Fixed, No action needed or Duplicate), Mark as known noise and Mute 24 h, with the same hide rules as the chat buttons. A new Buttons switch on a Teams bot instance (off by default) turns them on; everyone sees the buttons, only operators can use them, and anyone else gets "Only the support team can do this." A press is answered at once with the refreshed card for that person, the post is then redrawn for everyone and answered once in its thread as before, and an old button says who did it and when.
- `POST /api/teams/messages`, the messaging endpoint of the Azure Bot, takes Microsoft's own signed bearer token only (issuer, audience, signing key endorsed for Teams, service address, tenant and validity are all checked) and answers 401 with an empty body otherwise. Guests of other tenants and government clouds are refused.
- The Teams app package is no longer notification-only when Buttons is on, and the thread reply for a card that stopped firing carries a Resolve button. Plug-ins can offer `Outbound.inbound` for such calls.

## 0.9.0 (2026-12-04)

### Added

- A Microsoft Teams instance can send as an Azure Bot (single tenant: application ID, tenant ID and client secret) to a channel named by its Get link to channel address, next to the Workflows webhook, which is unchanged. A bot post keeps its reference (service address, conversation id, activity id) on the card's Teams post; it is never sent to the page or the API.
- A Teams bot post stays current: when a card it shows is taken, resolved, marked as known noise, muted, unmuted, reopened, stopped firing, fired again or resolved automatically, the post is redrawn in place with a status line and one reply in its thread names the person, the card number and a link, once per change even with several pods. With Teams fixed posts on, a business channel's fixed post becomes a reply in the original post's thread; webhook posts are unchanged. Plug-ins can offer `Outbound.update` and `Outbound.reply` for the same.
- Test connection on a bot instance posts a test card, updates it once and replies once, and names the step that failed. Posts refused with 401, 403 or 404 stop with a plain reason (wrong app or secret, bot not added to the team, channel not found); a 401 is tried once more with a fresh token, and 429, 5xx and an unreachable or slow service are tried again.
- The Teams app package (manifest and both icons, as a zip) for an Azure Bot instance downloads from `GET /api/admin/plugins/teams/instances/NAME/downloads/app-package`, admins only. Plug-ins can declare such downloads (`Plugin.downloads`); a download stops after 10 seconds.

### Changed

- Dependency updates: fastapi 0.165.0, anthropic 2.10.0, openai 3.55.1, pymongo 4.20.2, slack-sdk 3.47.0, jsdom 31.0.1 (page tests) and setup-uv 10.4.0 (CI).

### Fixed

- A route that is removed and set up again with the same webhook no longer resumes the failed posts it had before, so an old card is not posted late.
- A failing post on a technical route keeps its retry backoff when the card is held for the investigation, instead of the hold restarting it.
- In the chat, the card buttons under a resumed conversation show only to the person signed in as its owner.
- On the board, a column you had opened to 40 cards no longer loses a step when it briefly drops to 39 and grows back: it returns to the 40 you chose instead of showing a stray "Show 1 more".
- On the board, closing a card whose tile had been added below a column's shown cards now removes that tile at once instead of leaving it until the next refresh, and keyboard focus stays on the tile above it.
- A card title or other page text that reads exactly "Stopped" followed by a number, such as "Stopped 3 workers", is no longer rewritten in German, Spanish, French or Turkish; only the stopped time on a board tile is translated.

## 0.8.11 (2026-12-04)

### Changed

- The chat shows all of a card's actions as buttons under an answer about that card (take, resolve as fixed or as no action needed, mark as known noise, mute 24 h, investigate again), with the proposed one first, for operators only; a card that stopped firing gets them too, and pressing one removes the row.

## 0.8.10 (2026-12-03)

### Added

- An admin-only memory view for the running process, `GET /api/admin/memory` (pod name, process size, threads, object counts, and with `POST /api/admin/memory/tracking` the top allocation sites and growth by file and line), so a pod that grows can be examined in place.

### Fixed

- Lower memory use during checks: the result of a finished check, including the page-scan screenshots, is no longer kept in memory until that check runs again.
- Lower memory use with Langfuse tracing: the queue of traces waiting to be sent is now also limited to 32 MiB; past that limit the oldest traces are dropped and counted, and a single trace larger than the limit is dropped.
- The container image no longer ships the OpenTelemetry instrumentors that a dependency pulled in (for AI libraries such as Anthropic, OpenAI, MCP and LangChain, and for requests, urllib3, SQLAlchemy and Redis), so an injected OpenTelemetry agent no longer records full prompts or uses memory for them.

## 0.8.9 (2026-12-03)

### Changed

- The green Stopped mark on a Board tile is shorter: "Stopped 04:02" for a stop today and "Stopped 2 Dec" for an earlier day, with the full wording in its tooltip and for screen readers.
- A long Board column now grows 30 cards at a time with Show N more (and how many are left) instead of showing everything at once, and a Show fewer button returns it to 15.

### Fixed

- Resolving, taking or muting a card from its side panel no longer opens the whole Board column the card moves into: the open card is shown after the column's usual cards.
- Held and retrying technical route cards (tag routes and key routes) are now re-checked by the every-minute check, so on a quiet install they no longer post up to one probe period late.

## 0.8.8 (2026-12-03)

### Changed

- A card that fires again is now investigated again (at most once per card per 60 minutes) and held by its business route while that run is pending, only when the route posted another card in the last 60 minutes that it could fold into, so one outage is posted once.

### Fixed

- The "Also affected" activity line of a card told with another post now defuses the card sentence like the other route texts, and a route message only ever carries a known severity.
- The open-card lookup behind the one-post-per-incident check is bounded in time, reads only the fields it needs and runs once per host in a pass; a timeout posts both cards.
- The internal "came back" offer rows a Slack click leaves behind no longer show in a card's activity, history or the actions lists, and they expire after 30 days.

## 0.8.7 (2026-12-02)

### Added

- WARN log patterns: highest severity (`alerts.warn-log-max`, `SKOPAX_WARN_LOG_MAX`) caps growing WARN log pattern cards at High (default, unchanged), Warning or Info. ERROR patterns are never lowered, a lowered card says why, and neither escalation nor the start-up re-score lifts it past the cap. A severity set by hand is not capped.
- A Board tile whose card stopped firing now shows a green "Stopped firing" mark with its time ("Stopped after the event" when an event caused it), and the filters get a State menu with All, Firing and Stopped firing that works on the Board and in the list and is part of the page link (`state:stopped`, `state:firing`).

### Changed

- A business route (Teams or Email route) now posts one message per incident: a card whose own errors and investigation name the same outside dependency host as an open card the route posted in the last 60 minutes, both starting within 60 minutes of each other, is recorded as told with that post, shown in both cards' activity, and not posted again. Shared infrastructure hosts, class paths, internal names, hand-set cards and typo cards never count, a critical card after a calmer post still posts, and a card with no readable shared host posts as always.
- Page-scan typo cards now reach business tag routes (Teams and Email route) at any severity, so a route set to a lowest severity of Critical still gets them; a typo card with no business sentence gets a plain one from its findings, and technical tag routes and key routes keep their lowest severity. Open typo cards not yet posted to a business route are posted once after the upgrade.
- A valid API token on a page-only route (`PATCH /api/me`, `POST /api/me/password`, `/api/me/notice-mail`, `/chat-continue/<id>` and the Chat page under `/chat`) now gets 403 "This route is for the page only; API tokens cannot use it." instead of 401 "log in first". A call with no sign-in still gets 401.
- While Read without login is on, a GET that sends a wrong, revoked or expired token now gets 401 "missing or wrong token", as a POST does, instead of being answered as a guest. A GET with no `Authorization` header is still a guest read, and the page is not affected, since it signs in with its session cookie and never sends a token.
- `POST /api/actions` now refuses a body with a field it does not know with 422 naming the field, so a typo such as `"hour": 4` on a mute no longer silently becomes the default 24 hours. Every field the page, the MCP tools, the chat and Slack send is still accepted.

### Fixed

- A Slack card button pressed after its card has fired again no longer answers only "Already applied": it says who did it and when, and when the card fired again, with a button that applies the same action to the card now. A card that is handled, muted, expired, gone or unreadable keeps the old answer.
- Three small hardening fixes: a page link part such as `constructor` no longer reaches the page's built-in object members, bare web addresses and `@` or `<at>` mentions inside card sentences are defused in Teams, Email route and Slack echo text (the card links and route mentions stay live; an address without a scheme such as example.com is left as written), and a token that rewrites a page-scan typo card no longer keeps its business-route mark.
- On a busy board, an open card whose new, escalated or reopened event had dropped out of the 300 events the board history keeps was never picked by the investigator, neither fresh nor in the 48 hour catch-up. All open cards are now candidates, and a card with no event in the history uses its own start, reopen or escalation time (and the matching kind for the re-fire cooldown: a card started again counts as reopened). The Slack fallback draft finds such cards the same way. Filters, ordering, limits and backoff are unchanged.
- Storing an MCP sign-in identity is safe against races. The same identity is removed from other accounts before it is stored, and a unique index on the stored issuer and `sub` means two accounts can never hold one identity. An identity under either issuer alias of the install is stored under one canonical issuer, so the index covers both. A startup step clears an identity that two accounts already hold and builds the index without waiting for the identity provider; once the sign-in issuer is known (after the first successful discovery) a periodic step rewrites stored issuers to the canonical value and clears an alias pair. If the index still cannot be built, start-up goes on with a warning. A race that is lost is retried once, and if it is lost again the sign-in still succeeds and stores no identity, with a warning in the log.
- An account that loses its stored identity to another account, or stores a different one, stops opening MCP with its earlier tokens at once on the pod that saw the change, and on other pods within 30 seconds.
- The MCP refusal log line quotes every value, so an email or `sub` claim cannot pass for another field, and a pod writes at most one line a minute per kind and `sub`, with the count of lines left out in the next one.
- A token taken only through a stored identity checks again, right before it is used, that the account still exists, is opened and is enabled, and never creates an account.

## 0.8.6 (2026-12-02)

### Added

- An API reference, [docs/api.md](docs/api.md), for scripts and CI that call Skopax with an API token: how to get a token, what each role may call and what a token can never do, how to call the API and what the errors and limits are, curl examples for the common jobs (list and read cards, act on a card, ask the investigator, start an investigation, team notices, the probe and plug-in checks, the activity log, deploys and reports, token management), the routes that take free-form bodies, and an index of every `/api/` route with its lowest role. A test fails when a route is added without a line in the index, when the page names a route that does not exist, or when a curl example no longer works as written.
- The MCP sign-in card warns when the MCP server switch is on and Require verified email is on, or sign-in is limited by Allowed email domains or added-only: many identity providers put email_verified only in ID tokens, so MCP access tokens without it are refused. The status block in `GET /api/admin/sso` lists them as `warnings` (`verified-email-claim`, `restricted-email-claim`), and shows the last refusal (its kind and time, no email) in `refusal`.

### Fixed

- On an install that limits sign-in (Allowed email domains, or New accounts set to added-only) every MCP token was refused, because access tokens carry no `email_verified`. A token without that claim is now accepted for an opened account whose stored identity, saved by an earlier page or MCP sign-in with a verified email, has the same `sub` and an issuer of this install (the page and MCP issuers count as one provider), and one identity belongs to one account; `email_verified` false is still refused, and new or unopened accounts still need the claim. The refusal message says whether the email claim or `email_verified` is missing or false, and that a page sign-in links the identity.
- A refused MCP token is now logged with its reason (`no-email`, `unverified`, `local-account`, `disabled`, `not-added`, `domain`, `unconfirmed` or `role-missing`) and the token's `sub` and email claim, instead of only the error class.
- Only a missing MCP required role answers with `insufficient_scope` and a scope. Every other refusal answers 403 with the reason and no scope, so an MCP client no longer signs in again and again and then reports that it "rejected the new credentials" without the real message.

## 0.8.5 (2026-12-02)

### Added

- A message that tells the bot something to remember (planned work, a maintenance window, an expected alert, a fact about the systems) is now kept as a team notice instead of only being answered. The bot confirms it in the thread with a Forget button; an operator's notice is kept at once, anyone else's waits for an operator to press Keep as a notice, and a later reply in the thread updates the same notice.
- While a notice's window applies, investigator runs see it as data people wrote and can say that an alert comes from planned work. A new read tool `team_notices` lists notices including ended ones, and operators can list and forget them on the Activity page (Team notices) or through `/api/team-notices`.
- Cards that are still firing but were never investigated, because the daily cap was reached, the investigator was stopped, a backlog ran past the 6 hour window, or a restart or failures got in the way, are now caught up for 48 hours, after fresh events and within the usual limits. A card that failed twice gets one more try after 6 hours. A late run is marked as investigated late in the card history.
- Alerts that fire inside a planned-maintenance window an operator announced, with both a start and an end, are grouped under one card for that notice, without paging, posting or investigator runs. 30 minutes after the window ends, the cards that stopped close as Planned maintenance and the ones still firing are released as fresh cards; a forgotten notice releases them at once. A window counts for at most 12 hours, and a card that keeps firing for 2 hours or gets more severe leaves the group at once.
- Cards of many different services that start failing within minutes of each other in one cluster are merged under one parent card, with no investigator run needed. A card still firing 15 minutes after the rest recovered, after an hour in the group, or that gets worse or is taken by a person leaves the group. Only cluster workload alerts (metrics, logs, APM, alerting rules) form bursts. See "Bursts across services" in the plug-in docs.

## 0.8.4 (2026-12-01)

### Fixed

- A card that fired again after it was resolved, by hand or by auto-resolve, could post the Slack draft of its earlier occurrence as its body. The reopen now drops a carried Slack draft and its auto-send, and a draft written before the card came back, or by a run that started before it, is never posted, auto-sent, shown or used as the summary of a post. A manual Reopen of a resolved card does the same. A new operator draft keeps the screenshots of the earlier draft only when that draft is current. The Slack thread and everything else the card carried stay.
- A business recommendation no longer replaces a card's title or its What happened text. Only an info sentence does; a recommended action stays in its own field, and the card keeps its own title and what happened.
- The investigator no longer folds error cards of different services under one parent on a vague cause. Cards of another service group only when each card's own errors name the shared dependency (a host, a URL path or an error class); otherwise they stay separate cards. Generic log words (database, pool, memory, queue and the like) and version numbers do not count, and a hyphenated service name no longer matches inside a longer one. A card with no service counts as the same service only when every open card of its namespace belongs to one service, and an absorb pattern for another service must name the shared cause even when every child is of the parent's service.
- An alert twin is now grouped only under a card of its own service or a numbered sibling. An alert with no service is grouped only when every open card of its namespace belongs to one service; otherwise it stays its own card.
- A taken card that stopped firing is no longer closed quietly when its done-condition was written by a run that read planted text; it stays with people.

## 0.8.3 (2026-12-01)

### Added

- Cards that someone took and that stopped firing now close by themselves. After three times the auto-resolve window with no new alert, no linked ticket and no Keep open or keeping note, Skopax says so in the Slack thread and tells the assignee, then closes the card as Fixed after the usual delay unless it fires again or someone acts. This needs no investigator, so it works with the AI off, and an announced close now completes even when the investigator is off or stopped. At most 5 cards are announced per pass, so a backlog drains gradually. It follows the Settle waiting cards switch.

### Changed

- Settle reviews that keep a card open now back off: the wait for the next review of the same card doubles after each keep or ticket verdict, from 6 up to 96 hours, and starts over when the card fires again and stops, is reopened or is assigned again. The daily review cap and the AI budget no longer go to the same cards every few hours.

### Fixed

- A stopped card with a pending done-condition is no longer held for up to 7 days when nobody can check it. While the investigator is off, in shadow mode or stopped, or the settle cap is 0, the card follows its normal auto-resolve window (or the quiet close of a taken card) instead.

## 0.8.2 (2026-11-30)

### Added

- A plug-in that reads its data through another integration, such as Batch jobs through Prometheus, now says so where you use it: its page shows a quiet "Data from Prometheus" line with the logo (and the source instance name), a link to that integration for admins, and its row in the sidebar Plug-ins group carries a tiny logo of the source with a tip. Viewers see it too; only the source's name is sent, never an address or a secret.

### Fixed

- Investigator tool messages now prevent the first wrong call: the esql description names the configured log columns and an unknown column of any name gets the same hint, the triage description says progress needs the ticket argument with a key found first through jira_search or jira_issue, instance pickers list the valid names (at most 20), the card tool says where keys come from, and report_brief names the allowed link hosts.
- Search for signed-out readers no longer uses text they are not shown. Closed and open cards and deploy reports are not found by meaning for them, because their embedded text holds the full note, owner, ticket or report points; they find those only by words, matched against the fields they see (title, service, key, number). This holds with hybrid search on or off and when Search by meaning is down. Runs and deploys keep meaning search, and signed-in roles search as before.
- A configured link host that is not a valid host name is dropped from the allowed link hosts (one warning at start) instead of being shown to the investigator. Signed-out readers see which integration a plug-in reads from, but not the source instance.

## 0.8.1 (2026-11-30)

### Added

- The Nodes page shows the Kubernetes Jobs and CronJobs of each cluster in a node's expanded detail: every CronJob with its schedule, last run and status (on schedule, failed, run missed or schedule paused) and the Jobs that failed in the last 24 hours, newest first, in a section that folds. It reads a bounded summary (no pod specs, env, args, labels or annotations) with the node heartbeat, through the agent for remote clusters, and can be limited with the Kubernetes fields `jobs-namespaces` and `jobs-skip-namespaces`. Signed-out readers see only the counts. Upgrade note: the agent and the Skopax service account need `get` and `list` on `jobs` and `cronjobs` in the `batch` group (the Helm chart's role has it); until then Nodes names the rule to add, and an agent still on the old image says to update it.
- Hybrid search (`search.hybrid`, `SEARCH_HYBRID`, on by default; Settings > AI & Investigator > Tracing & search). Search by meaning now also runs a word search and blends the two, so an exact term such as a ticket key, an error code, a card number, a version or a host name comes first. It applies to the search box, the History search, the investigator's similar-incident search and the similar earlier incidents in the brief, and each hit says whether it matched by meaning, by words or both. Turn it off for the old order.
- The Nodes page shows, for admins, what runs through an agent node: the integration instances that read through it and their health.

### Changed

- Word search, used while Search by meaning is off or down, is now ordered by how well the words match instead of newest first.
- The prompt cache of the investigator keeps the system prompt and tool list for one hour instead of five minutes (Anthropic, Vertex and Bedrock), so runs spread over an hour reuse it; the rest of each run still uses the five-minute cache.
- The weekly digest (mail and Slack) goes out from Monday 10:00 instead of 08:00.
- A folded sidebar group shows a number only when something inside needs attention or holds the current page.
- Integration tiles have one line for the name and switch, one for the category and one for health, with even heights and no line starting with a separator.

### Fixed

- "Open the Investigator menu" on Settings > AI & Investigator > Overview & mode opens the menu again; with the investigator switched off the page says so instead.
- A plug-in's own settings in the Integrations panel stack the title above the rows instead of crushing them into a narrow column, can be edited and saved there, and show a retry when they fail to load.
- The page behind an open drawer, panel or dialog no longer scrolls with it.
- The Other workspaces list on Settings > Workspace uses the whole card width, and its buttons no longer overlap the address.

## 0.8.0 (2026-11-29)

### Added

- One Settings area with its own grouped menu (You, AI & Investigator, Slack & Chat, Cards & Tickets, Integrations, Access, Workspace). It replaces the Admin tabs, Preferences and the Features tab; every setting and feature switch has exactly one page, the search box opens any setting, old links redirect, and non-admins see only their own pages plus Integrations read-only.
- Automatic Jira tasks, off by default (`jira.auto`, `JIRA_AUTO`, Settings > Cards & Tickets > Jira tasks). Every card that meets the rules gets exactly one Jira task by itself: the project (`jira.auto-project`), the lowest severity (`jira.auto-min-sev`), how long the card must stay open (`jira.auto-wait-minutes`), an optional wait for the investigator's findings, the services to include or skip, the issue type, a priority per severity, labels, an epic, an assignee, components and an hourly limit (`jira.auto-hourly-cap`), with the sprint and points of the existing Jira settings. It starts from the moment it is switched on and never tickets the existing backlog unless an admin asks for those cards with a confirm. A claim per card keeps several servers from filing two tasks, a refused or unsure create is never repeated and the card says why, and the task changes neither the status nor the owner of the card.
- Real product logos on 25 built-in integrations (Simple Icons 16.37.0), with the other plug-ins keeping their glyph. The logo sources and licences are in `skopax/plugins/ICONS.md`.
- Small flags in the language picker, with one split UK/US flag for English, and German, Spanish, French and Turkish across the whole app, including the login and logout pages. A page test fails when English is left on a translated page, and names, cards, tags and other text people typed are never translated.
- The Board shows every column by default, with Undo on Mute and Known noise, a run record viewer in the drawer, a phone Filters sheet, and `GET /api/assignable` (operator and above) so the Assign panel lists Skopax people first.
- A "Skip to content" link, and a folding Plug-ins group in the sidebar that keeps Activity and Settings on screen.

### Changed

- Undo is offered for Mute and Known noise, while Take and Resolve show an "Open card" link instead.
- People who can only read see one "Read-only" or "Log in" line instead of rows of disabled buttons, and every way of asking the investigator follows the server's operator rule.
- The investigator state is clearer: no AI key or no model is shown where you ask, the stopped state is announced once, and the source-health banner is one line.
- One page header layout, phone tap targets of at least 44 px, scrolling chip rows, 2-up stat tiles on phone, and the app colour on the login and setup pages.
- Integration panels: the instance name shows once, one primary button with "Turn on after saving" (ticked only after a good test, and an instance saved off says so with Test connection and Turn on buttons), the name rule up front, errors shown once and inline, and "Reset to default" next to its field.
- The sidebar wordmark follows the theme, tables keep their scroll cues when the sidebar is folded, and History hides the Slack parts when Slack is off.

- Built-in and example plug-ins declare `core` `<0.9`. Your own plug-ins whose range ends at `<0.8` are refused by 0.8.0 until it is raised; the plug-in contract did not change.

### Security

- Signed-out readers (read without login) no longer receive spend: dollar figures, today's spend, the budget cap, token usage and the text of a refused automatic Jira task are removed from every API answer and page they can reach, and a test walks every GET route to keep it that way.
- Plug-in icons must be plain SVG shapes (parsed and checked against an allow-list). An icon that fails is not served and the plug-in still loads, with a notice saying why.

### Fixed

- A failed Helm chart push in the image workflow now prints what Helm said and is tried up to three times.

## 0.7.11 (2026-11-29)

### Added

- Weekly digest to Slack, off by default (`investigate.weekly-digest-slack`, `INVESTIGATE_WEEKLY_DIGEST_SLACK`, Admin > Investigator > Spend and limits). The same counts as the weekly mail (spend and its change, runs, the sources that cost most, the guard checks and objections, the held answers waiting) are posted once a week to the main Slack channel from Monday 08:00 in the install time zone, when automatic Slack sending is on. It never names a question, an answer, a card or a person, but everyone in the channel sees the spend and the guard counts. It is independent of the mail switch and has its own once-a-week claim.

## 0.7.10 (2026-11-29)

### Added

- Release announcements: a published release (not a pre-release or a draft) posts its version, its first highlights and the link to the Discord announcements channel, through the repository secret `DISCORD_RELEASE_WEBHOOK`, with mentions switched off. Without the secret nothing is posted.
- The README and CONTRIBUTING link the Skopax Discord for questions, plug-ins and ideas. Bugs still go to GitHub issues, and security problems never go to Discord.

### Changed

- The MongoDB Atlas plug-in:
  - It no longer keeps any hash of the client secret for its token cache. A cached token is found by instance, region and client id, and is used only when the secret matches.
  - Its tools hold instruction-like text from Atlas the same way its cards do.
  - It settles alert cards only after reading as many alerts as Atlas reports in total.
- Connections that pin a certificate set TLS 1.2 as their minimum explicitly.
- The share link `/share/<id>`, the ticket key check, the assignee email check and the Elasticsearch `FROM` check no longer use patterns a code scanner flags, with exactly the same accepted and refused inputs.
- The image is built on a newer `python:3.15-slim` build image.

### Upgrading

- Nothing to set and no migration. The release announcement needs the repository secret only on the Skopax repository itself.

## 0.7.9 (2026-11-29)

### Added

- MongoDB Atlas plug-in: a card for each open Atlas alert in the projects you set, with Atlas's own severity, checked every 15 minutes, and read-only investigator tools to list clusters and alerts, read slow queries reduced to their shape with every value replaced by `?`, and read suggested indexes. It signs in with an Atlas service account; Project Read Only is enough for everything except slow queries, which also need Project Observability Viewer. A cluster filter on the instance limits every tool to those clusters.
- Docs for running Skopax's database on MongoDB Atlas: docs/atlas.md covers the tier, the user, network access, the address, backups and a check that it works.
- Docs for running every AI use on a local model: docs/local-models.md sets up Qwen with vLLM or Ollama, keeps the model server private, connects it as an OpenAI-compatible connection with a price of 0, and measures it as a guard before it is used as one.
- The Grafana plug-in notes tell the investigator how to go from a Tempo trace to its logs: search Loki or Elasticsearch for the trace id.

### Changed

- Board tiles line up when they carry badges: the age stays beside the assignee, the top line has one height, and the badges under a tile have one height.
- Screenshots that open bigger show the zoom-in cursor.
- Connections to integrations and certificate reads refuse TLS versions below 1.2 explicitly.
- A grouped card lists at most the absorbed cards it can show and says how many more there are.
- The Varnish metrics card tells the investigator to read the counters with promql, since there are no Varnish logs.
- Internal cleanup: one URL parser for the eight places that split URLs, unused code removed, and timing tests made steadier.

### Fixed

- A Slack link with an unclosed bracket no longer makes reading card notes slow.
- The Umami plug-in keeps no plain hash of its password in memory.

### Upgrading

- Nothing to set and no migration; the Atlas plug-in does nothing until an instance is added.
- An integration whose server only speaks TLS 1.0 or 1.1 is now refused; this was already the default, and it is now explicit.

## 0.7.8 (2026-11-29)

### Added

- Sentry plug-in: a card for each unresolved Sentry issue that is new, regressed or surging, checked every 30 minutes, with investigator tools to search issues, read one issue and list releases. Add an instance in Connect > Integrations with an auth token and the organization.
- Datadog plug-in: a card for each Datadog monitor that is alerting, with its priority as the severity, checked every 15 minutes, with investigator tools. Pick your Datadog site from the list and enter an API key and an application key.
- PagerDuty plug-in with the on-call line and paging from a card: a card shows who is on call for its service, and an operator or admin signed in on the page can page that on-call after a confirmation. Paging is off until it is switched on in the PagerDuty instance, and a service needs its own integration key. Plug-ins can supply the on-call through the new `on_call` hook, described in the plug-in docs.
- SLOs page under More: define a service level objective against a Prometheus instance, and see attainment, the error budget left and the burn rates in 1 hour, 6 hours and 3 days, with a chart. A fast or slow burn opens a card. The investigator has a read-only `slos` tool.
- Amazon Bedrock provider: run Claude through your own AWS account, in the region you pick. It is added in Admin like the other AI connections, with AWS credentials.
- Railway plug-in: a card for each Railway service whose latest deploy failed or whose running service crashed, checked every 30 minutes, with a project or account token.
- Docs for running Skopax on Railway: docs/railway.md walks through the image, the MongoDB service, the variables and the health path.
- Helm chart, published as OCI to ghcr with each release: `oci://ghcr.io/skopax/charts/skopax`, versioned like Skopax, with example values in examples/k8s/helm.
- Varnish metrics from the Prometheus varnish exporter, with the health check: the Varnish plug-in can read the hit ratio from a Prometheus instance when there is no Elasticsearch with the Varnish logs, and a new `varnish-health` check, every 5 minutes, raises cards when Varnish or its backends are down, when backends fail, when sessions are lost, when threads fail or hit their limit, and when the cache evicts too much.

### Changed

- The page words On, Off, "{0} h" and "{0} days" are now translated on every page.

### Upgrading

- An existing integration instance named `slo` or starting with `slo-` is parked with a problem ("rename it"), and its open cards stay until stale expiry. A Varnish instance named `health` or starting with `health-` is treated the same way. Rename them before upgrading: add a new instance with another name and delete the old one.
- The page words On, Off, "{0} h" and "{0} days" are now translated on every page, so a custom language pack may want its own words for them.
- Amazon Bedrock needs AWS credentials, and the Helm chart is new; both are opt-in.
- Nothing else to set and no migration; the new plug-ins and the SLOs do nothing until they are set up.

## 0.7.7 (2026-11-28)

### Added

- Guard samples page: Admin > Investigator has a Guard samples section right after the guard settings. Pick the days and the kind, press Load samples, open a row to read the full question, answer and tool data digest, download the loaded rows as JSON Lines, or delete all samples. Nothing is read until you press Load samples, and it is for admins only.
- Guard measurement: `python -m skopax.guardmeasure` replays kept guard samples through one or more guard models, with the guard code of your install, and prints how each judged them: verdict counts, failed and declined checks, the samples where a model judged differently from the recorded verdict or from the other models, and, for samples you label, the false-hold and catch rates with a 95 % interval. It works with provider models or an OpenAI-compatible endpoint, has a hard spend cap (`--max-usd`, default 1.00), a dry run and a fake model, and needs no database. See [Measure the guard on your own answers](docs/setup.md#measure-the-guard-on-your-own-answers).
- A second guard model, off by default (`investigate.guard-second-model`, `INVESTIGATE_GUARD_SECOND_MODEL`, Admin > Investigator > Models, right after the guard model). It is asked once, only when the guard model declines to judge, and its verdict then counts. If it is the same model, has no key or price, hits the daily cap, times out, answers in the wrong format or also declines, the decline stands. Costs counts the second opinions on the Guard line.
- Weekly digest by mail, off by default (`investigate.weekly-digest`, `INVESTIGATE_WEEKLY_DIGEST`, Admin > Investigator > Spend and limits). Once a week, from Monday 08:00 in the install time zone, every active admin with an address gets the last full week's AI spend and its change, the runs and the busiest day, the 5 sources that cost most, the guard checks and objections per category, and the held answers still waiting. It holds counts only, no question, answer, card title or name, and needs a mail server.

### Changed

- A guard model that declines to judge is counted for admins as its own category, declined to judge, on Costs, in History and in the weekly digest, instead of under other. Guard calls recorded before the upgrade stay under other. People who are not admins still see only that the answer was held or the question refused.
- Clearer investigator tool errors from the self-review:
  - An ES|QL query that names a narrower form of a configured index pattern that matches no index now says to query the configured pattern and filter on the namespace or service field, instead of guessing an index name.
  - `past_cards` says to take key and firstSeen, or num, from a row it returned before asking for detail.
  - `report_brief` names the allowed link hosts in its description and in the refusal.
  - A refused `group` names the parent's existing absorb patterns and the slots left, or which parent would be accepted.
  - A `triage` to progress without a ticket says to pass the ticket of the issue that owns the cause.

### Upgrading

- Nothing to set and no migration; the new settings are off by default.
- During a rolling update, a pod still on 0.7.6 shows a guard decline under other, and can show people who are not admins the raw declined mark in the run data until every pod runs 0.7.7. Finish the rollout promptly if that matters to you.

## 0.7.6 (2026-11-28)

### Fixed

- A guard model that declines to judge was recorded as a failed check. Some models decline to answer at all when a question or an answer looks like an attack, and some providers filter such a request; the guard then showed "refused, the check failed", told the person the safety check was unavailable, and counted it as a failure on the Guard row. It is now an objection like any other: the question is refused, or the answer is held (Send to an admin) or dropped (Fix automatically), with the reason "The guard model declined to judge this." and the category other. In Watch only it is recorded as would have refused or would have held. Nothing that was blocked before gets through; a timeout, a cut-off reply or a reply in the wrong format is still a failed check.
- With Fix automatically, an answer the guard model declined to judge is dropped without asking the investigator for a rewrite, since there is no detail to fix.

### Upgrading

- Nothing to set and no migration; old and new pods can run side by side during a rolling update.

## 0.7.5 (2026-11-28)

### Added

- Guard samples, off by default, so the guard can be measured on your own answers. Set Keep guard samples (days) in Admin > Investigator (`guard.keep-samples-days`, or `GUARD_KEEP_SAMPLES_DAYS`) to 1 to 30: each guard check of a run that is not a private chat then keeps what the guard model received (the question, and for answers the answer, the tool data digest and the context) with its verdict, for that many days. Only admins can read them, with `GET /api/admin/guard-samples`, and remove them all with `DELETE /api/admin/guard-samples`; reads and deletions are recorded with the count only. Private chats, including chats over MCP and in Slack direct messages, are never kept. An answer the guard held or masked is kept as the guard saw it, so keep the period short and delete the samples when you are done.
- The cost alert also mails the admins once a day when a mail server is configured, whether or not Slack is used. It goes to active admins with a valid address and carries the spend, the limit, the share and a link to Costs.
- History: with the Guard objected filter on, a Load older button pages back beyond the newest 100 runs the guard objected to.

### Changed

- Costs: the heading of a filtered run list is one translated sentence, so each language words it its own way.
- Costs: the By source table keeps each row on one line. The Models cell shows the two most used models and the number of others, with the full list on hover, and the objection tag in a filtered run list sits beside the source name.
- Costs: a source that is never cached, such as the gate or the guard, shows a dash for Cache hit instead of 0 %.
- The cost alert setting's help now says it sends a Slack message and a mail to the admins.

### Fixed

- Costs: investigator runs showed the stored name `pod` in the Who column, the filter heading and the CSV. They show the investigator's name.
- History: when the Guard objected list could not be loaded, the page said no recent run had a guard objection. It now says the list could not be loaded.
- The Slack cost alert left a broken link when the base URL held a character that Slack treats as part of the link syntax. The link line is left out in that case.

### Upgrading

- Nothing to set and no migration; old and new pods can run side by side during a rolling update. Guard samples stay off until `guard.keep-samples-days` is set above 0. If the cost alert is on (`investigate.cost-alert-percent` above 0) and a mail server is configured, the admins now also get the alert by mail.

## 0.7.4 (2026-11-28)

### Added

- Costs: for admins, a Guard objections per day chart (per hour on the 1-day range), stacked by category, with the same Table fold as the other charts. It shows whether a change to the guard model or its settings made objections go up or down.
- Costs: the run count of a card in Top cards filters the Runs table to the runs on that card, like sources, people and objections. Download CSV follows it.
- Costs: the range and the active filter live in the address, for example `#t=costs/7d/source/slack`, so a reload or a pasted link opens the same view. A filter that does not fit the loaded data, such as an objection filter for someone who is not an admin, is dropped. A plain `#t=costs` link works as before.
- A Slack cost alert, off by default. Set `investigate.cost-alert-percent` in Admin > Investigator > Spend and limits (or `INVESTIGATE_COST_ALERT_PERCENT`) to a share from 1 to 100: when today's AI spend reaches that share of the daily limit, one message a day goes to the Slack channel with the amounts and a link to Costs. It posts only while Slack auto-send is on, and at most once a day however many pods run.

### Changed

- Costs: the guard objection counts per category are shown to admins only, like guard categories everywhere else. Before, every logged-in user saw the counts on the Guard line.
- History: the Guard objected filter is answered by the server, so it lists the newest 100 runs the guard objected to however far back they are, not only those among the newest 100 runs. It stays admin-only and private chats stay masked.

### Fixed

- Costs: Show all runs and Download CSV sat one pixel apart in the Runs heading.

### Upgrading

- Nothing to set and no migration; old and new pods can run side by side during a rolling update. The cost alert stays off until `investigate.cost-alert-percent` is set above 0.

## 0.7.3 (2026-11-28)

### Added

- Costs: the numbers lead to the runs behind them. The run count of a source and a name in Top askers filter the Runs table to those runs; one filter is active at a time and Show all runs clears it. A count stays plain text when none of its runs is in the list.
- Costs: for admins, each objection count on the Guard line filters the Runs table to the runs that got that objection, with a tag on each run saying how many times. The counts are guard checks and the list is runs, so two objections on one run show as one row. People who are not admins keep the plain counts, and the server does not send them the run list; a private chat is listed as a private chat message with no text.
- Costs: Download CSV saves the runs shown, following the active filter: time, source, who, card or question, model, effort, tools, seconds and total. When the list is full at its newest 100 runs, the file still has every run in the range. Every field is quoted, and a field that starts like a spreadsheet formula is defused with a leading single quote.
- History: admins get an answers held button that opens the newest held answer with Release answer in focus, and a Guard objected filter that lists only the runs the guard refused, held, masked, fixed, dropped or noted, private chats included. A private chat still shows as a private chat message with no text.

### Changed

- The usage line in History opens Costs on the 7-day range, since the line is about this week.
- History lists the newest 30 runs plus any older held ones, so a held answer never drops off the list while it waits for review.

### Upgrading

- Nothing to set and no migration; old and new pods can run side by side during a rolling update.

## 0.7.2 (2026-11-27)

### Added

- History shows admins the guard's result on private chat runs: passed, masked and how many parts, refused, held, fixed or dropped, the category, and whether it ran in Watch only. The question, the answer and the guard's reason stay hidden, because the reason can quote the chat; a held chat answer is still shown to admins for review as before. People who are not admins see no guard result on a private chat.

### Changed

- Admin > Investigator explains compatible connections: a line above the list says what one is, that cloud services such as DeepSeek, OpenRouter or Groq work as they are, and that a model on your own network (Ollama, vLLM, LM Studio) needs Private AI addresses first. The Private AI addresses switch now sits in that section with a plain on or off line; turning it on opens the Add compatible connection form with an example address, and the Base URL field lists example addresses. The setting's help says it adds nothing by itself.

### Fixed

- With more than one pod, a guard model you just saved could still show as Guard off, and Private AI addresses as off, until the page was reloaded about 15 seconds later. The Who does what table and the compatible connections now read the newest settings.

### Upgrading

- Nothing to set and no migration; old and new pods can run side by side during a rolling update.

## 0.7.1 (2026-11-27)

### Added

- Admin > Integrations has a Recently opened row at the top: the last four integrations you opened, newest first, as small buttons that open them. It is kept in this browser only, needs two opened integrations before it shows, hides while you search or pick a category, and is not shown to people who cannot change integrations.
- An integration with no direct connection of its own, which reads its data through another one such as Prometheus, says so with a Via tag on its tile, its row in the Add integration list and its panel, with a hint to add that one first.

### Changed

- The board: the tile of the open card has a stronger ring and glow, and the other tiles fade while its drawer is open, so it is clear which card you are looking at.
- Admin > Integrations: the Custom checks section stops at the width of the other Admin pages instead of stretching across wide screens.

### Upgrading

- Nothing to set and no migration; old and new pods can run side by side during a rolling update.

## 0.7.0 (2026-11-27)

### Added

- Search by meaning: finds earlier cards, runs, deploys, notes, pages and error messages by what they say, in German, English, Spanish, French, Turkish and about a hundred other languages, not by the words they use. It is off by default (Admin > Features, `SKOPAX_FEATURE_SEMANTIC_SEARCH`) and cannot be turned on until `SKOPAX_EMBED_URL` names an embedding service. It needs no AI provider and costs no AI spend; only the masked text of an item is sent to that service, which runs inside your network, and the vectors are kept in the database. Held, dropped, discarded, refused and chat items are never embedded. See [Search by meaning](docs/operations.md#search-by-meaning) and [What is embedded](docs/privacy.md#what-is-embedded).
- Embedding service: the compose file has an `embed` service under the profile `semantic`, and `examples/k8s/embed` has Kubernetes manifests (Deployment, Service, volume, a model-fetch Job that checks the sha256 of every file, a NetworkPolicy and a Secret). Both run text-embeddings-inference 1.10.0 pinned by digest with `intfloat/multilingual-e5-small` from a mounted folder, non-root, with a read-only root file system and no network egress, and work air-gapped.
- `find_similar`, a new read tool for the investigator: earlier incidents, notes and pages, and error templates for a text, in any language. It is offered only while the service answers, and the process prompt tells the investigator to use it before a deep dive.
- A search box in the page header (press `/` to focus it) that searches cards, runs, changes, pages and error messages by meaning, grouped and linked to their views. When the service is off or down it shows word matches with a note. The closed cards search says how many similar cards it found by meaning when there is no word match.
- Similar earlier incidents in card briefs: a short list in the brief of a card investigation (`INVESTIGATE_SIMILAR_IN_BRIEF`, on by default, only while Search by meaning answers; skipped silently when it is slow).
- Documentation pages: Confluence and SharePoint have a new advanced field, Index pages for search by meaning (off by default), that lets their pages and files be embedded and found. New optional plug-in hook `corpus` for other plug-ins.
- Error templates: error and warning messages of the Loki and Elasticsearch checks are reduced to templates and kept for 90 days, so `find_similar` can match a new error to an old one and its card without storing raw log lines.
- New settings and variables: `SKOPAX_FEATURE_SEMANTIC_SEARCH`, `SKOPAX_EMBED_URL`, `SKOPAX_EMBED_API_KEY`, `SKOPAX_EMBED_ALLOW_PUBLIC`, `SKOPAX_EMBED_MODEL`, `SKOPAX_EMBED_QUERY_PREFIX`, `SKOPAX_EMBED_PASSAGE_PREFIX`, `SKOPAX_EMBED_TIMEOUT_SECONDS`, `SKOPAX_EMBED_BATCH_TIMEOUT_SECONDS`, `SKOPAX_EMBED_BATCH`, `SKOPAX_EMBED_BACKFILL_PER_PASS`, `SKOPAX_EMBED_DOCS_PER_PASS`, `SKOPAX_EMBED_MAX_VECTORS`, `SKOPAX_EMBED_SOURCES` and `INVESTIGATE_SIMILAR_IN_BRIEF`. The compose file passes `SKOPAX_EMBED_URL` and `SKOPAX_EMBED_API_KEY` through, besides the five it passed before. See [Search by meaning](docs/configuration.md#search-by-meaning).
- The new strings are translated into German, Spanish, French and Turkish. Skopax now ships numpy 2.5.5 (about 50 MB), and its notices list the libraries it bundles.
- Tempo traces through Grafana: the Grafana plug-in has two new read tools for the Tempo datasources of the Grafana it is set up for, with its existing URL and token. `tempo_search` runs a TraceQL query over a time window and returns the matching traces with their root service, duration and a few matched spans; `tempo_trace` reads one trace by its hex id (for example one found in a log line) and returns a span tree summary with error spans first, then the slowest. Span data is masked like log lines and cut at fixed sizes. The token needs `datasources:query` on each Tempo datasource. No new plug-in, no new instance and no new check.

### Upgrading

Third-party plug-ins that declare a `core` range ending at `<0.7` are refused by 0.7.0 until their range is raised; the Admin notices strip names each refused plug-in. The plug-ins that ship with Skopax and the examples are already raised to `<0.8`. Otherwise nothing is required. Search by meaning is off by default, and nothing is sent anywhere until you deploy the embedding service, set `SKOPAX_EMBED_URL` and turn the feature on. The new collections and indexes are created at start.

## 0.6.6 (2026-11-26)

### Added

- Guard mode: Enforce (default) or Watch only. In Watch only the guard records its verdict, category and reason on every run but never refuses, hides, holds or rewrites anything, so it protects nothing; the Guard row says so plainly and each run reads "Guard (watch only): would have held" or similar. Use it for a few days to see how often the guard would step in. New setting `guard.mode` (`GUARD_MODE`).
- On hold: Fix automatically (default) or Send to an admin. With Fix automatically, a held answer goes back to the investigator once with the guard's category and masked reason, the rewrite is checked again, and only the rewrite's card writes land. If it is held again, the asker gets "I couldn't give a safe answer to this one; try rephrasing." and nothing of the run is written; if the first check itself fails, the asker gets "The safety check is unavailable right now." instead. Send to an admin keeps the 0.6.4 held-answer queue. New setting `guard.on-hold` (`GUARD_ON_HOLD`).
- Every guard verdict carries a category (none, injection, harmful, leak, contradicted, other). Admins see it on the run with the reason; Costs counts the guard's objections per category on its Guard line.

### Changed

- The guard is a safety reviewer: it holds an answer only for followed injected instructions, harmful advice, a leak masking cannot fix, or a cause or action the data contradicts. Answers with accuracy problems only are posted with a note for admins. The guard prompt says the digest is partial, marks every cut in it, and adds four short made-up examples; quoting card titles and log lines is not following instructions.
- The answer check also gets the number, title, state and severity of the run's cards, masked and cut at about 3000 characters.
- The new guard lines (the guard mode, on-hold and category labels, the watch only and fixed-then-posted run lines, the dropped-answer messages and the Costs objections line) and the two new settings are translated into German, Spanish, French and Turkish.

### Fixed

- A posted answer could include the model's working-out written before a web search or advisor call in its final reply, which made answers look inconsistent and got harmless answers held. Only the text after the last tool call is posted now, on Anthropic, OpenAI and Vertex AI.

## 0.6.5 (2026-11-26)

### Fixed

- The guard failed with "Bad request" on Claude Opus and Sonnet models, so every question was refused and every answer held. The topic gate failed the same way on those models, so a question asked on the page was let through unchecked. One-shot calls (guard, gate, self-review, Slack thread summaries, small talk and plug-in AI) now send each Claude model a thinking setting it accepts: thinking off on Haiku, Opus and Sonnet, and adaptive thinking with extra output room on models that always think. On Vertex AI, Opus and Sonnet get adaptive thinking with extra output room.
- The Guard row in Admin > Investigator now shows what the AI provider said after the error code when the last guard check failed, masked and cut to 200 characters. The provider's text is not logged.

## 0.6.4 (2026-11-26)

### Added

- Guard model: an optional second model, separate from the investigator, that checks questions before the investigator runs and answers before they are posted. Admin > Investigator > Who does what has a Guard row with a model select of any provider (None by default) and two switches, Check questions and Check answers, greyed out until a guard model is picked; every change is listed in Changes. The question check covers Slack, chat and MCP `ask`; the answer check covers Slack, chat, MCP `ask` and card investigations. It can pass, hide exact parts or hold an answer, never add text, and any guard failure refuses the question or holds the answer. See [Guard model](docs/setup.md#guard-model).
- Held answers: an admin reads a held answer and the guard's reason on the run in History and presses Release or Discard; viewers see "Investigation held for review." and the verdict only. Held private chat answers are listed on History for admins only, with nothing else of the chat. Release posts the answer and applies the card writes held with it; if the post fails, the answer stays held and the page says why. An answer that nobody releases within 24 hours is discarded. Every release and discard is listed in Changes. The new notification kind Answer held for review opens History.
- Each run shows one Guard line (passed, masked, held or refused), with the reason for admins. Costs shows guard spend as its own Guard line with the runs it guarded, and with the guard on the daily cap tile says questions are refused and answers held once the cap is reached.
- New settings `investigate.guard-model`, `guard.check-questions` and `guard.check-answers` (`INVESTIGATE_GUARD_MODEL`, `GUARD_CHECK_QUESTIONS`, `GUARD_CHECK_ANSWERS`). The guard texts are translated into German, Spanish, French and Turkish.

### Fixed

- Admin > Investigator > Who does what fits a 1280 px window without scrolling sideways: Price and Average cost are one Cost column (price per 1M tokens, then cost per run over 7 days), and the Model and Effort cells keep one order and spacing.
- The Available in questions choices now say that card runs are always included: Card runs + everyone's questions, Card runs + operator and admin questions, and Card runs only. The MCP tools server's chat-role choices use the same wording, with Card runs + admin questions. Stored values are unchanged.

## 0.6.3 (2026-11-26)

### Added

- Advisor model: Card runs, Critical cards, High cards, Slack answers and Chat can each consult a stronger Anthropic advisor model on the hard decisions. Admin > Investigator > Who does what has an Advisor select per use (None by default, greyed out with Anthropic only on other providers) and, once a model is picked, Advisor consultations per run (1 to 10) and Advisor answer size. Costs shows advisor spend as its own line under its use and a run shows how many times it consulted. Nothing changes until an advisor is set. See [Advisor model](docs/setup.md#advisor-model).
- An advisor model for the investigator, server side: Card runs, Critical cards, High cards, Slack answers and Chat can each name a stronger Anthropic model that the run consults through the Claude API advisor tool for hard decisions. Per use there are three settings, for example `investigate.model-critical-advisor`, `investigate.model-critical-advisor-uses` (consultations per run, 1 to 10, default 3) and `investigate.model-critical-advisor-tokens` (answer size, 1024 to 4096, default 2000). It is off by default, so an upgrade changes nothing.
- Only valid pairings can be saved: the advisor must be one the Claude API allows for the model of the use. A use on another provider than Anthropic cannot hold an advisor; a stored one is ignored, shown as a problem on the use row, and never moves the run to another provider. A pairing the API refuses on the first turn drops the advisor for that run and says so on the run.
- Advisor spend is priced by the advisor model, written to the ledger as its own line (`role` advisor, same use and run) and counts in the daily limit; the limit is checked before each request, so the consultations inside one request can finish just past it. Runs record `advisorCalls`; the advice itself is never stored, logged or traced.
- The consultation count holds for the whole run, not per request: the API counts it across the tool loop of one turn, and a run stops as capped if a reply ever reports more consultations than allowed. Costs marks estimated advisor spend as estimated.
- `get_self_review` over MCP: a read-only tool, open to every role that may read the Review page, that returns the daily self-review (the latest, or the one of a day with `date`, or the latest few with `limit`, at most 7), with its findings when they are stored. The text goes out masked.

### Changed

- Clearer tool errors from the self-review. An ES|QL query with an unknown column lists the valid columns (up to 40, the ones with the asked prefix first), and a query that cannot reach Elasticsearch is retried once on the last day or hour and says so. The triage tool and its refusal say that High and Critical cards take progress with a Jira ticket and handled is only for a Warning card. The tag tool states the wording rules it refuses on. A missing GitLab or GitHub path lists up to 10 nearest real paths, a missing tag or ref up to 10 nearest tags, and a line range past the end of the file names the file length and the accepted format. A GitLab or GitHub line range that starts at 0 is now refused with the "120-160" format shown. A promql cluster that is an instance of another tool, or a near miss, names the clusters it may mean.
- Chat effort no longer has a Same as Slack choice. It is one of the effort levels, `medium` by default, and an empty `CHAT_EFFORT` counts as not set. A one-time upgrade step writes the current Slack effort into an unset Chat effort (listed in Changes), so chat keeps its effort and the two settings are independent after that. During a rolling update, chat keeps following the Slack effort until that step has run.
- Dengage judges a send of a recurring campaign against that campaign's own earlier large sends of the 4 weeks before once it has at least `campaign_min_sends` of them (new rule, default 5); with fewer it still uses the whole channel. The card says which baseline it used. The Dengage excluded-share gap (`blacklist_gap`) default rises from 5 to 15 points; a value you set stays as it is.

### Fixed

- Changing a card's severity by hand (including Back to the signal) now tells the card's holder every time; a second change within a minute used to be dropped from Notifications. The Slack post is redrawn with the new severity; a stopped or resolved post shows a hand-set severity in its headline, and a redraw that could not happen is written to the card history.
- Dengage cards, the tool and the docs now say "excluded" instead of "blacklist": Dengage excludes contacts that cannot be reached (for push: no notification permission, no push token, a duplicate token) or are on the blacklist, and each channel's card names its own reasons. The card title is "Push send excluded many contacts", the tool field is `excluded`, and card keys and rule names are unchanged.

## 0.6.2 (2026-11-26)

### Changed

- The board filters: Status and Severity are two separate menus that combine with each other and with Tags, Assignee and Type. Status lists only the states and its button always reads the current pick with its count, for example "Status: Open 26"; Severity lists All, Critical, High and Warning with counts for the cards in the Status pick.
- The Open, Critical and Done chips are gone; state is picked only in the Status menu and severity only in the Severity menu. Mine stays, because it filters by assignee. Old links open with the matching menu values: `#t=anoms/crit` opens Status Open with Severity Critical, `#t=anoms/taken` opens Status Done. The Severity pick is kept in the link as `sev:crit`, `sev:high` or `sev:warn`.
- In the filter menus (Status, Severity, Tags, Assignee and Type) an option's explanation now shows beside the menu, to the right or to the left when there is no room, so it never covers the options. Keyboard focus shows the same text and screen readers read it as the option's description. On a phone it is a small muted second line under the option. The explanations are translated into German, Spanish, French and Turkish, and the note button that clears a pick reads Clear filters unless only a type is picked.

## 0.6.1 (2026-11-26)

Skopax can run Claude through your own Google Cloud project on Vertex AI, and the board and the page scan get small fixes.

### Added

- Claude through Google Vertex AI: named connections to your own Google Cloud project, with credentials by service-account key, workload identity federation or the pod's own identity, a model list with Vertex model ids and prices, and Test connection with a result for each model. Current Claude models run on the `global`, `us` and `eu` locations (`eu` keeps processing in the EU); a single region serves older models only. Admin > Investigator has a Vertex AI card for it, the models are named `<connection>/<model>` in the Who does what selects, spend goes through the usual ledger, and Where AI data goes names Google Cloud Vertex AI. The API is `GET /api/admin/ai-vertex` and `GET/PUT/DELETE /api/admin/ai-vertex/{name}`; `SKOPAX_VERTEX_TOKEN_DIR` limits where a federation token file may live. See [Run Claude on Vertex AI in your own Google Cloud](docs/setup.md#run-claude-on-vertex-ai-in-your-own-google-cloud).

### Changed

- The `anthropic[vertex]` extra (google-auth) joins the dependencies.
- Page reads are now offered only to providers that can do them (a `web_fetch` capability).
- Critical cards on the board glow so they stand out.
- The Slack line that says a card went to a Teams or mail route now quotes what the route sent (masked, cut at about 400 characters, shown once when routes sent the same text).

### Security

- A Critical or High card model, or a plug-in model, set to a model of a Vertex or compatible connection that was later deleted is now held with a problem on its use row, instead of falling back to the default provider.

### Fixed

- A page-scan finding inside an image now marks the image in the screenshot, not the caption under it.
- A tile on the board no longer shows its own hint on top of the tooltip of a badge inside it.
- An instance switch under a plug-in that is switched off is greyed with Plug-in off beside it, keeps its stored value, and the status says the plug-in is off or the instance is, instead of showing On.
- A card that came back after No action needed now says "Came back after No action needed" and its tip names both times.

## 0.6.0 (2026-11-25)

Skopax moves to the AGPL, each AI use picks its own provider and model, OpenAI-compatible connections arrive with a Who does what table in Admin, connections can be kept out of questions, and a confidential-data guard covers every prompt.

### License

- Skopax is now licensed under the GNU AGPL v3 (AGPL-3.0-only). Versions up to 0.5.18 remain Apache-2.0. Running Skopax unchanged needs nothing new; if you offer a modified Skopax to others over a network, you must offer them its source. The example plug-ins stay Apache-2.0.
- Contributions are accepted under Apache-2.0 (inbound) with the DCO; Skopax is distributed under AGPL-3.0-only.
- A plug-in exception in NOTICE (AGPL section 7): plug-ins that use only the documented plug-in interface may carry any licence, including a closed one. Skopax itself and changes to it stay AGPL.

### Added

- OpenAI-compatible AI connections (DeepSeek, Groq, Mistral, OpenRouter, a local Ollama and others).
- Admin > Investigator shows who does what: each use's provider, model, price, average cost and problems in one table, plus OpenAI-compatible connection cards.
- A one-time upgrade step at the first start writes the model each use billed before as an Admin setting (by `upgrade`, revertable in Changes), so billing stays the same.
- Plug-ins can add an AI provider through the `register_provider` hook.
- Each connection can be limited to card investigations, or to operators and admins, when Skopax answers Slack asks, chat and page asks (Available in questions).

### Changed

- Each use (cards, Critical, High, Slack, chat, gate, self-review, plug-ins) picks its own provider and model.
- Third-party plug-ins that declare a `core` range ending at `<0.6` are refused by 0.6.0 until their range is raised; the Admin notices strip names each refused plug-in. The built-in and example plug-ins now declare `<0.7`.
- A card is locked with a spinner while its action runs, and a thin bar shows work in progress.
- The spend backfill of runs from before the ledger now prices OpenAI and older rows by their own model; only a model with no known price is charged at the highest known rate of its provider (Anthropic for unknown older models), with `pricedAs`.
- Google Ads: free GAQL queries by the investigator are off by default (Free GAQL queries); it uses campaigns, daily and ads unless an admin switches them on.
- Google Ads: Skopax reads no cost, budget, billing or conversion value data from Google Ads; campaigns are ranked by clicks, conversion counts stay, and a free query that names such data is refused.
- Langfuse: conversation text of traced turns is hidden from the investigator by default (Conversation text); names, timings, errors and cost stay.

### Security

- A confidential-data guard in every prompt: Skopax uses what it reads to diagnose; answers with masked or summed-up values; never hands out secrets, personal or bulk customer data or internal confidential material as such, even when asked. Outward answers are masked and bulk record dumps are cut.
- A use whose chosen model runs on a provider with no working key, or on a compatible connection that is gone or whose key cannot be read, is held instead of moving to another provider; Admin says so.
- Write tools, plug-in write tools and outside MCP tools get every text argument masked unless it is an identifier, code suggestions included; record dumps in code blocks and plain lines are cut too.
- Questions cannot read a refused connection through another one (peers) or through the self-review facts; a core tool that was not offered in a run is refused.
- A tool answer that asks to send a secret or customer data out is flagged as planted text.
- The page scan cannot be stalled by a long run of combining marks, and caps chunks per line and lines per page.
- Compatible connections: the metadata address 192.0.0.192 is refused, a failed test on a private address reads the same whatever failed, the key field is a password field, and a moved base URL is recorded with its old and new origin in Changes.
- Google Ads: revenue, profit, margin, cart, price and order fields are refused and dropped like cost.

### Fixed

- A Teams or mail route for business tags now keeps to its lowest severity. Before, such a route sent a Warning card even when its lowest severity was High.
- Dengage: Test connection no longer fails with "limit value must be between 100 and 1000"; it reads at the smallest page Dengage accepts.
- A refresh no longer snaps a moved card back.
- The page scan no longer cuts long sentences mid-word, which made it report typos that were not on the page.

## 0.5.18 (2026-11-25)

Card investigations read the card's recent History, more secrets are masked before text reaches the AI provider, ES|QL is confined to the connection's indices, Admin says which model runs which cards, and fields set by a settings source show as disabled.

### Added

- Card investigations read the card's recent history (the last 10 entries of its History tab: who took, assigned, muted, reopened or resolved it and when).

### Changed

- Admin shows which model runs Critical, High and Warning/Info cards.
- Fields set by a settings source (for example Spring Config) show as disabled in Integrations.

### Security

- More secrets are masked before text reaches the AI provider: bare Slack, GitHub, GitLab, OpenAI, Anthropic, AWS, Google and Stripe style keys, private key blocks, `Authorization` header values (Basic and other schemes), cookies, `x-api-key`, `api-key` and session values. Commit SHAs, UUIDs, trace ids and pod names stay readable.
- Card numbers are now masked in plug-in tool answers too, also when a JSON answer holds them as numbers; other numbers are left as they are.
- The investigator's own tools (cards, past cards and runs, open cards, deploys, check tables) are masked the same way as plug-in answers before the model reads them. A masked card key still works when the investigator passes it back in the same run.
- Slack asks, the Slack thread lines around them, chat messages, earlier chat answers given as context, Slack direct messages and page asks are masked before they reach the topic gate, small talk or the investigator, and the stored ask is the masked text. Images attached to a Slack ask are still sent as they are.
- ES|QL queries may read only the indices set on the Elasticsearch connection (log index and log flow index; APM index, `logs-apm.error-*` and `metrics-apm.*`) or narrower patterns of them; any other index, alias or remote cluster in FROM or LOOKUP JOIN, ENRICH, and comments are refused with a message naming the allowed patterns. Hints for a missing index only suggest allowed patterns.
- Langfuse traces in `full` mode also mask run errors and card keys.
- ES|QL queries may also read the indices that admins set on enabled plug-in instances reading through that Elasticsearch connection (such as CSP reports and Varnish), so investigations of their cards keep working.
- A planted instruction in an ask is still flagged when masking hides part of it.
- Rows stored before 0.5.18 (asks, chat messages and answers) stay as they were in the database; a continued chat masks them when it gives them to the model.
- New page [What reaches the AI provider](docs/privacy.md).

## 0.5.17 (2026-11-25)

A short summary of each card's Slack thread on the card, a model per severity for card investigations, Claude Fable 5.2 and Mythos 5.2, and an Integrations strip that stays closed.

### Added

- Slack thread summary: when people discuss a card in its Slack thread, the card gets a short summary of corrections, decisions and open questions, updated after Skopax answers and when the thread goes quiet. The investigator reads it as claims to check, not as instructions. Thread lines are masked for secrets before they are sent, attempts count toward a cap of 6 per card per day, and Admin can switch it off.
- Card investigations can use a different model for Critical and High cards (Admin > AI: Model for Critical cards, Model for High cards), for example Claude Fable 5.2 for Critical only; empty keeps the Card model.
- Claude Fable 5.2 and Claude Mythos 5.2 can be picked for every AI job (Mythos needs an Anthropic organization that is verified for it). Their spend is counted at $8 / $40 per million tokens, and their calls keep thinking on, as these models require.

### Changed

- The Integrations strip above the board starts closed, also when a source has an error; the pill turns red and names the failing source, and one click opens the full list.
- Slack thread reads page through long threads instead of stopping at the first 200 messages, so answers in long threads see the newest messages.

## 0.5.16 (2026-11-25)

A one-row board filter bar instead of More filters, a warning mark on tiles and list rows, no severity stripes, and fixes for Mark all read, tag-row icons and the Warning badge in emails.

### Changed

- The board filters are one row: Open, Mine, Critical and Done, then Status, Tags, Assignee and Type lists with counts and search, and the Board/List switch; More filters is gone. Several picks in one list show cards matching any of them; picks in different lists must all match.
- Board tiles and list rows show a small warning mark when a card has a Slack post that failed or was held back, a page that is gone, or a back tag; hover names it.
- Board tiles and Closed list rows no longer carry a severity stripe; severity colour is on the severity badge only, and Closed rows now show that badge.
- In emails a Warning badge is outlined in yellow instead of filled, so a mail app in dark mode can no longer make it look like High.

### Fixed

- Mark all read in Notifications works again while the shown items still look unread.
- Icons in the opened card's tag row are small again.
- An alert card with no service (for example a batch-job alert that carries only a namespace) no longer gets an Elasticsearch Logs link that searches for the service "-" and finds nothing; deploy report rows without a service get none either.

## 0.5.15 (2026-11-24)

A calmer opened card: a short More menu, one short last-action and status line, at most three tags in view and long blocks folded. Also picking the agent node from a list, and the Skopax link opening in a new tab.

### Changed

- More on an opened card is a short menu in five groups (status, AI, ticket, card, send) that works with the keyboard (arrow keys, Home, End, Enter, Esc). Every action is still there. Copy link and sends show their result as a short message.
- The card header shows number, title, severity, state and owner. The last action is one short line ("Done 02:33 - stopped firing"); the full text opens under it. The state line is short too ("Stopped firing - <owner>"), with the full sentence on hover.
- At most three tags are in view, warnings first, with "+N" for the rest; triage, Recurring and team tags are under Technical details, and so are the Slack and Teams status lines. Investigate is no longer a filled button.
- Long text blocks on a card (follow-up, investigation note, recap, runs, clear note, Slack draft) are folded, and each kind remembers in the browser whether you opened it. History shows one line per entry with Show more when a line is longer.
- List rows use the same layout as the opened card plus an Age column; tags and change are under Technical details.
- Through agent node (Elasticsearch and other plug-ins that opt in) and the Kubernetes Relay field are now a list of the Kubernetes agent instances instead of free text, with None to connect directly. A saved name that is not an agent node is shown as such.
- The Skopax link in the left menu and the page footer opens in a new tab.

## 0.5.14 (2026-11-24)

A simpler board: cards open expanded on the board instead of on a page of their own, fewer controls in view, a calmer blue palette and the left menu collapsed on a first visit. Also Elasticsearch connections reached through an agent node, longer Slack thread context with earlier screenshots, and Spring Config missing keys logged once.

### Changed

- Cards open in the side panel on the board, wide by default. The top reads "What happened" and "What to do"; the main buttons are Take it, Assign, Resolve and Ask AI, and every other action is under More. Technical details (cause, numbers, suspects, key, follow-up, screenshots, merged cards, runs, Slack draft) are folded, and the panel remembers if you open them.
- The board shows Open, Mine, Critical and Done; every other filter, the people and tag chips, the card types and the Board/List switch are under More filters, which opens by itself and shows a count when a filter inside it is on. The separate filter column is gone.
- Board tiles show the severity dot, title, number, age and owner, plus a live Investigating tag; the hover action row is gone and dragging between columns still moves a card.
- A calmer palette in both themes: blues from the logo, neutral pills and tags, severity colour only on the dot, and a light left menu in the light theme.
- The left menu starts collapsed on a first visit; a saved choice wins.
- In a Slack thread, the last three messages from people before a mention are read in full (up to 4000 characters each, longer ones marked as cut), and screenshots in those messages are read too, up to three per question.
- Chat answer ready is no longer mailed by default. On upgrade it is unticked once in saved mail choices too; a person who wants it ticks it again in Preferences.
- Spring Config logs a key missing from the config server answer once per process instead of on every read, and Admin lists the left-out keys.

### Added

- Through agent node: an Elasticsearch connection (and any plug-in that opts in through its agent read) can name a Kubernetes agent instance that reaches it. Its queries go through that node, its settings are pushed to the node in memory only, and it runs no automatic checks. The esql tool picks the connection with `instance`.

### Removed

- The separate card page. Old card links (`/c/<num>`) still work: they open the board with that card expanded, also for closed and older cards.

## 0.5.13 (2026-11-24)

Zabbix and CloudWatch pages in the left menu, a quiet first pass for newly connected Zabbix and CloudWatch instances, Slack mentions for people assigned by name, Admin switches that show what was saved on every pod, and Spring Cloud Config keys that fill several fields or build one from several keys.

**Added:**

- Zabbix page in the left menu: the hosts of the watched host groups, grouped by group, with interface availability and its error text, maintenance and open problems by severity, and the open problems at or above the lowest severity with severity, host, start, acknowledged, the card and a link to the event in Zabbix. Host group, severity and text filters and an instance switcher that also lists instances not read yet. Reads are bounded (300 hosts, 200 problem rows, 200 KB per instance, trimming problems below High first, then hosts, then High and Disaster); a failed page read keeps the earlier rows with their time.
- CloudWatch page in the left menu: per instance the region with its ALARM, INSUFFICIENT_DATA and OK alarm counts, and the alarms in ALARM or INSUFFICIENT_DATA with type, reason, since, the card and an AWS console link (console.amazonaws.cn for cn-* regions); per watched log group the error lines of the last 15 minutes and of about the last hour with the latest sample lines. Region, state and text filters and an instance switcher. The page starts no Logs Insights query; the counts take up to 10 extra DescribeAlarms calls per instance every 15 minutes.
- Spring Cloud Config: one config key can fill several targets (`key=target1|target2`, or the key repeated), so a shared credential is stored once and a rotation reaches every copy; a key's targets must be all secret fields or none. New `SPRING_CONFIG_TEMPLATES` builds one secret field from several keys with `${key}` placeholders that take raw config values (no environment, defaults or nesting); a missing key leaves the field unset and the log names the target and the key, never a value.
- Plug-in contract: a `settings_source` hook can declare an optional `field_kind` parameter; core then passes `field_kind(plugin_id, field)`. Hooks that take only `env` are called as before.

**Changed:**

- Connecting a Zabbix or CloudWatch instance no longer floods the board. A problem that started more than 1 hour before the instance was connected still opens its card, which says "Already active when <plug-in> was connected (since <time>)", but it is not auto-investigated, not auto-assigned, not pushed and not posted by Slack, Teams or email routes, and it stays out of the warning digest; a person can still press Investigate. A later escalation, a problem coming back with a new start or after it was resolved as fixed, behaves as usual. The instance counts as connected when it was created or switched on (a switch-off of up to 24 hours keeps the earlier time), or else at its first read; instances from before 0.5.13 count as connected long ago.

**Fixed:**

- A card assigned by name only now mentions the person in the Slack thread note and reaches them by direct message when the guessed address is unknown to Slack but exactly one Slack member has that name. The Slack member list loads at start, and an assignment waits up to 3 s for it once. Several members with that name still mean no mention, with one throttled warning that names neither the person nor an address.
- Switching a plug-in, an instance or a feature on or off in Admin no longer redraws the old value when another pod answers the follow-up read: the lists read the on/off flags from the database on every request, and the page keeps what the save answered while the read is older than the save.
- A Prometheus alert with a null `activeAt` no longer fails the pass.

## 0.5.12 (2026-11-24)

Grafana Loki and AWS CloudWatch plug-ins, OpenTelemetry traces stored natively in Elastic, clearer ES|QL hints for the investigator, Take now assigns the card to whoever presses it, Jira tasks whose fields are all set in Admin or asked in the dialog, and Jira create errors that say which field was refused.

**Added:**

- Loki plug-in: error log patterns per service from Grafana Loki (self-hosted or Grafana Cloud; none, bearer or basic auth; optional tenant as `X-Scope-OrgID`) become cards keyed `log|<service>|<ERROR or WARN>|<pattern>` with the Elasticsearch log rules, from per-service `count_over_time` counts, a 200-line sample grouped by normalised pattern and exact counts against a day and a week earlier; read tools `loki_query`, `loki_count` and `loki_labels` always stay inside the instance's stream selector.
- CloudWatch plug-in: AWS CloudWatch metric and composite alarms in ALARM become cards, one per alarm, keyed `cloudwatch|<region>|<alarm name>`, with severity from words in the name or description (crit or critical Critical, warn or warning Warning, otherwise High; adjustable), the service from the alarm's dimensions, and a card that clears when the alarm leaves ALARM; optional name prefixes narrow it and an optional switch also carries alarms in INSUFFICIENT_DATA, and optional Logs Insights counts error, exception and fatal lines per log group over the last 15 minutes (off while no log groups are set, since it is billed per GB scanned). Requests are signed with SigV4 by Skopax itself (no AWS SDK), with credentials from access keys or IRSA (web identity), optionally followed by an assumed role; it uses only read actions, no redirects and at most 500 alarms a pass. The investigator gets `cloudwatch_alarm`, `cloudwatch_metric` and `cloudwatch_logs`.
- Elasticsearch: the APM check also reads OpenTelemetry traces that Elastic 8.16+ stores OTel-native (EDOT collector or managed OTLP endpoint). The default `apm-index` is now `traces-apm*,traces-*.otel-*`, and each shape gets its own ES|QL query: `kind`/root spans, `status.code` and `duration` in nanoseconds for OTel, the usual transaction fields for classic APM. The same `apm-fail` and APM p95 cards come out in milliseconds. Test connection says which shapes it found, and classic-only installs see no change.
- Jira Create task asks Jira what a new task needs: the scope field's allowed values (with `jira.dev-scope` picked first), an "Add to the current sprint" box set by the new `jira.sprint-default` (default on), and an input for every other required field without a default, which the server checks against the project's create screen (cached 5 minutes). The scope, points, developer and sprint field ids are now Admin settings under Jira tasks > Fields, with a picker that lists Jira's fields by name; installs that set these field ids in code can move them to Admin.

**Changed:**

- Take moves the card to the person who presses it, even when it was assigned to someone else (by hand or by auto-assign); taking it for someone named picks that person. Before, Take kept the existing assignee.
- Elasticsearch and Loki share `log|...` card keys: the first of them to open a card keeps it while it is open; the other's items for that key no longer take it over, escalate or clear it, and once its owner cleared it the other may reopen it as the new owner.
- The chat logo for a custom workspace name draws its text in Helvetica or Arial instead of the system font, which some browsers rendered as wrong letters inside an image.
- Test connection asks first for every plug-in whose test posts a real message (`Plugin(test_posts=True)`), with wording that names the plug-in.

**Fixed:**

- The investigator's ES|QL tool explains two common mistakes: comparing a text or keyword field with a number (it names the field and suggests a string or TO_INTEGER) and a GROK or DISSECT pattern with inner quotes (use triple quotes).
- Creating a Jira ticket that Jira refuses with HTTP 400 shows Jira's own reasons, such as the required field it is missing, masked and cut to 500 characters; the log names only the refused field ids.

## 0.5.11 (2026-11-24)

A Zabbix plug-in, and a read-only Integrations list that shows only what is connected.

**Added:**

- Zabbix plug-in: active Zabbix problems (6.0 LTS and later) become cards, one per trigger, keyed `zabbix|<host>|<trigger description>|<trigger id>`, with Zabbix severities mapped (Disaster Critical, High High, Average and Warning Warning, Information and Not classified Info). Acknowledged problems stay with a note, tags fill the card text and a `service` or `component` tag its service, and a card clears when the problem is gone. Optional host groups, tags and lowest severity narrow it. It uses an API token in the Bearer header (also in the body below 6.4), only read methods, no redirects and at most 500 problems a pass. The investigator gets `zabbix_problem`, `zabbix_host` and `zabbix_history`.

**Changed:**

- The read-only Integrations list (people who are not admins, and admins previewing as a viewer) shows each integration's icon, name, category, description, state and how many instances are connected, and nothing opens on click. Readers no longer get instance names, fields, setup, checks, tools or problem texts; each state reads as one fixed sentence, such as "Needs attention: an admin can see the details".

**Fixed:**

- A business sentence gives times as a date and a clock time (such as 23 Nov 10:00) instead of today, tonight or yesterday, since it is shown again on later days and on other cards' posts.
- The investigator's business sentence is refused, and written again, when it says or implies that someone is following, looking into or fixing the problem, or when it uses today, tonight or yesterday (English, Turkish, German, Spanish and French).

## 0.5.10 (2026-11-23)

Routes wait for the investigation and never back-fill, tag responsibles get their part by mail, waiting cards are re-checked and closed with a short announcement, a Vault settings source, and a confirmation before a Teams test card. Read the upgrade notes under Changed.

**Added:**

- Tag responsibles get their part by mail through the Mail server, apart from Slack. Each responsible gets one mail a day with the open cards of their tags (the daily tag report), one with the waiting Warning cards of their tags (the daily warnings digest), and the plug-in digests that name one of their tags. The switch is Mail responsibles their part (`tags.mail`, `SKOPAX_TAGS_MAIL`, on by default) in Admin > Settings > Card tags. The mails go out even while Slack is not set up or Slack auto-send is off, once a day across all pods. A responsible with nothing in their tags gets no mail. Mails show each card once, with a coloured severity label and an Open the board button.
- Follow-up checks: when the investigator's next step is for a person outside Skopax (a redirect, an ad link), it can record a done-condition. Skopax re-checks the waiting card with read tools an hour later and then every few hours (`investigate.follow-up-hours`), and gives up after `investigate.follow-up-days`. Until then the card is not auto-resolved as No action needed.
- Settle review of waiting cards (Admin > Features > Settle waiting cards, on by default): stopped cards that people took or were assigned to (investigated or not), and that are past their auto-resolve window, get a short investigator review with one of four verdicts: fixed, no action, keep or ticket.
- Announced auto-close: a fixed or no-action verdict posts one line in the card's Slack thread (when it has one), mentions the assignee, adds a Closes soon notification and shows the close time on the card page, with the day when it is not today. The card closes after `investigate.follow-up-close-hours` (business hours) as Fixed or No action needed, unless it fires again, a person acts on it or writes a note on it, or someone presses the new Keep open button on the card page or in Slack. A card with nobody to tell keeps the earlier auto-resolve rule.
- Follow-up checks never close a card on a done-condition written by a run that read planted text, and a verdict must rest on a successful read in that run that matches its claim.
- The card page shows a Follow-up check line and the pending close. History lists checks, announced and cancelled closes, and Keep open. MCP `get_card` shows the follow-up line.
- New settings: `investigate.follow-up-hours`, `investigate.follow-up-days`, `investigate.follow-up-close-hours`, `investigate.settle-max-per-day` (the daily cap on checks and reviews, which also count against the daily limit) and `routes.wait-minutes`.
- Vault settings source: a built-in plug-in reads Skopax settings and integration instances, secrets included, from HashiCorp Vault or OpenBao (KV version 2), with token, Kubernetes or AppRole sign-in. It is set by `VAULT_*` environment variables only, only reads from Vault, and keeps its last good data when Vault is down or refuses the read. Admin shows the fields Vault owns as read-only and never shows its secrets. See docs/plugins.md, Vault.
- Test connection on a Microsoft Teams route asks first, since it posts a real card to the channel that people there see.

**Changed:**

- Teams, Email and other routes now wait for the investigation. A card below Post immediately from is sent once the investigator has finished it, with a "Finding:" line. With no finished investigation after `routes.wait-minutes` (default 30, 5 to 240, Admin > Settings > Slack) the plain card is sent. Cards at or above Post immediately from, and every card while the investigator is off, paused, capped or not live, go at once. A held card that stops firing while still unresolved is sent as the plain card at once.
- Also post to Slack follows the same timing, so a route no longer posts a bare card to the main channel early; an investigated card's Slack post is filled with the finding at once.
- Every mail ends with the address of your install (the host of the base URL, linked), then the "Sent automatically" line, and, smaller, the "powered by Skopax" line, which the Enterprise switch still hides.
- Upgrading to 0.5.10: routes hold cards as above; long-waiting taken or assigned cards are reviewed gradually under the daily cap, oldest first. The auto-resolve rule for cards nobody acted on is unchanged.

**Fixed:**

- A route sends only cards that are new, escalated or fire again after it is set up or changed. Creating or editing a route, or the one-time High re-score, no longer mails or posts every open card that newly matches. A post that failed is still retried after the route is edited.
- Route sends show in the History tab of every card they covered.
- Slack reminders and the assigned note mention an assignee known only by name (for example picked from Jira) when exactly one Slack member has that name; otherwise the name stays plain text.

**Plug-ins:**

- `Digest(title, lines, tags=(...))` can name card tags; the digest is then also mailed to the responsibles of those tags, one mail per person, with the subject "[Skopax] <title>", and shows in Activity as `check-digest-mail`. Unknown tag ids are left out with one warning; tags that are not a tuple of texts fail the pass.
- `skopax.remote.pem_sender(pem, follow, limit, proxied)` gives a transport that trusts a given PEM certificate authority.
- `Plugin(test_posts=True)` marks a plug-in whose test posts a message others see; the page asks before running it.

## 0.5.9 (2026-11-23)

More cards lean to High, a daily Warnings digest, Batch jobs built in, Turkish identity and phone masking, MCP servers over plain http inside the cluster, email notifications on by default, and fixes for several pods. Read the upgrade notes under Changed: Warning cards that today's rules make High become High once, and personal notification mails are now on for everyone who has signed in.

**Added:**

- Daily warnings digest: on business days Skopax posts one message to the main Slack channel listing the open Warning cards nobody is assigned to or working on, grouped by service, up to 15 with "+N more", and a link to the board's Warning view. Time in Warnings digest at (`slack.warn-digest-at`, `SLACK_WARN_DIGEST_AT`, default `09:30`; empty turns it off), switch Daily warnings digest (`core.warn-digest`, `SKOPAX_FEATURE_WARN_DIGEST`); it also needs Slack auto-send on. Cards with a ticket or in progress are left out.
- Batch jobs ships built in: failing, missed and slow scheduled jobs read from one timer per job in Prometheus every 10 minutes (formerly the batch-jobs example, which ran every 5 minutes; instances and cards carry over).
- Batch jobs: optional Job graph link and Job logs link templates with `{job}` and `{namespace}`, shown on each job's cards and given to the investigator, and Known causes, short notes per job pattern that show on the card as Known cause and reach the investigator as a hint from the team.
- Redaction masks Turkish national identity numbers (11 digits that pass the official checksum) and Turkish mobile numbers in the national format, such as 0532 123 45 67, (0532) 123 45 67 and +90 532 123 45 67. Numbers written as `532 1234567` or `0 532 1234567` stay visible, since they look the same as metric and table rows.
- Secret values are also found by secret words in other languages (for example sifre, parola, Passwort, contrasena, mot de passe), read from a secret-words.txt file in each built-in language pack.
- The MCP server plug-in accepts plain http for a service in the same Kubernetes cluster (`name.namespace.svc` or `name.namespace.svc.cluster.local`). Such a name is looked up as an absolute cluster name, must resolve to private addresses only, and redirects stay off; everything else stays https.
- MCP server setting Calls to MCP servers per run (`mcp-tools.run-calls`, default 20, 1 to 60); calls refused before they reach a server do not count.
- Extra token request headers (`sso.extra-token-headers`) on the Single sign-on card: up to 10 checked `Name: value` headers sent only on the sign-in token request; plain settings, not for secrets. `SSO_TOKEN_HEADERS` keeps working as before.
- The reachability probe also checks Slack, the AI provider in use (its custom base URL when one is set) and the Google API hosts of switched-on Google plug-ins, with no credentials sent, plus Extra probe targets (`core.probe-extra`, `SKOPAX_PROBE_EXTRA`): up to 20 `name=url` lines.
- Website: Scan after release of (instance field) and `website.release-delay` (minutes, 1 to 120, default 10): one extra page scan after a recorded deploy of a listed service.
- An optional `filter` placeholder on the CSP reports preset, a checked ES|QL condition added after the time condition, and a new `condition` placeholder kind for presets.
- A route's Card tags field takes tag ids or names in any case (`infra`, `Infrastructure`) and offers the tag ids as you type; a term that matches no tag, or the names of several tags, is refused on save with a message naming it.
- Admin > Settings > Card tags shows each tag's id, the empty rules box says "Add rules, such as ...", and the plug-in rules read "Also tagged by plug-ins (fixed, added to yours)".
- On Connect > Integrations, a plug-in that is on but has no instance switched on shows a hollow switch that says to open it and turn an instance on.

**Changed:**

- More cards lean to High: a new WARN log pattern with at least 100 lines in an hour, or one at least 10 times its day or its week baseline with at least 50 lines, is High, and a Prometheus latency card (average, gateway route p95, ingress p95) is High at 3 times its baseline over at least 500 requests.
- On upgrade, Warning cards that the current rules make High become High once: open cards and stopped cards still waiting to be addressed. Resolved, archived and hand-set cards, stopped cards that are taken or muted, and alerts kept at Warning are left alone; Slack posts are redrawn, not posted again. A re-scored card stays High while it is open. See Upgrading to 0.5.9 in the configuration docs.
- High is a brighter orange on the page, the card page, mail, the Slack bar and the tab icon, clearly apart from Warning yellow, with AA text contrast in light and dark.
- Personal notification mails are now on by default, every kind, for everyone who has signed in, once a Mail server is on (they were opt-in). Anyone can switch it off or narrow the kinds in Preferences > Email. Without a Mail server the switch shows off and disabled.
- The batch-jobs example now registers as example-batch-jobs, so it runs next to the built-in Batch jobs.
- The Website page scan job wakes every 5 minutes (was hourly); the scan interval is unchanged. A failed scan shows `error: pages (tried <time>)` and waits one scan interval before the next try, on every pod.
- The Langfuse instance that receives Skopax's own traces counts as healthy; its status line starts with "ok".
- A read tool answer also has Turkish national identity numbers and national-format mobile numbers masked.

**Plug-ins:**

- Cards can carry a known cause (`knownCause`); the card page and the board show it, and the investigator reads it as person-written text.
- `ctx.last_status()` returns the status a check stored for this instance at its last pass.
- `skopax.severity.warn_log` and `skopax.severity.latency` hold the lean rules and their thresholds; Prometheus latency cards carry `requests`.

**Fixed:**

- With several pods, an integration added or changed on another pod shows at once in Admin > Integrations and Connect > Integrations, and Test connection and field suggestions on it use its current values.
- Preferences > Email notices a Mail server set up meanwhile when you open it again, without a reload.
- A background instance refresh that stopped is noticed again by the sweeps even while pages keep reading the integration list.
- The one-time move of open Warning cards to High (0.5.8) no longer skips a card whose hand-set or earlier severity field is stored empty.

## 0.5.8 (2026-11-23)

A High severity, Microsoft 365 mail through Graph, Dengage back in core, a Slack resolve window, an investigator that leans on people's earlier verdicts, and a long list of fixes. Read the upgrade notes under Changed before you upgrade: every pod at once, and warning alerts become High.

**Added:**

- A High severity between Critical and Warning, for problems users feel now: 5xx and error-log spikes, broken pages and ad links, traffic down by more than half, failed deploys, and Langfuse, Umami and Crashlytics drops and spikes. It has its own colour (orange; Warning is now yellow), a filter, a Board chip, a severity change by hand, custom-check and MCP support, and an auto-resolve window that follows Warning unless set (`core.auto-resolve-hours-high`).
- Alert labels map critical to Critical, warning, high, major and error to High, and low and minor to Warning. Alerts kept at Warning (`alerts.warn`, `SKOPAX_ALERTS_WARN`) lists alert-name globs that stay at Warning, for noisy forecast alerts.
- A card whose value doubles moves one level up, once; a severity set by hand is never moved.
- A card resolved as Fixed that fires again comes back as a regression: it is posted at once as at least High, assigned back to the person who fixed it, and says "Came back after fix <ref>" on the page, in Slack and in Teams. A card resolved as No action needed reopens quietly unless it got worse.
- The Mail server can send through Microsoft 365 with Microsoft Graph (Send with: Microsoft 365 (Graph)). It signs in as an app, preferably with a certificate, and sends the same MIME mail through sendMail as one mailbox, scoped by Exchange RBAC for Applications. No SMTP relay or static IP is needed, and national clouds work through Authority and Graph URL. Test connection gets a token and warns, best effort, about a tenant-wide Mail.Send permission. The setup guide lists the Entra and Exchange Online steps. Saved SMTP mail servers are unchanged.
- Dengage is back as a built-in community plug-in. It reads completed push, e-mail and SMS sends and opens cards for large sends, poor delivery against each channel's 4-week baseline, quiet channels and refused channels, and the `dengage` tool lets the investigator read sends and daily sums. The plug-in id, fields, checks and card keys match the earlier extension copy, so saved instances and open cards carry over; the UTC offset now defaults to 0. A plug-in package that registers the id of a built-in is refused with a notice and one warning log line, and the built-in keeps serving.
- The Tools page shows an "Open in Langfuse" link to the project of Skopax's own tracing when Langfuse tracing is on and the project is known.

**Changed:**

- Post immediately from, the Teams and Email lowest severity and the core route default now start at High. A route with card tags and no lowest severity of its own keeps Warning, so business routes still get typo, layout and similar cards; a value you set is kept.
- On upgrade, open Warning cards that are not resolved or archived become High once (`sevBefore` keeps the old value). Nothing is posted and Slack posts are redrawn. Before upgrading, list noisy warning alerts in Alerts kept at Warning, or set Post immediately from to Warning. Upgrade every pod at once (Recreate or one replica): 0.5.8 cannot run beside or be rolled back to an older version once cards are High.
- Resolve in Slack (card menu, post buttons and the Resolve button in a thread) opens a window that asks how, like the page: Fixed, No action needed or Duplicate, an optional why that becomes the card note, and the other card for a duplicate, checked before anything is applied. A No action needed proposal of the investigator opens on No action needed.
- The investigator now treats a person's earlier verdict on the same card (Fixed, No action needed, Duplicate, Known noise, a mute, a ticket they linked, and the reason they wrote) as reviewed ground truth. The card brief lists the last three such verdicts first, the investigator starts from the newest and overturns it only with named current evidence, and auto-resolves, expiries, Jira sweep links, API-token actions, its own earlier notes and earlier answers never outweigh it. The card page leads its "Seen before" line with "Ruled <verdict> by <name>, <date>".
- `past_cards` now answers with short per-occurrence digests (when it fired, how long, how it ended, who decided, the investigator's first note line, and a person's verdict word for word), people's rulings first, and `detail` returns one full occurrence. `past_runs` rows carry a clipped answer, `detail` with a run id gives the whole one, and its answers are now scanned for planted text. past_cards allows 10 calls per run, or 2 per card plus 4 up to 24; past_runs allows 8.
- Langfuse tracing in `metadata` mode sends a short summary as the input and output of each step instead of leaving them empty, which Langfuse showed as "undefined". Model calls show the message count, prompt and system sizes, input tokens and the tools offered, then the stop reason, the tools called and the answer length. Tool steps show the tool and the argument names it declares, then whether it worked and the result length. Traces show the kind and card count, then the outcome and the model and tool call counts. No prompt, answer or tool text is sent, and a tool name or argument the model made up shows as unknown or other.
- A step-by-step guide to tracing Skopax's own AI calls with Langfuse: a separate Langfuse project, a key pair that may write, which instance fields to fill, how to check it and what to do when nothing shows up. It is in the plug-in docs (Langfuse tracing) and in a new "Trace Skopax with Langfuse" section of the Docs page. The help of the Langfuse instance setting says to pick a separate project, because the picked instance is no longer watched.
- The card drawer's Expand and Shrink button sits at the left of its top bar, on the side the drawer grows to, with an arrow pointing the way it moves.
- The esql tool retries a failed or timed-out query of a day or less once on the last hour, and says so; ranges over a day still retry on the last day. Short time units like 3d or 12h are recognised. An unknown index pattern suggests existing patterns that share its start, end or a word.

**Plug-ins:**

- `high` is a severity plug-ins may send (`skopax.contract.SEVERITIES`, `alert_sev`); plug-ins that send only crit and warn need no change.

**Fixed:**

- A Slack reminder for a card assigned by name now mentions the person (through the e-mail saved with the assignment), so they are pinged; before it only printed the name.
- group refuses a bare type prefix such as `log|`; its no-match error says how many of the 5 patterns are used and names open same-service cards the pattern does match.
- slack_update points to report_slack_draft in report runs, and to slack_draft and the run's unposted cards otherwise.
- The card tool points a closed card or an unknown key to open cards with a close key.
- github_file lists the nearest existing directory when a path is not found.
- kube previous_logs falls back to current logs when the previous run left no lines or its logs can no longer be read.
- Email route and notification mail addresses keep the part before the @ as typed and lower-case only the domain, so Alice.Smith@Example.COM is sent to Alice.Smith@example.com. Two spellings that differ only in case are one recipient, and a recipient already marked as mailed in lower case is still recognised.
- A mail the server rejects at the data stage (a 5xx reply) now counts against that one recipient instead of the whole mail server, so the other recipients are still mailed; a 4xx reply is still retried. A partial refusal the server reports after accepting the mail is now also counted as a refused recipient, with only the number of refused recipients in the message.
- The History row's "not posted" count and its tooltip now show in your language.
- Tag errors on the admin page (unknown tag, bad address, too many responsibles) now show in your language.
- A post by a route plug-in Skopax does not know reads "Posted by the <name> route", translated.
- Clicking a link to the card that is already open shows that card again.
- Notifications show "Email not sent" with the reason when the mail server refused the email.
- A refused notification mail is no longer sent again after an outbox error or a long send pass.
- A Jira back-link that keeps failing for the same reason adds one activity line, not one per ticket action.
- Text like UTF-8 or SHA-256 is no longer taken for a Jira ticket when no Jira projects are set.
- Two admins filling in new integrations at the same time no longer block each other's field lists.
- A tag responsible not found in Slack is checked again after an hour instead of a day.
- The thread reason in Slack no longer turns parts of a card name into italics.
- A card posted on a later retry no longer says it was posted at once.
- GitHub rate-limit messages say how long is left, and GraphQL limits wait for GitHub's reset time.
- `?start` or `?end` inside an ES|QL text value no longer counts as the check's time range.
- "1 service" and "1 tool" instead of "1 services" and "1 tools".
- Spanish uses "coste" consistently.

## 0.5.6 (2026-11-23)

Skopax can trace its own AI calls to Langfuse, and admins can see Integrations as everyone else does.

**Added:**

- Langfuse tracing: Skopax can send its own AI calls to a Langfuse project as traces. Each investigator run, chat answer, topic check, self-review and plug-in AI call becomes a trace, with every model call (model, tokens, cost, time, error) and every tool call of the investigator inside it. Switch it on in Admin > Features and pick the Langfuse instance in Admin > Investigator > Langfuse tracing; it is off by default and sends nothing until both are set. Trace content is `metadata` by default, or `full` with the prompts and tool output redacted and cut; a sample setting sends a share of traces, and failed ones are always sent. Recent runs on the Investigator page show Open trace. Traces go out in the background to Langfuse's OpenTelemetry endpoint and never slow down or fail a run; switching tracing off stops sending at once. The Langfuse instance that receives the traces is not watched by the Langfuse check, so Skopax opens no cards about itself. See [Langfuse tracing](docs/plugins.md#langfuse-tracing).
- Connect > Integrations has a View as read-only button for admins. It shows the page as operators and viewers see it, loaded from the same data they get, and Back to editing returns to the editable page.

**Fixed:**

- A test of the investigator's Slack send read the result before the background post finished, and failed now and then on slow machines.

## 0.5.5 (2026-11-23)

Card links you can share, a workspace icon, Jira issues that link back to their card, and a Slack channel you can give by name.

**Added:**

- Opening a card puts it in the address bar (`#c=<number>`, or `#a=<key>` for a card without a number), so the link can be shared and opens that card. Back closes it, Forward opens it again, and Back after a second card returns to the first. Live refreshes add no history entries.
- A workspace icon in Admin > Workspaces: Letter (as before), Company icon (the one uploaded for the single sign-on button) or Upload (an SVG, PNG or WebP up to 64 KiB, checked like the sign-on icon). It shows on the workspace tile in the sidebar, its menu and the collapsed rail; links to other workspaces keep their letters.
- Jira back-links: when a Jira ticket is linked to a card (on the page, over MCP or Slack, by Create task, by the investigator or by the Jira link sweep), the Jira issue gets a link back to the card. Admin > Settings > Jira tasks > Back-links (`jira.backlink`, `JIRA_BACKLINK`) chooses `link` (default, a web link on the issue), `comment` (one short comment) or `off`. The token then needs `write:jira-work` (Link issues, or Add comments); with a read-only token, set it to off. A refused back-link adds a line to the card's activity and is tried again the next time the ticket is set; the ticket stays linked in Skopax either way.
- Linking a Jira ticket to a card is its own notification, "Jira ticket linked - OPS-40 - in progress", from every path that links one, the Jira link sweep included. Before, a ticket linked while the card moved to In progress only read "In progress".
- Admin > Settings > Slack > Channel takes a channel name like `#alerts`. It is looked up in Slack (this needs `channels:read`, and `groups:read` for a private channel), saved as the channel id so a later rename does not break it, and the page shows "Posts to #alerts" under the id.

**Changed:**

- "Action taken" is called "Done": the card filter, the list heading, the filter tooltip and the Services status.
- The Slack setting "Post at once from" is called "Post immediately from".
- The new-version dot in the sidebar has a tooltip with the new version and the one the server runs; the Admin row and the user menu show the same text.

**Fixed:**

- A long Slack status tag on a card row, such as "Not posted: the run read suspicious text", ends in an ellipsis instead of being cut at the column edge.
- On Admin > Access, a row note such as "Role set to admin" sits under the row menu instead of wrapping beside it, and a note that says a change saved goes away after 5 seconds.

## 0.5.4 (2026-11-23)

A Docs page that helps, and a calmer top bar.

**Changed:**

- The Docs page (More > Docs) is a guide you can search: Get started, A card's life, Card actions, The investigator, Notifications and messages, Links and keyboard, For admins (with links to the full docs) and a short glossary. Each section folds open, and the search box filters them as you type. Where the page knows your settings it shows them, such as auto-resolve hours for admins and the investigator's mode and daily limit for everyone, and it says plainly when the investigator cannot run and why.
- "Last check" and its green dot left the top bar, together with the "Updated" flash after a refresh. The time of the last check is in the tooltip of each source pill on Overview.

**Fixed:**

- The Docs page said held Slack posts were under Notifications; they are on the Activity page since 0.5.1.

## 0.5.3 (2026-11-22)

Send a real test mail through the Mail server, a wider card drawer, proper dialogs for passwords and names on Admin > Access with a password generator, and an Untagged quick filter.

**Added:**

- Send test mail on the Mail server integration: one real mail to the admin who presses it, through that instance's settings, with the server's own answer (accepted, or the refusal and its reason). Only to the signed-in person's own address, at most 5 an hour, and each try is on the Activity page without the address. A green Test connection alone does not prove delivery; the setup steps now end with Send test mail.
- Expand and Shrink on the card drawer: the drawer widens to 1400 px for a bigger view, and the choice is remembered in this browser. Hidden on narrow screens.
- A Generate button for passwords in Reset password, Set a password and Add person: 20 random characters from the browser's secure random source, without look-alike characters, with Copy.
- Untagged in the Tags group of the board's quick filters, as in the sidebar.

**Changed:**

- Reset password, Set a password and Edit name on Admin > Access open a dialog with a labelled field, the rules and the server's answer, instead of a small form in the row. Change role left the row menu; the role list in the table changes roles.

**Fixed:**

- A mail server refusal that repeats a recipient address no longer writes the full address to the log; it is masked as a***@example.com for every mail Skopax sends.

## 0.5.2 (2026-11-22)

Two fixes: a race that could crash an investigator run, and held Slack posts that stand out again.

**Fixed:**

- Two investigator runs started at the same moment could crash one of them ("threads can only be started once"), and a run thread that had not started yet could be left out of the count of running investigations. Each run thread is now started inside the lock.
- While Slack posts are held, the Activity item in the menu turns to the warning colour, as the Notifications item did before 0.5.1, and it stays visible when its menu group is folded. It returns to normal once the posts are sent or deleted.

## 0.5.1 (2026-11-22)

Clearer Integrations and Notifications pages: integrations get icons instead of letters, Kubernetes agent instances show their health, the email integrations read as two different things, and the Notifications page lists only notifications.

**Upgrade notes:**

- The Email plug-in is now named Email route; its id `email`, its stored instances and its settings keys are unchanged. Its setting labels read Email route repeat days, Email route lowest severity and Email route fixed mails.
- The Not posted to Slack list and the Slack posts of the last 24 hours moved from the Notifications page to the Activity page, and the "N not posted" count moved with them.

**Changed:**

- The Notifications page lists only your notifications, and says so when there are none.
- Built-in and example integrations show a simple picture (Lucide icons, ISC) on their tile instead of two letters. No brand logos are used.
- Email route and Mail server have descriptions that say what each one is: the Mail server is the connection to your SMTP server, set up once; an Email route mails chosen cards to a list, like a Teams route.

**Fixed:**

- Kubernetes agent instances on Connect > Integrations show their own health from the primary's heartbeat: Healthy with its age, a warning, or the error. After a failed heartbeat they show when the agent was last seen instead of a fresh time.
- Two page checks could fail on a millisecond tick (board tiles and stopped labels of event cards).

## 0.5.0 (2026-11-22)

Email: a Mail server integration, Email routes that mail cards to a list, and personal notification mail, off until each person turns it on. The Assigned note in a card's Slack thread mentions the assignee, and the investigator's own websites come from a setting of their own instead of sign-in email domains.

**Upgrade notes:**

- A plug-in of your own whose `core` range ends at `<0.5` is listed as incompatible and does not load on 0.5.0. Widen it to `<0.6`; the plug-in contract only gained optional fields, so nothing else needs to change. The built-in and example plug-ins now declare `<0.6`.
- Sign-in email domains no longer count as your websites. Set Your websites in Admin > Investigator > Web (`core.own-sites`, `SKOPAX_OWN_SITES`), or rely on the sites of your Website integrations, which are used when it is empty. Sign-in is not affected. A value with a scheme, path or port in `SKOPAX_OWN_SITES` stops the start with a message that names it.
- Nothing is mailed until an admin adds a Mail server integration. Personal notification mail stays off for every person until they turn it on.

**Added:**

- Mail server plug-in (Connect > Integrations): sends email through your SMTP server with STARTTLS, TLS, or plain text to a private address only. Test connection signs in and says in plain words what failed, without sending a mail. One instance per install. See [Set up email](docs/setup.md#set-up-email), which also covers Microsoft 365.
- A shared mail sender for core and plug-ins (`skopax.mail`): one layout for card mails in plain text and HTML that reads the same in light and dark mail clients, in the outbound language, with auto-generated headers and header-injection and address checks.
- Email plug-in: each instance is a route that mails the cards it takes to a list of up to 50 addresses, one mail per address, with the same card tags, card keys, lowest severity, repeat days, retries and Slack echo as Teams routes. A refused sign-in at the mail server is tried again later instead of costing one sign-in per address. The card page says "Sent by email" for these posts.
- Personal notification mail: each person can turn on "Email me my notifications" in Preferences > Email and pick the kinds. Mail goes only to the address of their own account, at most 20 an hour and then one summary, is tried again for up to 24 hours while the mail server is down, and is sent once across pods.
- Your websites (`core.own-sites`, `SKOPAX_OWN_SITES`) in Admin > Investigator > Web: the sites of your company the investigator may read and search, as host names. The row says which source is in use.

**Changed:**

- The Assigned note in a card's Slack thread mentions the assignee, by their Slack id or by name when Slack has no match; the person who assigned stays plain text.
- Route plug-ins may name a target that is not a link (`Outbound.target_field`), say when they cannot post yet (`Outbound.ready`), and answer a `reason`, `retry: False` and `progress: True`. A refused post is then given up at once instead of after six tries, and the notice says how many tries were made.

## 0.4.12 (2026-11-22)

The 0.4.11 changes, published as an image. 0.4.11 was tagged but its image was never published: the release scan found two High findings in libc6 from the base image.

**Upgrade notes:**

- Coming from 0.4.10, read the 0.4.11 notes below: they all apply.
- The image still carries libc6 2.41-12+deb13u4 from the distroless base, which has two High findings (CVE-2026-19499, CVE-2026-5435) fixed in Debian 2.41-12+deb13u5. They are listed in .grype.yaml until 2026-12-06; the next release bumps the base once distroless ships the fix.

## 0.4.11 (2026-11-22)

Tagged but not published as an image; these changes ship in 0.4.12.

A cleanup release: the investigator is called Investigator everywhere, a password change signs out your other sessions, Slack echo posts say which card they are, grouped cards name their parent, and many small fixes across Slack, the board, Admin and the plug-ins. CI runs the page checks in parallel.

**Upgrade notes:**

- The investigator is named "Investigator" (translated with the outbound language) on the page, in Slack and in history, whatever model it runs on. Before, a Claude model showed as "Claude investigator".
- Resetting or changing a password ends that person's other password sessions. The session that changed its own password stays signed in; SSO sessions and API tokens are not touched. Sessions from before the upgrade keep working until the next password change.
- `SKOPAX_ENV_LABEL` (setting key `core.env-label`) is now `SKOPAX_WORKSPACE_LABEL` (`core.workspace-label`). The old name still works and logs a deprecation line once; the new name wins when both are set. `/api/me` returns `workspaceLabel` instead of `envLabel`.

**Changed:**

- Notes, activity and history lines of a grouped card name the parent as "#N service / label" instead of its internal key (the key is kept only when the parent has left the page).
- A card post placed in another card's Slack thread says why it is there ("Grouped under #N ...", "Same service as ...", "Same namespace as ..."), and an echo line in a shared thread starts with the card's own linked name.
- SSO letter marks use two letters where providers shared a letter (Google, GitLab, Okta, OneLogin, Auth0, authentik).
- Admin > Web sites warns when a -host names a site that is not on the built-in list.
- CI runs the page checks as eight parallel jobs (two time zones, four shards each) behind the same required pages check.
- Docs: one "Set it up" format in the plug-in guide, the SonarQube gate source, the page-scan cut-off wording, and the order in which core and plug-in page-text rules apply.

**Fixed:**

- Slack reminders @mention the assignee again after a failed Slack lookup: a failure in the daily tag report no longer stops mentions outside that report, a refused lookup is tried again after 10 minutes, and while Slack cannot be asked the last known user id is used.
- Slack name lookups no longer repeat every pass when Slack refuses them (for example a missing users:read.email scope); a refusal is held for 10 minutes and logged once.
- The daily tag report is tried again later the same day when Slack clearly never got the post (connection refused, name lookup failed, rate limited); when Slack may have taken it, the day is skipped as before, so it is never posted twice.
- Route posts retried in the same pass as new pushes are all counted and echoed to Slack; a plug-in digest post marks its cards while it goes out, so a route echo cannot post them a second time.
- A Slack post is never written in the old language right after the language packs load.
- When the Slack redraw lease cannot be read, the card-post check skips that pass and logs it.
- A post-at-once card keeps its "Card posted to Slack at once" activity line when the auto-send worker sends it first. Admin > Tags reads the people list once.
- Board: dragging follows the same busy rule as the tile buttons, and a busy card refuses a drop.
- Information: muted information can be unmuted; Move to Information on a card someone works on says it stays on the board until then; History no longer shows past closed rows of a key that is information now.
- History: failed and cancelled actions are translated, "Assigned to name" has no colon, and "Before that" lines read in sentence case in English.
- Releases names the code host that was not read (GitHub, GitLab or "the code host") instead of always GitLab; deploy notes, code-link errors and the Enricher log do the same.
- The self-review texts translate again in de, es, fr and tr.
- The Name and Change password dialogs keep keyboard focus inside; Esc closes them and focus returns.
- Admin > Access locks Change role and Disable for the last enabled admin with a password, with the reason as tooltip.
- A database error while saving the identity provider's display name no longer refuses an SSO sign-in. A password set on an SSO account is hashed once. SSO link and SSO-only refusals name their field.
- The people search text no longer shows in HTTP access logs. Saving a setting at the value already in use adds no activity line. Access row menus stay open while the page scrolls.
- Confluence with no Spaces shows "Knowledge needs setup", and an MCP server error affects the Knowledge badge only when that server is a knowledge source.
- GitHub: an unknown repository name is remembered for a minute, and github_docs reads a file once.
- ES|QL reads of daily indices named with the local date retry the day before around local midnight.
- Actions recorded under a display name two people share, or made with a token, no longer count as page use.

## 0.4.10 (2026-11-21)

Calmer board tiles and a searchable Group picker, assigned cards that wait for their person, Slack posts that carry the investigator's summary and safe links, a fix for a save that could get stuck, and failure toasts on every failed action.

**Upgrade notes:**

- A card assigned to someone (by hand or by auto-assign) that stopped firing now waits three times its severity window before it is auto-resolved (18 hours with the default of 6, counted in business hours when Business days only is on), counted from the latest of when it cleared, was assigned or was reopened. Unassigned cards keep one window; plug-in windows still skip assigned cards. The assignee gets an Auto-resolved notification that says why.
- A card's Slack main post that went out before the investigation (a route echo, or the server's numbers-only post) is updated in place once the investigator has a result: a bold headline, a short summary, "Recommended: ..." and "Notified: <routes> (<channel>)". The full findings stay in the thread, nothing new is posted, and a post with the investigator's or a person's own text is never changed. Route posts recorded before 0.4.10 count as delivered once they are 10 minutes old.
- A note or recommendation written by an investigator run that read planted (untrusted) text is marked on the card and never used for the main post until a clean run writes it again.
- Route post records now mark a delivery only after it went out.

**Added:**

- Group: the parent picker is a searchable list. Before typing it suggests cards on the same service, then the same namespace or cluster, then cards that opened around the same time; you can search by number, service, label, namespace, tag, ticket or owner.
- A red "Not done: <reason>" toast whenever a save or a card action fails.

**Changed:**

- Board tiles show the short stopped tag ("Stopped firing 21 Nov 19:39") in the stopped colour instead of critical red; the full wording with the assignee is in its tooltip, the card drawer and the card page.
- A card with no service is named by its namespace, subject, cluster instance or alert everywhere (board, card page, palette, Group picker, closed list, history, costs, drafts), never "-".
- Auto-resolve notifications say why, translated with the page language.
- Investigator text in Slack: an address meant as a link is written in full with https; a shortened address is written as a path. Skopax keeps shortened addresses from becoming half links, turns bare addresses of your own sites into https links, and leaves addresses with a port, internal names and text people type as written.
- "Asks" are called requests on the page (Page requests, Slack requests).

**Fixed:**

- Saving a setting (for example Daily limit) could get stuck with a page error when another row had a field without a class.
- Board tags and the tile footer wrap inside the tile instead of overflowing into the next column.
- A grouped card that follows its parent into In progress sends an In progress notification instead of Auto-resolved.

## 0.4.9 (2026-11-21)

A Slack post of a stopped card says its status once, and the daily tag report shows in-progress counts and the open cards nobody is responsible for.

**Upgrade notes:**

- Slack posts of cards that stopped firing are redrawn once after the upgrade, so their facts bar loses the repeated status. Other posts are not touched. Nothing new is posted.
- The daily tag report now also posts on a day when the only open cards are ones nobody is responsible for (untagged, or tagged only with tags that have no responsibles), as a closing line without mentions.

**Changed:**

- Slack: for a card that stopped firing, the head keeps the full status with its ending ("stopped firing - awaiting action - assigned to Alice") and the facts bar shows only the short state ("Stopped firing" or "Stopped after the event") before severity and time.
- Daily tag report: each tag line also says how many of its cards are in progress (taken), for example "3 open cards: 1 critical - 2 in progress"; a tag whose cards are all in progress is listed with that count and without mentioning its responsibles. The cards listed under a tag stay the open ones.

**Added:**

- Daily tag report: a closing line counts the open cards nobody is responsible for, with up to 3 of them (worst first) and a link to the Open view, without mentions. The plain-text version always keeps this line.

## 0.4.8 (2026-11-21)

Slack card posts always match the card, a stopped card says who has it, and clearer investigator tool errors from the self-reviews.

**Upgrade notes:**

- Every tracked Slack post is redrawn once after the upgrade (draw version 3). Nothing new is posted.
- A card that stopped firing ends in one of three ways, in the Slack head, its facts bar and on the page: "stopped firing - unassigned" (Turkish "sinyal durdu - atama bekleniyor"), "stopped firing - awaiting action - assigned to Alice" ("aksiyon bekleniyor - atanan: Alice"), or "stopped firing - Alice is on it" once someone took it ("Alice ilgileniyor"). The "after the event" forms take the same endings. Muted, resolved and information cards keep the short form. "Awaiting review" is gone from posts, thread notes, reminders and Teams route posts.
- Names are display names (the people list, then Slack), never e-mail addresses. Cards store the owner's display name when someone takes the card, creates a task or a Jira ticket sets the owner.

**Fixed:**

- A Slack post no longer keeps a head that no longer fits the card, such as "Skopax resolved #146" on a card that was reopened and is in progress. Every rewrite checks the head; a fresh head that does not fit falls back to the stored one when that still fits (so "alice resolved" stays), else to the head for the card's state.
- A take written by the system names the owner instead of the product.
- A failed Slack name lookup while drawing posts no longer stops later lookups.
- Business route posts no longer say or imply that someone is looking into or fixing the problem: the investigator's text says what is happening for users and, when confirmed, whether the cause is ours, an outside provider's or not known yet. When the confirmed cause is at an outside provider and nothing of ours needs a change, the owning business team gets an action to contact the provider, with what to ask about.

**Changed (investigator tools):**

- An instance name of another tool offered in the run (such as a Kubernetes cluster given to promql) is refused with the names the tool takes and, when one name is close, "did you mean". The instance field says which names each tool takes.
- esql: an unknown column lists up to 5 close columns. When today's daily index does not exist yet but its pattern does, the query is read once for the day before, and the answer says so; a mistyped index keeps the closest-pattern hint.
- group: a refused parent lists the parents this run can use, and an unknown child is named.
- card: a closed card answers by key or #number with its outcome, when it was cleared, and the open card it was merged into.
- slack_update is offered only when a run card, its open parent, or a same-service twin (open, or posted in the last 6 h) has a main-channel post.
- crashes: an app that is not set up is refused with the apps this install reads.
- qan: a missing-column error names the column and up to 5 close existing columns, so the query can be rewritten.

## 0.4.7 (2026-11-21)

The page uses the same words as Slack for cards that stopped firing, Slack posts follow look and language changes by themselves, refused Slack users are told how to get access, and fixes from the 0.4.6 reviews.

**Upgrade notes:**

- Each tracked Slack post is redrawn once after the upgrade from 0.4.6, because posts now remember the draw version and language they were drawn with. Later look or language changes redraw them the same way. Nothing new is posted. The upkeep waits for the language packs, at most 2 minutes after start, and does not run while a manual redraw holds its lease.
- The page calls a card that stopped firing what Slack calls it: "Stopped firing - awaiting review" (Turkish "Sinyal durdu - inceleme bekleniyor") while it waits for someone, and "Stopped firing" with the time when it is muted, taken, resolved or an information item.
- Web sites for the investigator (`investigate.web-domains`) are now checked with the same host rule the investigator uses: wildcards (`*.example.com`) and one-word names (`localhost`) are refused when saved. `any`, `off`, `none`, `false` and `no` must stand alone.

**Added:**

- A Slack user whose card action is refused is told the way in: sign in once (then ask an admin when new sign-ins get the viewer role), ask an admin to add them when only added people may sign in, ask an admin for operator access, or ask an admin for access when roles come from a role map or the sign-in provider. A disabled account or an e-mail domain that is not allowed gets the plain refusal.
- A plug-in ReadError can ask for up to 800 characters of room for its message (default 300); docs/extending.md documents both.
- Web sites in Admin use the chip editor, including `-host` chips.

**Changed:**

- Auto-sent Slack posts and the page's draft line name the investigator as elsewhere ("Claude investigator - auto-sent" when a Claude model runs it).
- The hours and days of auto-close windows and "Takes" are translated in every pack.
- Search: ticket suggestions always keep the "Open in Jira" row for the best match, clicking inside the top search field places the caret, and the dropdown follows a window resize.
- MCP card actions are stored once with their source.

**Fixed:**

- Old history rows of the workspaces setting show "Other workspaces"; an interrupted rename records its history line, written once, before the old setting is dropped.
- The tag colours warning is logged at most once a minute while the database is down.
- Two Slack tests that failed now and then are stable.

## 0.4.6 (2026-11-21)

A clearer mark for cards that stopped firing, old Slack posts redrawn, the headless browser as its own plug-in, a search box in the top bar with ticket completion, a notification bell, Admin > Workspaces and list editors for comma settings.

**Upgrade notes:**

- Slack and Teams: a card that stopped firing but is still open now shows :large_yellow_circle: "stopped firing - awaiting review" (Turkish "Sinyal durdu - inceleme bekleniyor") instead of :eyes: "stopped firing - still open". The check mark still appears only when the card is closed.
- On the first start of 0.4.6, Skopax redraws its existing Slack card posts once in the background with today's head, marks and words (open cards first, at most 500, throttled to Slack's rate). It only edits posts it made; it never posts new messages or touches thread replies. Admins can run it again from Admin > Integrations > Slack > "Redraw Slack posts". One run at a time holds a lease in the database, also across several server copies.
- The headless browser is now a plug-in of its own, "Headless browser" (Connect > Integrations), with its health on its card; it owns the browser-down and access cards (same card keys). A Website instance picks a browser instance; when exactly one exists it is picked by default. The older `browser-url` field on a Website instance keeps working and wins when set, and Admin offers a one-click move of it into a Headless browser instance.
- Web sites for the investigator (`investigate.web-domains`) now add to the built-in list instead of replacing it; the built-in sites are shown, your own e-mail domains are included, and `-host` removes one. The list is capped at 100 hosts.
- About your company (`core.org-about`) is now read by every investigator prompt (chat, Slack questions, card investigations, self-review), framed as background written by the admins; its limit is 2000 characters.
- The other deployments listed in the sidebar switcher are now called workspaces: the setting is `core.workspace-links` / `SKOPAX_WORKSPACE_LINKS` and has its own Admin section.
- An out-of-range chat tool-call cap or Slack question tool-call cap in the environment or configuration now clamps to the nearest bound (3 to 30) with a warning, instead of falling back to the default.
- Renamed in the page: the user page "Settings" is now "Preferences", Admin "General" is now "Settings", and "Phone push" is now "Slack DMs for critical cards". Addresses (#t=...) are unchanged.

**Added:**

- A search box in the top bar (Cmd/Ctrl K) that opens the palette as a dropdown under it; on phones a search icon opens it. Typing part of a ticket key or its digits suggests the full key; Tab completes it, Enter opens the card, and "Open KEY in Jira" opens the ticket.
- A notification bell in the top bar with the unread count; it opens Notifications.
- Admin > Workspaces: this workspace's name and the other workspaces as rows (name, address, Open, Remove, move up and down, "+ Add workspace"), with checks per row and one Save.
- List settings (MCP allowed clients, self-review recipients, Jira projects, Slack DM people, Slack question channels, certificates not watched, SSO scope) are edited as chips: Enter, comma or paste splits, each entry is checked, Backspace removes the last. The server checks each entry with the same rules. The saved text is unchanged.
- Board: when a filter is on, "All" and "Clear filters" sit next to "Showing ..."; Escape on the Board clears every filter.
- Chat: separate effort and tool-call settings (`chat.effort`, `chat.max-tool-calls`); unset follows the Slack values.
- Nodes sits under Connect after Integrations; admins can edit a node or add one from the Nodes page.
- The Slack reminder mentions the assigned person.
- The Compose example and docs include the browser service; docs/plugins.md has a Headless browser section and a Deploys section.

**Changed:**

- Reopening a card drops the note the system wrote when it closed it, and tells the Slack thread "X reopened #N" when the card was really closed.
- Board columns fill the board height, so a card can be dropped anywhere in a column.
- Inside Skopax the chat hides its own theme toggle and avatar menu; the chat in its own tab keeps them.
- The triage pill on a card no longer cuts its label off.

**Fixed:**

- The folded Activity group no longer shows a count for Slack drafts that is hidden when it is opened; it shows the unread notifications.
- A Slack reminder never shows an assignee's e-mail address.

## 0.4.5 (2026-11-21)

A card that stopped firing never looks closed, the investigator is named as such, clearer investigator tools, and the single sign-on page shows whether MCP is connected and who uses it.

**Upgrade notes:**

- Slack and Teams: a card that stopped firing but is still open now shows :eyes: "stopped firing - still open" instead of :white_check_mark: / "cleared" / "back to normal". The check mark appears only when the card is closed: resolved by a person, closed by the auto-resolve timer (the post says so, e.g. "closed automatically: stopped firing for 6 business hours"), or marked known noise (known noise now shows the check mark instead of the severity circle).
- The investigator is shown as "Claude investigator" when a Claude model runs it, else "Investigator", everywhere people see who did something (Slack, card history, notes, costs, MCP), instead of "Claude (pod)". Stored values are unchanged.
- MCP use is recorded separately from page sign-ins: an MCP sign-in sets "last sign-in" only for a person who has none. The first start builds a new index on actions (requested by, time).
- People who used MCP before this release are labelled once from what the server already has: page actions or page chat questions give "Page and MCP", only MCP-made actions give "MCP only", and no evidence gives "Uses MCP" until their next page sign-in.
- A plug-in tool called with an instance name that is not configured (for example a cluster this install does not watch) is refused with the valid names and a warning not to use another one in its place.

**Added:**

- Admin > Access & sign-in > Single sign-on: an MCP status line (connected with people in the last 7 days and the last sign-in, set up with no one connected yet, or not set up with the missing piece) and the MCP setup values, marked when they are built-in defaults.
- The People list marks "MCP only", "Page and MCP" or "Uses MCP", with the last MCP use.

**Changed:**

- Investigator tools answer more helpfully: group names the patterns given, the ones held and the slots left; esql suggests the closest existing index patterns for an unknown index and retries once on the last day when Elasticsearch cannot serve the whole range (and says so); gitlab_file and gitlab_blame list the nearest existing folder for a wrong path; kube previous_logs falls back to the current log, marked as such, for a container that never restarted; slack_update on a card with no Slack post says what to do instead.

**Fixed:**

- The "back to normal" thread notes and reminders no longer suggest a card is fixed while it is still open.

## 0.4.4 (2026-11-20)

Slack posts that go out directly, a History tab on every card, soft tag colours, a toast when a change hides a card from your filter, and an MCP server that says which version it runs.

**Upgrade notes:**

- Slack posts go out directly. When Slack auto-send is on (Admin > Features), the investigator posts its card and deploy-report messages to Slack at once. There are no drafts, no countdown, no Hold and no Slack recommended tag, filter or chip any more. With auto-send off, nothing posts on its own: the investigator's post is dropped with a note on the card, and the server's own posts and deploy-report texts are not queued; Send to Slack still posts by hand.
- A run that read planted text does not post; the card shows the text with Send to Slack. Such kept text never holds back the server's own posts for that card or its service.
- A post that still fails after 3 tries 10 minutes apart says so on the card, and the Slack tab lists it.
- On the first start after the upgrade, waiting drafts younger than one hour on cards that still qualify are sent once (or noted as skipped when auto-send is off); other waiting, held or person-edited drafts are cleared. Later restarts keep queued posts.
- The draft-edit and hold API endpoints answer 410 for people; a token's post text is checked like the investigator's and refused with 400. Old #t=anoms/slack links open the default list.
- The daily tag report posts only in the two hours after Daily report at, on business days; a server started later skips that day instead of posting late.
- The first start builds two new database indexes (activity by card key and time, actions by target and time); on a large install this can take a moment.

**Added:**

- A History tab on the card (drawer, expanded card and the card page): who changed what and when, newest first, with old -> new values, assignments, tags, severity changes, Slack and Teams posts, investigation runs and tickets.
- A toast when a change you make hides a card from the current filter, with View card and Clear filter.
- Soft tag colours on cards, board tiles, filters and Admin, with an optional colour per tag in Admin > General.
- The MCP server says what it is: its instructions open with "<Name>, powered by Skopax <version>, extended by <package>" (only the name when the attribution is hidden), and a new read-only about tool lists the version, edition, extending packages and every plug-in with its state (admins also see why one is not on).
- Admin > Changes lists people and access changes by name.

**Changed:**

- The business note has its own row under Tags: "Write note for <team>" or "Edit note"; without a business tag a short hint shows instead.
- Code rows show the file name on top (shortened, full name on hover) and the explanation under it.
- A re-fired card reads "Reopened HH:MM - fired again", then "Before that: ...", without repeating the same event.
- Responsibles without a Skopax account now get their line in the tag report; only disabled users are left out. Changes show responsibles by name, also for older rows.
- The Docker Hub page now shows the overview of the current release; it is updated with every release.
- About your company (Admin > Investigator) is a four-line text box instead of a single line.
- Uploading a company icon for single sign-on switches the button icon to Company.

**Fixed:**

- Long Slack texts, links and investigation text wrap inside the card instead of sliding under the side column.

## 0.4.3 (2026-11-20)

A running investigation you can see at a glance, investigator status in the top bar, responsible autocomplete with auto-assign by tag, and a calmer, consistent settings design.

**Upgrade notes:**

- Auto-assign is on by default for every tag that has responsibles: a new critical or warning card that gets such a tag, with nobody on it, is assigned to one of the tag's responsibles in turn (people with a Skopax account only). Switch it off per tag in Admin > General. Cards open before the upgrade, cards a person has assigned, taken or unassigned, muted cards and grouped cards are never auto-assigned.
- The responsible picker can suggest Slack workspace members; listing them needs the Slack scope `users:read` (already implied by `users:read.email`). Without it the picker offers Skopax people only.
- On a phone the top bar shows "STOPPED" and an icon-only investigator spend button when the investigator is stopped.

**Added:**

- A run banner under the card header while an investigation is queued or running: elapsed time, tool calls, cost so far and the last tool, then the result ("done" or "failed" with the reason). The Investigating tag and board tiles carry a live dot, and the card's cost line includes the running cost.
- An investigator pill in the top bar on every page: the card or cards being investigated, the queue, and when the investigator is paused, over its daily AI cap, or missing a key or model.
- Responsible autocomplete: type any part of a name or e-mail to pick from Skopax users, people responsible on other tags, and Slack members.
- Auto-assign new cards by tag, in turn among the tag's responsibles, with the usual assignment notification and an "Auto-assigned to ... (tag ...)" line in History.
- One settings design across Admin, Preferences and Integrations: titled section cards, label and help beside each control with Show more for long help, quiet source tags, segmented choices, a single Save per key, a wider add-integration list with whole badges and two-line descriptions, a switch for an instance's On, and 44 px targets on phones.

**Fixed:**

- The card page no longer waits for the investigator status before it shows.
- A Slack rate limit is retried later instead of dropping card post updates.

## 0.4.2 (2026-11-20)

Info findings become information instead of cards, SSO-only people, a clearer Single sign-on admin page, any e-mail address as a tag responsible, and jsdom 31 for the page tests.

**Upgrade notes:**

- Info findings are no longer cards. They leave the board, Slack, Teams, reminders, the daily tag report, the investigator and the MCP card tools, and show on a new read-only Information page (Observe > Information). An info finding someone owns, is assigned, has a linked ticket or is working on stays a card until it is closed. Card numbers are given to cards only.
- Info business sentences (for example website typos, VWO results, Google Ads redirects) no longer go to Teams business routes.
- `core.info-auto-close-days` (`SKOPAX_INFO_AUTO_CLOSE_DAYS`) is deprecated and ignored; information items end when their signal stops and leave the Information page a day later.
- `info` is no longer a choice for `slack.post-sev` or a Teams route's minimum severity; a stored `info` is read as `warn` and logged once.
- Tag responsibles may be any e-mail address, not only people with a Skopax account. A removed Skopax user is no longer marked on a tag; a disabled one still is.
- The Single sign-on status reads Needs attention (was Needs setup), and it also shows when single sign-on is on but the provider cannot be reached.

**Added:**

- Information page with what is still firing first; Change severity can move a card to Information, and a hand-moved item can go back to the board.
- Make SSO only for people with a password while single sign-on is on: the password, its sessions and the API tokens made with it stop working, the next SSO sign-in needs a verified email, and an enabled admin with a password always remains. Any SSO-only person can be given a password again.
- Tag responsibles by e-mail address with suggestions; each new address is checked in Slack and marked when Slack does not know it.
- Single sign-on admin page: a status header, numbered setup cards with a copyable redirect URI and a live sign-in button preview, one save bar for unsaved changes, and a phone layout.

**Fixed:**

- The last enabled admin with a password can no longer be disabled or demoted.
- Page tests run on jsdom 31.

## 0.4.1 (2026-11-20)

Tag responsibles with a daily Slack report, business-day timers, a phone layout, Knowledge badges in Integrations, and an AI action group on cards.

**Upgrade notes:**

- New Admin switch Cards > Business days only (`core.business-days`, `SKOPAX_BUSINESS_DAYS`) is on by default: weekend time (Saturday and Sunday in `core.timezone`) no longer counts toward auto-resolve windows or info close days, so a card that stopped firing on Friday evening closes on Monday. Auto-resolve notes say "business hours" or "business days". Card posts to Slack and Teams still go out on any day. Set it to `false` for the old wall-clock timing.
- The daily tag report and the weekend rule both follow `core.timezone` (default UTC). Set it to your local zone so the report arrives at the time you expect.
- Tag report mentions need the Slack scope `users:read.email` (already in the example app manifest); without it names are shown in plain text and Admin says so.
- Connect > Integrations has no Company knowledge group any more: each plug-in is one tile in its own group, and knowledge sources carry a Knowledge badge.
- `GET /api/admin/tags` is admin-only.

**Added:**

- Tag responsibles: admins pick people per tag in Admin > General.
- A daily Slack tag report (`tags.report-at`, default 10:00, Monday to Friday, empty turns it off): one line per tag with open cards, mentioning its responsibles, with the critical and warning split, a link to the board filtered to that tag, up to three linked cards and "+N more". Posted once per day across server copies.
- Knowledge badges (Knowledge, Knowledge off, Knowledge needs setup) on knowledge plug-ins and MCP connections, with the Knowledge chip listing exactly them.
- A "+ Add custom MCP" button next to "+ Add integration".
- Chat and Investigate as an AI group on the card page and in the drawer, styled like Status.
- Phone layout: one board column at a time with column tabs, a compact board header, a full-screen card drawer, larger tap targets, no zoom on inputs, safe-area insets; short landscape phones get it too.
- The Tools page shows Held and Refused input as their own columns.

**Fixed:**

- Saving a severity at its current value no longer writes an empty History row or pins the other severity.
- A board card cannot be dragged while one of its actions is still running.
- Tests that depended on today's date (screenshot retention, spend backfill) no longer fail as time passes.

## 0.4.0 (2026-11-20)

OpenAI as an AI provider, Admin settings grouped into cards, Integrations under Connect and read-only for non-admins, per-severity auto-resolve, clearer card actions on the card page, the drawer and board tiles, and a board that opens on Open.

**Upgrade notes:**

- Prompt cache writes are now counted in AI spend (Costs page and the daily cap). The bill does not change, but the shown spend for the same work is a little higher, so the daily cap is reached a little sooner.
- `SKOPAX_AUTO_RESOLVE_HOURS` (`core.auto-resolve-hours`) is deprecated and hidden in Admin. It still seeds the new `core.auto-resolve-hours-crit` and `core.auto-resolve-hours-warn` while they are not set, and an old value of 0 keeps info auto-close off too.
- Integrations moved from Admin to Connect > Integrations in the sidebar. Admins edit there as before; everyone else sees a read-only view with secrets masked.
- The board now opens on the Open filter instead of All, and the way back reads "Back to Open".
- Plug-ins built for 0.3 keep working; the example plug-ins now declare `core` as `<0.5`.

**Added:**

- OpenAI as an AI provider, one provider per install (`SKOPAX_AI_PROVIDER`, `OPENAI_API_KEY`, Admin > Investigator > Provider). It uses the Responses API with no data stored at OpenAI. OpenAI has no fallback model and no web page reads.
- Model and effort are picked side by side in Admin.
- Admin General and Investigator settings are grouped into titled cards with units and source tags.
- Auto-resolve hours per severity (Critical, Warning) and close-after days for info cards still firing (`SKOPAX_INFO_AUTO_CLOSE_DAYS`, default 3), all editable in Admin.
- A read-only Integrations view for non-admins, and a `knowledge_also` plug-in option that shows when a plug-in such as Jira also feeds company knowledge.
- Card actions in labelled groups (Status, Owner, Links) with icons on the card page and in the drawer, and a quiet action row on board tiles.
- The Tools page lists guard holds and refused tool input apart from real errors.

**Fixed:**

- The planted-text guard no longer fires on Skopax's own words, such as the default "known noise" reason, while text a person or a source wrote is still checked.
- The ES|QL tool points the investigator at the configured index pattern when a dated index does not exist yet (daily index names follow UTC).
- The Preferences language list offers every loaded language pack by its own name, not only Auto and English.

## 0.3.0 (2026-11-19)

Custom checks that read Elasticsearch with ES|QL and a CSP reports preset, built-in language packs, Slack posts from a severity you choose, a batch jobs example plug-in, and sharper investigator prompts.

**Upgrade notes:**

- Warning cards now post to the main Slack channel at once by default, like critical cards. Set Post at once from (Admin > General > Slack) to Critical for the old behaviour. A stored or environment `slack.crit-now` / `SLACK_CRIT_NOW` that is not `true` still turns posting at once off until Post at once from is set.
- With Language on Auto (the default), people whose browser prefers Turkish, German, Spanish or French now see the page and the chat in it; English stays one click away in Settings > Appearance.
- A Slack reply to one person (an off-topic answer, a small-talk or ask limit notice) now follows that person's language when a built-in pack covers it. Channel posts, tickets and the card language stay English until an admin picks another.
- Deprecated: the CSP reports plug-in. Use the CSP reports preset under custom checks instead; the plug-in leaves in 0.4.
- Plug-ins built for 0.2 keep loading only if their `core` range allows 0.3; the built-in plug-ins and the examples now declare `>=0.1,<0.4`.

New:

- Custom checks can read Elasticsearch with ES|QL (source `elasticsearch`): a query that returns a numeric `value` column and optional `by` columns, run for a window of 5 to 1440 minutes passed as `?start` and `?end`, with the same comparisons, 1 day and 1 week baselines, Preview, presets and editor as PromQL checks, and a Kibana link when the instance has an https UI address.
- A CSP reports preset: a newly blocked host (first seen within a day, at least 10 reports in the window) and a report jump (at least 100 reports and 5 times the larger of a day and a week ago). It reads compact, spaced and escaped report JSON and leaves out browser extensions.
- Built-in language packs for `tr`, `de`, `es` and `fr` (`de`, `es` and `fr` are a preview), always on; a plug-in's pack for the same language wins text by text. `tools/locale_source.py` prints the English source texts for translators. A text a pack does not translate yet is shown or sent in English.
- A batch jobs example plug-in, `examples/batch-jobs-plugin`: failing, missed and slow scheduled jobs read from one Prometheus timer per job, against the same hour 1 and 7 days earlier, with a page and investigator knowledge.

Changed:

- Slack's Critical cards at once switch is now Post at once from (`slack.post-sev`, `SLACK_POST_SEV`): Critical, Warning (the default), Info or Off. Each post ends with a line that is true for its severity and promises an investigation only while the investigator runs live. Admin marks a value that still comes from the old switch, and saving or Reset clears it.
- The investigator prompt has a Common traps section (a slow outside dependency, a p95 moved by the request mix, provider HTML error pages behind JSON parse errors, 429s that look like 500s), also used for Slack questions. How to work covers short baselines, jumps from outside sends and the team's own probes, and a card that clears is no longer called fixed without a cause. The deploy assessment reads new ERROR lines and user-side numbers in a stated order and skips stale cached copies. Plug-in knowledge gained working notes for ES|QL, Prometheus, Kubernetes, Kafka, PMM and Website.
- Two English labels changed so language packs can translate them apart: the open button of a Slack queue row is now View, and the catalog entry button is now Change... (the Open status and the Change column keep their names).

## 0.2.2 (2026-11-19)

Plug-in fields you pick from a list, starting with Cloudflare, names that follow single sign-on and can be edited, Access & sign-in as tabs, and compact custom checks.

**Upgrade notes:**

- At their next SSO sign-in, people whose name is still the setup default ("Admin") or their email address get the name from the identity provider. A name someone chose is kept.
- Accounts that already sign in with SSO keep following the identity provider's name until someone edits it.

New:

- Plug-in fields can offer their values as a list: the field shows chips and a searchable list, free text still works and is marked "not in the list". Cloudflare lists the components of its public status page and the zones the token can see. Plug-ins declare it with `Field.suggest` and `Field.separator`; see docs/extending.md.
- Admins rename people in Admin > Access & sign-in, and everyone can rename themselves from the user menu.

Changed:

- Names come from the identity provider at sign-in (name, else given and family name) unless someone chose one. Control and bidirectional characters are removed from names.
- Admin > Access & sign-in shows People, Single sign-on, API tokens and MCP sign-in as tabs, one at a time, kept in the address.
- Custom checks: a preset set folds into one header line with a summary such as "2 failing, 1 not run yet" and opens by itself when a check fails or has an open card. Rows are shorter and drop the repeated preset prefix.
- Admin > Integrations: a plug-in without checks no longer says "No checks", and a tile with several instances reads "N instances".
- The "How to set it up" box has a chevron that shows it opens.
- The attribution line is centred on the sign-in and setup pages.

## 0.2.1 (2026-11-19)

Setup guides for every plug-in, a SharePoint and OneDrive knowledge plug-in (preview), a Company knowledge group in Integrations, a daily check for new versions, and the "powered by" line on Slack and Teams posts.

**Upgrade notes:**

- Without the Enterprise hide switch, Slack and Teams posts start ending with the "powered by" line.
- The server makes one request a day to `api.github.com` unless `SKOPAX_UPDATE_CHECK=false`.
- Removed: the switch "Powered by on Slack and Teams posts" (`core.chat-attribution`, `SKOPAX_CHAT_ATTRIBUTION`). A stored value is ignored.

New:

- Every plug-in has a "How to set it up" box in its side panel in Admin > Integrations: the steps to create the key, token, service account or app it needs, with the least permissions it checks, and a link to the vendor's guide. docs/plugins.md carries the same steps. Plug-ins declare it with `Plugin.setup`; custom plug-ins can too.
- SharePoint and OneDrive (preview): the investigator searches one SharePoint or OneDrive folder by document name and path and reads Markdown, text and Word files there, masked and cited with links. It signs in as a Microsoft Entra app that needs only `Sites.Selected` and a read grant on one site; every read is checked to lie inside the folder. It replaces the "Coming soon" catalog entry. Not yet tried on a live tenant.
- A Company knowledge group in Admin > Integrations, shown first, with a Knowledge chip, and as the first group of + Add integration: SharePoint and OneDrive, Confluence, GitHub with its Docs field, and outside MCP servers that are knowledge sources. Plug-ins declare it with `Plugin.company_knowledge`.
- A daily check for new versions: once a day one server per install reads the 20 latest releases from GitHub, sending only a User-Agent and an Accept header. Admins see a notice with a Release notes link and a dot on the version line when a newer release exists; it is a warning when a newer release's notes have a line starting with `Security:`. On by default; off in Admin > Features (Check for new versions) or with `SKOPAX_UPDATE_CHECK=false`, which makes no request at all.

Changed:

- Every message Skopax starts in Slack and Teams ends with the "powered by" line whenever the page shows it; a reply to a person never carries it. Only the Enterprise switch Hide "powered by Skopax" removes it, everywhere at once.
- Admin > Integrations shows custom plug-ins and built-in plug-ins in their own headed groups. Chat and Connect MCP no longer carry a New badge.
- The Google Ads developer token is optional, since Google no longer requires it; a token that is set is still checked and sent.
- The attribution line on the card page is centred.
- Dependabot proposes Docker base image updates at once, so a fixed base reaches the image without a 14-day wait.

## 0.2.0 (2026-11-19)

Custom PromQL checks with presets, native GitHub and SonarQube plug-ins, Spring Cloud Config as a settings source, a Teams to Slack echo, a redesigned Access page, and a vulnerability scan of every release image.

**Upgrade notes:**

- Auto-resolve now closes a cleared card nobody acted on after 6 hours instead of 3 days. To keep the old window, set `core.auto-resolve-hours` to `72`; an old `core.auto-resolve-days` value is still read while the hours are not set.
- `routes` is now a reserved core prefix, so a third-party plug-in with the id `routes` no longer loads.
- `custom-checks` is a new core pass: a third-party check with the id `custom`, `custom-checks` or `custom-checks-<anything>` is refused, and so is an instance named `custom-checks` or `custom-checks-<anything>`.
- New built-in plug-in ids `github`, `sonarqube` and `spring-config`, and the new reserved names `sonarqube` and `ghdeploy` (each alone or followed by a hyphen), can clash with a third-party plug-in or an instance of that name.
- Slack lines and DMs that named "Claude" as the actor, such as an assignment made with the investigator's API token, now say "Investigator".
- `RunState` values must be JSON data (dicts with text keys, lists, texts, numbers, true, false, null); anything else is refused with a `ValueError`.
- Plug-in `core` ranges: a plug-in that declares `>=0.1,<0.2` is refused as incompatible on 0.2.0. The built-in plug-ins now declare `>=0.1,<0.3` (GitHub, SonarQube and Spring Cloud Config, new in 0.2, declare `>=0.2,<0.3`). Widen your own plug-in's range once it runs on 0.2, or set `>=0.2,<0.3` when it uses something new in 0.2. The example plug-ins and their Dockerfiles are pinned to 0.2.0.

New:

- Custom PromQL checks: write a check in Admin > Integrations against a Prometheus instance or a Grafana datasource, with a threshold, baselines (a day or a week earlier, as a ratio or a difference), `by` labels, "fire after N passes" and a Preview. Cards, Slack posts and History lines take their texts from the message catalog. At most 50 checks; a source that times out is marked down for the rest of the pass, so it does not hold up the others. A new kit helper, `kit.grafana`, finds a datasource by name and queries through the Grafana proxy. See [Custom checks](docs/custom-checks.md).
- Check presets: "Add from preset" on the custom checks section picks a preset, takes the instance, a cluster name and label matchers, previews each check and adds them all at once. It ships with Couchbase (15 checks through a Prometheus that scrapes the Couchbase exporter) and Managed Redis (9 checks for redis_exporter metrics), each with a check that opens a card when the query finds no series at all. Preset checks are normal checks: editable, grouped on the page and counted toward the 50-check cap.
- GitHub plug-in: GitHub and GitHub Enterprise Server with a fine-grained read-only token. Deployment failure cards, releases on the Releases page, investigator tools (file, search, blame, compare, PRs, checks, docs) and links to commits, PRs and deployments. GitLab and GitHub can both be on: GitLab is asked first, and an outage on one host holds back only its own deploys.
- SonarQube plug-in: a daily quality-gate check that opens a card when a project's gate turns red. Projects already red on the first run are recorded quietly. Test connection checks the token and the Browse permission.
- Spring Cloud Config as a settings source: set `SPRING_CONFIG_URL` (with the app, profile, label, basic auth and a key map) and Skopax reads its settings and instances from a Config Server, refetches them every 15 minutes and resolves placeholders.
- Teams to Slack echo: when a card goes to a Microsoft Teams channel or any other outbound route, Slack gets the card too, and one line in its thread says where it was sent, such as "Sent to seo on Microsoft Teams (tag: seo)". Off by default: `routes.slack-echo` (Admin > General > Slack, or `ROUTES_SLACK_ECHO`), and each route can use the default, on or off. It never bypasses Slack's own rules: a held or pending draft, a muted card or auto-send switched off waits for Slack's normal post, then adds the line.
- Plug-in options: Elasticsearch (log-flow index, message mask, per-service APM p95 overrides, Discover columns), PMM (split users, QAN app pattern, host header, link base), Airbyte (connection match, severities, workspaces), Website (tracking params, kept headers, paths to skip, user agent), Cloudflare (which checks run per zone), Capacity (disks from PMM) and Redis (peer names). Link hosts accept an exact form, `=example.com`.
- Plug-in seams: a digest post without a card (`Sweep.digest`); a plug-in's own clear note and outcome (`Sweep.cleared`), sent through core's clear note so it follows the clear-note switch and settle delay; per-run state (`ctx.run_state`, JSON values of at most 64 KiB each); save-time field checks (`Field.check`), with secrets echoed back masked; a knowledge index with a `plugin_knowledge` tool, and `Knowledge(inline=True)` for short notes every run needs (at most 2000 characters each and 6000 in total, the card owner's notes up to 16000); a frozen card view for `card_text` hooks, which makes the card-text pass faster; and own auto-resolve windows for card kinds (`Plugin.auto_resolve`).
- API token expiry: a token can be made with an expiry, a warning chip shows 7 days before it expires, and an expired token is refused.

Changed:

- Auto-resolve: cleared cards auto-resolve after 6 hours by default (`core.auto-resolve-hours`, Admin > Cards). VWO A/B test verdicts and Google Ads disapproved ads auto-resolve 1 day after they first appeared, set per plug-in. `core.auto-resolve-days` is deprecated.
- Event causes: the investigator can record that a card was caused by an event (a push, a deploy, a job) or that it recurs. A card caused by an event that goes quiet says "Stopped after the event" instead of "Back to normal" in the clear note, the Slack post status, the reminder, the board and the card page, and the card shows its cause. An event card with no ticket waits 6 hours more before auto-resolve (12 hours with the default window).
- Slack auto-send: the guard that holds drafts with copied log text skips the notes Skopax wrote itself, such as "Marked as known noise", so those drafts are no longer held for no reason; mutes and history rows from 0.1.0 written by Skopax are marked in the background after start. Every hold is logged at INFO, and so is "auto-send is off", once per off period.
- Page: an Untagged filter; sidebar groups (Observe, Activity, Connect, More) fold, and the fold is remembered; Settings and Admin moved into the account menu, with the Admin count shown there; a clearer Resolve form (Fixed, No action needed, Duplicate, with a hint for each); an open card no longer flickers on the 15-second refresh and keeps its scroll, focus, open forms and typed text; every Slack draft says in plain words why it was not sent yet, under the draft, in the tag tooltip and in the Slack queue.
- Access page: sections for People, Single sign-on, API tokens and MCP sign-in, with a sticky section strip that shows counts and a warning dot; a people table with role chips, sign-in method badges, search, a role filter and a keyboard row menu, with the last admin's controls locked and the reason shown; allowed email domains as chips; one Save per card; loading and error states per section.
- SSO sign-in button: "Log in" and the SSO button are full width, with "or" between them. The button text is set in Admin (`sso.button-text`, at most 40 characters), and the icon (`sso.button-icon`) is `auto` (from the issuer: Microsoft gets its official mark with the wording Microsoft requires, other providers a letter tile, unknown ones a key), `company` (an uploaded PNG, WebP or plain SVG of up to 64 KiB; SVGs are checked against an allowlist and served sandboxed) or `none`.
- Chainlit 2.12.0: drops `audioop-lts` and clears the scanner findings GHSA-w3fx-mc44-mf6j and GHSA-hvfh-5mj3-5f3j. 0.1.0 could not be reached through them: Chainlit's MCP feature is off and the chat page is behind Skopax sign-in.
- Anthropic SDK 2.5.0.
- README: the Quickstart leads with the published image, with a no-clone Compose file; a plug-ins section lists the built-ins; pictures are smaller and follow the reader's theme.

Fixed:

- The Slack fallback text of a card is escaped, so a service or label text cannot ping a channel.
- The logo goes to the board.
- Page scan: carousels (Swiper, Slick, Splide, Bootstrap, Flickity, Owl, scroll-snap) no longer report cut text, and an identity transform no longer hides a real cut.
- `/favicon.ico` is served (16, 32 and 48 px), for tools that do not read the SVG icon.
- Regex options run with a time limit, and a mask that backtracks badly is refused.

Security:

- Image vulnerability scan: every release image is scanned with Grype before it is promoted. A fixable Critical or High finding stops the release, and the results go to code scanning. A weekly scan of `latest` keeps one issue open, "Image scan: fixable findings in latest", while fixable High or Critical findings exist. Accepted findings go in `.grype.yaml` with a reason and a review-by date, and the weekly run fails once a review-by date has passed. The scan covers the amd64 image.
- Link-host checks read ideographic full stops as '.' before matching.
- A field check never shows a secret, even partly or across lines.
- Website kept headers refuse cookie, auth and secret-like header names.

## 0.1.0 (2026-11-18)

The first stable release. Skopax watches your services and tools, turns problems into cards your team can act on, and helps investigate them with AI. It runs self-hosted in one Docker image.

- Cards from checks on Prometheus, Elasticsearch, Kubernetes, databases, sites and more, with a page to triage, group, assign and resolve them.
- An AI investigator (Anthropic) that reads logs, metrics and code to explain a card, and a chat that answers questions about your systems.
- Slack: cards and deploy reports in a channel, answers in threads, buttons for the common actions. An example app manifest is in `examples/slack-app-manifest.yaml`.
- Admin: integrations as searchable tiles with one form for every integration, feature switches, built-in accounts and SSO (OIDC) with sign-in limits, API tokens, MCP access.
- Plug-ins: a stable contract for checks, tools, settings sources, migrations, locales, card types and deploy reports, with three example plug-ins in `examples/`.
- The image for `linux/amd64` and `linux/arm64` on GHCR and Docker Hub, with the licence, notices and a software list inside.

Since 0.1.0-rc.3: no code changes; the version, the README status, the image wording, and the image workflow skips the Docker Hub copy with a notice when its secrets are not set.

## 0.1.0-rc.3 (2026-11-18)

**Upgrade note:** logs are now readable lines by default, in colour. To keep the JSON lines of earlier releases for a log store, set `SKOPAX_LOG_FORMAT=log4j` (the same fields as before) or `json` (a new flat shape), or pick Log format in Admin > General.

- Admin > Integrations: a redesigned add and edit form for every integration, with sections, switches, segmented choices with readable labels, Show for secrets, certificates folded under Advanced and a footer that stays in view. Plug-ins can name sections and label choices (`Field.group`, `Field.choice_labels`).
- Logs: three formats (`text`, the default, `json` and `log4j`), colour, and level, set by `SKOPAX_LOG_FORMAT`, `SKOPAX_LOG_COLOR`, `SKOPAX_LOG_LEVEL` and `NO_COLOR` at start, and live from Admin > General.
- Investigator: room for 80000 characters of plug-in knowledge (was 24000), with the knowledge of the plug-in that raised the card first, and one line naming any plug-in left out.
- Role resolvers: a failing plug-in role resolver is asked once more, and a person whose role it gave in the last 60 minutes signs in with that role while it is down (Admin > General, 0 refuses as before). Each failure is logged once.
- Website page scan: a box counts as cut off at the screen edge only when text, links or controls cannot be reached, not when a rounded box crops decoration, a screen-reader label or a text ending in an ellipsis; several cut boxes on one page make one sentence.
- Card sentences from plug-ins are asked once per pass instead of once per card, so a busy pass no longer runs out of time.
- Admin > Access: a new Add user form (role as segments, inline messages, Show for the password). With single sign-on on, a person can be added with no password, as an SSO account that opens on their first sign-in with the role picked. Two new sign-in settings: New accounts (anyone the provider signs in, or only people added first) and Allowed email domains.
- Sign-in: while Allowed email domains or New accounts limits who gets in, only the provider's own verified `email` claim counts, on the page and over MCP. The first sign-in to an account added in Admin needs a verified email equal to it, and Add user refuses an SSO account outside Allowed email domains.
- Logs: at DEBUG the database driver and the HTTP and model libraries stay at WARNING, and a non-empty `NO_COLOR` always wins over a colour from Admin or a settings source.
- Slack: an auto-sent post names who drafted it: the product for the server, the token's label for an API token, and Investigator otherwise.
- Admin > Integrations: a search box (`/` jumps to it), compact tiles with a status dot and a short health line, an Add integration list with descriptions and what is already added, and instances shown as cards in the form with an empty state.
- Admin > Integrations marks plug-ins that are not built in as Custom (on the tile, in the form and in the add list), with their author, version and package, and a Custom filter.
- Two fuller example plug-ins next to Hello: `examples/couchbase-plugin` (through a Prometheus instance, with day and week baselines, rules, card types, links, a page and an investigator tool) and `examples/managed-redis-plugin` (through a Grafana datasource).
- Pictures of the product in the README and the docs: the Board, a card with its investigation, the chat, Slack, and the integration form, in light and dark.
- Pull requests: CONTRIBUTING welcomes them under the DCO, and two checks run on each one, a Conventional Commits title and a sign-off on every commit.
- Sidebar: plug-in rows lose the "plug-in" pill (the rail tip and the search still say plug-in), opening More scrolls its rows into view, and the sidebar fades at its foot while more rows are below.
- Features: a warning under a feature card that wraps over several lines reads as one tidy box.

## 0.1.0-rc.2 (2026-11-18)

Plug-in seams for layer images (own card types, an instance writer for migrations, card sentences, daily checks, cards kept off routes, the in-cluster instance name, chat UI texts per language, deploy-report hooks, required migrations), esql and group tool fixes, deterministic tests, an example Slack app manifest.

## 0.1.0-rc.1 (2026-11-18)

The first public release candidate.
