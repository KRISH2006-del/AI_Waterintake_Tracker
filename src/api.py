from fastapi import FastAPI, HTTPException, Header, Depends, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, EmailStr
from pathlib import Path
from typing import Optional
from src.agent import WaterIntakeAgent
from src.database import (
    register_user,
    authenticate_user,
    log_water_intake,
    get_daily_intake,
    get_intake_entries,
    get_daily_summary,
    get_user_profile,
    get_user_reminder_setting,
    set_user_profile,
    update_user_email,
    get_user_email,
    delete_intake_entry,
    create_session_token,
    verify_session_token,
    update_intake_entry,
    delete_intake_entries,
    get_hydration_analytics,
    import_intake_records,
    delete_user_account,
    save_push_subscription,
    delete_push_subscription,
)
from src.notifier import send_hydration_email, email_reminder_manager
from src.logger import log_message
from src.push_notifications import get_public_key, is_allowed_push_endpoint

app = FastAPI(title="HydroPulse AI - API", version="2.0")
agent = WaterIntakeAgent()

import os

_cors_origins_env = os.getenv("CORS_ORIGINS", "http://localhost,http://127.0.0.1")
_cors_origins = [origin.strip() for origin in _cors_origins_env.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=r"https://.*\.streamlit\.app",
    allow_methods=["*"],
    allow_headers=["*"],
)

def require_user(authorization: str | None = Header(default=None)) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Bearer authentication is required")
    token = authorization.split(" ", 1)[1].strip()
    username = verify_session_token(token)
    if not username:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    return username

def require_matching_user(request_user_id: str, authenticated_user: str) -> None:
    if request_user_id.strip().lower() != authenticated_user:
        raise HTTPException(status_code=403, detail="Access denied for this user")

class AuthRequest(BaseModel):
    username: str
    password: str
    email: Optional[str] = None
    daily_goal_ml: Optional[int] = 2500
    weight_kg: Optional[float] = None
    activity_level: Optional[str] = "Moderate"
    timezone: Optional[str] = Field(default=None, max_length=64)

class LoginRequest(BaseModel):
    username: str
    password: str
    timezone: Optional[str] = Field(default=None, max_length=64)

class WaterIntakeRequest(BaseModel):
    user_id: str
    intake_ml: int = Field(gt=0, description="Amount of liquid consumed in ml")
    beverage_type: Optional[str] = Field(default="Water", description="Type of beverage")
    timestamp: Optional[str] = None
    client_entry_id: Optional[str] = Field(default=None, min_length=1, max_length=80)
    notes: Optional[str] = Field(default=None, max_length=500)

class UserProfileRequest(BaseModel):
    user_id: str
    daily_goal_ml: int = Field(default=2500, gt=0)
    weight_kg: Optional[float] = None
    activity_level: Optional[str] = "Moderate"
    email: Optional[str] = None
    age: Optional[int] = None
    height_cm: Optional[float] = None
    climate: Optional[str] = "Temperate"
    exercise_minutes: Optional[int] = 0
    health_notes: Optional[str] = None
    timezone: Optional[str] = Field(default=None, max_length=64)
    display_unit: Optional[str] = Field(default=None, pattern="^(ml|L|oz)$")

class DeleteAccountRequest(BaseModel):
    password: str

class EmailReminderRequest(BaseModel):
    user_id: str
    email: str
    inactivity_hours: Optional[float] = 2.0

class UpdateIntakeRequest(BaseModel):
    intake_ml: int = Field(gt=0)
    beverage_type: str = "Water"
    timestamp: str
    notes: Optional[str] = Field(default=None, max_length=500)

class BulkDeleteRequest(BaseModel):
    entry_ids: list[int]

class HealthImportEntry(BaseModel):
    intake_ml: int = Field(gt=0)
    timestamp: str
    beverage_type: Optional[str] = "Water"
    client_entry_id: Optional[str] = Field(default=None, min_length=1, max_length=80)
    notes: Optional[str] = Field(default=None, max_length=500)

class HealthImportRequest(BaseModel):
    provider: str
    entries: list[HealthImportEntry]

class PushSubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=256)
    auth: str = Field(min_length=1, max_length=128)

class PushSubscriptionRequest(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2048)
    keys: PushSubscriptionKeys

class PushUnsubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2048)

@app.get("/health")
async def health_endpoint():
    return {"status": "healthy", "service": "HydroPulse AI"}

@app.post("/auth/register")
async def register_endpoint(request: AuthRequest):
    success, msg = register_user(
        username=request.username,
        password=request.password,
        email=request.email,
        daily_goal_ml=request.daily_goal_ml or 2500,
        weight_kg=request.weight_kg,
        activity_level=request.activity_level or "Moderate",
        timezone_name=request.timezone,
    )
    if not success:
        raise HTTPException(status_code=400, detail=msg)
    username = request.username.strip().lower()
    return {
        "status": "success",
        "message": msg,
        "username": username,
        "email": request.email,
        "access_token": create_session_token(username),
        "token_type": "bearer",
    }

