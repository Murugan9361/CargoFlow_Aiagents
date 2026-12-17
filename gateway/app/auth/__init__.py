import hmac

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from cargoflow_shared.auth import InvalidTokenError, create_token, decode_token

from app.config import Settings

router = APIRouter(prefix="/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request) -> TokenResponse:
    s: Settings = request.app.state.settings
    email_ok = hmac.compare_digest(body.email.strip().lower().encode(), s.admin_email.lower().encode())
    password_ok = hmac.compare_digest(body.password.encode(), s.admin_password.get_secret_value().encode())
    if not (email_ok and password_ok):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect")
    return TokenResponse(
        access_token=create_token(s.admin_email, s.jwt_secret.get_secret_value(), s.jwt_ttl_minutes)
    )


def current_user(
    request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)
) -> str:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is None:
        raise unauthorized
    try:
        claims = decode_token(credentials.credentials, request.app.state.settings.jwt_secret.get_secret_value())
    except InvalidTokenError:
        raise unauthorized from None
    return str(claims["sub"])
