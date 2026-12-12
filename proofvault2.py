import streamlit as st
import sqlite3
import hashlib
import datetime
import json
import random
import time
from pathlib import Path
import socket
import platform
import io
import pandas as pd
import plotly.express as px
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image as RLImage
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.units import inch
from PIL import Image
import qrcode

# ---------------------------
# Files + defaults
# ---------------------------
ROOT = Path(".")
LOGO_PNG = ROOT / "logo.png"
LOGO_ICO = ROOT / "logo.ico"
EMBLEM_PNG = ROOT / "emblem.png"
EVIDENCE_DIR = ROOT / "evidence_files"
DB_FILE = "proof_vault.db"

EVIDENCE_DIR.mkdir(exist_ok=True)

POLICE_STATIONS = [
    "Srikakulam", "Amadalavalasa", "Samalakota", "Pedhapuram", "Kakinada",
    "Rajahmundry", "Tuni", "Visakhapatnam", "Vizianagaram", "Anakapalle",
    "Vijayawada", "Guntur", "Ongole", "Nellore", "Tirupati",
    "Chittoor", "Kadapa", "Kurnool", "Anantapur", "Tadpatri"
]

# ---------------------------
# Streamlit config & styling
# ---------------------------
page_icon = str(LOGO_ICO) if LOGO_ICO.exists() else "🔒"
st.set_page_config(page_title="PROOF VAULT", page_icon=page_icon, layout="wide", initial_sidebar_state="collapsed")

st.markdown("""
<style>
body { background-color: #071425; color: #e6eef8; }
.header { font-size: 30px; font-weight:800; color:#7dd3fc; }
.subcap { color: #a7f3d0; font-weight:600; }
.stSidebar { background-color: #052033; color: white; padding: 12px; }
.card { background: linear-gradient(#071b2a, #062034); border: 1px solid #0f3a55; border-radius:10px; padding: 12px; margin-bottom:10px; }
div.stButton > button { background-color:#0b5b8a; color: white; border-radius:8px; padding:8px 14px; font-weight:600; }
.dataframe-container {
    overflow-x: auto;
}
.dataframe-container table {
    width: 100%;
}
</style>
""", unsafe_allow_html=True)

# ---------------------------
# Utilities
# ---------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def now_year():
    return datetime.datetime.now().year

def compute_hash_bytes(b: bytes):
    return hashlib.sha256(b).hexdigest()

def compute_hash_text(s: str):
    return hashlib.sha256(s.encode()).hexdigest()

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "Unknown"

def device_info():
    try:
        return f"{platform.system()} {platform.release()} ({platform.machine()})"
    except Exception:
        return "Unknown"

def make_qr_bytes(text):
    if qrcode is None:
        return None
    try:
        img = qrcode.make(text)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return buf
    except Exception:
        return None

def safe_json_load(s):
    if not s:
        return []
    try:
        return json.loads(s)
    except Exception:
        return []

def safe_row_get(row, key, default=None):
    try:
        if row is None:
            return default
        if key in row.keys():
            val = row[key]
            return val if val is not None else default
        return default
    except Exception:
        return default

# ---------------------------
# Database init + migrations (robust)
# ---------------------------
def get_conn():
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def ensure_column_exists(conn, table, column, col_def):
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    cols = [r["name"] for r in cur.fetchall()]
    if column not in cols:
        try:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")
            conn.commit()
        except Exception:
            pass

