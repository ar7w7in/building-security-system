# Buzzer System — Build & Launch Plan

## Context

This is a phone-based building entry system: a visitor dials a Twilio number, keys in a unit code, and Twilio calls the resident(s) for that unit in priority order. The resident can press a digit to remotely unlock the door (via MQTT to a relay — simulated for now) or press another digit to talk to the visitor first. The project is greenfield (no existing code in this directory) and targets 2–5 buildings for the initial rollout, with production hosted on infrastructure the client provides. Real door-relay hardware is explicitly out of scope for v1 — this build ends at a working MQTT simulator that prints/acks unlock commands, so the call logic can be fully proven before anyone wires it to a physical door strike.

Because the client is non-technical, this plan also enumerates exactly what they need to set up, provide, and pay for — Twilio account and numbers, hosting, resident data, and the legal/safety caveats around replacing a physical building intercom — so nothing blocks a handoff.

## Architecture

| Component | Tech | Purpose |
|---|---|---|
| Telephony | Twilio Voice | Inbound calls, DTMF capture, outbound dial to residents |
| Tunnel (dev only) | ngrok | Local dev exposes the FastAPI server to Twilio's webhooks |
| Logic | Python / FastAPI | Stateless webhook handlers + policy engine |
| DB | PostgreSQL / SQLAlchemy | Buildings, units, residents, grants, audit log |
| Bus | MQTT (Mosquitto) | Decouples logic from relays; simulator today, real hardware later with zero API changes |

Call state travels in webhook URL query params, never in server memory — every handler is a stateless function of the request.

## Data model

```
buildings   id, name, twilio_number (E.164, unique), concierge_number, policy JSONB, address (for E911)
units       id, building_id, label "402", buzzer_code, grants TEXT[]
            UNIQUE (building_id, buzzer_code)
residents   id, unit_id, name, phone_number, call_priority, active
call_events id, call_sid, building_id, unit_id, event_type, payload JSONB, created_at
```

`buzzer_code` lives on `units`, not `residents` — visitors dial an apartment, not a person. `grants` are semantic strings (`["door.main", "elevator.floor.4"]`); the MQTT adapter owns the mapping to real relay channels later.

## Policy (per building)

```json
{
  "code_length": 4,
  "concierge_code": "0000",
  "unlock_digit": "9",
  "talk_digit": "1",
  "ring_timeout": 15,
  "max_failed_codes": 3,
  "unlock_duration_ms": 5000
}
```

Nothing in the codebase hardcodes `0000`, `9`, or `15`. Building isolation comes from the `To` number → `buildings.twilio_number` lookup; an unrecognized `To` is rejected and logged.

## Call flow

Twilio cannot read DTMF on an already-bridged call — digits pass through to the other party. The resident's unlock/talk decision must happen *before* the bridge, via `<Number url="...">`.

```
1. Visitor calls  → /voice/incoming
   <Gather numDigits=code_length action="/voice/code">
2. /voice/code
   - code == concierge_code → <Dial>concierge_number</Dial>
   - unknown code           → increment fail counter, re-prompt or hang up
   - valid code              → resolve unit, goto step 3 with next=1
3. /voice/dial?unit_id=&next=N
   <Dial timeout=ring_timeout answerOnBridge="true"
         action="/voice/dial-status?unit_id=&next=N">
     <Number url="/voice/whisper?unit_id=">RESIDENT_N</Number>
   </Dial>
4. /voice/whisper  (resident's leg only; visitor still hears ringback)
   <Gather numDigits=1 action="/voice/decision?unit_id=">
     <Say>Unit 402 at the front door. Press 9 to unlock, 1 to talk.</Say>
5. /voice/decision
   - unlock_digit → publish MQTT grant, <Say>Door open</Say>, <Hangup>
   - talk_digit   → empty TwiML → legs bridge, they talk
   - timeout      → <Hangup> on that leg, falls through to step 6
6. /voice/dial-status  (DialCallStatus == no-answer | busy | failed)
   - next resident exists → redirect to /voice/dial?next=N+1
   - exhausted            → <Say>Nobody available</Say> or dial concierge
```

