# Instant push alerts (Telegram / ntfy)

Issue #239. Every crawl ends with **one message per new matching unit** on your phone: the photo,
price, USD/m², the valuation range when the model passed its backtest (#233), the key facts, which
search it matches, and links to the viewer and the source. A flat three agencies publish is one
message. Price cuts on matches push too. The run summary (toast / e-mail) still goes out as before.

Off by default: nothing is sent until `PW_PUSH` names a channel in `.env`. Pick one or both.

## Telegram (photo + caption; free)

1. In Telegram, talk to **@BotFather** → `/newbot` → pick a name. Copy the token it gives you.
2. Open a chat with your new bot and send it any message (a bot can only write to someone who wrote first).
3. In a browser open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `"chat":{"id": ...}`.
4. In `.env`:
   ```
   PW_PUSH=telegram
   PW_TELEGRAM_BOT_TOKEN=<token>
   PW_TELEGRAM_CHAT_ID=<chat id>
   ```

## ntfy (no account; free)

1. Install the ntfy app (Android / iOS) and subscribe to a **long random topic name**, e.g. the output of
   `python -c "import secrets; print('pw-' + secrets.token_urlsafe(16))"`. Anyone who knows the topic
   can read it, so don't use a guessable one (or run your own ntfy server and set `PW_NTFY_TOKEN`).
2. In `.env`:
   ```
   PW_PUSH=ntfy
   PW_NTFY_TOPIC=<topic>
   ```
   Both: `PW_PUSH=telegram,ntfy`.

## Options (`.env`, all optional)

| variable | default | |
|---|---|---|
| `PW_PUSH_PRICE_DROPS` | `1` | push price cuts on matches |
| `PW_PUSH_MIN_DROP_PCT` | `3` | ...of at least this many percent |
| `PW_PUSH_QUIET_HOURS` | (none) | e.g. `23-8`: held, then sent by the first run after 8:00 |
| `PW_PUSH_MAX_PER_RUN` | `10` | more units than this in one run → the best ones, then "and N more" |
| `PW_PUSH_HEARTBEAT` | `0` | `1` = one "still running" message a day; if it doesn't arrive, the laptop didn't run |
| `PW_WEB_URL` | (none) | the viewer's address, for the "Ver" link (else the local app) |

## How it behaves

- Once per unit (Property, #232) and, for cuts, once per unit and price. A unit that leaves your
  searches (sold, price out of range) and comes back pushes again.
- Sites on probation, runs that failed their quality checks or timed out, and listings you
  dismissed never push, same as the summary.
- A send that fails (no network) is retried by the next run; a broken photo link falls back to text.
- Messages go only to your own bot / topic. The photo is a link to the agency's image: it is never
  downloaded or stored.