@app.post("/auth/login")
async def login_endpoint(request: LoginRequest):
    valid = authenticate_user(request.username, request.password)
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    username = request.username.strip().lower()
    profile = get_user_profile(username)
    if not profile.get("timezone") and request.timezone:
        try:
            set_user_profile(
                username,
                int(profile.get("daily_goal_ml") or 2500),
                profile.get("weight_kg"),
                profile.get("activity_level") or "Moderate",
                profile.get("age"),
                profile.get("height_cm"),
                profile.get("climate") or "Temperate",
                int(profile.get("exercise_minutes") or 0),
                profile.get("health_notes") or "",
                request.timezone,
                profile.get("display_unit", "ml"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "success",
        "message": "Authenticated",
        "username": username,
        "access_token": create_session_token(username),
        "token_type": "bearer",
    }

@app.post("/log-intake/")
async def log_water_intake_endpoint(request: WaterIntakeRequest, authenticated_user: str = Depends(require_user)):
    require_matching_user(request.user_id, authenticated_user)
    try:
        entry_id = log_water_intake(
            request.user_id,
            request.intake_ml,
            beverage_type=request.beverage_type,
            custom_timestamp=request.timestamp,
            client_entry_id=request.client_entry_id,
            notes=request.notes or "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    profile = get_user_profile(request.user_id)
    daily_goal = profile.get("daily_goal_ml", 2500)
    today_total = get_daily_intake(request.user_id)
    
    analysis = agent.analyze_intake(
        intake_ml=request.intake_ml,
        total_daily_ml=today_total,
        daily_goal_ml=daily_goal,
        display_unit=profile.get("display_unit", "ml"),
        timezone_name=profile.get("timezone") or "UTC",
    )
    
    log_message(f"Logged {request.intake_ml} ml ({request.beverage_type}) for user {request.user_id}. Today total: {today_total} ml")
    
    return {
        "status": "success",
        "entry_id": entry_id,
        "user_id": request.user_id,
        "logged_ml": request.intake_ml,
        "beverage_type": request.beverage_type,
        "notes": request.notes or "",
        "today_total_ml": today_total,
        "daily_goal_ml": daily_goal,
        "progress_percentage": round((today_total / daily_goal) * 100, 1) if daily_goal > 0 else 100,
        "analysis": analysis
    }

@app.get("/today/{user_id}")
async def get_today_endpoint(
    user_id: str,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    profile = get_user_profile(user_id)
    daily_goal = int(profile.get("daily_goal_ml") or 2500)
    today_total = get_daily_intake(user_id)
    return {
        "user_id": user_id,
        "today_total_ml": today_total,
        "daily_goal_ml": daily_goal,
        "remaining_ml": max(0, daily_goal - today_total),
        "progress_percentage": round((today_total / daily_goal) * 100, 1)
        if daily_goal > 0
        else 100,
    }

@app.get("/summary/{user_id}")
async def get_daily_summary_endpoint(user_id: str, authenticated_user: str = Depends(require_user)):
    require_matching_user(user_id, authenticated_user)
    profile = get_user_profile(user_id)
    daily_goal = profile.get("daily_goal_ml", 2500)
    today_total = get_daily_intake(user_id)
    history_7d = get_daily_summary(user_id, days=7)
    
    analysis = agent.analyze_intake(
        intake_ml=0,
        total_daily_ml=today_total,
        daily_goal_ml=daily_goal,
        display_unit=profile.get("display_unit", "ml"),
        timezone_name=profile.get("timezone") or "UTC",
    )
    
    return {
        "user_id": user_id,
        "email": profile.get("email", ""),
        "today_total_ml": today_total,
        "daily_goal_ml": daily_goal,
        "remaining_ml": max(0, daily_goal - today_total),
        "progress_percentage": round((today_total / daily_goal) * 100, 1) if daily_goal > 0 else 100,
        "last_7_days": [{"date": row[0], "total_ml": row[1]} for row in history_7d],
        "current_ai_analysis": analysis
    }

@app.get("/history/{user_id}")
async def get_intake_history_endpoint(
    user_id: str,
    limit: int = Query(default=50, ge=1, le=5000),
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    beverage: str = "",
    min_ml: Optional[int] = Query(default=None, ge=0),
    max_ml: Optional[int] = Query(default=None, ge=0),
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    try:
        history = get_intake_entries(
            user_id,
            start_date=start_date,
            end_date=end_date,
            beverage_query=beverage,
            min_ml=min_ml,
            max_ml=max_ml,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_message(f"Retrieved {len(history)} history records for user {user_id}")
    return {
        "user_id": user_id,
        "count": len(history),
        "history": history,
    }

@app.post("/profile/")
async def update_profile_endpoint(
    profile_data: UserProfileRequest,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(profile_data.user_id, authenticated_user)
    current_profile = get_user_profile(profile_data.user_id)
    try:
        set_user_profile(
            user_id=profile_data.user_id,
            daily_goal_ml=profile_data.daily_goal_ml,
            weight_kg=profile_data.weight_kg,
            activity_level=profile_data.activity_level,
            age=profile_data.age,
            height_cm=profile_data.height_cm,
            climate=profile_data.climate or "Temperate",
            exercise_minutes=profile_data.exercise_minutes or 0,
            health_notes=profile_data.health_notes or "",
            timezone_name=profile_data.timezone or current_profile["timezone"],
            display_unit=profile_data.display_unit or current_profile["display_unit"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if profile_data.email is not None:
        update_user_email(profile_data.user_id, profile_data.email)
        
    log_message(f"Updated profile for user {profile_data.user_id}")
    return {"status": "success", "profile": get_user_profile(profile_data.user_id)}

@app.get("/profile/{user_id}")
async def get_profile_endpoint(user_id: str, authenticated_user: str = Depends(require_user)):
    require_matching_user(user_id, authenticated_user)
    return get_user_profile(user_id)

@app.post("/reminders/send-test")
async def send_test_reminder_endpoint(
    user_id: str,
    email: str,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    success, msg = send_hydration_email(
        user_id=user_id,
        to_email=email,
        message="This is a test hydration reminder from HydroPulse AI."
    )
    return {"success": success, "message": msg}

@app.get("/reminders/settings/{user_id}")
async def get_reminder_settings_endpoint(
    user_id: str,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    return get_user_reminder_setting(user_id)

@app.delete("/intake/{user_id}/{entry_id}")
async def delete_entry_endpoint(
    user_id: str,
    entry_id: int,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    success = delete_intake_entry(entry_id, user_id)
    if not success:
        raise HTTPException(status_code=404, detail="Entry not found or does not belong to user")
    return {"status": "success", "message": f"Entry {entry_id} deleted"}

@app.patch("/intake/{user_id}/{entry_id}")
async def update_entry_endpoint(
    user_id: str,
    entry_id: int,
    update: UpdateIntakeRequest,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    success = update_intake_entry(
        entry_id,
        user_id,
        update.intake_ml,
        update.beverage_type,
        update.timestamp,
        update.notes,
    )
    if not success:
        raise HTTPException(status_code=404, detail="Entry not found or does not belong to user")
    return {"status": "success", "entry_id": entry_id}

@app.post("/intake/{user_id}/bulk-delete")
async def bulk_delete_entries_endpoint(
    user_id: str,
    request: BulkDeleteRequest,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    deleted = delete_intake_entries(request.entry_ids, user_id)
    return {"status": "success", "deleted": deleted}

@app.get("/analytics/{user_id}")
async def analytics_endpoint(
    user_id: str,
    days: int = 30,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    if days < 1 or days > 365:
        raise HTTPException(status_code=400, detail="days must be between 1 and 365")
    return {"user_id": user_id, **get_hydration_analytics(user_id, days)}

@app.post("/integrations/{user_id}/import")
async def import_health_entries(
    user_id: str,
    request: HealthImportRequest,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    provider = request.provider.strip().lower()
    if provider not in {"apple_health", "google_health", "android_health_connect", "csv"}:
        raise HTTPException(status_code=400, detail="Unsupported health provider")
    try:
        result = import_intake_records(
            user_id,
            [
                {
                    "intake_ml": entry.intake_ml,
                    "beverage_type": entry.beverage_type,
                    "timestamp": entry.timestamp,
                    "client_entry_id": entry.client_entry_id,
                    "notes": entry.notes,
                }
                for entry in request.entries
            ],
        )
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "success", "provider": provider, **result}

@app.get("/push/vapid-public-key")
async def get_push_vapid_public_key():
    public_key = get_public_key()
    return {"configured": public_key is not None, "public_key": public_key}

@app.post("/push/subscriptions")
async def create_push_subscription(
    request: PushSubscriptionRequest,
    authenticated_user: str = Depends(require_user),
):
    if get_public_key() is None:
        raise HTTPException(
            status_code=503,
            detail="Background push is not configured on this server.",
        )
    if not is_allowed_push_endpoint(request.endpoint):
        raise HTTPException(
            status_code=400,
            detail="Push subscription endpoint is not a supported browser push service.",
        )
    save_push_subscription(
        authenticated_user,
        request.endpoint,
        request.keys.p256dh,
        request.keys.auth,
    )
    return {"status": "success"}

@app.delete("/push/subscriptions")
async def remove_push_subscription(
    request: PushUnsubscribeRequest,
    authenticated_user: str = Depends(require_user),
):
    deleted = delete_push_subscription(authenticated_user, request.endpoint)
    return {"status": "success", "deleted": deleted}

@app.delete("/account/{user_id}")
async def delete_account_endpoint(
    user_id: str,
    request: DeleteAccountRequest,
    authenticated_user: str = Depends(require_user),
):
    require_matching_user(user_id, authenticated_user)
    if not authenticate_user(user_id, request.password):
        raise HTTPException(status_code=401, detail="Password confirmation failed")
    if not delete_user_account(user_id):
        raise HTTPException(status_code=404, detail="Account not found")
    email_reminder_manager.stop_for_user(user_id)
    return {"status": "success", "message": "Account and associated data deleted"}

app.mount(
    "/mobile",
    StaticFiles(directory=Path(__file__).resolve().parent.parent / "static" / "mobile", html=True),
    name="mobile",
)