`answerOnBridge="true"` is required — without it the visitor hears silence during the whisper, and Twilio starts billing before anyone actually answers. Trade-off accepted for v1: the resident decides unlock *before* talking to the visitor (true "talk then unlock" needs `<Conference>` and is a later enhancement).

## Hardware contract (MQTT simulator for v1)

Publish to `building/{id}/access/request`, QoS 1, **retain=False**:

```json
{"request_id": "uuid", "call_sid": "CA...", "unit": "402",
 "grants": ["door.main", "elevator.floor.4"],
 "duration_ms": 5000, "expires_at": "2026-08-24T14:03:12Z"}
```

- Never retain — a retained unlock replays on every subscriber reconnect (door opens on a Pi reboot).
- A standalone simulator subscriber prints the grant and publishes an ack to `building/{id}/access/status`; the ack is logged.
- When real hardware is added later, it subscribes to the same topic — zero API changes, just a new subscriber with an adapter that enforces `expires_at` and a hard max pulse duration.

## Security (non-negotiable for something that opens a door)

- Validate `X-Twilio-Signature` on every webhook via FastAPI middleware — without it, anyone with the server's public URL can POST `Digits=9` directly.
- Idempotency: key unlocks on `call_sid` (Twilio retries webhooks).
- Rate-limit failed codes per building per hour.
- Treat buzzer codes as directory entries, not security credentials — the real security boundary is a human deciding to press 9. Prefer a per-building concierge code over a global default.
- Every step writes to `call_events` for audit.

## Build phases

1. **Foundation** — Docker Compose (Postgres + Mosquitto), FastAPI skeleton, models, policy loader, seed one building for local dev.
2. **Whisper spike (do first — highest risk)** — Prove `<Number url>` + `<Gather>` + `answerOnBridge` end-to-end on a real phone call with hardcoded values, using ngrok to expose local dev. If this doesn't behave as expected, it changes everything downstream.
3. **Ingestion + auth** — Signature middleware, `/voice/incoming`, code gather, building resolution by `To`, concierge branch, audit log.
4. **Dial chain** — Priority loop via `next=N` in the URL, `/voice/dial-status` fallback, exhaustion handling.
5. **MQTT + simulator** — `paho-mqtt` publisher, standalone subscriber that prints grants and publishes acks.
6. **Harden + multi-building** — Rate limiting, idempotency, admin CRUD for residents, a second and third building with different policies (e.g. different `unlock_digit`/`concierge_code`) to prove the abstraction actually isolates buildings.
7. **Client handoff prep** — provision the 2–5 real Twilio numbers, deploy to the client's VPS, point each number's webhook at production, cut over from ngrok.

## Test harness (build in Phase 1, not last)

Pytest fixtures POST fake Twilio form-encoded payloads at the routes and assert on the returned TwiML — no Twilio account, no ngrok, no cost needed for ~90% of the logic. Real calls are only needed to verify the whisper path (Phase 2) and the final cutover (Phase 7). A second fixture building with different policy values (`unlock_digit: "5"`, `concierge_code: "9999"`) catches any place a rule leaked out of the policy engine.

---

## What the client needs to provide

This is the checklist to hand the client directly — nothing above can go live without these.

### 1. Twilio account (client owns the account and pays Twilio directly)

- Sign up at twilio.com and complete identity/business verification (required before buying numbers or making live calls at volume).
- Add a payment method — Twilio is pay-as-you-go, no big upfront cost.
- **Buy one local voice-capable phone number per building (2–5 numbers for this rollout).** Each number needs an associated physical address for **E911 registration** — the client must supply the real street address of each building.
- From the Twilio Console, retrieve and securely share with the dev team:
  - **Account SID**
  - **Auth Token** (treat like a password — used to validate that webhooks really come from Twilio)
