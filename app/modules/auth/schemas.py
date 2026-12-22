from pydantic import BaseModel, EmailStr, Field, ConfigDict, field_validator
from typing import Literal


class UserPreferenceCreate(BaseModel):
    market: Literal["NSE", "BSE"] = "NSE"
    timezone: str = "Asia/Kolkata"
    currency: Literal["INR"] = "INR"
    default_timeframe: Literal["1m", "5m", "15m", "1h", "1D"] = "1D"
    theme: Literal["light", "dark", "system"] = "system"
    notifications_enabled: bool = True
    exchanges: list[str] = Field(
        default_factory=lambda: ["NSE", "BSE"]
    )
    segments: list[str] = Field(
        default_factory=lambda: ["Cash", "Futures", "Options"]
    )
    watchlists: list[str] = Field(
        max_length=20,
        default_factory=lambda: ["Nifty 50", "Bank Nifty"]
    )
    alerts: dict[str, bool] = Field(
        default_factory=lambda: {
            "price": True,
            "signal": True,
            "order": True,
        }
    )

    @field_validator("watchlists")
    @classmethod
    def validate_watchlists(cls, values: list[str]) -> list[str]:
        names = [value.strip() for value in values]
        if any(not name or len(name) > 60 for name in names):
            raise ValueError("Watchlist names must contain 1 to 60 characters.")
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError("Watchlist names must be unique.")
        return names


class SignupRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    mobile: str = Field(min_length=10, max_length=15)
    age: int | None = Field(default=None, ge=10, le=120)
    password: str = Field(min_length=8, max_length=128)
    preferences: UserPreferenceCreate = Field(
        default_factory=UserPreferenceCreate
    )


class SignupResponse(BaseModel):
    id: str
    full_name: str
    email: EmailStr
    role: str
    age: int
    mobile: str
    preferences: UserPreferenceCreate

    model_config = ConfigDict(from_attributes=True)

class LoginRequest(BaseModel):
    identifier: str = Field(
        min_length=3,
        max_length=254,
        description="Email address or mobile number"
    )
    password: str = Field(min_length=1, max_length=128)

class LogoutRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int

class RefreshRequest(BaseModel):
    refresh_token: str

class ForgotPasswordRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=254)

class VerifyOTPRequest(BaseModel):
    identifier: str
    otp: str = Field(pattern=r"^\d{6}$")

class ResetPasswordRequest(BaseModel):
    reset_token: str
    new_password: str = Field(min_length=8, max_length=128)
