from flask import Flask, render_template, request, redirect, url_for, session, flash, send_from_directory
import uuid
import sqlite3
from flask_mail import Mail, Message
import sqlite3, os
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
from PIL import Image
import torch
from PIL import Image
import numpy as np
import cv2
from torchvision import transforms
from torchvision.models import resnet50, ResNet50_Weights
from datetime import datetime

# --- AI Setup for Cleanliness Detection ---
import torch
import clip
from PIL import Image

# ✅ Load CLIP model once globally
device = "cuda" if torch.cuda.is_available() else "cpu"
clip_model, preprocess = clip.load("ViT-B/32", device=device)
print("✅ CLIP model loaded successfully!")

# ✅ Define cleaning-related keywords (for logs / fallback)
CLEAN_KEYWORDS = [
    "broom", "mop", "trash", "garbage", "clean",
    "dustbin", "sweeping", "recycle", "road cleaning",
    "waste collection", "mopping floor", "picking up litter"
]

# === App Setup ===
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'database.db')
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
ALLOWED_EXT = {'png', 'jpg', 'jpeg', 'gif', 'mp4', 'mov', 'webm'}
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

app = Flask(__name__)
app.secret_key = 'replace_with_a_strong_secret_here'
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# === Gmail SMTP Setup (update with your credentials) ===
app.config.update(
    MAIL_SERVER='smtp.gmail.com',
    MAIL_PORT=587,
    MAIL_USE_TLS=True,
    MAIL_USERNAME='your_email@gmail.com',       # <-- Replace
    MAIL_PASSWORD='your_app_password',          # <-- Replace (App password)
    MAIL_DEFAULT_SENDER=('SwachhSankalp', 'your_email@gmail.com')
)
mail = Mail(app)

