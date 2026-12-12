"""Obtain an app access token from PayPal's fixed sandbox OAuth endpoint."""
import base64
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from paypal_agent.adapters.invoices import NoRedirect


def sandbox_token():
    # Explicit process credentials also support callers with a pre-issued token.
    if os.getenv("PAYPAL_SANDBOX_ACCESS_TOKEN"):
        return os.environ["PAYPAL_SANDBOX_ACCESS_TOKEN"]
    try:
        from dotenv import load_dotenv
    except ImportError:
        pass
    else:
        load_dotenv(Path(".env"), override=False)
    client = os.getenv("PAYPAL_SANDBOX_CLIENT_ID")
    secret = os.getenv("PAYPAL_SANDBOX_CLIENT_SECRET")
    if not (client and secret):
        token = os.getenv("PAYPAL_SANDBOX_ACCESS_TOKEN")
        if token:
            return token
        raise ValueError("Configure the PayPal sandbox client ID and secret in .env.")
    auth = base64.b64encode(f"{client}:{secret}".encode()).decode()
    request = Request("https://api-m.sandbox.paypal.com/v1/oauth2/token",
                      data=b"grant_type=client_credentials",
                      headers={"Authorization": "Basic " + auth,
                               "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            result = json.loads(response.read(65536))
    except HTTPError as exc:
        raise ValueError(f"PayPal sandbox authentication failed (HTTP {exc.code}).") from None
    except (TimeoutError, URLError) as exc:
        reason = getattr(exc, "reason", exc)
        code = getattr(reason, "winerror", None)
        detail = f" (Windows socket error {code})" if code else ""
        raise ValueError(f"The chat server could not reach PayPal sandbox{detail}. "
                         "Check its outbound HTTPS access, then retry.") from exc
    except ValueError as exc:
        raise ValueError("PayPal sandbox returned an unreadable authentication response.") from exc
    token = result.get("access_token") if isinstance(result, dict) else None
    if not isinstance(token, str) or not token:
        raise ValueError("PayPal sandbox returned no access token.")
    return token
