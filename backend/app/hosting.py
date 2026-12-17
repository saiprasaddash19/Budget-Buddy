"""What differs between running on your own computer and on Vercel."""

import os
import time

from fastapi import Request

# On Vercel the code only runs while a request is being answered, in several copies at once.
ON_VERCEL = bool(os.getenv("VERCEL"))


def set_time_zone() -> None:
    """Vercel's clock is in UTC, which would start each day and month hours late or early.
    TIME_ZONE uses the POSIX form, where the sign is reversed: IST-5:30 is five and a half hours ahead."""
    zone = os.getenv("TIME_ZONE") or ("IST-5:30" if ON_VERCEL else "")
    if zone and hasattr(time, "tzset"):  # not on Windows
        os.environ["TZ"] = zone
        time.tzset()


def setting(name: str) -> str:
    """An environment variable without what is easily pasted along with it on Vercel: quotes, spaces or its own name."""
    return os.getenv(name, "").strip().removeprefix(name + "=").strip().strip("\"'").strip()


def client_ip(request: Request) -> str:
    """The visitor's address. Vercel sets this header itself, so it can be trusted there but nowhere else."""
    if ON_VERCEL and request.headers.get("x-real-ip"):
        return request.headers["x-real-ip"]
    return request.client.host if request.client else ""
