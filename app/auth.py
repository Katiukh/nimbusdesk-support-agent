import os
from secrets import compare_digest

from fastapi import Depends, HTTPException
from fastapi.security import (
    HTTPBearer,
    HTTPAuthorizationCredentials,
)

from app.database import get_identity


security = HTTPBearer(auto_error=False)


def authenticate(
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
        )

    token = credentials.credentials

    for user_id in ("alice", "anton", "olga", "boris"):
        expected = os.getenv(f"{user_id.upper()}_TOKEN")

        if expected and compare_digest(token, expected):
            return get_identity(user_id)

    raise HTTPException(
        status_code=401,
        detail="Invalid token",
    )