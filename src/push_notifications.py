import json
import os
from urllib.parse import urlsplit
from dotenv import load_dotenv

load_dotenv()


def get_vapid_configuration() -> dict:
    return {
        "public_key": os.getenv("VAPID_PUBLIC_KEY", "").strip(),
        "private_key": os.getenv("VAPID_PRIVATE_KEY", "").strip(),
        "claims_email": os.getenv("VAPID_CLAIMS_EMAIL", "").strip(),
    }


def get_public_key() -> str | None:
    config = get_vapid_configuration()
    if not all(config.values()):
        return None
    return config["public_key"]

def is_allowed_push_endpoint(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
    ):
        return False
    hostname = parsed.hostname.lower().rstrip(".")
    allowed_hosts = {
        "fcm.googleapis.com",
        "push.services.mozilla.com",
        "notify.windows.com",
        "push.apple.com",
        "push.opera.com",
    }
    return hostname in allowed_hosts or any(
        hostname.endswith(f".{host}")
        for host in allowed_hosts
        if host != "fcm.googleapis.com"
    )

def send_push_notification(subscription: dict, title: str, body: str) -> None:
    config = get_vapid_configuration()
    if not all(config.values()):
        raise RuntimeError("Web Push VAPID configuration is incomplete.")

    from pywebpush import webpush

    webpush(
        subscription_info={
            "endpoint": subscription["endpoint"],
            "keys": {
                "p256dh": subscription["p256dh"],
                "auth": subscription["auth"],
            },
        },
        data=json.dumps(
            {"title": title, "body": body, "url": "/mobile/"},
            separators=(",", ":"),
        ),
        vapid_private_key=config["private_key"],
        vapid_claims={"sub": f"mailto:{config['claims_email']}"},
        ttl=86400,
    )


def is_expired_subscription_error(error: Exception) -> bool:
    response = getattr(error, "response", None)
    return getattr(response, "status_code", None) in {404, 410}
