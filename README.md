# Building Buzzer

A multi-building phone entry service. Twilio gathers a visitor's unit code, calls active residents in priority order, privately asks the answering resident whether to unlock or talk, and publishes approved access grants over MQTT. The included relay simulator acknowledges grants without controlling real hardware.

## What is implemented

- Stateless FastAPI/TwiML call flow with all state carried in signed callback URLs
- Per-building policy and isolation based on the inbound Twilio `To` number
- Twilio signature validation on every `/voice/*` webhook
- PostgreSQL models for buildings, units, residents, grants, and audit events
- Per-call attempt limits and per-building hourly invalid-code rate limits
- Priority resident failover with concierge fallback
- Idempotent unlock requests, QoS 1 MQTT publishing, `retain=false`, expiry, and acknowledgement logging
- MQTT relay simulator with expiry and hard 30-second pulse checks
- API-key-protected CRUD endpoints under `/admin`
- Three intentionally different demo buildings and a no-cost webhook test suite

The v1 contract ends at the MQTT simulator. It does not operate a real door relay and must not be presented as a certified emergency or life-safety intercom.

For a building whose existing physical entry panel already maps a buzzer code to a Twilio
number, set `direct_forward` to `true` in that building's policy. Incoming panel calls then bridge
directly to the primary resident with the Twilio number as caller ID. No Twilio `<Gather>` or
resident whisper is used, so the resident's DTMF (for example, `9`) passes back to the physical
panel. The buzzer-code-to-phone-number mapping still has to be configured on the physical panel;
this application cannot change the panel's directory.

## Local setup

1. Copy `.env.example` to `.env`. Set a long `ADMIN_API_KEY`. For real Twilio calls, also set `TWILIO_AUTH_TOKEN` and the exact HTTPS `PUBLIC_BASE_URL` exposed by ngrok or your deployment.
2. Start the stack:

   ```bash
   docker compose up --build -d
   docker compose exec api buzzer-seed
   docker compose logs -f api simulator
   ```

3. Point a Twilio voice-capable number's incoming-call webhook to `https://your-host/voice/incoming` using HTTP POST.

The demo records use non-routable `+1 416 555 ...` numbers. Replace every Twilio, concierge, and resident number before a live test. Demo seeding is idempotent and refuses to add fixtures to a non-empty building table.

To change the first building's live test configuration later, run the interactive helper and
press Enter to keep any current value:

```bash
docker compose exec api buzzer-configure-test
```

You can also supply all values without prompts:

```bash
docker compose exec api buzzer-configure-test \
  --twilio-number +14165550100 \
  --resident-number +14165550111 \
  --code 2468
```

Phone numbers must use E.164 format (`+` followed by country code and digits). The test helper
updates the database immediately, so the API does not need to be restarted. If the Twilio number
changes, also configure that number's incoming-call webhook in the Twilio Console.

To simulate someone entering a buzzer code during local development, pass the code to the trigger
command. It uses the configured Twilio number to call that code's resident:

```bash
docker compose exec api buzzer-trigger-test 2468
```

Answer the call and press the configured unlock digit (`9` in the demo). This follows the webhook
and MQTT simulator path without requiring a physical entry panel. `TWILIO_ACCOUNT_SID`,
`TWILIO_AUTH_TOKEN`, and the public HTTPS `PUBLIC_BASE_URL` must be set in the ignored `.env` file.

For direct Python development:

```bash
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env
.venv/bin/pytest
```

## Admin API

Send `X-Admin-Key: <ADMIN_API_KEY>` to all admin routes. CRUD is available for:

- `/admin/buildings`
- `/admin/units`
- `/admin/residents`

Interactive docs are disabled because this API stores resident contact information. Schemas are visible in `/openapi.json`; expose that endpoint only on a trusted network if needed. Phone numbers must be E.164. A unit code must match its building's configured length and cannot equal its concierge code.

## Twilio flow

1. `POST /voice/incoming`
2. `POST /voice/code?building_id=...&attempt=...`
3. `POST /voice/dial?building_id=...&unit_id=...&next=1`
4. `POST /voice/whisper?building_id=...&unit_id=...` on the resident leg
5. `POST /voice/decision?building_id=...&unit_id=...`
6. `POST /voice/dial-status?building_id=...&unit_id=...&next=...`

`PUBLIC_BASE_URL` must match the URL Twilio calls byte-for-byte or signature validation will correctly reject the request. If a TLS reverse proxy rewrites the host or scheme, keep `PUBLIC_BASE_URL` set to the public origin.

## MQTT contract

Approved requests publish to `building/{id}/access/request` with QoS 1 and no retained message:

```json
{
  "request_id": "stable UUID for this call",
  "call_sid": "CA...",
  "unit": "402",
  "grants": ["door.main", "elevator.floor.4"],
  "duration_ms": 5000,
  "expires_at": "2026-08-24T14:03:12Z"
}
```

The simulator publishes its result to `building/{id}/access/status`; the API records the acknowledgement in `call_events`. Real hardware must independently reject expired commands, deduplicate `request_id`, cap pulse duration, use authenticated TLS MQTT, and map semantic grants to locally configured relay channels.

## Production handoff

Before deployment, the client must provide its own Twilio account and one voice-capable number per building, actual building/E911 addresses, resident data via a secure channel, a VPS/domain with DNS access, and written confirmation that local building, fire, privacy, and accessibility obligations were reviewed. Put the API behind HTTPS, use a managed secret store, enable authenticated TLS on MQTT, back up PostgreSQL, restrict the admin API by network as well as API key, and establish an audit-log retention policy.

Real-call verification is still required: use ngrok for the whisper spike, confirm the resident hears the private menu while the visitor hears ringback, test talk and unlock separately, then repeat against a second building whose policy uses different digits.
