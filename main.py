import sqlite3
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "players.db"

app = FastAPI(title="खेळाडू लिलाव")


# ---------- Schemas ----------
class Role(str, Enum):
    batsman = "Batsman"
    bowler = "Bowler"
    all_rounder = "All-rounder"
    wicket_keeper = "Wicket-keeper"


class PlayerIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=80)
    age: int = Field(ge=14, le=50)
    city: str = Field(min_length=2, max_length=60)
    phone: str
    role: Role
    batting_style: Optional[str] = None
    bowling_style: Optional[str] = None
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


# ---------- Database ----------
@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


@app.on_event("startup")
def init_db():
    with db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS players (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                age INTEGER NOT NULL,
                city TEXT NOT NULL,
                phone TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL,
                batting_style TEXT,
                bowling_style TEXT,
                experience_years INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'registered'
            )
            """
        )


# ---------- API ----------
@app.post("/api/players", response_model=PlayerOut, status_code=201)
def register_player(player: PlayerIn):
    data = player.model_dump(mode="json")
    try:
        with db() as conn:
            cur = conn.execute(
                """
                INSERT INTO players (full_name, age, city, phone, role,
                    batting_style, bowling_style, experience_years)
                VALUES (:full_name, :age, :city, :phone, :role,
                    :batting_style, :bowling_style, :experience_years)
                """,
                data,
            )
            row = conn.execute(
                "SELECT * FROM players WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
    except sqlite3.IntegrityError:
        raise HTTPException(409, "या फोन नंबरचा खेळाडू आधीच नोंदवलेला आहे")
    return dict(row)


@app.get("/api/players", response_model=List[PlayerOut])
def list_players(role: Optional[Role] = None, status: Optional[str] = None):
    query, params = "SELECT * FROM players WHERE 1=1", []
    if role:
        query += " AND role = ?"
        params.append(role.value)
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY id DESC"
    with db() as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


@app.get("/api/players/{player_id}", response_model=PlayerOut)
def get_player(player_id: int):
    with db() as conn:
        row = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    if not row:
        raise HTTPException(404, "खेळाडू सापडला नाही")
    return dict(row)


@app.patch("/api/players/{player_id}/status", response_model=PlayerOut)
def update_status(player_id: int, body: StatusUpdate):
    with db() as conn:
        cur = conn.execute(
            "UPDATE players SET status = ? WHERE id = ?", (body.status, player_id)
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "खेळाडू सापडला नाही")
        row = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    return dict(row)


@app.delete("/api/players/{player_id}", status_code=204)
def delete_player(player_id: int):
    with db() as conn:
        cur = conn.execute("DELETE FROM players WHERE id = ?", (player_id,))
    if cur.rowcount == 0:
        raise HTTPException(404, "खेळाडू सापडला नाही")


# ---------- Frontend ----------
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")
