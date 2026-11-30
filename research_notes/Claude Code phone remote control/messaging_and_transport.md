# Messaging platforms and transport/relay options for a custom two-way phone notification system (as of 2026-11-28)

Scope reminder: single developer; local daemon is Python 3 standard library only, behind NAT, outbound HTTPS only; phone is iOS or Android; many concurrent pending requests; replies are button taps or free text.

Source-quality note: all pages were fetched on 2026-11-28. Items marked "(secondary)" come from blogs/aggregators surfaced by search, not from the vendor. Anything I know only from background knowledge and did not verify this session is listed under Gaps, not under Cited Findings.

## Telegram Bot API

### Takeaway
Telegram is the only mainstream messenger where every required piece (buttons, free-text reply, per-session topics, message editing, receive path) works with plain outbound HTTPS request/response, so it fits a stdlib-only `urllib` daemon with no relay server, at zero cost. Since Bot API 9.3/9.4 (Dec 2025 / Feb 2026) a bot can create forum topics inside the private 1:1 chat with the user, so a "one topic per session" layout no longer needs a supergroup. The main costs are that messages are not end-to-end encrypted and that only one process can long-poll a given bot token.

### Cited Findings
- Current version is Bot API 10.5, dated November 22, 2026. — [Bot API](https://core.telegram.org/bots/api)
- `getUpdates` long polling: `timeout` is "Timeout in seconds for long polling. Defaults to 0, i.e. usual short polling"; `limit` accepts 1-100 (default 100); an update is confirmed "as soon as getUpdates is called with an offset higher than its update_id". — [Bot API](https://core.telegram.org/bots/api)
- `getUpdates` "will not work if an outgoing webhook is set up"; undelivered updates "will not be kept longer than 24 hours". — [Bot API](https://core.telegram.org/bots/api)
- Webhooks need a publicly reachable HTTPS endpoint: supported ports are 443, 80, 88, 8443; `secret_token` (1-256 chars) is echoed in the `X-Telegram-Bot-Api-Secret-Token` header; `max_connections` defaults to 40. — [Bot API](https://core.telegram.org/bots/api)
- `InlineKeyboardButton.callback_data`: "Data to be sent in a callback query to the bot when the button is pressed, 1-64 bytes". — [Bot API](https://core.telegram.org/bots/api)
- `InlineKeyboardButton.style`: "Must be one of "danger" (red), "success" (green) or "primary" (blue)" (added in 9.4, Feb 9 2026, with `icon_custom_emoji_id`); `copy_text` button copies text to clipboard. — [Bot API](https://core.telegram.org/bots/api); [Changelog](https://core.telegram.org/bots/api-changelog)
- "After the user presses a callback button, Telegram clients will display a progress bar until you call answerCallbackQuery." — [Bot API](https://core.telegram.org/bots/api)
- `ForceReply`: "Shows reply interface to the user, as if they had manually selected the bot's message and tapped 'Reply'"; `input_field_placeholder` 1-64 characters. — [Bot API](https://core.telegram.org/bots/api)
- Bot API 10.3 (Aug 24 2026) added a `force_reply` field to `InlineKeyboardMarkup` and `ReplyKeyboardMarkup`, and a `DisabledButton` class / `disabled` field on `InlineKeyboardButton`. — [Changelog](https://core.telegram.org/bots/api-changelog)
- Topics in private bot chats: 9.3 (Dec 31 2025) added `has_topics_enabled` and "Supported the parameter message_thread_id in private chats with topics in the methods sendMessage…"; 9.4 (Feb 9 2026) "Allowed bots to create topics in private chats using the method createForumTopic" and let bots prevent users from creating/deleting topics; 10.4 (Nov 9 2026) added links to private-chat topics (`https://t.me/<bot_username>/<message_thread_id>`); 10.5 added a topics sidebar in private chats with the bot. — [Changelog](https://core.telegram.org/bots/api-changelog)
- `message_thread_id` is "Unique identifier of a message thread or forum topic to which the message belongs; for supergroups and private chats only". — [Bot API](https://core.telegram.org/bots/api)
- `sendMessageDraft` (9.3; opened to all bots in 9.5, Mar 1 2026) streams partial messages to a user. — [Changelog](https://core.telegram.org/bots/api-changelog)
- Ephemeral messages (10.2, Jul 14 2026; extended 10.3/10.4) exist for group messages and callback-query replies. — [Changelog](https://core.telegram.org/bots/api-changelog)
- Rate limits: in a single chat "avoid sending more than one message per second" (short bursts tolerated, then 429); in groups, bots are capped at "20 messages per minute"; bulk about 30 messages/second overall; paid broadcasts (up to 1000/s) need 100,000 Stars and 100,000 MAU, so are irrelevant here. — [Bots FAQ](https://core.telegram.org/bots/faq)
- Files: bots can send up to 50 MB and download up to 20 MB via getFile. — [Bots FAQ](https://core.telegram.org/bots/faq)
- Group privacy mode: a privacy-enabled bot only gets commands addressed to it, replies to its own messages, and service messages; admins or privacy-disabled bots get all messages except those from other bots. — [Bots FAQ](https://core.telegram.org/bots/faq)
- Encryption: cloud chats use "client-server/server-client encryption and are stored encrypted in the Telegram Cloud"; only secret chats add client-client (end-to-end) encryption and "are not part of the Telegram cloud". Telegram states cloud-chat data disclosure needs "several court orders from different jurisdictions" and that it has "disclosed 0 bytes of user messages to third parties". — [Telegram FAQ](https://telegram.org/faq)
- Account protection: with two-step verification "you will need both an SMS code and a password to log in"; login codes arrive in the Telegram service chat and "should never be shared with anyone". — [Telegram FAQ](https://telegram.org/faq)
- One-consumer constraint: a second process polling the same token gets HTTP 409 "Conflict: terminated by other getUpdates request; make sure that only one bot instance is running"; reported across many libraries and hosts, with the hidden second poller a recurring cause. — [Home Assistant thread](https://community.home-assistant.io/t/telegram-bot-issue-update-none-caused-error-conflict-terminated-by-other-getupdates-request-make-sure-that-only-one-bot-instance-is-running/471804); [Render thread](https://community.render.com/t/telegram-bot-go-service-doesnt-deploy/5118) (community sources, not official docs)
- Late `answerCallbackQuery` fails with 400 "query is too old and response timeout expired or query ID is invalid"; one user hit it answering after about five minutes. — [Make community](https://community.make.com/t/answercallbackquery-returns-400-query-is-too-old-immediately-after-button-press-telegram-inline-keyboard/111024); [openHAB thread](https://community.openhab.org/t/cancel-telegram-query-advanced-callback-query-response/146865) (community sources)

### Inferences
- Everything the daemon needs is HTTPS POST/GET with JSON, so `urllib.request` + `json` suffice; long polling keeps one outbound request open (e.g. `timeout=25-50`), giving near-instant receipt with no inbound port and no relay.
- Group cap of 20 messages/minute applies to a supergroup-with-topics layout; the private-chat-with-topics layout is governed by the roughly 1 msg/s per-chat guidance instead. With many concurrent sessions, prefer editing an existing message over sending new ones, and honour `retry_after` on 429.
- Multi-PC consequence of the 409 rule: either one bot token per PC (simplest; each PC is its own bot chat, no coordination), or one shared bot with a single always-on consumer (a relay), or a webhook to a small serverless relay that fans out. One bot per PC keeps the "no server" property.
- 64 bytes of `callback_data` is enough for a short opaque id plus an action code (e.g. 16-22 chars of base64 nonce + 1-2 chars of action) but not for payloads; state must live on the PC.
- Because the callback progress spinner persists until `answerCallbackQuery`, the daemon should answer immediately on receipt (before doing the real work) and then edit the message to show the decision and remove the keyboard.
- Because the bot only receives messages after the user has started it, and anyone who finds the bot username can message it, the daemon must filter on `from.id` / `chat.id`; the Bot API has no server-side allowlist (see Gaps).
- Telegram (the company) can technically read bot-chat content, since bot chats are cloud chats; treat everything sent as disclosed to a third party.

### Gaps
- The `sendMessage` text limit (widely known as 4096 characters after entity parsing) was not reached in the truncated fetch of the 640 KB API page; verify at core.telegram.org/bots/api#sendmessage.
- No official statement found on how long a callback query stays answerable; only community reports of "query is too old".
- The official docs fetched do not describe the 409 conflict or state "one getUpdates consumer per token" in so many words; evidence is community threads.
- Whether bots can participate in secret chats was not in the fetched portion of the FAQ (background knowledge: they cannot; unverified this session).
- No measured data on Telegram push latency/reliability on iOS/Android found; Telegram uses its own APNs/FCM-backed native apps, and I found no vendor SLA.
- Exact behaviour of private-chat topics on all client versions (older apps) not verified.

## Slack

### Takeaway
Slack can do everything functionally (Block Kit buttons, threads, modals) and Socket Mode avoids a public URL, but Socket Mode is WebSocket-only, which the Python standard library does not provide, and setup is heavier (workspace + app + two tokens). It is a worse fit than Telegram for a stdlib-only personal tool.

### Cited Findings
- Socket Mode lets apps receive Events API and interactive payloads over a WebSocket "without exposing a public HTTP Request URL"; you call `apps.connections.open` with an app-level `xapp-` token as a Bearer header and get a `wss://` URL. — [Slack: Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/)
- Up to 10 concurrent WebSocket connections per app; payloads may be delivered to any of them. — [Slack: Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/)
- Connections are refreshed "once every few hours"; `warning` may precede a disconnect by about 10 s; `refresh_requested` can arrive without warning; the `hello` message carries `approximate_connection_time`. — [Slack: Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/)
- Each envelope must be acknowledged by echoing its `envelope_id`; inbound events need no signature verification because the socket is pre-authenticated. Block Kit buttons, modals, slash commands and App Home interactions all arrive over the socket. — [Slack: Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/)
- Socket Mode apps cannot be listed in the public Slack Marketplace (irrelevant for a private app). Bolt for Python/JS/Java support it directly. — [Slack: Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/)
- Free workspaces can view and search only the last 90 days of messages and files. — [Slack help: usage limits for free workspaces](https://slack.com/help/articles/115002422943)
- (secondary) Free plan is capped at 10 apps, and data older than one year is deleted. — [costbench](https://costbench.com/software/communication/slack/free-plan/)

### Inferences
- Python's standard library has no WebSocket client. A stdlib-only Socket Mode client means hand-writing RFC 6455 (HTTP upgrade, masking, framing, ping/pong, close) over `ssl` + `socket` and handling the few-hourly reconnects; feasible (a few hundred lines) but it is new protocol code to maintain. The alternative, the Events API, needs a public HTTPS endpoint, which means a relay or tunnel.
- Because up to 10 sockets may each receive any payload, several PCs sharing one Slack app would receive each other's button clicks at random, so multi-PC needs one app per PC or cross-PC forwarding.
- One app per PC plus the secondary-source 10-app cap would bound the number of PCs on a free workspace.

### Gaps
- Could not confirm from Slack's own pages: the 10-app cap, the acknowledgement deadline for envelopes, current Web API rate-limit tiers, or whether any 2026 change affects Socket Mode on the free plan.
- No data found on Slack mobile push latency.

## Discord

### Takeaway
Discord supports buttons, modals and threads, but receiving a button click requires either a persistent Gateway WebSocket or a public HTTPS Interactions Endpoint; neither is available to a stdlib-only daemon behind NAT without extra work. Outbound-only webhooks can send but not receive.

### Cited Findings
- Interactions arrive either as the `INTERACTION_CREATE` Gateway event or as HTTP POSTs to a configured Interactions Endpoint URL: "These two methods are mutually exclusive; you can only receive Interactions one of the two ways." — [Discord: Receiving and Responding](https://docs.discord.com/developers/interactions/receiving-and-responding)
- The initial response must be sent within 3 seconds or the token is invalidated; interaction tokens are valid for 15 minutes for follow-ups; deferred update (type 6) acknowledges a component click without a loading state so the original message can be edited later. — [Discord: Receiving and Responding](https://docs.discord.com/developers/interactions/receiving-and-responding)
- Modal `custom_id` is 1-100 characters, modal title up to 45 characters. — [Discord: Receiving and Responding](https://docs.discord.com/developers/interactions/receiving-and-responding)
- Component `custom_id` is 1-100 characters. — [Discord: Component reference](https://docs.discord.com/developers/components/reference)
- Global rate limit is 50 requests per second per bot; interaction endpoints are not bound to the global limit. — [Discord: Rate limits](https://docs.discord.com/developers/topics/rate-limits)

### Inferences
- Same stdlib problem as Slack: the Gateway needs a WebSocket client (plus heartbeats, resume, intents). The HTTP alternative needs a public endpoint and (background knowledge) Ed25519 signature verification, which the Python stdlib also lacks, so it would have to live on a relay (e.g. a Worker using WebCrypto).
- The 3-second response deadline is tight for a path that goes phone -> Discord -> relay -> PC; the relay would have to send the deferred acknowledgement itself.
- The 15-minute interaction token lifetime means "edit the message after a decision" must use the bot token and message id, not the interaction token, for long-pending requests.
- `custom_id` at 100 characters is roomier than Telegram's 64 bytes for correlation ids.

### Gaps
- Ed25519 verification requirement for the HTTP endpoint and the 2000-character message limit were not confirmed in the fetched pages.
- No fetched source on forum channels/threads per session or on Discord mobile push reliability.

## Push-only and lightweight services (ntfy, Pushover, Gotify, Pushbullet, Apprise) and other messengers (WhatsApp, Signal, Matrix, email, SMS)

### Takeaway
ntfy is the strongest non-messenger option: publish and subscribe are plain HTTP (stdlib-friendly, including a long-lived JSON stream), and notifications can carry up to three buttons. Its weaknesses are that a button tap is an HTTP request made by the phone to a URL (so it needs a reachable endpoint or a second ntfy topic as the return path), there is no free-text reply, and iOS support is weaker than Android. Pushover is reliable one-way push with only an "acknowledge" signal. WhatsApp, Signal, SMS and email are all workable in principle but each adds cost, heavy dependencies, or poor structure.

### Cited Findings
ntfy
- "You can define up to three user actions in your notifications"; types are `view`, `broadcast`, `http`, `copy`. `broadcast` is Android-only; `copy` shows only in the web app and Android notification list. — [ntfy: Publishing](https://docs.ntfy.sh/publish/)
- `http` action fields: `label`, `url` (required), `method` (default POST), `headers`, `body`, `clear` (notification cleared only if the request succeeds). — [ntfy: Publishing](https://docs.ntfy.sh/publish/)
- "the topic is essentially a password"; topic names are up to 64 chars of letters, digits, `_`, `-`; no sign-up needed. — [ntfy: Publishing](https://docs.ntfy.sh/publish/)
- Messages over 4,096 bytes are turned into attachments; ntfy.sh attachments are limited to 15 MB each and expire after 3 hours. Priorities run 1 (min) to 5 (max/urgent). — [ntfy: Publishing](https://docs.ntfy.sh/publish/)
- Subscribe via `<topic>/json` (one JSON object per line, recommended), `/sse`, `/raw`, or `/ws`; the HTTP GET "stays open forever" with `keepalive` events; `poll=1` returns cached messages and closes; `since=<id|duration|timestamp>` replays; cache lasts "a couple of hours" depending on server config; protected topics use Basic auth or an `auth` query parameter. — [ntfy: Subscribe API](https://docs.ntfy.sh/subscribe/api/)
- Android: instant delivery uses a foreground service with a permanent notification; without it, delivery goes via FCM and "can be delayed by minutes or hours". The Play build uses Firebase only for ntfy.sh; the F-Droid build has no Firebase. — [ntfy: Phone apps](https://docs.ntfy.sh/subscribe/phone/)
- iOS known issues: notifications sometimes do not arrive ("Firebase and APNS sometimes behave unpredictably"; fix is removing and re-adding the subscription); the list view does not refresh until pulled down; self-hosted servers must set `upstream-base-url: https://ntfy.sh` so ntfy.sh can wake the iOS app; if the phone cannot reach the self-hosted server, the notification shows only "New message". — [ntfy: Known issues](https://docs.ntfy.sh/known-issues/)
- ntfy.sh paid tiers (secondary): Supporter 2,500 messages/day ($5-6/mo), Pro 20,000/day ($10-12/mo), Business 50,000/day ($20-25/mo). v2.37.0 release notes are dated November 2, 2026, so the project is actively maintained. — [toolradar](https://toolradar.com/tools/ntfy/pricing); [ntfy release notes](https://docs.ntfy.sh/releases/)

Pushover
- Message body 1,024 characters, title 250, supplementary URL 512; one attachment up to 5 MB; `ttl` auto-deletes a message. — [Pushover API](https://pushover.net/api)
- "Each account is permitted to send 10,000 messages per month for free." — [Pushover API](https://pushover.net/api)
- Emergency priority (2) repeats every `retry` (min 30 s) until `expire` (max 10,800 s) or until the user acknowledges; the API returns a `receipt` that can be polled, and an optional `callback` URL is hit on acknowledgement. — [Pushover API](https://pushover.net/api)
- The API page documents no action buttons and no reply mechanism; the supplementary URL and emergency acknowledgement are the only interactive elements. — [Pushover API](https://pushover.net/api)

WhatsApp Business Cloud API
- Pricing has been per delivered message since July 1, 2025, by category (marketing, utility, authentication, service), varying by market. — [Meta: Pricing on the WhatsApp Business Platform](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing)
- Free-form (non-template) messages are allowed only inside the customer service window, which closes 24 hours after the user's last message; outside it, only pre-approved templates can be sent. — [Meta: Pricing on the WhatsApp Business Platform](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing)
- Twilio's notice says Meta charges again for all utility messages from October 1, 2026 (they were free inside an open service window from July 2025). — [Twilio notice](https://support.twilio.com/hc/en-us/articles/53100480177819-Notice-Changes-to-WhatsApp-s-Pricing-October-2026) (secondary; not confirmed on a Meta page)
- Example utility rates effective Jan 1 2026 (secondary): $0.0078 (Brazil) to $0.0299 (Argentina) per message. — [ManyChat](https://help.manychat.com/hc/en-us/articles/14281380243740)

Signal (signal-cli)
- signal-cli is an unofficial command-line / JSON-RPC / D-Bus interface to Signal; current upstream requires at least JRE 25; JSON-RPC mode speaks over stdin/stdout, and the daemon can expose HTTP JSON-RPC with Server-Sent Events for receiving. — [AsamK/signal-cli](https://github.com/AsamK/signal-cli); [signal-cli Quickstart](https://github.com/AsamK/signal-cli/wiki/Quickstart)

### Inferences
- ntfy as a two-way channel, stdlib-only, without any inbound port: the PC publishes the prompt with `http` action buttons whose URL is `https://ntfy.sh/<secret-reply-topic>` and whose body carries `<request-id>:<action>`; the phone's tap publishes to the reply topic; the PC holds a `/json` stream open on that topic. This works with ntfy.sh alone, but (a) anyone who learns the reply-topic name can approve, (b) there is no sender identity, only topic secrecy, (c) three buttons maximum, and (d) no free-text reply. Free text would need a `view` action opening a web form somewhere reachable.
- Whether `http` actions work on the ntfy iOS app is not stated on the publish page; combined with the iOS delivery issues above, ntfy is a weak choice if the phone is an iPhone.
- Pushover can give a reliable "attention" alert (emergency priority repeats until acknowledged) and a single-bit acknowledgement via receipt polling from stdlib, but not Approve/Deny or text.
- WhatsApp Cloud API is impractical here: it needs a Meta business account, a dedicated phone number, a public webhook for inbound messages, template approval for anything sent after 24 h of user silence, and per-message fees since October 2026.
- Signal gives real end-to-end encryption but requires a Java 25 runtime and an unofficial client, which conflicts with "Python standard library only, nothing else installed"; it also has no buttons, so replies would be text conventions ("1", "y", quoted reply).
- Email works with stdlib (`smtplib`, `imaplib`) and reply-to threading can carry a correlation id in the subject or `Message-ID`, but latency is seconds to minutes with IMAP polling, and there are no buttons other than links to a reachable URL.

### Gaps
- ntfy.sh free/anonymous tier quotas are not stated in any source I fetched; check ntfy.sh pricing directly.
- No fetched source on: Gotify (background: self-hosted server, Android client only, no official iOS app, no reply path), Pushbullet, Apprise (a send-only Python library, i.e. a pip dependency), Matrix (background: client-server `/sync` is HTTP long-poll and would be stdlib-friendly, but E2EE needs libolm/vodozemac and there are no native buttons), Twilio SMS pricing and A2P 10DLC registration cost, Pushover's one-time licence price. None of these were verified this session.
- WhatsApp interactive reply-button limit (commonly cited as 3) not verified.
- The October 2026 WhatsApp utility-message charge is from Twilio/WATI notices, not a Meta page.

## Custom PWA / web dashboard with Web Push (VAPID)

### Takeaway
A PWA gives full control of the UI and avoids third-party messengers, but on iPhone it must be installed to the Home Screen, notification action buttons are not available, delivery has known soft spots, and it needs both a public HTTPS origin and a Web Push sender (VAPID signing and payload encryption use elliptic-curve crypto that the Python standard library lacks). It is best treated as an optional richer view, not as the primary alert channel.

### Cited Findings
- Web Push for Home Screen web apps arrived in iOS/iPadOS 16.4; a web app "that has been added to the Home Screen can request permission to receive push notifications", and the request must be "in response to direct user interaction". — [WebKit blog](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/)
- It uses the standard Push API, Notifications API and Service Workers; delivery is via APNs (allow `*.push.apple.com`); you "do not need to be a member of the Apple Developer Program"; notifications integrate with Focus; the Badging API is supported. — [WebKit blog](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/)
- The Notifications API defines `actions` (each with `action`, `title`, optional `icon`, optional `navigate`), handled in `notificationclick` via `event.action`; MDN notes parts of `showNotification()` "may have varying levels of support". — [MDN: showNotification](https://developer.mozilla.org/en-US/docs/Web/API/ServiceWorkerRegistration/showNotification)
- (secondary) Declarative Web Push shipped in Safari 18.4 for Home Screen web apps (18.5 on macOS): a JSON-format push is displayed by the browser without running the service worker, which avoids the classic iOS failure modes of revoked subscriptions and deleted service worker registrations. — [Aimtell: State of Declarative Web Push 2026](https://aimtell.com/blog/state-of-declarative-web-push-2026); [dev.to WWDC 2025 summary](https://dev.to/arshtechpro/wwdc-2025-declarative-web-push-dn4)
- (secondary, developer issue threads) On iOS: every classic push must show a notification or Safari revokes the permission; there are still no action buttons and no `requireInteraction` equivalent; subscriptions can silently disappear if the PWA is not opened for weeks; a tap sometimes opens the app without reaching the notification URL. — [fabrik issue #508](https://github.com/jrey8343/fabrik/issues/508); [medical-management-app issue #3](https://github.com/HADKASHI/medical-management-app/issues/3)
- ntfy's own docs record that Safari treated web push as silent (no sound), expected to be fixed in iOS 17, and that its installed PWA sometimes crashes on resume due to a WebKit IndexedDB bug. — [ntfy: Known issues](https://docs.ntfy.sh/known-issues/)

### Inferences
- On iOS the flow is necessarily "notification -> tap -> PWA opens -> tap Approve in the page" (two taps plus app launch), versus one tap on a Telegram inline button after opening the chat. On Android/Chrome, notification action buttons are available (see Gaps for the unverified compatibility table), so Approve/Deny from the shade is possible there.
- Sending Web Push needs ES256-signed VAPID JWTs and aes128gcm payload encryption (ECDH on P-256, HKDF, AES-GCM). Python's stdlib has no elliptic-curve or AES-GCM primitives, so the sender must be a relay (e.g. a Cloudflare Worker with WebCrypto) or a shelled-out tool; the PC daemon itself cannot push directly. Declarative Web Push does not remove this requirement.
- Hosting needs: a stable public HTTPS origin for the PWA and service worker (static hosting is enough for the shell), a store for the push subscription, the push sender, and a path from the phone back to the PC (see the relay section). That is three or four moving parts versus one bot token.

### Gaps
- MDN's browser-compatibility table for `options.actions` did not load, so per-browser support (including "not supported in Safari/iOS") is backed only by secondary developer reports here.
- No official WebKit statement found on 2026 changes to subscription revocation or action buttons; one secondary source claims the 2026 Safari releases made no web-push changes (unverified).
- No quantitative delivery-latency or loss data for iOS or Android web push found.

## Relay / connectivity options for reaching the PC from the phone

### Takeaway
If a custom web UI is used, the cleanest no-inbound-port choices are Tailscale (private, free, but the phone must run the Tailscale app/VPN) or a serverless relay on Cloudflare Workers that the PC polls outbound (free tier is ample for one user). Tunnels (Cloudflare Tunnel, ngrok, Tailscale Funnel) expose the PC's local server to the internet and require installing a third-party agent on every PC.

### Cited Findings
Tailscale
- The Personal plan is free "for non-commercial use" and allows 6 users in one tailnet with unlimited user devices; Personal Plus was retired on April 8, 2026. — [Tailscale pricing](https://tailscale.com/pricing/); [Tailscale blog: pricing v4](https://tailscale.com/blog/pricing-v4)
- Serve shares a local service only with devices in the tailnet; Funnel makes it reachable "for anyone" on the public internet and is still labelled beta. — [Tailscale Funnel docs](https://tailscale.com/kb/1223/funnel)
- Funnel listens only on ports 443, 8443 and 10000, TLS only, on the tailnet's `ts.net` name; requires MagicDNS, HTTPS certificates and a `funnel` node attribute; traffic has non-configurable bandwidth limits; it is "available for all plans". — [Tailscale Funnel docs](https://tailscale.com/kb/1223/funnel)
- Funnel relay servers proxy encrypted TCP and cannot decrypt the traffic; TLS terminates in the Tailscale client on the PC; public DNS resolves to the relay, hiding the PC's IP. — [Tailscale Funnel docs](https://tailscale.com/kb/1223/funnel)

Cloudflare Workers platform (free plan)
- Workers: 100,000 requests/day, 10 ms CPU per invocation. — [Cloudflare Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/)
- Durable Objects (SQLite-backed only on free): 100,000 requests/day, 13,000 GB-s duration/day, 5 million rows read/day, 100,000 rows written/day, 5 GB storage; hibernating WebSocket objects are not billed for duration; incoming WebSocket messages bill at 20:1. — [Cloudflare Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/)
- KV: 100,000 reads/day but only 1,000 writes, 1,000 deletes and 1,000 list operations/day; 1 GB. — [Cloudflare Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/)
- Queues: 10,000 operations/day, 24-hour retention. D1: 5 million rows read/day, 100,000 rows written/day, 5 GB. — [Cloudflare Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/)
- Daily limits reset at 00:00 UTC and operations fail once exceeded; the paid plan starts at $5/month. — [Cloudflare Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/)

Cloudflare Tunnel + Access
- Cloudflare's Zero Trust free plan is $0 for teams under 50 users; pay-as-you-go is $7/user/month. — [Cloudflare SASE / Zero Trust plans](https://www.cloudflare.com/plans/sase-zero-trust.md)
- (secondary) A named tunnel publishing a public hostname needs a domain whose nameservers point at Cloudflare (free plan is fine); account-less "quick tunnels" do not. — [recca0120 blog, 2026-04-14](https://recca0120.github.io/en/2026/04/14/cloudflare-tunnel-2026/)

ngrok
- Free plan: 1 user, 1 active endpoint, 1 assigned static dev domain (`*.ngrok-free.app`), up to 3 tunnels per agent, 1 GB outgoing bandwidth/month; free endpoints have no session timeout. — [ngrok licensing FAQ](https://ngrok.com/docs/guides/licensing/); [ngrok free plan limits](https://ngrok.com/docs/pricing-limits/free-plan-limits)
- The free plan shows an interstitial page to browser visitors (the docs have a section on removing it). — [ngrok free plan limits](https://ngrok.com/docs/pricing-limits/free-plan-limits)

### Inferences
- Comparison for this use case:

| Option | Inbound port on PC | Extra software on PC | Always-on server | Phone needs | Cost (1 user) | Who can reach the UI |
|---|---|---|---|---|---|---|
| Tailscale Serve | No | Tailscale client | No | Tailscale app with VPN on | Free | Only tailnet devices |
| Tailscale Funnel | No | Tailscale client | No | Browser | Free (beta, bandwidth-limited) | Anyone with the URL; app must authenticate |
| Cloudflare Tunnel + Access | No | `cloudflared` | No | Browser + Access login | Free; needs a domain | Access-authenticated users |
| ngrok free | No | ngrok agent | No | Browser | Free; 1 endpoint, 1 GB/month, interstitial | Anyone with the URL unless auth added |
| Small VPS relay | No (PC dials out) | None (stdlib polls) | Yes, yours to patch | Browser | Typically a few dollars/month (not verified) | Whatever you build |
| Workers + Durable Object/D1 relay | No (PC long-polls out) | None (stdlib polls) | No (serverless) | Browser/PWA | Free tier | Whatever you build |
| MQTT broker | No | None, but no stdlib MQTT client | Hosted or self-hosted broker | An MQTT-capable app | Varies | Broker credentials |

- Every tunnel option installs a non-Python agent on each PC, which breaks the project's "fresh machine with only Python" rule; the serverless relay keeps the PC side stdlib-only (outbound HTTPS long-poll, exactly like Telegram's `getUpdates`).
- Free-tier fit: a single user generating even 1,000 prompts/day is far below 100,000 Worker requests/day, but a naive design that long-polls every few seconds from several PCs (e.g. 3 PCs x 1 poll/25 s is about 10,400 requests/day) and stores state in KV would hit KV's 1,000 writes/day first; use a Durable Object or D1 for pending-request state.
- With multiple PCs, tunnels give one URL per PC (several dashboards), while a relay gives one phone-facing page aggregating all PCs.
- A relay sees request content unless the PC and phone encrypt it end to end (e.g. a key shared by QR code); a Tailscale path does not expose content to a third party.
- MQTT has no client in the Python standard library, so it would mean hand-rolling the protocol; no advantage over HTTP long-polling here.

### Gaps
- Tailscale Serve identity headers (e.g. `Tailscale-User-Login`) were not on the fetched page; unverified.
- Funnel bandwidth-limit figures are not published on the page.
- Third-party claims not verified with the vendor: Tailscale Personal "50 tagged resources" (dated Aug 17 2026), a "Tunnel free for every account" change dated July 15 2026, ngrok monthly request cap (20,000/month appears in an older guide) and a "2-hour session" claim that contradicts ngrok's own docs.
- No VPS pricing or MQTT broker free-tier data was fetched.

## Security practices for a personal remote-approval channel

### Takeaway
The messenger account becomes equivalent to a keyboard on the PC: whoever controls it (or the bot token plus the ability to forge the user) can approve shell commands. Mitigations are an explicit sender allowlist, opaque single-use correlation ids with expiry, minimal content in messages, and keeping the highest-risk approvals local-only.

### Cited Findings
- Anthropic's official Claude Code Channels feature (secondary sources: `--channels` in v2.1.80, permission relay in v2.1.81, around March 20 2026) forwards tool-approval prompts to Telegram/Discord with Allow/Deny buttons; terminal answers still work and the first answer wins; pairing is done by DMing the bot and confirming a pairing code in the terminal. — [cc-telegram-channel-tutorial](https://github.com/cversek/cc-telegram-channel-tutorial); [agent37 guide](https://www.agent37.com/blog/claude-code-channels) (third-party; official docs not fetched)
- Those guides warn that the sender allowlist also governs approvals: anyone who can message the paired bot can approve or deny tool use, so pair only fully trusted accounts. — [agent37 guide](https://www.agent37.com/blog/claude-code-channels) (third-party)
- Channels reportedly requires a claude.ai subscription login (Pro/Max/Team/Enterprise) and does not work with API-key auth. — [dmarketertayeeb guide](https://dmarketertayeeb.com/blog/claude-code-channels-telegram-discord-guide/) (third-party)
- One community hook deliberately does not relay everything: routine operations pass a filter and risky ones "fall back to the normal terminal prompt". — [webcomunicasolutions/claude-telegram-hook](https://github.com/webcomunicasolutions/claude-telegram-hook)
- Telegram bot chats are cloud chats (client-server encryption, stored on Telegram's servers), not end-to-end encrypted. — [Telegram FAQ](https://telegram.org/faq)
- Telegram account takeover defence: enable two-step verification (password in addition to the SMS code) and never share login codes. — [Telegram FAQ](https://telegram.org/faq)
- Webhook authenticity on Telegram is via the `secret_token` header; Slack Socket Mode payloads need no signature check because the socket is pre-authenticated. — [Bot API](https://core.telegram.org/bots/api); [Slack: Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/)
- ntfy has no sender identity on open topics: "the topic is essentially a password". — [ntfy: Publishing](https://docs.ntfy.sh/publish/)

### Inferences
- Responder authentication: check `callback_query.from.id` (and `message.from.id` for text) against a single stored user id, and ignore everything else silently. Capture that id through a pairing step initiated from the PC (a one-time code typed into the bot), mirroring the pairing flow the official plugin uses, rather than trusting the first `/start`.
- Bot-token threat model: the token lets its holder read updates and send as the bot, and stealing updates from the real daemon (the 409 behaviour shows only one poller wins). It does not let the holder forge a callback from the user's account. So token theft mainly enables denial of service and disclosure of prompts, while Telegram account theft enables approving commands. Both matter.
- Per-request tokens: put a random opaque id (at least 64 bits) in `callback_data`, mapped locally to {session, request, allowed actions, expiry, used flag}. Mark it used atomically on first answer; reject unknown, expired or used ids; never encode the command or decision semantics in a form that could be replayed against a different request. An HMAC is unnecessary when the id is a random lookup key held only by the PC, but is useful if a stateless relay must validate callbacks.
- Cross-session misrouting: bind the id to the session and to the exact tool-call fingerprint (hash of tool name + input); if the pending request has changed since the message was sent, treat the tap as stale.
- Content minimisation: send tool name, a short truncated summary and the project name, not full tool input; redact obvious secret patterns; offer a "show more" button that reveals detail on demand (the official plugin has a "See more" button per the tutorials). Everything sent is retained in the provider's cloud history.
- Risk tiering: allow remote approval only for an allowlisted class (file edits, test runs), require the local terminal for destructive or network-exfiltrating commands, and never offer a remote "always allow" for shell.
- Token storage: the daemon is stdlib-only, so the OS keychains (Windows Credential Manager/DPAPI, macOS Keychain, libsecret) are reachable only by shelling out or `ctypes`; the pragmatic baseline is a file under the user's config directory with user-only permissions (`0600` on POSIX; an ACL restricted to the user on Windows), excluded from git, with the token revocable through BotFather. This matches the repo rule against committing anything holding tokens.
- Fail safe: on timeout, expiry or any transport error, the hook should fall back to the normal local prompt (or deny), never auto-approve; and hooks must still exit 0 within the hook timeout.

### Gaps
- Anthropic's own Channels documentation and plugin source were not fetched; all Channels details are from third-party tutorials, and one source (quasa.io) contradicts the others by saying permissions cannot be granted remotely (likely describing pre-relay behaviour).
- No authoritative source fetched on OS keychain usage from Python without third-party packages.
- No published incident data found on approval-bot compromise.

## Routing design patterns in existing approval bots

### Takeaway
Existing Claude Code approval bots converge on the same shape: a hook blocks on a pending request, the bot posts a message with inline buttons carrying a short id, and a callback (or a reply to that message) resolves the matching request and edits the message. First-answer-wins between phone and terminal is the established behaviour.

### Cited Findings
- `jsayubi/ccgram`: uses a `PermissionRequest` hook; buttons are Allow / Deny / Always / Defer; "the bot writes a response file, and the hook reads it and returns the decision to Claude" (file-based rendezvous between bot process and hook process). — [jsayubi/ccgram](https://github.com/jsayubi/ccgram)
- `Seraphli/tg-cli`: registers several hooks including `PermissionRequest`; offers Allow / Deny / Always Allow. — [Seraphli/tg-cli](https://github.com/Seraphli/tg-cli)
- `webcomunicasolutions/claude-telegram-hook`: a Bash `PreToolUse` hook with a smart filter; inline-button approve/reject; falls back to the terminal prompt. — [webcomunicasolutions/claude-telegram-hook](https://github.com/webcomunicasolutions/claude-telegram-hook)
- `Nickqiaoo/chatcode`: no hooks; uses the Claude Code SDK's `canUseTool` callback to send the request to Telegram and wait for an inline-keyboard answer. — [Nickqiaoo/chatcode](https://github.com/Nickqiaoo/chatcode)
- `TayMcQuaya/Claude-Telegram-Bridge`: Python `telegram_approver.py` permission hook with inline-button approval. — [TayMcQuaya/Claude-Telegram-Bridge](https://github.com/TayMcQuaya/Claude-Telegram-Bridge)
- Official plugin behaviour (third-party description): approval prompts arrive with See more / Allow / Deny buttons, or can be answered by text reply; terminal and remote answers race and the first wins. — [cc-telegram-channel-tutorial](https://github.com/cversek/cc-telegram-channel-tutorial); [nazt gist comparing the plugin](https://gist.github.com/nazt/fe520be13c0f6d340ab74ec7de728209)
- There is an open request for richer inline-keyboard confirmations in the official plugin. — [anthropics/claude-plugins-official issue #837](https://github.com/anthropics/claude-plugins-official/issues/837)
- Primitives available for routing on Telegram: `callback_data` (1-64 bytes), `message_thread_id` (topic per session, including in private chats), `ForceReply` (makes the user's next message a reply to a specific bot message), `DisabledButton`, and message editing. — [Bot API](https://core.telegram.org/bots/api); [Changelog](https://core.telegram.org/bots/api-changelog)

### Inferences
- A workable routing scheme with four layers, strongest first: (1) correlation id in `callback_data` for button taps; (2) `reply_to_message.message_id` -> request map for free text (send the prompt with ForceReply or have the "Type answer" button trigger a ForceReply message, so the reply is unambiguous even with many pending requests); (3) `message_thread_id` -> session map so un-threaded text in a topic goes to that session's oldest pending request; (4) reject or ask when ambiguous.
- Process model that fits this repo: because only one process may call `getUpdates`, a single long-lived local poller per PC must own the bot connection, and short-lived hook processes rendezvous with it through files or a localhost socket (ccgram's response-file approach shows this works). Hooks must not each poll Telegram.
- Stale and double answers: keep request state as pending -> answered | expired | superseded (answered in terminal). On any terminal state, edit the message to show the outcome and remove or disable the keyboard (10.3 `DisabledButton`), and answer late taps with a short `answerCallbackQuery` notice such as "already answered" rather than an error. Because late `answerCallbackQuery` can fail with "query is too old", treat that failure as non-fatal.
- Update offsets should be persisted so a daemon restart neither replays an old Approve (double answer) nor drops one; replayed callbacks are harmless if ids are single-use.
- One topic per session scales visually to many concurrent requests better than a flat chat; topic creation counts against rate limits, so create lazily and reuse per project/session.

### Gaps
- I did not read the source code of the listed projects; descriptions are from their READMEs/search summaries.
- No write-up found that documents expiry timeouts or correlation-id formats used in practice.

## Latency, reliability and total cost for a single user

### Takeaway
No vendor publishes delivery-latency guarantees for any of these channels, so only qualitative ranking is supportable: native messenger apps with long polling (Telegram) and Slack/Discord sockets are "seconds" paths; ntfy on Android with instant delivery is comparable; FCM-dependent paths and iOS web push have documented delay or loss modes. Telegram, Tailscale and a Cloudflare free-tier relay all cost nothing for one user.

### Cited Findings
- Telegram long polling returns as soon as an update is available within the `timeout` window; undelivered updates are retained up to 24 hours, so a PC that was asleep still receives a tap made while it was offline. — [Bot API](https://core.telegram.org/bots/api)
- Telegram throttles at about 1 message/second per chat and 20/minute per group. — [Bots FAQ](https://core.telegram.org/bots/faq)
- ntfy on Android without instant delivery relies on FCM and "can be delayed by minutes or hours"; on iOS, notifications sometimes fail to arrive until the subscription is re-added. — [ntfy: Phone apps](https://docs.ntfy.sh/subscribe/phone/); [ntfy: Known issues](https://docs.ntfy.sh/known-issues/)
- ntfy caches messages only for "a couple of hours", so a subscriber offline longer than that misses replies. — [ntfy: Subscribe API](https://docs.ntfy.sh/subscribe/api/)
- Slack Socket Mode connections are recycled every few hours, with as little as about 10 s warning or none. — [Slack: Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/)
- Discord requires the first response to an interaction within 3 seconds. — [Discord: Receiving and Responding](https://docs.discord.com/developers/interactions/receiving-and-responding)
- Pushover emergency priority re-alerts every 30 s or more for up to 3 hours until acknowledged; 10,000 messages/month free of per-message charge. — [Pushover API](https://pushover.net/api)
- Costs: Tailscale Personal is free (6 users, non-commercial); Cloudflare Workers free plan is $0 with 100,000 requests/day, paid from $5/month; Cloudflare Zero Trust is $0 under 50 users; ngrok free is limited to 1 endpoint and 1 GB/month; ntfy.sh paid tiers are roughly $5-25/month (secondary); WhatsApp charges per delivered message. — [Tailscale pricing](https://tailscale.com/pricing/); [Cloudflare Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/); [Cloudflare Zero Trust plans](https://www.cloudflare.com/plans/sase-zero-trust.md); [ngrok licensing FAQ](https://ngrok.com/docs/guides/licensing/); [toolradar](https://toolradar.com/tools/ntfy/pricing); [Meta pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing)

### Inferences
- Summary matrix (qualitative; "stdlib" = PC side needs only Python standard library and outbound HTTPS):

| Channel | Buttons | Free text | Per-session grouping | Stdlib, no relay | iOS and Android | E2E encrypted | Cost |
|---|---|---|---|---|---|---|---|
| Telegram bot | Yes (inline, coloured) | Yes (reply / ForceReply) | Topics, incl. private chat | Yes (long poll) | Both, native app | No | Free |
| Slack | Yes (Block Kit) | Yes (modals, threads) | Threads | No (WebSocket) | Both | No | Free plan, 90-day history |
| Discord | Yes (components) | Yes (modals) | Threads | No (WebSocket or public endpoint) | Both | No | Free |
| ntfy | Up to 3, via HTTP action | No | Topics | Yes (HTTP stream; reply via second topic) | Android good, iOS weaker | No (self-host possible) | Free / self-host / about $5+ |
| Pushover | Acknowledge only | No | No | Yes (receipt polling) | Both | No | Free quota; licence price not verified |
| WhatsApp Cloud API | Yes | Yes | No | No (needs webhook) | Both | Business API is not a private E2E channel to you alone (not verified) | Per message |
| Signal (signal-cli) | No | Yes | No | No (Java 25) | Both | Yes | Free |
| Email | Links only | Yes | Threads | Yes (smtplib/imaplib) | Both | No | Free |
| PWA + Web Push | Android yes; iOS no | Yes (in page) | Custom UI | No (needs relay for push crypto and hosting) | iOS needs Home Screen install | Possible if you build it | Free tier possible |

- Expected end-to-end latency for the Telegram path is dominated by the phone's push delivery and the human; the PC-side legs (HTTPS send, long-poll return) are sub-second to a few seconds on a normal connection. I have no measurement to cite.
- For "works on a fresh machine with only Python, low maintenance, both phone platforms, many concurrent requests", Telegram with one bot per PC, a private chat with topics, single-use callback ids and a strict user-id allowlist is the best-supported option; ntfy is the fallback if avoiding Telegram, and a Workers relay plus PWA is the option if content confidentiality or a custom UI outweighs simplicity.
- Anthropic's own Channels feature already covers Telegram/Discord approval for subscription-authenticated sessions; a custom build is justified mainly by multi-account/multi-PC routing, stdlib-only constraints, API-key sessions, or tighter content control.

### Gaps
- No vendor SLA or independent measurement of push latency or loss for Telegram, Slack, Discord, ntfy or iOS/Android web push was found; all latency statements are qualitative.
- Pushover licence price, VPS prices, and Twilio SMS prices were not verified this session.
- Telegram availability by country/network (some networks block it) was not researched.
