# Attainly agency pilot operations

## Before accepting a client

Use the pilot for people who requested email. [Google’s Workspace developer policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy) permits consented customer relationship management and prohibits unsolicited commercial mail. Check the customer’s permission records, scope of consent and suppression lists before importing a list. Research data and mailbox access grant no permission to contact a person.

1. Start at [/app/companies](https://attainly-web.ashymeadow-644c5a42.swedencentral.azurecontainerapps.io/app/companies). Try a company website or short business description when signed in. Choose from the proposed searches and inspect the filters. Compare a similar company against the supporting record. A Wikidata role can be historical. Check the listed claim and verify the current role independently. Attainly supplies no address for that person.
2. Check an authorized contact file in the browser. An opt-out anywhere in the file suppresses that address. Confirm the person and company manually. Review each suggested opening against its source. Save a paused campaign with up to two optional follow-ups, then review the message, permission source, campaign checks, audience and each send. A changed, unavailable or incomplete Gmail conversation holds a market follow-up. A reply can still arrive between the last provider read and the send.
3. Use [/app/operations/mailboxes](https://attainly-web.ashymeadow-644c5a42.swedencentral.azurecontainerapps.io/app/operations/mailboxes) to review consent, connect and check the correct sending account. Do not resume a paused sender to verify a setup. Record agreements separately from Calendar invitations. Keep bookings, attendance, payments and renewals distinct.

## Separate Google project and reconnect

Keep the existing sign-in client and the current Google project unchanged. Do not migrate a user by reusing another OAuth client’s refresh token. Do not copy tokens into a browser, repository, release log or issue.

| Setting | Where | Meaning |
|---|---|---|
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Existing web deployment | Existing platform sign-in and default mailbox authorization |
| `AUTOREACH_GOOGLE_AUDIENCE` | Web | State confirmed in Google Auth Platform for the existing platform client |
| `AUTOREACH_GOOGLE_MAIL_CLIENT_ID`, `AUTOREACH_GOOGLE_MAIL_CLIENT_SECRET` | Web, together | Dedicated web client for future Gmail and Calendar consent only. Store the secret in a managed secret reference |
| `AUTOREACH_GOOGLE_MAIL_AUDIENCE` | Web | Dedicated project audience. Use `testing`, `internal` or `production` only when confirmed by Google. Omit if unknown |

1. Use the separate project. Enable Gmail and Calendar APIs there. Confirm the owner, audience, client type, support and developer contacts. Before inviting external customers, use an owned, verified domain with HTTPS and a publicly accessible landing page. The shared Azure host does not establish domain ownership. Publish an approved privacy policy with working contact and deletion procedures. Review the actual [/app/privacy](https://attainly-web.ashymeadow-644c5a42.swedencentral.azurecontainerapps.io/app/privacy) disclosure against the deployment and contracts. Complete Google’s branding, scope and domain review. A verification decision comes from Google.
2. Configure a **Web application** client. Register the exact callbacks `https://<approved-host>/api/mailboxes/connect/callback` and `https://<approved-host>/api/calendar/connect/callback`. Keep `AUTOREACH_PUBLIC_BASE_URL` consistent with the actual origin. Test and production should use distinct clients. List approved testers while the audience is Testing. Test consent with an authorized pilot account before changing the default. Do not change social sign-in.
3. Explain identity, email and profile, `gmail.send` and `gmail.readonly`. A new UI connection leaves Calendar off by default. Optional booking also needs `calendar.freebusy` and `calendar.events`. Legacy API clients request both unless they pass `gmail_only: true`. A reconnect that would drop an existing complete permission set is rejected. Review [restricted-scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification) and the applicable server-side assessment. Confirm the model provider’s actual retention and training terms before making manual AI available to customers.
4. After setting all three dedicated settings together, open Mailboxes and choose **Reconnect Gmail** on the same account. Confirm the client, consent scope, original account identity, counters and pause state. Review saved access, then use **Check Google access**. The presence of credentials alone proves no live capability. Check a completed authorized test thread with the background worker if available. New consent clears the old readback result. Turning off the dedicated configuration returns future authorizations to the prior client. A stored grant remains tied to its own client.
5. The [Testing refresh-token rule](https://developers.google.com/identity/protocols/oauth2#expiration) still applies to these scopes. The app records seven days only for a newly issued Testing grant or a shorter explicit provider lifetime. An ordinary refresh cannot push the deadline forward. An old connection can show an unknown date. A reminder downloads a private file only. Import it yourself if wanted. A declined offline grant requires new user consent. The local setting cannot publish or verify an OAuth app.

## Background checks

Run one Beat scheduler and workers consuming `engine`, `maintenance` and `standard-agents`. Use one shared PostgreSQL database, Redis broker and credentials encryption key. Run the same candidate image on all roles. The web app cannot certify worker health on its own.

- For the worker set `AUTOREACH_RUNTIME_SMART_DISPATCH=1` and `AUTOREACH_REPLY_SYNC_ENABLED=1`. Each owner separately enables monitoring for their own active Gmail sender. Beat schedules a dispatcher every minute. A five-minute mailbox cooldown, five mailbox claims per dispatcher and up to ten threads in one campaign per pass bound the work. Campaigns and threads rotate. A large list can take many passes. Worker liveness expires after three minutes. Last successful read, unreadable thread and zero eligible threads are distinct states. A scoped diagnostic requires an explicit owner request and checks only the message IDs of a previous replied test. No message or event is created.
- Pause, disconnect or stop monitoring to invalidate queued work. To halt automatic scheduling across the pilot remove the worker opt-in flag. Review interrupted checks manually and reconcile uncertain deliveries before any further approval. Automatic detection uses deterministic dispositions. It never drafts through an external model or sends a reply.
- `AUTOREACH_HIRING_WATCHES=1` on the worker enables the shared [Himalayas](https://himalayas.app/api) feed for subscribed roles. One due role per minute, first page only, up to 20 postings, nominal hourly refresh and at most 120 retained items per role. A stale or failed check does not advance the baseline. Each workspace reviews changes separately. A changed listing is evidence of a posting only.
- For an intentional directory refresh, run `python3 scripts/build_technology_index.py` then `python3 scripts/build_technology_roles.py` and inspect the resulting data and provenance. The role supplement is keyed by company entity and groups only referenced, best-rank founder, CEO and chair statements without a recorded end date. Known deceased people are excluded. Statements can be incomplete or out of date. See [Wikidata licensing](https://www.wikidata.org/wiki/Wikidata:Licensing). Rebuild the dashboard in a disposable checkout and compare the served bytes.

## Evidence and customer requests

**Campaign results** counts distinct normalized addresses per source and segment among accepted sends, with separate totals for messages, interested replies and recorded meetings. A person can be in several groups. Treat manually recorded and qualified meetings as records. Do not infer causality or inbox placement.

**Inbox placement** uses consenting testers. Agree on an observation window, a stable sender and one message before creating a panel. Assign one private, single-use link per mailbox. Keep the address mapping outside the application. Share links separately. Neither creating a panel nor opening a link sends an email. Each report is a self-report. The organizer cannot prove participant independence, dispatch or original location from it. Count missing responses in the denominator. The displayed range is a worst-to-best bound on this panel. It supplies no statistical confidence estimate. Close it when the window ends and keep a redacted results CSV.

**Agency pilot** records interest in a proposed one-client, US$750 guided handoff. It does not take payment. An owner can withdraw. In a private operator terminal with an existing read-only PostgreSQL connection in `DATABASE_URL` run the following. Aggregate reports omit identities. Use `--contacts` only to handle the specific requests, never in shared logs.

```sh
python -m engine.pilot_requests
python -m engine.pilot_requests --removals
```

Review both queues during the pilot. Verify a current request immediately before any contact. Separate removal requests from sales. Confirm the requester and scope privately, stop relevant access, honor applicable retention obligations including opt-outs, reconcile authorized deletion across providers, copies and backups, and close the request through the operator’s approved data process. The app records a request for human review and does not run automated deletion. Do not accept customers without a working process and public contact channel.
