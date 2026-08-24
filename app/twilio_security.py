from collections.abc import Callable
from urllib.parse import parse_qsl

from sqlalchemy.orm import Session
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from twilio.request_validator import RequestValidator

from app.audit import record_event
from app.config import Settings


class TwilioSignatureMiddleware:
    """Validate the exact externally visible URL and form body on all voice routes."""

    def __init__(self, app, settings: Settings, session_factory: Callable[[], Session]):
        self.app = app
        self.settings = settings
        self.session_factory = session_factory
        self.validator = RequestValidator(settings.twilio_auth_token)

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or not scope.get("path", "").startswith("/voice/")
            or not self.settings.validate_twilio_signatures
        ):
            await self.app(scope, receive, send)
            return

        messages = []
        body = b""
        more_body = True
        while more_body:
            message = await receive()
            messages.append(message)
            body += message.get("body", b"")
            more_body = message.get("more_body", False)

        headers = Headers(scope=scope)
        signature = headers.get("x-twilio-signature", "")
        query = scope.get("query_string", b"").decode("latin-1")
        url = f"{self.settings.public_base_url}{scope['path']}"
        if query:
            url = f"{url}?{query}"
        params = dict(parse_qsl(body.decode("utf-8"), keep_blank_values=True))

        if not signature or not self.validator.validate(url, params, signature):
            self._audit_rejection(params, scope["path"])
            response = PlainTextResponse("Invalid Twilio signature", status_code=403)
            await response(scope, receive, send)
            return

        index = 0

        async def replay_receive():
            nonlocal index
            if index < len(messages):
                message = messages[index]
                index += 1
                return message
            return {"type": "http.request", "body": b"", "more_body": False}

        await self.app(scope, replay_receive, send)

    def _audit_rejection(self, params: dict[str, str], path: str) -> None:
        try:
            with self.session_factory() as db:
                record_event(
                    db,
                    "signature_rejected",
                    params.get("ParentCallSid") or params.get("CallSid"),
                    payload={"path": path},
                )
                db.commit()
        except Exception:
            # Signature rejection must never turn into a 500 because audit storage is unavailable.
            pass