# === Database Helpers ===
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()

    # Users table (now includes points)
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT,
        email TEXT UNIQUE,
        username TEXT UNIQUE,
        password TEXT,
        city TEXT,
        country TEXT,
        phone TEXT,
        points INTEGER DEFAULT 0,
        is_admin INTEGER DEFAULT 0
    )''')

    # Proofs table
    c.execute('''CREATE TABLE IF NOT EXISTS proofs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        description TEXT,
        media_filename TEXT,
        media_type TEXT,
        auto_score REAL DEFAULT 0,
        approved INTEGER DEFAULT 0,
        notify_user INTEGER DEFAULT 0,
        timestamp DATETIME
    )''')

   

    # Rewards and redemptions
    c.execute('''CREATE TABLE IF NOT EXISTS rewards (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        proof_id INTEGER,
        points_awarded INTEGER,
        timestamp DATETIME
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS redemptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        reward_name TEXT,
        points_redeemed INTEGER,
        timestamp DATETIME
    )''')

    conn.commit()

    # create default admin if not exists
    c.execute("SELECT id FROM users WHERE username = 'admin'")
    if not c.fetchone():
        c.execute("INSERT INTO users (name, email, username, password, points, is_admin) VALUES (?, ?, ?, ?, ?, ?)",
                  ('Administrator', 'admin@local', 'admin', generate_password_hash('admin123'), 0, 1))
        conn.commit()

    conn.close()

    def add_reset_token_column():
        conn = get_db()
        c = conn.cursor()
        try:
            c.execute("ALTER TABLE users ADD COLUMN reset_token TEXT;")
            conn.commit()
            print("✅ reset_token column added")
        except Exception as e:
            print("⚠️ Column may already exist:", e)
        conn.close()

    add_reset_token_column()

    def add_missing_user_columns():
        conn = get_db()
        c = conn.cursor()
        columns_to_add = [
            ("city", "TEXT"),
            ("country", "TEXT"),
            ("phone", "TEXT"),
            ("points", "INTEGER DEFAULT 0"),
            ("is_admin", "INTEGER DEFAULT 0")
        ]

        for column, coltype in columns_to_add:
            try:
                c.execute(f"ALTER TABLE users ADD COLUMN {column} {coltype}")
                conn.commit()
                print(f"✅ Added missing column: {column}")
            except:
                pass  # Column already exists — ignore

        conn.close()

    add_missing_user_columns()

init_db()

# === Utility ===
def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXT

def send_email(to, subject, body):
    try:
        msg = Message(subject=subject, recipients=[to], body=body)
        mail.send(msg)
        return True
    except Exception as e:
        app.logger.error(f"email send failed: {e}")
        return False

# === Routes ===

# ✅ AI Cleanliness Detection (Simple Keyword Logic for Now)
def verify_cleanliness_image(filepath):
    """
    Uses OpenAI CLIP to verify whether an uploaded image
    is related to cleanliness activities (e.g., sweeping, mopping, garbage, etc.)
    and rejects unrelated content like selfies, documents, diagrams, etc.
    """
    import torch
    import clip
    from PIL import Image

    try:
        # --- Setup model only once per app run ---
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model, preprocess = clip.load("ViT-B/32", device=device)

        # --- Load and preprocess the uploaded image ---
        image = preprocess(Image.open(filepath)).unsqueeze(0).to(device)

        # --- Define prompts for CLIP comparison ---
        cleaning_prompts = [
            "a person cleaning a street",
            "a person sweeping the floor",
            "a person mopping the floor",
            "a broom and garbage on the ground",
            "a person collecting waste or trash",
            "a dustbin or trash can",
            "garbage being thrown away",
            "a road being cleaned",
            "people cleaning with brooms",
            "cleaning activity outdoors",
            "a waste collection scene",
            "someone removing litter",
        ]

        non_cleaning_prompts = [
            "a selfie or portrait of a person",
            "a certificate or document",
            "a flowchart or diagram",
            "a laptop or computer screen",
            "a classroom or office",
            "a logo or badge",
            "a cat or dog",
            "a flower or garden",
            "a scenic landscape",
            "a poster or printed paper",
        ]

        all_prompts = cleaning_prompts + non_cleaning_prompts
        text_tokens = clip.tokenize(all_prompts).to(device)

        # --- Compute image-text similarity ---
        with torch.no_grad():
            image_features = model.encode_image(image)
            text_features = model.encode_text(text_tokens)
            similarities = (image_features @ text_features.T).squeeze(0)

        # --- Compute the best match ---
        best_idx = similarities.argmax().item()
        best_label = all_prompts[best_idx]
        best_score = similarities[best_idx].item()

        print(f"🧠 CLIP detected: '{best_label}' (score={best_score:.3f})")

        # --- Compute separate cleaning vs non-cleaning scores ---
        cleaning_score = max(similarities[:len(cleaning_prompts)]).item()
        non_cleaning_score = max(similarities[len(cleaning_prompts):]).item()

        print(f"Cleaning score: {cleaning_score:.3f} | Non-cleaning score: {non_cleaning_score:.3f}")

        # --- Decision rule ---
        # Must be at least 0.10 higher than non-cleaning to approve
        if cleaning_score > non_cleaning_score + 0.10:
            print("✅ Accepted: Cleaning-related image")
            return True
        else:
            print("🚫 Rejected: Not cleaning-related")
            return False

    except Exception as e:
        print("❌ CLIP verification error:", e)
        return False



@app.context_processor
def inject_user_points():
    """Makes user_points available in templates (0 if not logged in)."""
    if session.get('user_id'):
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT points FROM users WHERE id = ?", (session['user_id'],))
        row = c.fetchone()
        conn.close()
        return {'user_points': row['points'] if row else 0}
    return {'user_points': 0}

@app.route('/')
def home():
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        SELECT proofs.*, users.username
        FROM proofs JOIN users ON proofs.user_id = users.id
        WHERE approved = 1
        ORDER BY timestamp DESC
        LIMIT 8
    """)
    proofs = c.fetchall()
    conn.close()
    return render_template('index.html', proofs=proofs)

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('name')
        email = request.form.get('email')
        username = request.form.get('username')
        password = request.form.get('password')
        city = request.form.get('city')
        country = request.form.get('country')
        phone = request.form.get('phone')

        if not (name and email and username and password and city and country and phone):
            flash('⚠️ Please fill in all fields before submitting.', 'error')
            return redirect(url_for('register'))

        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE username = ? OR email = ?", (username, email))
        if c.fetchone():
            conn.close()
            flash('❌ Username or Email already exists. Please try logging in.', 'error')
            return redirect(url_for('register'))

        hashed_pw = generate_password_hash(password)
        c.execute("""INSERT INTO users
                     (name, email, username, password, city, country, phone, points, is_admin)
                     VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)""",
                  (name, email, username, hashed_pw, city, country, phone))
        conn.commit()
        conn.close()
        flash('✅ Registration successful! You can now log in.', 'success')
        return redirect(url_for('login'))

    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')

        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE username = ?", (username,))
        user = c.fetchone()

        # --- Check if user exists ---
        if user is None:
            conn.close()
            flash('⚠️ No account found with that username. Please register first.', 'error')
            return redirect(url_for('login'))

        # --- Validate password ---
        if not check_password_hash(user['password'], password):
            conn.close()
            flash('❌ Incorrect password. Please try again.', 'error')
            return redirect(url_for('login'))

        # --- Set session values ---
        session['user_id'] = user['id']
        session['username'] = user['username']
        session['is_admin'] = True if user['is_admin'] == 1 else False

        # --- Check for approved proofs ---
        c.execute("SELECT COUNT(*) AS count FROM proofs WHERE user_id = ? AND approved = 1", (user['id'],))
        approved_count = c.fetchone()['count']
        conn.close()

        # --- Show points notification if user has approvals ---
        # if approved_count > 0:
        #     flash("🎉 Congratulations! One or more of your cleaning proofs have been approved — you’ve earned points!", "success")

        # --- Final flash message ---
        flash(f'👋 Welcome back, {user["username"]}!', 'success')

        # --- Redirect based on role ---
        if session['is_admin']:
            return redirect(url_for('admin_panel'))
        else:
            return redirect(url_for('dashboard'))

    return render_template('login.html')


# ---- FORGOT PASSWORD ----
@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form['email']

        conn = sqlite3.connect('database.db')
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE email=?", (email,))
        user = c.fetchone()

        if user:
            token = str(uuid.uuid4())
            c.execute("UPDATE users SET reset_token=? WHERE email=?", (token, email))
            conn.commit()

            reset_link = url_for('reset_password', token=token, _external=True)
            flash(f"Reset link has been sent! (Testing link below)\n{reset_link}", "info")

        else:
            flash("Email not found!", "danger")

        conn.close()
        return redirect(url_for('forgot_password'))

    return render_template('forgot_password.html')

# ---- RESET PASSWORD ----
@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT email FROM users WHERE reset_token=?", (token,))
    user = c.fetchone()

    if not user:
        flash("Invalid or expired reset link!", "danger")
        conn.close()
        return redirect(url_for('login'))

    if request.method == 'POST':
        new_password = request.form['password']
        c.execute("UPDATE users SET password=?, reset_token=NULL WHERE reset_token=?", (new_password, token))
        conn.commit()
        conn.close()

        flash("Password reset successful! Please login.", "success")
        return redirect(url_for('login'))

    conn.close()
    return render_template('reset_password.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'info')
    return redirect(url_for('home'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        flash('Please log in first.', 'error')
        return redirect(url_for('login'))

    conn = get_db()
    c = conn.cursor()

    # Fetch user info
    c.execute("SELECT * FROM users WHERE id = ?", (session['user_id'],))
    user = c.fetchone()

    # ✅ Check how many newly approved proofs the user has
    c.execute("""
        SELECT COUNT(*) AS new_approvals
        FROM proofs
        WHERE user_id = ? AND approved = 1 AND notify_user = 1
    """, (session['user_id'],))
    new_approvals = c.fetchone()['new_approvals']

    # ✅ Custom congratulation message depending on count
    if new_approvals > 0:
        if new_approvals == 1:
            flash("🎉 Congratulations! Your cleaning proof has been approved — you’ve earned +10 points!", "success")
        else:
            flash(f"🎉 Great job! {new_approvals} of your cleaning proofs were approved — you’ve earned {new_approvals * 10} points!", "success")

        # Mark them as notified (so message won't repeat)
        c.execute("""
            UPDATE proofs
            SET notify_user = 0
            WHERE user_id = ? AND notify_user = 1
        """, (session['user_id'],))
        conn.commit()

    # Fetch all proofs & rewards
    c.execute("SELECT * FROM proofs WHERE user_id = ? ORDER BY timestamp DESC", (session['user_id'],))
    proofs = c.fetchall()

    c.execute("SELECT * FROM rewards WHERE user_id = ? ORDER BY timestamp DESC", (session['user_id'],))
    rewards = c.fetchall()

    conn.close()

    return render_template('dashboard.html', user=user, proofs=proofs, rewards=rewards)

# --- Single upload route (no duplicates) ---
@app.route('/upload', methods=['GET', 'POST'])
def upload():
    if 'user_id' not in session:
        flash('Please log in to upload your proof.', 'warning')
        return redirect(url_for('login'))

    conn = get_db()
    c = conn.cursor()

    if request.method == 'POST':
        description = request.form.get('description', '').strip()
        file = request.files.get('media')

        if not file or file.filename == '':
            flash('⚠️ Please select a file to upload.', 'error')
            conn.close()
            return redirect(url_for('upload'))

        if not allowed_file(file.filename):
            flash('⚠️ Invalid file type. Please upload an image or video.', 'error')
            conn.close()
            return redirect(url_for('upload'))

        # ✅ Generate unique filename
        filename = secure_filename(datetime.now().strftime('%Y%m%d%H%M%S_') + file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)

        try:
            file.save(filepath)
        except Exception as e:
            app.logger.error(f"File save failed: {e}")
            flash('⚠️ Failed to save file.', 'error')
            conn.close()
            return redirect(url_for('upload'))

        ext = filename.rsplit('.', 1)[1].lower()
        media_type = 'video' if ext in ('mp4', 'mov', 'avi', 'webm') else 'image'

        # ✅ Video proof check — minimum 3 seconds required
        if media_type == 'video':
            import cv2
            cap = cv2.VideoCapture(filepath)
            fps = cap.get(cv2.CAP_PROP_FPS)
            frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            duration = frames / fps if fps > 0 else 0
            cap.release()

            if duration < 3:
                os.remove(filepath)
                flash("🚫 Video must be at least 3 seconds showing cleaning action!", "error")
                return redirect(url_for('upload'))

        # ✅ Cleanliness Verification before saving
        if media_type == 'image':
            print("Checking cleanliness for:", filepath)  # Debug log

            if not verify_cleanliness_image(filepath):
                os.remove(filepath)
                flash("🚫 AI could not detect cleaning action. Upload real cleaning proof (broom, garbage, dustbin, sweeping etc.)", "error")
                conn.close()
                return redirect(url_for('upload'))

        # ✅ Insert proof — no points yet
        c.execute("""
            INSERT INTO proofs (user_id, description, media_filename, media_type, approved, timestamp)
            VALUES (?, ?, ?, ?, 0, ?)
        """, (session['user_id'], description, filename, media_type, datetime.now()))
        conn.commit()
        conn.close()

        flash('✅ Proof uploaded successfully! Waiting for admin approval.', 'success')
        return redirect(url_for('dashboard'))

    # === GET method: show recent uploads ===
    c.execute("""
        SELECT proofs.*, users.username
        FROM proofs JOIN users ON proofs.user_id = users.id
        ORDER BY timestamp DESC LIMIT 8
    """)
    proofs = c.fetchall()
    conn.close()

    return render_template('upload.html', proofs=proofs)



# Delete proof (only uploader or admin)
@app.route('/delete/<int:proof_id>', methods=['POST'])
def delete_proof(proof_id):
    if 'user_id' not in session:
        flash('Please log in first.', 'error')
        return redirect(url_for('login'))

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT media_filename, user_id FROM proofs WHERE id = ?", (proof_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        flash('Proof not found.', 'error')
        return redirect(request.referrer or url_for('gallery'))

    owner_id = row['user_id']
    # Allow delete if current user is owner or admin
    if owner_id != session['user_id'] and not session.get('is_admin'):
        conn.close()
        flash('You are not authorized to delete this proof.', 'error')
        return redirect(request.referrer or url_for('gallery'))

    # Delete file from disk
    try:
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], row['media_filename'])
        if os.path.exists(file_path):
            os.remove(file_path)
    except Exception as e:
        app.logger.warning(f"Failed to remove file: {e}")

    # Deduct points if deleted by the uploader
    if owner_id == session['user_id']:
        c.execute("UPDATE users SET points = MAX(points - 10, 0) WHERE id = ?", (owner_id,))

    # Delete DB record
    c.execute("DELETE FROM proofs WHERE id = ?", (proof_id,))
    conn.commit()
    conn.close()

    flash('✅ Proof deleted successfully.', 'success')
    return redirect(request.referrer or url_for('dashboard'))


@app.route('/gallery')
def gallery():
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        SELECT proofs.*, users.username
        FROM proofs JOIN users ON proofs.user_id = users.id
        WHERE approved = 1
        ORDER BY timestamp DESC
    """)
    proofs = c.fetchall()
    conn.close()
    return render_template('gallery.html', proofs=proofs)

@app.route('/leaderboard')
def leaderboard():
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT username, points FROM users ORDER BY points DESC LIMIT 20")
    users = c.fetchall()
    conn.close()
    return render_template('leaderboard.html', users=users)

@app.route('/uploads/<path:filename>')
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

@app.route('/redeem', methods=['GET', 'POST'])
def redeem():
    if 'user_id' not in session:
        flash('Please login to redeem your rewards.', 'error')
        return redirect(url_for('login'))

    conn = get_db()
    c = conn.cursor()

    if request.method == 'POST':
        reward_name = request.form.get('reward_name')
        points_needed = int(request.form.get('points_needed', 0))

        c.execute("SELECT points FROM users WHERE id = ?", (session['user_id'],))
        user = c.fetchone()

        if user and user['points'] >= points_needed:
            c.execute("UPDATE users SET points = points - ? WHERE id = ?", (points_needed, session['user_id']))
            c.execute("INSERT INTO redemptions (user_id, reward_name, points_redeemed, timestamp) VALUES (?, ?, ?, ?)",
                      (session['user_id'], reward_name, points_needed, datetime.now()))
            conn.commit()
            flash(f'🎉 You redeemed "{reward_name}" for {points_needed} points!', 'success')
        else:
            flash('⚠️ Not enough points to redeem this reward.', 'error')

        conn.close()
        return redirect(url_for('redeem'))

    rewards = [
        {'name': 'Eco Kit', 'points': 100},
        {'name': 'Partner Coupon', 'points': 200},
        {'name': 'Community Badge', 'points': 500}
    ]

    conn.close()
    return render_template('rewards.html', rewards=rewards)

@app.route("/admin", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]

        if username == "admin" and password == "admin123":
            session["is_admin"] = True
            return redirect(url_for("admin_panel"))

        return render_template("admin.html", error="Invalid admin credentials")

    return render_template("admin.html")

@app.route('/admin_panel')
def admin_panel():
    if 'user_id' not in session or not session.get('is_admin'):
        return redirect(url_for('login'))

    conn = get_db()
    c = conn.cursor()
    c.execute("""
        SELECT proofs.*, users.username
        FROM proofs JOIN users ON proofs.user_id = users.id
        WHERE approved = 0
    """)
    proofs = c.fetchall()
    conn.close()

    return render_template("admin_panel.html", proofs=proofs)

@app.route('/approve_proof/<int:proof_id>', methods=['POST'])
def approve_proof(proof_id):
    if not session.get('is_admin'):
        flash("Unauthorized access.", "error")
        return redirect(url_for('login'))

    conn = get_db()
    c = conn.cursor()

    # Fetch proof and user
    c.execute("SELECT * FROM proofs WHERE id = ?", (proof_id,))
    proof = c.fetchone()
    if not proof:
        flash("Proof not found.", "error")
        conn.close()
        return redirect(url_for('admin_panel'))

    user_id = proof['user_id']

    # ✅ Approve proof and mark for user notification
    c.execute("UPDATE proofs SET approved = 1, notify_user = 1 WHERE id = ?", (proof_id,))

    # ✅ Add points
    c.execute("UPDATE users SET points = points + 10 WHERE id = ?", (user_id,))

    # ✅ Log reward
    c.execute("""
        INSERT INTO rewards (user_id, proof_id, points_awarded, timestamp)
        VALUES (?, ?, ?, ?)
    """, (user_id, proof_id, 10, datetime.now()))

    conn.commit()
    conn.close()

    flash("✅ Proof approved and user rewarded +10 points.", "success")
    return redirect(url_for('admin_panel'))



@app.route('/reject_proof/<int:proof_id>', methods=['POST'])
def reject_proof(proof_id):
    if 'user_id' not in session or not session.get('is_admin'):
        return redirect(url_for('login'))

    conn = get_db()
    c = conn.cursor()

    # Optionally log the rejection (for admin history)
    c.execute("SELECT user_id FROM proofs WHERE id = ?", (proof_id,))
    proof = c.fetchone()

    if proof:
        user_id = proof['user_id']
        # No points awarded — simply remove the proof
        c.execute("DELETE FROM proofs WHERE id = ?", (proof_id,))

        # Optional: record the rejection in a separate table (if you want audit logs)
        # c.execute("""
        #     INSERT INTO rejections (user_id, proof_id, timestamp)
        #     VALUES (?, ?, datetime('now'))
        # """, (user_id, proof_id))

        conn.commit()
        flash("❌ Proof rejected and removed successfully.", "info")
    else:
        flash("⚠️ Proof not found or already deleted.", "warning")

    conn.close()
    return redirect(url_for('admin_panel'))

# === Run App ===
if __name__ == '__main__':
    app.run(debug=True)
