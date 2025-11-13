import os, io, base64, csv, datetime
from flask import Flask, render_template, request, jsonify, redirect, url_for
from PIL import Image
import numpy as np
import cv2

from ocr_logic import run_ocr_and_debug

app = Flask(__name__)

# -------- Paths & env --------
DATA_DIR = os.environ.get("DATA_DIR", "data")
os.makedirs(DATA_DIR, exist_ok=True)

DEBUG_DIR = os.path.join(DATA_DIR, "debug")
os.makedirs(DEBUG_DIR, exist_ok=True)

CSV_PATH = os.path.join(DATA_DIR, "bp_records.csv")
USERS_CSV_PATH = os.path.join(DATA_DIR, "users.csv")
DISCORD_WEBHOOK = "https://discord.com/api/webhooks/XXXXXXXX/XXXXX"  # ใส่ของคุณ

# -------- CSV setup --------
def init_csv():
    if not os.path.exists(USERS_CSV_PATH):
        with open(USERS_CSV_PATH, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(["user_id", "full_name", "created_at"])

    if not os.path.exists(CSV_PATH):
        with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(["timestamp", "patient_id", "name", "SYS", "DIA", "PULSE"])

init_csv()

# -------- Views --------
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/history")
def history():
    return render_template("history.html")

@app.route("/guide")
def guide():
    return render_template("guide.html")

@app.route("/register")
def register():
    return render_template("register.html")

# -------- Register API (CSV Only) --------
def get_next_sequential_id():
    max_id = 0
    if os.path.exists(USERS_CSV_PATH):
        with open(USERS_CSV_PATH, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            next(reader)
            for row in reader:
                try:
                    max_id = max(max_id, int(row[0]))
                except:
                    pass
    return f"{max_id+1:04d}"

@app.route("/api/register", methods=["POST"])
def api_register():
    data = request.get_json(force=True, silent=True) or {}
    full_name = data.get("full_name","").strip()
    if not full_name:
        return jsonify({"error": "กรุณากรอกชื่อ-นามสกุล"}), 400

    user_id = get_next_sequential_id()
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with open(USERS_CSV_PATH, "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow([user_id, full_name, ts])

    return jsonify({
        "ok": True,
        "user_id": user_id,
        "message": f"ลงทะเบียนสำเร็จ! เลข ID ของคุณคือ: {user_id}"
    })

# -------- Load Records --------
def load_rows(filter_name=None):
    rows = []
    if not os.path.exists(CSV_PATH):
        return rows
    with open(CSV_PATH, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            if filter_name:
                if filter_name.lower() not in r["name"].lower() and filter_name.lower() not in r["patient_id"]:
                    continue
            rows.append(r)
    rows.sort(key=lambda x: x["timestamp"])
    return rows

@app.route("/api/records")
def api_records():
    key = request.args.get("name","").strip()
    return jsonify({"ok": True, "rows": load_rows(key)})

# -------- Upload OCR --------
def read_image_to_bgr(file):
    arr = np.array(Image.open(io.BytesIO(file.read())).convert("RGB"))[:, :, ::-1]
    return arr

@app.route("/api/upload", methods=["POST"])
def api_upload():
    f = request.files.get("file")
    if not f:
        return jsonify({"error":"no file"}), 400
    bgr = read_image_to_bgr(f)
    values, dbg = run_ocr_and_debug(bgr)
    _, buf = cv2.imencode(".png", dbg)
    return jsonify({
        "ok": True,
        "values": values,
        "debug_png_b64": base64.b64encode(buf).decode(),
        "meta": {"w": dbg.shape[1], "h": dbg.shape[0]}
    })

# -------- Save BP (CSV Only) --------
@app.route("/api/save", methods=["POST"])
def api_save():
    d = request.get_json() or {}
    name, pid = d.get("name","").strip(), d.get("patient_id","").strip()
    SYS, DIA, PULSE = d.get("SYS"), d.get("DIA"), d.get("PULSE")
    debug = d.get("debug_png_b64")
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if not pid:
        return jsonify({"error":"กรุณาระบุ ID"}), 400
    if not name:
        return jsonify({"error":"กรุณาระบุชื่อให้ตรงตามที่ลงทะเบียน"}), 400

    # must have all three values and they must be integers
    def _to_int(x):
        try:
            return int(x)
        except Exception:
            return None
    si, di, pi = _to_int(SYS), _to_int(DIA), _to_int(PULSE)
    if si is None or di is None or pi is None:
        return jsonify({"error":"กรุณากรอกค่า SYS/DIA/PULSE ให้ครบและเป็นตัวเลข"}), 400
    if si <= 1 or di <= 1 or pi <= 1:
        return jsonify({"error":"ค่าทั้ง 3 (SYS/DIA/PULSE) ต้องเป็นตัวเลขและมากกว่า 1"}), 400

    user_exist = False
    name_match = False
    reg_name = None
    with open(USERS_CSV_PATH, "r", encoding="utf-8") as f:
        for row in csv.reader(f):
            if row and row[0] == pid:
                user_exist = True
                if len(row) >= 2:
                    reg_name = row[1]
                    if (reg_name or "").strip() == name:
                        name_match = True

    if not user_exist:
        return jsonify({"error":"ไม่พบ ID นี้ กรุณาลงทะเบียน"}), 400
    if not name_match:
        return jsonify({"error": f"ชื่อไม่ตรงกับทะเบียน (คาดว่า: {reg_name or '-'} )"}), 400

    with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow([ts, pid, name, str(si), str(di), str(pi)])

    # save debug image
    debug_path = None
    if debug:
        if "," in debug: debug = debug.split(",",1)[1]
        img = base64.b64decode(debug)
        safe = "".join(c for c in pid if c.isalnum())
        fname = f"{ts.replace(':','').replace(' ','_')}__{safe}.png"
        debug_path = os.path.join(DEBUG_DIR, fname)
        open(debug_path,"wb").write(img)

    return jsonify({"ok":True, "debug_path":debug_path, "path": debug_path})

# -------- Lookup user by name (for auto-fill) --------
@app.route("/api/user_by_name/<path:full_name>")
def api_user_by_name(full_name):
    name_query = (full_name or "").strip()
    if not name_query:
        return jsonify({"ok": True, "user": None})
    name_q_lower = name_query.lower()

    if not os.path.exists(USERS_CSV_PATH):
        return jsonify({"ok": True, "user": None})

    exact_match = None
    contains_match = None
    with open(USERS_CSV_PATH, "r", encoding="utf-8") as f:
        r = csv.reader(f)
        # skip header if present
        header = next(r, None)
        for row in r:
            if not row or len(row) < 2:
                continue
            uid, full_name_row = row[0], row[1]
            fn_lower = (full_name_row or "").lower()
            if fn_lower == name_q_lower and not exact_match:
                exact_match = {"user_id": uid, "full_name": full_name_row}
            if name_q_lower in fn_lower and not contains_match:
                contains_match = {"user_id": uid, "full_name": full_name_row}

    user = exact_match or contains_match
    return jsonify({"ok": True, "user": user})

# -------- List users for autocomplete --------
@app.route("/api/users")
def api_users():
    users=[]
    with open(USERS_CSV_PATH, "r", encoding="utf-8") as f:
        r=csv.reader(f); next(r)
        for u in r:
            users.append({"user_id":u[0],"full_name":u[1]})
    return jsonify({"ok":True,"users":users})

# -------- Lookup user by ID (reverse auto-fill) --------
@app.route("/api/user_by_id/<user_id>")
def api_user_by_id(user_id):
    uid = (user_id or "").strip()
    if not uid:
        return jsonify({"ok": True, "user": None})

    if not os.path.exists(USERS_CSV_PATH):
        return jsonify({"ok": True, "user": None})

    with open(USERS_CSV_PATH, "r", encoding="utf-8") as f:
        r = csv.reader(f)
        header = next(r, None)
        for row in r:
            if not row or len(row) < 2:
                continue
            if row[0] == uid:
                return jsonify({"ok": True, "user": {"user_id": row[0], "full_name": row[1]}})
    return jsonify({"ok": True, "user": None})

# -------- Main --------
#if __name__ == "__main__":
#    app.run(host="0.0.0.0", port=5000, debug=True)
