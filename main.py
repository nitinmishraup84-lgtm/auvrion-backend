import os
import shutil
import sqlite3
import uuid
from typing import List
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import razorpay

from video_engine import clone_reel, auto_trending_edit

app = FastAPI(title="AUVRION AI Video Engine API")

# Mobile app se connect karne ke liye CORS allow karein
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = "uploads"
OUTPUT_DIR = "outputs"
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Rendered videos ko download/stream karne ke liye static mount
app.mount("/outputs", StaticFiles(directory=OUTPUT_DIR), name="outputs")

# Razorpay Test Keys (Jab live karein to apni Razorpay dashboard keys daalein)
RAZORPAY_KEY_ID = "rzp_test_YourTestKeyHere"
RAZORPAY_KEY_SECRET = "YourTestSecretHere"
razorpay_client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))

# ---------------- DATABASE SETUP ----------------
def init_db():
    conn = sqlite3.connect("auvrion.db")
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            name TEXT,
            plan TEXT DEFAULT 'FREE',
            clones_left INTEGER DEFAULT 4
        )
    """)
    conn.commit()
    conn.close()

init_db()

def get_or_create_user(user_id: str, name: str = "Creator"):
    conn = sqlite3.connect("auvrion.db")
    c = conn.cursor()
    c.execute("SELECT user_id, name, plan, clones_left FROM users WHERE user_id = ?", (user_id,))
    row = c.fetchone()
    if not row:
        c.execute(
            "INSERT INTO users (user_id, name, plan, clones_left) VALUES (?, ?, 'FREE', 4)",
            (user_id, name)
        )
        conn.commit()
        row = (user_id, name, "FREE", 4)
    conn.close()
    return {"user_id": row[0], "name": row[1], "plan": row[2], "clones_left": row[3]}

def get_quality_for_plan(plan: str):
    if plan == "PRO":
        return "4k"
    elif plan == "ADVANCE":
        return "1080p"
    return "720p"

# ---------------- API ENDPOINTS ----------------

@app.get("/user/{user_id}")
def fetch_user_profile(user_id: str, name: str = "Creator"):
    """User ka current plan aur bache hue clones batata hai."""
    return get_or_create_user(user_id, name)
class AuthRequest(BaseModel):
    email: str
    name: str = "Creator"

@app.post("/auth/login")
def login_or_signup(req: AuthRequest):
    user_id = req.email.strip().lower()
    if not user_id or "@" not in user_id:
        raise HTTPException(status_code=400, detail="Valid email address daalein.")
    return get_or_create_user(user_id, req.name.strip() or "Creator")

class UpgradeRequest(BaseModel):
    user_id: str
    item_type: str      # 'ADVANCE_99', 'PRO_199', ya 'EXTRA_CLONES'
    extra_count: int = 0

@app.post("/create-order")
def create_payment_order(req: UpgradeRequest):
    """Razorpay payment order banata hai (₹99, ₹199, ya Extra Clones ke liye)."""
    if req.item_type == "ADVANCE_99":
        amount_inr = 99
    elif req.item_type == "PRO_199":
        amount_inr = 199
    elif req.item_type == "EXTRA_CLONES":
        if req.extra_count < 1:
            raise HTTPException(status_code=400, detail="Kam se kam 1 clone select karein")
        amount_inr = req.extra_count * 10  # ₹10 per extra clone
    else:
        raise HTTPException(status_code=400, detail="Invalid plan selected")

    # Test mode response (Bina real Razorpay keys ke bhi app test karne ke liye)
    if "YourTestKeyHere" in RAZORPAY_KEY_ID:
        return {
            "mode": "TEST_SIMULATION",
            "order_id": f"order_test_{uuid.uuid4().hex[:8]}",
            "amount": amount_inr * 100,
            "currency": "INR"
        }

    order = razorpay_client.order.create({
        "amount": amount_inr * 100,
        "currency": "INR",
        "payment_capture": 1
    })
    return order

@app.post("/confirm-upgrade")
def confirm_upgrade(req: UpgradeRequest):
    """Payment successful hone par user ke account mein plan/clones add karta hai."""
    user = get_or_create_user(req.user_id)
    conn = sqlite3.connect("auvrion.db")
    c = conn.cursor()

    if req.item_type == "ADVANCE_99":
        new_clones = user["clones_left"] + 12
        c.execute("UPDATE users SET plan = 'ADVANCE', clones_left = ? WHERE user_id = ?", (new_clones, req.user_id))
    elif req.item_type == "PRO_199":
        new_clones = user["clones_left"] + 18
        c.execute("UPDATE users SET plan = 'PRO', clones_left = ? WHERE user_id = ?", (new_clones, req.user_id))
    elif req.item_type == "EXTRA_CLONES":
        new_clones = user["clones_left"] + req.extra_count
        c.execute("UPDATE users SET clones_left = ? WHERE user_id = ?", (new_clones, req.user_id))

    conn.commit()
    conn.close()
    return get_or_create_user(req.user_id)

@app.post("/api/clone-reel")
async def api_clone_reel(
    user_id: str = Form(...),
    reference_reel: UploadFile = File(...),
    raw_clips: List[UploadFile] = File(...)
):
    """1 Reference Reel + 3-4 Raw Clips -> Cloned Reel"""
    user = get_or_create_user(user_id)
    if user["clones_left"] <= 0:
        raise HTTPException(status_code=403, detail="Aapke clones khatam ho gaye hain! Plan upgrade karein ya extra clones kharidein.")

    if len(raw_clips) < 2 or len(raw_clips) > 5:
        raise HTTPException(status_code=400, detail="Kripya 2 se 5 raw camera clips upload karein.")

    job_id = uuid.uuid4().hex[:10]
    ref_path = os.path.join(UPLOAD_DIR, f"{job_id}_ref.mp4")
    raw_paths = []

    try:
        # Reference reel save karein
        with open(ref_path, "wb") as f:
            shutil.copyfileobj(reference_reel.file, f)

        # Raw clips save karein
        for idx, clip in enumerate(raw_clips):
            p = os.path.join(UPLOAD_DIR, f"{job_id}_raw_{idx}.mp4")
            with open(p, "wb") as f:
                shutil.copyfileobj(clip.file, f)
            raw_paths.append(p)

        output_filename = f"AUVRION_CLONE_{job_id}.mp4"
        output_path = os.path.join(OUTPUT_DIR, output_filename)
        quality = get_quality_for_plan(user["plan"])

        # Video Engine run karein
        clone_reel(ref_path, raw_paths, output_path, quality=quality)

        # 1 Clone credit minus karein
        conn = sqlite3.connect("auvrion.db")
        c = conn.cursor()
        c.execute("UPDATE users SET clones_left = clones_left - 1 WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()

        updated_user = get_or_create_user(user_id)
        return {
            "status": "success",
            "video_url": f"/outputs/{output_filename}",
            "clones_left": updated_user["clones_left"],
            "quality": quality
        }
    finally:
        # Storage bachane ke liye temporary uploads turant delete karein
        if os.path.exists(ref_path):
            os.remove(ref_path)
        for p in raw_paths:
            if os.path.exists(p):
                os.remove(p)

@app.post("/api/auto-edit")
async def api_auto_edit(
    user_id: str = Form(...),
    preset: str = Form("BEAT_MIX"),
    raw_video: UploadFile = File(...)
):
    user = get_or_create_user(user_id)
    if user["clones_left"] <= 0:
        raise HTTPException(status_code=403, detail="Credits khatam ho gaye hain! Plan upgrade karein.")

    job_id = uuid.uuid4().hex[:10]
    raw_path = os.path.join(UPLOAD_DIR, f"{job_id}_single.mp4")

    try:
        with open(raw_path, "wb") as f:
            shutil.copyfileobj(raw_video.file, f)

        output_filename = f"AUVRION_{preset}_{job_id}.mp4"
        output_path = os.path.join(OUTPUT_DIR, output_filename)
        quality = get_quality_for_plan(user["plan"])

        auto_trending_edit(raw_path, output_path, quality=quality, preset=preset)

        conn = sqlite3.connect("auvrion.db")
        c = conn.cursor()
        c.execute("UPDATE users SET clones_left = clones_left - 1 WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()

        updated_user = get_or_create_user(user_id)
        return {
            "status": "success",
            "video_url": f"/outputs/{output_filename}",
            "clones_left": updated_user["clones_left"],
            "quality": quality
        }
    finally:
        if os.path.exists(raw_path):
            os.remove(raw_path)