def init_db(conn):
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT UNIQUE,
        role TEXT,
        password TEXT,
        locality TEXT,
        aadhaar_masked TEXT
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS reports(
        id TEXT PRIMARY KEY,
        title TEXT,
        description TEXT,
        location TEXT,
        locality TEXT,
        priority TEXT,
        evidence_filename TEXT,
        evidence_hash TEXT,
        status TEXT,
        remarks TEXT,
        reporter TEXT,
        timestamp TEXT,
        reporter_masked_aadhaar TEXT,
        assigned_court TEXT,
        case_type TEXT,
        case_number TEXT,
        case_seq INTEGER,
        source TEXT
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS evidence(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        report_id TEXT,
        filename TEXT,
        filepath TEXT,
        hash TEXT,
        timestamp TEXT
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS blocks(
        idx INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT,
        data TEXT,
        previous_hash TEXT,
        hash TEXT
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS audit_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        report_id TEXT,
        user_id TEXT,
        role TEXT,
        action TEXT,
        ip TEXT,
        device TEXT,
        timestamp TEXT,
        extra TEXT
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS case_sequence(
        id INTEGER PRIMARY KEY CHECK (id = 1),
        seq INTEGER
    )
    """)
    conn.commit()

    cur.execute("SELECT COUNT(*) as cnt FROM case_sequence")
    if cur.fetchone()["cnt"] == 0:
        cur.execute("INSERT INTO case_sequence (id, seq) VALUES (1, 0)")
        conn.commit()

    ensure_column_exists(conn, "reports", "assigned_court", "TEXT")
    ensure_column_exists(conn, "reports", "case_type", "TEXT")
    ensure_column_exists(conn, "reports", "case_number", "TEXT")
    ensure_column_exists(conn, "reports", "case_seq", "INTEGER")
    ensure_column_exists(conn, "reports", "source", "TEXT")

    cur.execute("DELETE FROM users WHERE role IN ('Official', 'Court Representative')")
    demo = []
    for station in POLICE_STATIONS:
        demo.append((station, "Official", f"{station.lower()}@police", station, None))
        demo.append((f"court_{station.lower()}", "Court Representative", f"{station.lower()}_court", station, None))
    for user_id, role, pwd, locality, aad in demo:
        cur.execute("INSERT OR IGNORE INTO users (user_id, role, password, locality, aadhaar_masked) VALUES (?, ?, ?, ?, ?)",
                    (user_id, role, pwd, locality, aad))
    conn.commit()

    cur.execute("SELECT COUNT(*) as bc FROM blocks")
    bc = cur.fetchone()["bc"]
    if bc == 0:
        genesis = {"event": "genesis", "note": "PROOF VAULT Genesis", "timestamp": now_iso()}
        previous_hash = "0"
        block_string = f"{1}{genesis['timestamp']}{json.dumps(genesis, sort_keys=True)}{previous_hash}"
        h = hashlib.sha256(block_string.encode()).hexdigest()
        cur.execute("INSERT INTO blocks (idx, timestamp, data, previous_hash, hash) VALUES (?, ?, ?, ?, ?)",
                    (1, genesis["timestamp"], json.dumps(genesis), previous_hash, h))
        conn.commit()

conn = get_conn()
init_db(conn)

# ---------------------------
# Document generation functions (new)
# ---------------------------

def create_qr_image(text):
    if qrcode is None:
        return None
    try:
        img = qrcode.make(text)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return buf
    except Exception:
        return None

def create_pdf(title, content_list):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter)
    styles = getSampleStyleSheet()
    
    # Modify existing styles
    styles['Heading1'].fontSize = 18
    styles['Heading1'].spaceAfter = 12
    styles['Heading1'].alignment = TA_CENTER
    styles['Normal'].fontSize = 12
    styles['Normal'].spaceAfter = 6
    styles['Normal'].fontName = 'Helvetica'
    
    # Add custom styles only if they don't already exist
    if 'Code' not in styles.byName:
        styles.add(ParagraphStyle(name='Code', fontSize=10, fontName='Courier', spaceAfter=6))
    
    story = [Paragraph(title, styles['Heading1']), Spacer(1, 0.2*inch)]
    story.extend(content_list)
    doc.build(story)
    buffer.seek(0)
    return buffer

def generate_fir_copy(report):
    styles = getSampleStyleSheet()
    
    # Create QR image
    qr_img_buffer = create_qr_image(report['evidence_hash'])
    
    content = [
        Paragraph(f"<b>FIRST INFORMATION REPORT (FIR)</b>", styles['Normal']),
        Paragraph(f"<b>Case Number:</b> {report['case_number']}", styles['Normal']),
        Paragraph(f"<b>Report ID:</b> {report['id']}", styles['Normal']),
        Paragraph(f"<b>Date & Time:</b> {report['timestamp']}", styles['Normal']),
        Paragraph(f"<b>Locality:</b> {report['locality']}", styles['Normal']),
        Paragraph(f"<b>Location of Incident:</b> {report['location']}", styles['Normal']),
        Spacer(1, 0.2*inch),
        Paragraph(f"<b>Incident Title:</b> {report['title']}", styles['Normal']),
        Paragraph(f"<b>Description:</b>", styles['Normal']),
        Paragraph(f"{report['description']}", styles['Normal']),
        Spacer(1, 0.2*inch),
        Paragraph(f"<b>Digital Evidence Hash:</b>", styles['Normal']),
        Paragraph(f"<font face='Courier'>{report['evidence_hash']}</font>", styles['Code']),
        Paragraph(f"This hash serves as a unique digital fingerprint of the original evidence submitted by the citizen.", styles['Normal']),
        Spacer(1, 0.2*inch),
        Paragraph("Scan QR code to verify evidence hash:", styles['Normal']),
    ]
    
    if qr_img_buffer:
        img_rl = RLImage(qr_img_buffer, width=1.5*inch, height=1.5*inch)
        content.append(img_rl)
    
    content.append(Spacer(1, 0.2*inch))
    content.append(Paragraph("This is a digital document and does not require a signature.", styles['Normal']))
    
    return create_pdf("First Information Report", content)


def generate_65b_certificate(report):
    styles = getSampleStyleSheet()
    
    qr_img_buffer = create_qr_image(report['evidence_hash'])
    
    content = [
        Paragraph(f"<b>CERTIFICATE UNDER SECTION 65B OF THE BHARATIYA SAKSHYA ADHINIYAM, 2023</b>", styles['Normal']),
        Spacer(1, 0.2*inch),
        Paragraph("I, the undersigned, being an official in charge of a computer resource, hereby certify to the best of my knowledge and belief, that the electronic record containing the evidence relating to the following case is genuine and accurate.", styles['Normal']),
        Spacer(1, 0.2*inch),
        Paragraph(f"<b>Case Number:</b> {report['case_number']}", styles['Normal']),
        Paragraph(f"<b>Report ID:</b> {report['id']}", styles['Normal']),
        Paragraph(f"<b>Evidence Title:</b> {report['title']}", styles['Normal']),
        Paragraph(f"<b>Description:</b> {report['description']}", styles['Normal']),
        Paragraph(f"<b>Digital Evidence Hash:</b>", styles['Normal']),
        Paragraph(f"<font face='Courier'>{report['evidence_hash']}</font>", styles['Code']),
        Spacer(1, 0.2*inch),
        Paragraph("The computer output was produced by an automated process and has not been altered.", styles['Normal']),
        Paragraph("During the period over which the computer was used, it was operating properly. The computer resource system is maintained securely to prevent any unauthorized access or data alteration.", styles['Normal']),
        Spacer(1, 0.2*inch),
        Paragraph("Scan QR code to verify evidence hash:", styles['Normal']),
    ]
    
    if qr_img_buffer:
        img_rl = RLImage(qr_img_buffer, width=1.5*inch, height=1.5*inch)
        content.append(img_rl)
    
    content.append(Spacer(1, 0.2*inch))
    content.append(Paragraph("This is a digitally generated and signed document for the purposes of the PROOF VAULT system.", styles['Normal']))
    content.append(Paragraph(f"<b>Certified by:</b> {st.session_state['user_id']}", styles['Normal']))
    content.append(Paragraph(f"<b>Date:</b> {now_iso()}", styles['Normal']))
    
    return create_pdf("Section 65B Certificate", content)

# ---------------------------
# Blockchain helpers
# ---------------------------
def latest_block_internal():
    cur = conn.cursor()
    cur.execute("SELECT idx, timestamp, data, previous_hash, hash FROM blocks ORDER BY idx DESC LIMIT 1")
    r = cur.fetchone()
    if not r:
        return None
    try:
        data = json.loads(r["data"])
    except Exception:
        data = r["data"]
    return {"idx": r["idx"], "timestamp": r["timestamp"], "data": data, "previous_hash": r["previous_hash"], "hash": r["hash"]}

def add_block_internal(data_dict):
    cur = conn.cursor()
    last = latest_block_internal()
    idx = (last["idx"] if last else 0) + 1
    timestamp = now_iso()
    previous_hash = last["hash"] if last else "0"
    block_string = f"{idx}{timestamp}{json.dumps(data_dict, sort_keys=True)}{previous_hash}"
    h = hashlib.sha256(block_string.encode()).hexdigest()
    cur.execute("INSERT INTO blocks (idx, timestamp, data, previous_hash, hash) VALUES (?, ?, ?, ?, ?)",
                (idx, timestamp, json.dumps(data_dict), previous_hash, h))
    conn.commit()
    return {"idx": idx, "timestamp": timestamp, "data": data_dict, "previous_hash": previous_hash, "hash": h}

def chain_valid_internal():
    cur = conn.cursor()
    cur.execute("SELECT idx, timestamp, data, previous_hash, hash FROM blocks ORDER BY idx")
    rows = cur.fetchall()
    prev_hash = None
    for r in rows:
        idx = r["idx"]
        ts = r["timestamp"]
        try:
            data = json.loads(r["data"])
        except Exception:
            data = r["data"]
        prev = r["previous_hash"]
        h = r["hash"]
        block_string = f"{idx}{ts}{json.dumps(data, sort_keys=True)}{prev}"
        calc = hashlib.sha256(block_string.encode()).hexdigest()
        if calc != h:
            return False
        if prev_hash and prev != prev_hash:
            return False
        prev_hash = h
    return True

# ---------------------------
# Audit helper
# ---------------------------
def add_audit_internal(report_id, user_id, role, action, extra=None):
    cur = conn.cursor()
    cur.execute("INSERT INTO audit_logs (report_id, user_id, role, action, ip, device, timestamp, extra) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (report_id, user_id, role, action, get_local_ip(), device_info(), now_iso(), json.dumps(extra or {})))
    conn.commit()

# ---------------------------
# Page Header
# ---------------------------
def page_header():
    c1, c2, c3 = st.columns([1, 2, 1])
    with c1:
        if EMBLEM_PNG.exists():
            st.image(str(EMBLEM_PNG), width=110)
    with c2:
        st.markdown(f"""
            <div style="text-align:center;">
                <div style="font-size:46px; font-weight:800; color:#7dd3fc;">PROOF VAULT</div>
                <div style="font-size:16px; color:#a7f3d0; margin-top:2px;">Secure Evidence 🔒 — Tamper-Proof Digital Evidence System</div>
            </div>
        """, unsafe_allow_html=True)
    with c3:
        if LOGO_PNG.exists():
            st.image(str(LOGO_PNG), width=160)

# ---------------------------
# UI: Landing / Login
# ---------------------------
def landing_and_login():
    page_header()

    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) as cnt FROM reports")
    total = cur.fetchone()["cnt"]
    cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE status='Resolved'")
    resolved = cur.fetchone()["cnt"]
    cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE status IN ('Submitted','Under Review','Escalated')")
    pending = cur.fetchone()["cnt"]

    c1, c2, c3 = st.columns(3)
    c1.metric("Total Cases", total)
    c2.metric("Resolved", resolved)
    c3.metric("Pending", pending)

    st.markdown("---")
    st.subheader("Sign In")
    tabs = st.tabs(["Civilian", "Official", "Court"])

    # CIVILIAN
    with tabs[0]:
        st.write("Login as Civilian — Mobile + Aadhaar (prototype OTP).")
        phone = st.text_input("Mobile number (10 digits)", key="login_phone", max_chars=10)
        aadhaar = st.text_input("Aadhaar (12 digits)", key="login_aadhaar", max_chars=12)
        if st.button("Send OTP & Verify Aadhaar", key="btn_otp"):
            if phone and phone.isdigit() and len(phone) == 10 and aadhaar and aadhaar.isdigit() and len(aadhaar) == 12:
                otp = str(random.randint(100000, 999999))
                st.session_state["prototype_otp"] = otp
                st.session_state["otp_phone"] = phone
                st.session_state["otp_aadhaar"] = aadhaar
                st.session_state["otp_sent"] = True
                st.success(f"OTP sent (prototype): {otp}")
            else:
                st.session_state.pop("prototype_otp", None)
                st.session_state.pop("otp_sent", None)
                st.error("Enter a valid 10-digit mobile number and 12-digit Aadhaar (digits only).")

        otp_input = st.text_input("Enter OTP (prototype)", key="otp_input", max_chars=6)
        if st.button("Login as Civilian", key="btn_login_civil"):
            if st.session_state.get("otp_sent") and st.session_state.get("prototype_otp") and otp_input == st.session_state.get("prototype_otp"):
                masked = f"XXXX-XXXX-{st.session_state['otp_aadhaar'][-4:]}"
                user_id = f"civil_{st.session_state['otp_aadhaar'][-4:]}"
                st.session_state["user_role"] = "Civilian"
                st.session_state["user_id"] = user_id
                st.session_state["user_aadhaar_masked"] = masked
                cur = conn.cursor()
                cur.execute("SELECT id FROM users WHERE user_id=?", (user_id,))
                if not cur.fetchone():
                    cur.execute("INSERT INTO users (user_id, role, password, locality, aadhaar_masked) VALUES (?, ?, ?, ?, ?)",
                                 (user_id, "Civilian", None, None, masked))
                    conn.commit()
                st.success("Logged in as Civilian.")
                st.session_state.pop("prototype_otp", None)
                st.session_state.pop("otp_sent", None)
                st.rerun()
            else:
                if not st.session_state.get("otp_sent"):
                    st.error("Please request an OTP first.")
                else:
                    st.error("Invalid OTP.")

    # OFFICIAL
    with tabs[1]:
        st.write("Officials / Station: login with your Station Name and password. (Case-insensitive)")
        station_name = st.text_input("Station Name (e.g., Kakinada)", key="login_station_name")
        pwd = st.text_input("Password (e.g., kakinada@police)", type="password", key="login_off_pwd")
        if st.button("Login as Official", key="btn_login_off"):
            if station_name and pwd:
                cur.execute("SELECT user_id, role, locality FROM users WHERE LOWER(user_id)=LOWER(?) AND LOWER(password)=LOWER(?)", (station_name, pwd))
                r = cur.fetchone()
                if r and r["role"] == "Official":
                    st.session_state["user_role"] = "Official"
                    st.session_state["user_id"] = r["user_id"]
                    st.session_state["locality"] = r["locality"]
                    st.success(f"Logged in as Official ({r['locality']})")
                    st.rerun()
                else:
                    st.error("Invalid station name or password.")
            else:
                st.error("Enter station and password.")

    # COURT
    with tabs[2]:
        st.write("Court Representatives: login with your Court's Locality and password. (Case-insensitive)")
        cid = st.text_input("Court Locality (e.g., Kakinada)", key="login_court_loc")
        cpwd = st.text_input("Password", type="password", key="login_cpwd")
        if st.button("Login as Court", key="btn_login_court"):
            if cid and cpwd:
                cur.execute("SELECT user_id, role, locality FROM users WHERE LOWER(locality)=LOWER(?) AND LOWER(password)=LOWER(?)", (cid, cpwd))
                r = cur.fetchone()
                if r and r["role"] == "Court Representative":
                    st.session_state["user_role"] = "Court Representative"
                    st.session_state["user_id"] = r["user_id"]
                    st.session_state["locality"] = r["locality"]
                    st.success(f"Logged in as Court Representative ({r['locality']})")
                    st.rerun()
                else:
                    st.error("Invalid court credentials.")
            else:
                st.error("Enter court locality and password.")

# ---------------------------
# Civilian dashboard
# ---------------------------
def display_cases(cases, is_resolved):
    if not cases:
        st.info("No cases found in this category.")
    for r in cases:
        st.markdown('<div class="card">', unsafe_allow_html=True)
        case_num = safe_row_get(r, "case_number", "N/A")
        case_tp = safe_row_get(r, "case_type", "N/A")
        st.markdown(f"**{r['title']}** — {r['id']}")
        st.write(f"Case Number: {case_num} | Type: {case_tp} | Status: {r['status']}")
        st.write(f"Location: {r['location']} | Locality: {r['locality']}")
        st.write(r['description'])
        
        if r['evidence_filename']:
            cur = conn.cursor()
            cur.execute("SELECT filepath FROM evidence WHERE report_id=? AND filename=?", (r['id'], r['evidence_filename']))
            ef = cur.fetchone()
            if ef and ef['filepath'] and Path(ef['filepath']).exists():
                with open(ef['filepath'], "rb") as f:
                    st.download_button("Download Evidence", data=f.read(), file_name=r['evidence_filename'], key=f"dl_civil_{r['id']}")
            else:
                st.warning("Evidence recorded but not found on disk.")
            st.write("Stored Evidence Hash:")
            st.code(r['evidence_hash'] or "N/A")
            if r['evidence_hash']:
                qr = make_qr_bytes(r['evidence_hash'])
                if qr:
                    st.image(qr, width=150)
        
        # New: Tabular remarks history
        rems = safe_json_load(r['remarks'])
        if rems:
            st.write("History / Remarks:")
            rem_df = pd.DataFrame(rems)
            if not rem_df.empty:
                rem_df = rem_df[['timestamp', 'author', 'status_change', 'text']]
                rem_df.columns = ['Timestamp', 'Author', 'Status Change', 'Remark']
                st.dataframe(rem_df)
        st.markdown('</div>', unsafe_allow_html=True)

def civilian_view():
    page_header()
    st.title("Civilian Dashboard")
    st.markdown("File a complaint, attach evidence, and get a tamper-evident hash + QR you can present in court.")
    st.markdown("Your masked ID: " + st.session_state.get("user_aadhaar_masked", "N/A"))

    tab1, tab2 = st.tabs(["File a Case", "My Cases"])

    with tab1:
        st.subheader("File a new complaint")
        with st.form("file_case_form"):
            title = st.text_input("Incident Title *")
            desc = st.text_area("Detailed Description *")
            location = st.text_input("Location *")
            locality = st.selectbox("Locality / Station *", options=POLICE_STATIONS)
            case_type = st.selectbox("Case Type *", ["Criminal", "Civil"])
            evidence = st.file_uploader("Attach Evidence (optional) — image/pdf/video", type=["jpg", "jpeg", "png", "pdf", "mp4", "mov"])
            submit = st.form_submit_button("Submit Secure Report")
        if submit:
            if not title or not desc or not location or not locality:
                st.error("Please fill all required fields.")
            else:
                report_id = hashlib.sha256(f"{now_iso()}{title}{st.session_state['user_id']}".encode()).hexdigest()[:16]
                evidence_filename = None
                evidence_hash = None
                cur = conn.cursor()
                if evidence:
                    data = evidence.getvalue()
                    evidence_filename = f"{report_id}_{evidence.name}"
                    filepath = EVIDENCE_DIR / evidence_filename
                    with open(filepath, "wb") as f:
                        f.write(data)
                    evidence_hash = compute_hash_bytes(data)
                    cur.execute("INSERT INTO evidence (report_id, filename, filepath, hash, timestamp) VALUES (?, ?, ?, ?, ?)",
                                 (report_id, evidence_filename, str(filepath), evidence_hash, now_iso()))
                    conn.commit()

                seq = get_next_case_seq(conn)
                year = now_year()
                case_number = format_case_number(case_type, seq, year)
                timestamp = now_iso()
                remarks = json.dumps([{"author": st.session_state["user_id"], "text": "Initial submission", "status_change": "Submitted", "timestamp": timestamp, "ip": get_local_ip(), "device": device_info()}])

                cur.execute("""INSERT INTO reports (id, title, description, location, locality, priority, evidence_filename, evidence_hash, status, remarks, reporter, timestamp, reporter_masked_aadhaar, assigned_court, case_type, case_number, case_seq, source)
                             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (report_id, title, desc, location, locality, "Medium", evidence_filename, evidence_hash, "Submitted", remarks, st.session_state["user_id"], timestamp, st.session_state.get("user_aadhaar_masked"), None, case_type, case_number, seq, "civilian"))
                conn.commit()

                metadata = {
                    "event": "create_report",
                    "report_id": report_id,
                    "title": title,
                    "reporter": st.session_state["user_id"],
                    "masked_aadhaar": st.session_state.get("user_aadhaar_masked"),
                    "priority": "Medium",
                    "location": location,
                    "locality": locality,
                    "evidence_hash": evidence_hash,
                    "timestamp": timestamp,
                    "ip": get_local_ip(),
                    "device": device_info(),
                    "case_type": case_type,
                    "case_number": case_number
                }
                add_block_internal(metadata)
                add_audit_internal(report_id, st.session_state["user_id"], st.session_state["user_role"], "create_report", extra=metadata)
                st.success(f"Report submitted! ID: {report_id} | Case Number: {case_number}")
                if evidence_hash:
                    st.write("Evidence SHA-256:")
                    st.code(evidence_hash)
                    qr = make_qr_bytes(evidence_hash)
                    if qr:
                        st.image(qr, width=200)

    with tab2:
        st.subheader("My Submitted Cases")
        search = st.text_input("Search by keyword", key="civil_search")
        cur = conn.cursor()
        
        pending_query = "SELECT * FROM reports WHERE reporter=? AND status != 'Resolved' ORDER BY timestamp DESC"
        pending_params = [st.session_state["user_id"]]
        if search:
            pending_query = "SELECT * FROM reports WHERE reporter=? AND status != 'Resolved' AND (title LIKE ? OR description LIKE ?) ORDER BY timestamp DESC"
            pending_params.extend([f"%{search}%", f"%{search}%"])
        cur.execute(pending_query, pending_params)
        pending_cases = cur.fetchall()

        resolved_query = "SELECT * FROM reports WHERE reporter=? AND status = 'Resolved' ORDER BY timestamp DESC"
        resolved_params = [st.session_state["user_id"]]
        if search:
            resolved_query = "SELECT * FROM reports WHERE reporter=? AND status = 'Resolved' AND (title LIKE ? OR description LIKE ?) ORDER BY timestamp DESC"
            resolved_params.extend([f"%{search}%", f"%{search}%"])
        cur.execute(resolved_query, resolved_params)
        resolved_cases = cur.fetchall()

        st.markdown("### Pending Cases")
        display_cases(pending_cases, False)

        st.markdown("---")
        st.markdown("### Resolved Cases")
        display_cases(resolved_cases, True)

# ---------------------------
# Official dashboard
# ---------------------------
def official_view():
    page_header()
    st.title("Official Dashboard")
    locality = st.session_state.get("locality", None)
    st.write(f"Logged in as: {st.session_state['user_id']} | Locality: {locality or 'All'}")
    st.markdown("You will only see and manage cases assigned to your locality/station. You can also file manual station cases.")

    cur = conn.cursor()
    if locality:
        cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE locality=?", (locality,))
        total = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE locality=? AND status='Resolved'", (locality,))
        resolved = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE locality=? AND status IN ('Submitted','Under Review','Escalated')", (locality,))
        pending = cur.fetchone()["cnt"]
    else:
        cur.execute("SELECT COUNT(*) as cnt FROM reports")
        total = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE status='Resolved'")
        resolved = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE status IN ('Submitted','Under Review','Escalated')")
        pending = cur.fetchone()["cnt"]

    c1, c2, c3 = st.columns(3)
    c1.metric("Total (station)", total)
    c2.metric("Resolved", resolved)
    c3.metric("Pending", pending)

    st.markdown("---")
    tabs = st.tabs(["Manage Cases", "File Manual Case", "Analytics"])

    def display_official_cases(cases):
        if not cases:
            st.info("No cases found in this category.")
        for r in cases:
            with st.container():
                st.markdown('<div class="card">', unsafe_allow_html=True)
                case_num = safe_row_get(r, "case_number", "N/A")
                case_tp = safe_row_get(r, "case_type", "N/A")
                st.markdown(f"**{r['title']}** — {r['id']}")
                st.write(f"Case Number: {case_num} | Type: {case_tp} | Location: {r['location']} | Status: {r['status']}")
                st.write(r['description'][:400] + ("..." if len(r['description']) > 400 else ""))

                # Download documents section
                col_dl1, col_dl2 = st.columns(2)
                if r['evidence_hash']:
                    with col_dl1:
                        fir_doc = generate_fir_copy(r)
                        st.download_button("Download Digital FIR 📜", data=fir_doc, file_name=f"FIR_{r['case_number'] or r['id']}.pdf", mime="application/pdf", key=f"dl_fir_off_{r['id']}")
                    with col_dl2:
                        cert_65b_doc = generate_65b_certificate(r)
                        st.download_button("Download 65B Certificate 📄", data=cert_65b_doc, file_name=f"65B_Cert_{r['case_number'] or r['id']}.pdf", mime="application/pdf", key=f"dl_65b_off_{r['id']}")


                if r['evidence_filename']:
                    cur.execute("SELECT filepath FROM evidence WHERE report_id=? AND filename=?", (r['id'], r['evidence_filename']))
                    ef = cur.fetchone()
                    if ef and ef['filepath'] and Path(ef['filepath']).exists():
                        with open(ef['filepath'], "rb") as f:
                            st.download_button("Download Evidence", data=f.read(), file_name=r['evidence_filename'], key=f"dl_official_{r['id']}")
                    else:
                        st.warning("Evidence recorded but not found on disk.")
                    st.write("Stored Evidence Hash:")
                    st.code(r['evidence_hash'] or "N/A")

                col1, col2 = st.columns(2)

                # Evidence verify & replace (col1)
                with col1:
                    reup = st.file_uploader(f"Re-upload to verify evidence for {r['id']}", key=f"reup_off_{r['id']}")
                    if reup:
                        nb = reup.getvalue()
                        nh = compute_hash_bytes(nb)
                        st.write("Uploaded hash:")
                        st.code(nh)
                        if r['evidence_hash'] and nh == r['evidence_hash']:
                            st.success("✅ Uploaded evidence matches stored hash (NOT tampered).")
                        else:
                            st.error("⚠️ Hash mismatch: possible tampering.")
                        if st.button("Replace stored evidence with this (Official)", key=f"rep_off_{r['id']}"):
                            new_fn = f"{r['id']}_official_{reup.name}"
                            p = EVIDENCE_DIR / new_fn
                            with open(p, "wb") as f:
                                f.write(nb)
                            new_hash = compute_hash_bytes(nb)
                            timestamp = now_iso()
                            rems = safe_json_load(r['remarks'])
                            rems.append({
                                "author": st.session_state['user_id'],
                                "text": f"Official replaced evidence. OldHash: {r['evidence_hash']} NewHash: {new_hash}",
                                "status_change": r['status'],
                                "timestamp": timestamp,
                                "ip": get_local_ip(),
                                "device": device_info()
                            })
                            
                            cur.execute("UPDATE reports SET evidence_filename=?, evidence_hash=?, remarks=? WHERE id=?", (new_fn, new_hash, json.dumps(rems), r['id']))
                            conn.commit()
                            metadata = {"event": "official_replace_evidence", "report_id": r['id'], "user": st.session_state['user_id'], "new_evidence_hash": new_hash, "timestamp": timestamp}
                            add_block_internal(metadata)
                            add_audit_internal(r['id'], st.session_state['user_id'], st.session_state['user_role'], "official_replace_evidence", extra=metadata)
                            st.success("Replaced and recorded on chain.")
                            time.sleep(1)
                            st.rerun()

                # Court assignment & proceed (col2)
                with col2:
                    cur.execute("SELECT user_id FROM users WHERE role='Court Representative' AND LOWER(locality)=LOWER(?)", (r["locality"],))
                    c_row = cur.fetchone()
                    assigned = c_row["user_id"] if c_row else None
                    if assigned:
                        st.info(f"Auto-mapped court for locality '{r['locality']}': {assigned}")
                        if st.button("Proceed to Court", key=f"proceed_to_court_{r['id']}"):
                            ts = now_iso()
                            rems = safe_json_load(r['remarks'])
                            rems.append({"author": st.session_state['user_id'], "text": f"Assigned to court {assigned}", "status_change": "Escalated", "timestamp": ts, "ip": get_local_ip(), "device": device_info()})
                            cur.execute("UPDATE reports SET status=?, remarks=?, assigned_court=? WHERE id=?", ("Escalated", json.dumps(rems), assigned, r['id']))
                            conn.commit()
                            metadata = {"event": "official_assign_proceed_to_court", "report_id": r['id'], "user": st.session_state['user_id'], "assigned_court": assigned, "timestamp": ts, "case_number": r["case_number"]}
                            add_block_internal(metadata)
                            add_audit_internal(r['id'], st.session_state['user_id'], st.session_state['user_role'], "official_assign_proceed_to_court", extra=metadata)
                            st.success(f"Case {r['id']} assigned to {assigned} and escalated.")
                            time.sleep(1)
                            st.rerun()
                    else:
                        st.warning("No court auto-registered for this locality.")
                        # manual assignment
                        cur.execute("SELECT user_id, locality FROM users WHERE role='Court Representative'")
                        all_courts = [(c["user_id"], c["locality"]) for c in cur.fetchall()]
                        if all_courts:
                            options = [f"{uid} ({loc})" for uid, loc in all_courts]
                            sel = st.selectbox("Select court to assign (manual)", options=["-select-"] + options, key=f"manual_court_select_{r['id']}")
                            if sel != "-select-" and st.button("Assign Selected & Proceed", key=f"manual_proceed_{r['id']}"):
                                assigned_manual = sel.split(" ")[0]
                                ts = now_iso()
                                rems = safe_json_load(r['remarks'])
                                rems.append({"author": st.session_state['user_id'], "text": f"Manually assigned to court {assigned_manual}", "status_change": "Escalated", "timestamp": ts, "ip": get_local_ip(), "device": device_info()})
                                cur.execute("UPDATE reports SET status=?, remarks=?, assigned_court=? WHERE id=?", ("Escalated", json.dumps(rems), assigned_manual, r['id']))
                                conn.commit()
                                metadata = {"event": "official_manual_assign_proceed_to_court", "report_id": r['id'], "user": st.session_state['user_id'], "assigned_court": assigned_manual, "timestamp": ts, "case_number": r["case_number"]}
                                add_block_internal(metadata)
                                add_audit_internal(r['id'], st.session_state['user_id'], st.session_state['user_role'], "official_manual_assign_proceed_to_court", extra=metadata)
                                st.success(f"Case {r['id']} assigned to {assigned_manual} and escalated.")
                                time.sleep(1)
                                st.rerun()
                        else:
                            st.info("No court representatives are registered in the system.")

                # update status & remark
                status_options = ["Submitted", "Under Review", "In Progress", "Escalated", "Resolved"]
                current_index = status_options.index(r['status']) if r['status'] in status_options else 0
                new_status = st.selectbox("Change status", status_options, index=current_index, key=f"status_{r['id']}")
                remark = st.text_input("Add remark", key=f"remark_{r['id']}")
                if st.button("Update Case", key=f"update_{r['id']}"):
                    ts = now_iso()
                    rems = safe_json_load(r['remarks'])
                    rems.append({"author": st.session_state['user_id'], "text": remark or "Status update", "status_change": new_status, "timestamp": ts, "ip": get_local_ip(), "device": device_info()})
                    cur.execute("UPDATE reports SET status=?, remarks=? WHERE id=?", (new_status, json.dumps(rems), r['id']))
                    conn.commit()
                    metadata = {"event": "official_update_status", "report_id": r['id'], "user": st.session_state['user_id'], "new_status": new_status, "remark": remark, "timestamp": ts, "case_number": r["case_number"]}
                    add_block_internal(metadata)
                    add_audit_internal(r['id'], st.session_state['user_id'], st.session_state['user_role'], "official_update_status", extra=metadata)
                    st.success("Updated.")
                    time.sleep(1)
                    st.rerun()

                st.markdown('</div>', unsafe_allow_html=True)
            
    with tabs[0]:
        st.subheader("Manage Cases")
        search = st.text_input("Search by title, id or case number (optional)", key="off_search")
        cur = conn.cursor()

        pending_query = "SELECT * FROM reports WHERE locality=? AND status != 'Resolved' ORDER BY timestamp DESC"
        pending_params = [locality]
        if search:
            pending_query = "SELECT * FROM reports WHERE locality=? AND status != 'Resolved' AND (title LIKE ? OR id LIKE ? OR case_number LIKE ?) ORDER BY timestamp DESC"
            pending_params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])
        cur.execute(pending_query, pending_params)
        pending_cases = cur.fetchall()

        resolved_query = "SELECT * FROM reports WHERE locality=? AND status = 'Resolved' ORDER BY timestamp DESC"
        resolved_params = [locality]
        if search:
            resolved_query = "SELECT * FROM reports WHERE locality=? AND status = 'Resolved' AND (title LIKE ? OR id LIKE ? OR case_number LIKE ?) ORDER BY timestamp DESC"
            resolved_params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])
        cur.execute(resolved_query, resolved_params)
        resolved_cases = cur.fetchall()

        st.markdown("### Pending Cases")
        display_official_cases(pending_cases)
        
        st.markdown("---")
        st.markdown("### Resolved Cases")
        display_official_cases(resolved_cases)

    with tabs[1]:
        st.subheader("File Manual Station Case (Official)")
        with st.form("manual_case_form"):
            title = st.text_input("Incident Title *")
            desc = st.text_area("Detailed Description *")
            location = st.text_input("Location *")
            plocality = st.selectbox("Locality / Station *", options=POLICE_STATIONS, index=POLICE_STATIONS.index(locality) if locality in POLICE_STATIONS else 0)
            case_type = st.selectbox("Case Type *", ["Criminal", "Civil"])
            evidence = st.file_uploader("Attach Evidence (optional)", type=["jpg", "jpeg", "png", "pdf", "mp4", "mov"])
            submit = st.form_submit_button("File Manual Case")
        if submit:
            if not title or not desc or not location or not plocality:
                st.error("Please fill all required fields.")
            else:
                report_id = hashlib.sha256(f"{now_iso()}{title}{st.session_state['user_id']}".encode()).hexdigest()[:16]
                evidence_filename = None
                evidence_hash = None
                cur = conn.cursor()
                if evidence:
                    data = evidence.getvalue()
                    evidence_filename = f"{report_id}_{evidence.name}"
                    filepath = EVIDENCE_DIR / evidence_filename
                    with open(filepath, "wb") as f:
                        f.write(data)
                    evidence_hash = compute_hash_bytes(data)
                    cur.execute("INSERT INTO evidence (report_id, filename, filepath, hash, timestamp) VALUES (?, ?, ?, ?, ?)",
                                 (report_id, evidence_filename, str(filepath), evidence_hash, now_iso()))
                    conn.commit()

                seq = get_next_case_seq(conn)
                year = now_year()
                case_number = format_case_number(case_type, seq, year)
                timestamp = now_iso()
                remarks = json.dumps([{"author": st.session_state["user_id"], "text": "Manual official entry", "status_change": "Submitted", "timestamp": timestamp, "ip": get_local_ip(), "device": device_info()}])
                cur.execute("""INSERT INTO reports (id, title, description, location, locality, priority, evidence_filename, evidence_hash, status, remarks, reporter, timestamp, reporter_masked_aadhaar, assigned_court, case_type, case_number, case_seq, source)
                             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (report_id, title, desc, location, plocality, "Medium", evidence_filename, evidence_hash, "Submitted", remarks, st.session_state["user_id"], timestamp, None, None, case_type, case_number, seq, "official"))
                conn.commit()
                metadata = {"event": "official_create_manual_report", "report_id": report_id, "user": st.session_state['user_id'], "case_number": case_number, "timestamp": timestamp}
                add_block_internal(metadata)
                add_audit_internal(report_id, st.session_state["user_id"], st.session_state["user_role"], "official_create_manual_report", extra=metadata)
                st.success(f"Manual case filed. ID: {report_id} | Case Number: {case_number}")
                time.sleep(1)
                st.rerun()

    with tabs[2]:
        st.subheader("Analytics — Locality (Scoped)")
        search = st.text_input("Search analytics by keyword", key="analytics_search_off")
        if locality:
            query = "SELECT id, title, locality, priority, status, timestamp, case_type FROM reports WHERE locality=?"
            params = [locality]
            if search:
                query += " AND (title LIKE ? OR id LIKE ? OR case_type LIKE ?)"
                params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])
            cur.execute(query, params)
        else:
            st.info("Analytics are scoped to your locality. Please log in as a specific official.")
            return
        rows = cur.fetchall()
        if not rows:
            st.info("No data for analytics.")
        else:
            df = pd.DataFrame([dict(r) for r in rows])
            if not df.empty:
                try:
                    status_count = df.groupby("status").size().reset_index(name="count")
                    fig1 = px.bar(status_count, x="status", y="count", title="Cases by Status")
                    st.plotly_chart(fig1, use_container_width=True)
                except Exception:
                    st.error("Could not generate status chart.")
                try:
                    type_count = df.groupby("case_type").size().reset_index(name="count")
                    fig3 = px.bar(type_count, x="case_type", y="count", title="Cases by Type")
                    st.plotly_chart(fig3, use_container_width=True)
                except Exception:
                    st.error("Could not generate case type chart.")

# ---------------------------
# Court view
# ---------------------------
def court_view():
    page_header()
    st.title("Court Representative Dashboard")
    uid = st.session_state.get("user_id")
    locality = st.session_state.get("locality")
    st.write(f"Logged in as: {uid} | Locality: {locality or 'All'}")
    st.markdown("You will see cases escalated to your court, as well as cases from your locality that have been filed.")

    cur = conn.cursor()
    
    search = st.text_input("Search cases by title, ID or case number", key="court_search")
    
    base_query = "SELECT * FROM reports WHERE (assigned_court=? OR locality=?)"
    params = [uid, locality]
    if search:
        base_query += " AND (title LIKE ? OR id LIKE ? OR case_number LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])
    base_query += " ORDER BY timestamp DESC"
    
    cur.execute(base_query, params)
    case_rows = cur.fetchall()

    if not case_rows:
        st.info("No cases to display.")
        return

    selected_case = st.selectbox("Select a case to view details", options=[f"{r['title']} ({r['id']})" for r in case_rows])
    if selected_case:
        report_id = selected_case.split('(')[-1].strip(')')
        cur.execute("SELECT * FROM reports WHERE id=?", (report_id,))
        r = cur.fetchone()

        if r:
            st.subheader(f"Case Details: {r['title']} ({r['id']})")
            st.markdown('<div class="card">', unsafe_allow_html=True)
            st.write(f"Case Number: **{safe_row_get(r, 'case_number', 'N/A')}** | Status: **{r['status']}** | Type: **{safe_row_get(r, 'case_type', 'N/A')}**")
            st.write(f"Reporter: {r['reporter']} | Location: {r['location']} | Locality: {r['locality']}")
            st.markdown("---")
            st.write("Description:", r['description'])

            if r['evidence_filename']:
                st.write("Stored Evidence Hash:")
                st.code(r['evidence_hash'] or "N/A")
                if r['evidence_hash']:
                    qr = make_qr_bytes(r['evidence_hash'])
                    if qr:
                        st.image(qr, width=150)

            rems = safe_json_load(r['remarks'])
            if rems:
                st.write("History / Remarks:")
                rem_df = pd.DataFrame(rems)
                if not rem_df.empty:
                    rem_df = rem_df[['timestamp', 'author', 'status_change', 'text']]
                    rem_df.columns = ['Timestamp', 'Author', 'Status Change', 'Remark']
                    st.dataframe(rem_df)
            st.markdown('</div>', unsafe_allow_html=True)

            st.subheader("Action")
            with st.form(f"court_action_{report_id}"):
                new_remark = st.text_area("Add Court Remark *")
                new_status = st.selectbox("Update Case Status", ["Under Review", "Resolved"], index=["Under Review", "Resolved"].index(r['status']) if r['status'] in ["Under Review", "Resolved"] else 0)
                submit_action = st.form_submit_button("Submit Action")

            if submit_action and new_remark:
                ts = now_iso()
                rems = safe_json_load(r['remarks'])
                rems.append({"author": uid, "text": new_remark, "status_change": new_status, "timestamp": ts, "ip": get_local_ip(), "device": device_info()})
                cur.execute("UPDATE reports SET status=?, remarks=? WHERE id=?", (new_status, json.dumps(rems), report_id))
                conn.commit()
                metadata = {"event": "court_update_status", "report_id": report_id, "user": uid, "new_status": new_status, "remark": new_remark, "timestamp": ts, "case_number": r["case_number"]}
                add_block_internal(metadata)
                add_audit_internal(report_id, uid, st.session_state['user_role'], "court_update_status", extra=metadata)
                st.success("Case updated successfully.")
                time.sleep(1)
                st.rerun()

# ---------------------------
# Civilian Download Page (NEW)
# ---------------------------
def civilian_downloads_view():
    page_header()
    st.title("My Downloads")
    st.markdown("Download important documents related to your cases.")
    
    cur = conn.cursor()
    search = st.text_input("Search downloads by case title, ID, or case number", key="downloads_search")
    
    base_query = "SELECT * FROM reports WHERE reporter=?"
    params = [st.session_state["user_id"]]
    if search:
        base_query += " AND (title LIKE ? OR id LIKE ? OR case_number LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])
    base_query += " ORDER BY timestamp DESC"

    cur.execute(base_query, tuple(params))
    cases = cur.fetchall()

    if not cases:
        st.info("No cases with documents available for download.")
        return

    for r in cases:
        st.markdown('<div class="card">', unsafe_allow_html=True)
        st.markdown(f"**Case: {r['title']}** - ID: {r['id']}")
        st.write(f"Case Number: {safe_row_get(r, 'case_number', 'N/A')} | Status: {r['status']}")
        
        col_dl1, col_dl2 = st.columns(2)
        
        with col_dl1:
            if r['case_number']:
                fir_doc = generate_fir_copy(r)
                st.download_button("Download Digital FIR 📜", data=fir_doc, file_name=f"FIR_{r['case_number']}.pdf", mime="application/pdf", key=f"dl_fir_{r['id']}")
            else:
                st.info("FIR not yet generated.")
        
        with col_dl2:
            if r['status'] in ["Under Review", "Escalated", "Resolved"]:
                cert_65b_doc = generate_65b_certificate(r)
                st.download_button("Download 65B Certificate 📄", data=cert_65b_doc, file_name=f"65B_Cert_{r['case_number']}.pdf", mime="application/pdf", key=f"dl_65b_{r['id']}")
            else:
                st.info("Waiting for official confirmation.")
        
        st.markdown('</div>', unsafe_allow_html=True)


# ---------------------------
# Blockchain explorer & audit
# ---------------------------
def blockchain_explorer_view():
    page_header()
    st.title("Blockchain Explorer")
    allowed_ids = get_allowed_report_ids_for_user(st.session_state["user_id"], st.session_state["user_role"])

    cur = conn.cursor()
    if not allowed_ids:
        st.info("No cases assigned to you to explore.")
        return

    placeholders = ",".join(["?"] * len(allowed_ids))
    cur.execute(f"SELECT id, case_number FROM reports WHERE id IN ({placeholders})", tuple(allowed_ids))
    reports_map = {r["id"]: r["case_number"] for r in cur.fetchall()}

    st.subheader("Chain validity: " + ("✅ Valid" if chain_valid_internal() else "❌ Invalid"))
    st.markdown("---")
    st.subheader("Blockchain Blocks by Case")

    search = st.text_input("Search blocks by case number or ID", key="block_search")
    
    case_blocks = {}
    cur.execute("SELECT idx, timestamp, data, previous_hash, hash FROM blocks ORDER BY idx")
    for r in cur.fetchall():
        try:
            data = json.loads(r["data"])
        except Exception:
            data = r["data"]
        block_report_id = data.get("report_id") if isinstance(data, dict) else None
        
        # Only show blocks related to the user's cases and match the search query
        if block_report_id in reports_map and (not search or search.lower() in reports_map[block_report_id].lower() or search.lower() in block_report_id.lower()):
            case_num = reports_map[block_report_id]
            if case_num not in case_blocks:
                case_blocks[case_num] = []
            case_blocks[case_num].append(r)

    if not case_blocks:
        st.info("No blockchain entries related to your cases or matching the search query.")
        return

    for case_num, blocks in case_blocks.items():
        with st.expander(f"Case: {case_num} ({len(blocks)} blocks)"):
            for r in blocks:
                try:
                    data = json.loads(r["data"])
                except Exception:
                    data = r["data"]
                st.markdown(f"**Block {r['idx']}** | Hash: `{r['hash'][:12]}...`")
                st.write("Timestamp:", r['timestamp'])
                st.json(data)
                st.write("Previous Hash:", r['previous_hash'])
                st.markdown("---")


def audit_logs_view():
    page_header()
    st.title("Audit Logs")
    allowed_ids = get_allowed_report_ids_for_user(st.session_state["user_id"], st.session_state["user_role"])

    cur = conn.cursor()

    if not allowed_ids:
        st.info("No audit logs available for your cases.")
        return

    search = st.text_input("Search logs by keyword, user, or action", key="audit_search")
    
    placeholders = ",".join(["?"] * len(allowed_ids))
    base_query = f"SELECT id, report_id, user_id, role, action, ip, device, timestamp, extra FROM audit_logs WHERE report_id IN ({placeholders})"
    params = list(tuple(allowed_ids))

    if search:
        search_like = f"%{search}%"
        base_query += " AND (user_id LIKE ? OR action LIKE ? OR extra LIKE ?)"
        params.extend([search_like, search_like, search_like])

    base_query += " ORDER BY timestamp DESC LIMIT 200"
    logs = pd.read_sql_query(base_query, conn, params=tuple(params))

    if logs.empty:
        st.info("No audit logs for your cases yet or matching the search query.")
    else:
        logs['extra'] = logs['extra'].apply(lambda x: json.loads(x) if x else {})
        logs['Action Details'] = logs['extra'].apply(lambda x: ', '.join([f'{k}: {v}' for k, v in x.items()]))
        
        df = logs[['timestamp', 'report_id', 'user_id', 'role', 'action', 'Action Details', 'ip', 'device']].copy()
        df.rename(columns={
            'timestamp': 'Timestamp',
            'report_id': 'Case ID',
            'user_id': 'User',
            'role': 'Role',
            'action': 'Action',
            'ip': 'IP Address',
            'device': 'Device Info'
        }, inplace=True)
        
        st.dataframe(df.style.set_properties(**{'white-space': 'pre-wrap', 'overflow-wrap': 'break-word'}))


# ---------------------------
# Helpers (reused)
# ---------------------------
def get_allowed_report_ids_for_user(user_id, role):
    cur = conn.cursor()
    ids = set()
    if role == "Civilian":
        cur.execute("SELECT id FROM reports WHERE reporter=?", (user_id,))
        ids.update([r["id"] for r in cur.fetchall()])
    elif role == "Official":
        cur.execute("SELECT locality FROM users WHERE user_id=?", (user_id,))
        row = cur.fetchone()
        locality = row["locality"] if row else None
        if locality:
            cur.execute("SELECT id FROM reports WHERE locality=?", (locality,))
            ids.update([r["id"] for r in cur.fetchall()])
    elif role == "Court Representative":
        cur.execute("SELECT locality FROM users WHERE user_id=?", (user_id,))
        row = cur.fetchone()
        locality = row["locality"] if row else None
        if locality:
            cur.execute("SELECT id FROM reports WHERE locality=? OR assigned_court=?", (locality, user_id))
            ids.update([r["id"] for r in cur.fetchall()])
        else:
            cur.execute("SELECT id FROM reports WHERE assigned_court=?", (user_id,))
            ids.update([r["id"] for r in cur.fetchall()])
    
    return ids

def get_next_case_seq(conn):
    cur = conn.cursor()
    cur.execute("SELECT seq FROM case_sequence WHERE id=1")
    row = cur.fetchone()
    seq = row["seq"] if row else 0
    seq += 1
    cur.execute("UPDATE case_sequence SET seq=? WHERE id=1", (seq,))
    conn.commit()
    return seq

def format_case_number(case_type, seq, year):
    if case_type and case_type.lower().startswith("crim"):
        prefix = "CRL.CASE NO"
    else:
        prefix = "CIV.CASE NO"
    return f"{prefix}.{seq}/{year}"

# ---------------------------
# Main routing & sidebar
# ---------------------------
def main():
    if "user_role" not in st.session_state:
        landing_and_login()
        st.markdown("---")
        st.caption("Demo: OTP and seeded credentials are for prototype only. Replace with production authentication (SMS/email/Aadhaar verification) for real deployments.")
        return

    st.sidebar.markdown("## Menu")
    col_emblem, col_logo = st.sidebar.columns(2)
    with col_emblem:
        if EMBLEM_PNG.exists():
            st.image(str(EMBLEM_PNG), use_container_width=True)
    with col_logo:
        if LOGO_PNG.exists():
            st.image(str(LOGO_PNG), use_container_width=True)

    if "page_choice" not in st.session_state:
        st.session_state["page_choice"] = "Dashboard"

    if st.sidebar.button("Home"):
        st.session_state["page_choice"] = "Home"
    if st.sidebar.button("Dashboard"):
        st.session_state["page_choice"] = "Dashboard"

    # Add a dedicated download section to the sidebar for Civilians
    if st.session_state.get("user_role") == "Civilian":
        if st.sidebar.button("My Downloads"):
            st.session_state["page_choice"] = "Downloads"

    if st.session_state.get("user_role") in ["Official", "Court Representative"]:
        if st.sidebar.button("Blockchain Explorer"):
            st.session_state["page_choice"] = "Blockchain Explorer"
        if st.sidebar.button("Audit Logs"):
            st.session_state["page_choice"] = "Audit Logs"

    if st.sidebar.button("Logout"):
        keys = list(st.session_state.keys())
        for k in keys:
            del st.session_state[k]
        st.success("Logged out.")
        time.sleep(1)
        st.rerun()

    choice = st.session_state["page_choice"]
    role = st.session_state["user_role"]

    if choice == "Home":
        page_header()
        st.header("Home")
        st.write("Welcome back — use sidebar to navigate.")
        
        if role == "Civilian":
            st.subheader("Your Rights and the Law ⚖️")
            st.info("As a citizen, you have fundamental rights in the legal process. This platform helps you exercise your right to file a complaint and securely submit evidence.")
            
            st.markdown("""
            ### Key Laws on Evidence & Your Rights in India
            The **Bharatiya Sakshya Adhiniyam, 2023** is a landmark law that modernizes evidence rules. It recognizes the legal validity of electronic evidence, making digital submissions like yours admissible in court.
            
            | Right | What it Means for You |
            |---|---|
            | **Right to be Heard** | Your case and evidence must be considered fairly by law enforcement and the courts. |
            | **Right to a Fair Trial** | All evidence, including what you submit, must be handled with integrity and without tampering. |
            | **Right to Privacy** | Your personal details (like Aadhaar) are masked to protect your identity while your evidence remains verifiable. |
            
            > "Justice must not only be done but must also be seen to be done." - Lord Hewart
            ---
            ### Laws Protecting Evidence Integrity
            Since evidence tampering undermines justice, Indian law has several provisions that deal with it:
            
            | IPC Section | Provision |
            |---|---|
            | **Section 201** | Causing Disappearance of Evidence of Offence. Punishes those who hide or destroy evidence to save an offender. |
            | **Section 193** | False Evidence. Punishes those who intentionally give false evidence in any judicial proceeding. |
            """)
            
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) as cnt FROM reports")
        total = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE status='Resolved'")
        resolved = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) as cnt FROM reports WHERE status IN ('Submitted','Under Review','Escalated')")
        pending = cur.fetchone()["cnt"]
        c1, c2, c3 = st.columns(3)
        c1.metric("Total Cases", total)
        c2.metric("Resolved", resolved)
        c3.metric("Pending", pending)

    elif choice == "Dashboard":
        if role == "Civilian":
            civilian_view()
        elif role == "Official":
            official_view()
        elif role == "Court Representative":
            court_view()
        else:
            st.info("Unknown role.")
    
    elif choice == "Downloads":
        if role == "Civilian":
            civilian_downloads_view()
        else:
            st.warning("This page is only for civilians.")
            
    elif choice == "Blockchain Explorer":
        blockchain_explorer_view()

    elif choice == "Audit Logs":
        audit_logs_view()

    st.sidebar.markdown("---")
    st.sidebar.write(f"Logged in as: {st.session_state.get('user_id','-')}")
    if role in ["Official", "Court Representative"]:
        st.sidebar.write(f"Locality: {st.session_state.get('locality','-')}")

# ---------------------------
# Launch
# ---------------------------
if __name__ == "__main__":
    main()