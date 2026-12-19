import csv
import io
import os
import secrets
from contextlib import asynccontextmanager
from enum import Enum
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import (
    Column, Integer, MetaData, String, Table, create_engine, delete, insert,
    select, update,
)
from sqlalchemy.exc import IntegrityError

BASE_DIR = Path(__file__).parent


# ---------- Database ----------
def get_db_url() -> str:
    """Render gives DATABASE_URL (Postgres). Locally we fall back to SQLite."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        return f"sqlite:///{BASE_DIR / 'players.db'}"
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


engine = create_engine(get_db_url(), pool_pre_ping=True)
metadata = MetaData()

players = Table(
    "players",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("full_name", String(80), nullable=False),
    Column("age", Integer, nullable=False),
    Column("city", String(60), nullable=False),
    Column("phone", String(10), nullable=False, unique=True),
    Column("role", String(20), nullable=False),
    Column("batting_style", String(60)),
    Column("bowling_style", String(60)),
    Column("experience_years", Integer, nullable=False, default=0),
    Column("status", String(20), nullable=False, default="registered"),
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    metadata.create_all(engine)
    yield


app = FastAPI(title="हरेकरवाडी प्रीमियर लीग", lifespan=lifespan)


# ---------- Admin password ----------
security = HTTPBasic()


def require_admin(credentials: HTTPBasicCredentials = Depends(security)):
    password = os.environ.get("ADMIN_PASSWORD")
    if not password:
        raise HTTPException(503, "ADMIN_PASSWORD सेट केलेला नाही")
    user_ok = secrets.compare_digest(credentials.username.encode(), b"admin")
    pass_ok = secrets.compare_digest(credentials.password.encode(), password.encode())
    if not (user_ok and pass_ok):
        raise HTTPException(
            401, "चुकीचा पासवर्ड", headers={"WWW-Authenticate": 'Basic realm="admin"'}
        )


# ---------- Schemas ----------
class Role(str, Enum):
    batsman = "Batsman"
    bowler = "Bowler"
    all_rounder = "All-rounder"
    wicket_keeper = "Wicket-keeper"


ROLE_MR = {
    "Batsman": "फलंदाज",
    "Bowler": "गोलंदाज",
    "All-rounder": "अष्टपैलू",
    "Wicket-keeper": "यष्टिरक्षक",
}
STATUS_MR = {"registered": "नोंदणीकृत", "sold": "विकला गेला", "unsold": "न विकलेला"}


class PlayerIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=80)
    age: int = Field(ge=14, le=50)
    city: str = Field(min_length=2, max_length=60)
    phone: str
    role: Role
    batting_style: Optional[str] = Field(default=None, max_length=60)
    bowling_style: Optional[str] = Field(default=None, max_length=60)
    experience_years: int = Field(ge=0, le=40, default=0)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, v: str) -> str:
        digits = "".join(ch for ch in v if ch.isdigit())
        if len(digits) != 10:
            raise ValueError("फोन नंबर १० अंकी असावा")
        return digits


class PlayerOut(PlayerIn):
    id: int
    status: str


class StatusUpdate(BaseModel):
    status: str = Field(pattern="^(registered|sold|unsold)$")


# ---------- Public API (anyone can register) ----------
@app.post("/api/players", status_code=201)
def register_player(player: PlayerIn):
    data = player.model_dump(mode="json")
    try:
        with engine.begin() as conn:
            conn.execute(insert(players).values(**data))
    except IntegrityError:
        raise HTTPException(409, "या फोन नंबरचा खेळाडू आधीच नोंदवलेला आहे")
    return {"ok": True}


# ---------- Admin API (password required) ----------
@app.get("/api/players", response_model=List[PlayerOut], dependencies=[Depends(require_admin)])
def list_players(role: Optional[Role] = None, status: Optional[str] = None):
    q = select(players).order_by(players.c.id.desc())
    if role:
        q = q.where(players.c.role == role.value)
    if status:
        q = q.where(players.c.status == status)
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(q)]


@app.get("/api/export.csv", dependencies=[Depends(require_admin)])
def export_csv():
    with engine.connect() as conn:
        rows = conn.execute(select(players).order_by(players.c.id)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["क्र.", "नाव", "वय", "वाडी", "फोन", "भूमिका", "फलंदाजी शैली",
                "गोलंदाजी शैली", "अनुभव (वर्षे)", "स्थिती"])
    for r in rows:
        w.writerow([r.id, r.full_name, r.age, r.city, r.phone,
                    ROLE_MR.get(r.role, r.role), r.batting_style or "",
                    r.bowling_style or "", r.experience_years,
                    STATUS_MR.get(r.status, r.status)])
    # utf-8-sig so Excel shows Marathi correctly
    return Response(
        buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="players.csv"'},
    )


@app.patch("/api/players/{player_id}/status", response_model=PlayerOut,
           dependencies=[Depends(require_admin)])
def update_status(player_id: int, body: StatusUpdate):
    with engine.begin() as conn:
        res = conn.execute(
            update(players).where(players.c.id == player_id).values(status=body.status)
        )
        if res.rowcount == 0:
            raise HTTPException(404, "खेळाडू सापडला नाही")
        row = conn.execute(select(players).where(players.c.id == player_id)).first()
    return dict(row._mapping)


@app.delete("/api/players/{player_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_player(player_id: int):
    with engine.begin() as conn:
        res = conn.execute(delete(players).where(players.c.id == player_id))
    if res.rowcount == 0:
        raise HTTPException(404, "खेळाडू सापडला नाही")


# ---------- Pages ----------
@app.get("/admin", include_in_schema=False, dependencies=[Depends(require_admin)])
def admin_page():
    return FileResponse(BASE_DIR / "private" / "admin.html")


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")