- No SMS/A2P registration is needed for this project (voice-only).
- After each build phase that touches production, the dev team configures each number's **Voice webhook URL** to point at the deployed server — this requires either the client granting the dev team access to the Twilio Console, or the client making the change themselves from written instructions.

**Estimated Twilio cost (5 buildings, light usage):**
| Item | Cost |
|---|---|
| 5 US local numbers | ~$1.15/mo each ≈ $5.75/mo |
| Inbound minutes (visitor → system) | ~$0.0085/min |
| Outbound minutes (system → resident cell) | ~$0.013/min |

Actual usage cost scales with call volume; the above is Twilio's base rate, not a bill estimate.

### 2. Hosting

- **Development/testing (now):** runs locally via Docker Compose on the dev machine, tunneled through ngrok — no client action needed yet.
- **Production:** the **client provides a VPS** (e.g., a DigitalOcean Droplet, AWS Lightsail, or similar — recommend 2GB RAM minimum to comfortably run FastAPI + Postgres + Mosquitto in Docker). The client needs to either:
  - Create the VPS account/server and hand the dev team access (SSH key or login), or
  - Have their IT provider do so.
- A **domain name** pointed at the VPS is strongly recommended over a bare IP (so the Twilio webhook URL is stable and HTTPS-friendly). If the client doesn't already own one, budget ~$12/year.
- HTTPS/TLS certificate — free via Let's Encrypt/Caddy once the domain is set up; no client cost, but DNS access is needed to issue it.

**Estimated hosting cost:** ~$12–20/mo for the VPS + ~$12/yr domain.

### 3. Building & resident data (client must supply, ideally as a spreadsheet)

For each building:
- Building name and physical address (needed for Twilio E911 registration)
- Concierge phone number, if the building has one
- Any policy preferences that should differ from the defaults (unlock digit, code length, ring timeout) — defaults are fine if none specified

For each unit in each building:
- Unit label (e.g. "402")
- Desired buzzer code (or let the system auto-assign)

For each resident:
- Name, unit, phone number, call priority (who gets called first if a unit has multiple residents), active/inactive flag

This is personal contact information — the client should transmit it securely (not over plain email if avoidable) and understand it will be stored in the system's database and audit log.

### 4. Compliance and safety caveats to flag to the client explicitly

- **This system is not a certified emergency/life-safety intercom.** Many jurisdictions have fire code or building code requirements for entry intercoms (especially if this replaces an existing physical unit). The client should confirm with their local fire marshal/building code authority before decommissioning any existing intercom hardware.
- **Accessibility:** an audio-only, DTMF-driven entry flow may not be usable by deaf or hard-of-hearing visitors. The client should consider whether ADA or local equivalent accessibility requirements apply to their building's entry system, and whether a supplementary option (e.g., a text-based or video option) is needed.
- **E911:** because outbound calls go to residents' personal cell phones (not emergency services), this system does not need E911 configured for outbound calls — but the Twilio number itself still requires an address on file per Twilio's regulatory requirements for inbound number provisioning.

---

## Verification (end-to-end)

1. **Unit tests:** `pytest` against the fake-Twilio-payload fixtures — validates policy engine, dial chain, and building isolation without touching Twilio.
2. **Local integration:** `docker compose up` (Postgres + Mosquitto + FastAPI), run the MQTT simulator subscriber in a terminal, confirm unlock events appear when a decision endpoint is hit manually (curl) with the right form fields.
3. **Real call test (Phase 2 and again at cutover):** ngrok tunnel to local dev (or the deployed VPS URL in production), a real Twilio number pointed at `/voice/incoming`, and an actual phone call walked through: enter code → resident phone rings → press 9 → confirm the simulator logs the unlock grant and the ack round-trips.
4. **Multi-building isolation test:** repeat the real call test against a second building's number with a different policy (different unlock digit) to confirm no cross-building leakage.
