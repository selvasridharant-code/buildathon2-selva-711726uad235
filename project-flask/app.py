"""
Study Hub — Flask Application with JSON Persistence, Email Login,
Real Quiz Mode, and Class Notes (.txt / .pdf) Upload & Q&A.
"""
from datetime import date, datetime
import io
import json
from pathlib import Path
import re

from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from pypdf import PdfReader
import requests

app = Flask(__name__)
app.secret_key = "study-hub-buildathon-secret-key"

DATA_FILE = Path(__file__).resolve().parent / "data.json"

DEFAULT_DATA = {
    "users": {
        "student@studyhub.com": "study123",
        "selva@studyhub.com": "studyhub",
    },
    "items": [
        "Revise Flask routing and Jinja2 templates",
        "Practice 5 flashcards before sleep",
    ],
    "cards": [
        {
            "q": "What is Flask?",
            "a": "Flask is a lightweight Python web framework used for building web apps and APIs.",
        },
        {
            "q": "Which folder stores HTML files in Flask?",
            "a": "templates",
        },
    ],
    "docs": [],
    "exams": [],
    "quiz_stats": {
        "best_score": 0,
        "best_total": 0,
        "attempts": 0,
    },
    "gamification": {
        "points": 10,
        "streak": 1,
        "last_active": "",
        "pomodoros": 0,
    },
}


def load_data():
    """Load persistent app data from data.json, creating it if missing."""
    if not DATA_FILE.exists():
        save_data(DEFAULT_DATA)
        return json.loads(json.dumps(DEFAULT_DATA))
    try:
        with DATA_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        for key, val in DEFAULT_DATA.items():
            if key not in data:
                data[key] = json.loads(json.dumps(val))
        return data
    except (json.JSONDecodeError, OSError):
        return json.loads(json.dumps(DEFAULT_DATA))


def save_data(data):
    """Persist app data to data.json."""
    with DATA_FILE.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def record_activity(data, points=0, pomodoro=False):
    """Update daily study streak, points, and pomodoro count."""
    g = data.setdefault("gamification", {"points": 0, "streak": 1, "last_active": "", "pomodoros": 0})
    today = date.today().isoformat()
    last = g.get("last_active", "")
    if last and last != today:
        try:
            diff = (date.today() - date.fromisoformat(last)).days
            if diff == 1:
                g["streak"] = g.get("streak", 1) + 1
            elif diff > 1:
                g["streak"] = 1
        except ValueError:
            g["streak"] = 1
    elif not last:
        g["streak"] = max(1, g.get("streak", 1))
    g["last_active"] = today
    g["points"] = g.get("points", 0) + points
    if pomodoro:
        g["pomodoros"] = g.get("pomodoros", 0) + 1


def compute_badges(data):
    """Return list of achievement badges with unlocked status."""
    g = data.get("gamification", {})
    q = data.get("quiz_stats", {})
    return [
        {"icon": "📝", "name": "Note Taker", "desc": "Add 3+ study notes", "unlocked": len(data.get("items", [])) >= 3},
        {"icon": "🎯", "name": "Quiz Master", "desc": "Complete a quiz", "unlocked": q.get("attempts", 0) >= 1},
        {"icon": "⏱️", "name": "Focus Champ", "desc": "Finish 1 Pomodoro session", "unlocked": g.get("pomodoros", 0) >= 1},
        {"icon": "📚", "name": "Bookworm", "desc": "Upload 1+ study file", "unlocked": len(data.get("docs", [])) >= 1},
        {"icon": "🔥", "name": "Streak Star", "desc": "Earn 50+ study points", "unlocked": g.get("points", 0) >= 50},
    ]


def generate_cards_from_text(text, max_cards=5):
    """Extract key definition/fact sentences from notes and convert to Q&A flashcards."""
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+|\n+", text)
        if 20 <= len(s.strip()) <= 220
    ]
    cards = []
    seen_q = set()
    patterns = [
        re.compile(r"^([A-Za-z0-9 ,()-]{3,50}?)\s+(?:is|are|refers to|means|represents)\s+(.+)$", re.IGNORECASE),
        re.compile(r"^([A-Za-z0-9 ,()-]{3,50}?)\s*:\s*(.+)$"),
    ]
    for s in sentences:
        for pat in patterns:
            m = pat.match(s)
            if m:
                topic = m.group(1).strip(" :-")
                ans = m.group(2).strip()
                q = f"What is {topic}?" if not topic.lower().startswith("what") else topic
                if q.lower() not in seen_q and len(ans) >= 8:
                    seen_q.add(q.lower())
                    cards.append({"q": q, "a": ans})
                    break
        if len(cards) >= max_cards:
            break

    # Fallback: turn top informative sentences into "Explain: <first words>..."
    if len(cards) < max_cards:
        for s in sentences:
            words = s.split()
            if len(words) >= 6:
                q = f"Explain: {' '.join(words[:5])}..."
                if q.lower() not in seen_q:
                    seen_q.add(q.lower())
                    cards.append({"q": q, "a": s})
            if len(cards) >= max_cards:
                break
    return cards


def extract_text_from_pdf(raw_bytes):
    """
    Extract clean readable text from text-based PDFs using pypdf.
    Returns "" for scanned/image-only PDFs instead of dumping raw stream/ASCII85 bytes.
    """
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages_text = []
        for page in reader.pages:
            txt = (page.extract_text() or "").strip()
            if txt:
                pages_text.append(txt)
        return "\n".join(pages_text).strip()
    except Exception as e:
        print("pypdf extract error:", e)
        return ""


def search_notes(docs, question, doc_idx=None):
    """Find the most relevant sentences/passages from uploaded notes for a question."""
    stop_words = {
        "what", "is", "are", "the", "a", "an", "in", "on", "of", "to", "for",
        "and", "or", "how", "why", "when", "where", "who", "which", "explain",
        "define", "tell", "me", "about", "with", "from", "by", "do", "does",
        "used", "this", "that", "these", "those",
    }
    words = [
        w for w in re.findall(r"[a-z0-9]+", question.lower())
        if len(w) > 1 and w not in stop_words
    ]
    if not words:
        words = re.findall(r"[a-z0-9]+", question.lower())

    target_docs = docs
    if doc_idx is not None and 0 <= doc_idx < len(docs):
        target_docs = [docs[doc_idx]]

    results = []
    skip_prefixes = ("Title (", "Author (", "Creator (", "Producer (", "PDF ")
    for doc in target_docs:
        content = doc.get("content", "")
        # Split into sentences or lines
        segments = [
            seg.strip()
            for seg in re.split(r"(?<=[.!?])\s+|\n+", content)
            if len(seg.strip()) >= 8
        ]
        for seg in segments:
            if seg.startswith(skip_prefixes) or " 0 R" in seg or seg.startswith("FEFF"):
                continue
            seg_lower = seg.lower()
            score = sum(1 for w in words if w in seg_lower)
            if score > 0:
                results.append({
                    "filename": doc["filename"],
                    "text": seg,
                    "score": score,
                })

    results.sort(key=lambda r: r["score"], reverse=True)
    return results[:5]


def tamil_to_tanglish(text):
    """Transliterate Tamil Unicode script into readable Tanglish (Latin script)."""
    vowels = {
        "அ": "a", "ஆ": "aa", "இ": "i", "ஈ": "ee", "உ": "u", "ஊ": "oo",
        "எ": "e", "ஏ": "ae", "ஐ": "ai", "ஒ": "o", "ஓ": "oo", "ஔ": "au", "ஃ": "ak",
    }
    consonants = {
        "க": "k", "ங": "ng", "ச": "ch", "ஞ": "nj", "ட": "t", "ண": "n",
        "த": "th", "ந": "n", "ப": "p", "ம": "m", "ய": "y", "ர": "r",
        "ல": "l", "வ": "v", "ழ": "zh", "ள": "l", "ற": "r", "ன": "n",
        "ஜ": "j", "ஷ": "sh", "ஸ": "s", "ஹ": "h",
    }
    signs = {
        "ா": "aa", "ி": "i", "ீ": "ee", "ு": "u", "ூ": "oo",
        "ெ": "e", "ே": "ae", "ை": "ai", "ொ": "o", "ோ": "oo", "ௌ": "au",
        "்": "",
    }
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in vowels:
            out.append(vowels[ch])
        elif ch in consonants:
            base = consonants[ch]
            if i + 1 < n and text[i + 1] in signs:
                out.append(base + signs[text[i + 1]])
                i += 1
            else:
                out.append(base + "a")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def translate_text(text, target_lang):
    """
    Translate text to English ('en'), Tamil ('ta'), Tanglish ('tanglish'), or Malayalam ('ml').
    Uses Google Translate public endpoint with romanization for Tanglish and graceful fallback.
    """
    if not text or target_lang == "en":
        return text

    tl = "ta" if target_lang == "tanglish" else target_lang
    if tl not in ("ta", "ml", "en"):
        return text

    snippet = text[:1500]
    dt_param = ["t", "rm"] if target_lang == "tanglish" else ["t"]
    try:
        resp = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": tl, "dt": dt_param, "q": snippet},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if resp.status_code == 200:
            payload = resp.json()
            if target_lang == "tanglish":
                # Prefer Google's natural romanization (dt=rm) when available
                roman_parts = [
                    part[2]
                    for part in payload[0]
                    if part and len(part) >= 3 and part[2]
                ]
                if roman_parts:
                    return " ".join(roman_parts)
                translated_ta = "".join(part[0] for part in payload[0] if part and part[0])
                return tamil_to_tanglish(translated_ta)
            return "".join(part[0] for part in payload[0] if part and part[0])
    except Exception as e:
        print("Translate error:", e)

    return text


def grade_answer(user_ans, expected_ans):
    """Fair grading: exact match OR high keyword overlap."""
    u = user_ans.strip().lower()
    e = expected_ans.strip().lower()
    if not u:
        return False
    if u == e or (len(u) >= 3 and (u in e or e in u)):
        return True

    stop = {"is", "a", "an", "the", "of", "to", "in", "for", "and", "or", "used"}
    e_words = {w for w in re.findall(r"[a-z0-9]+", e) if w not in stop}
    u_words = {w for w in re.findall(r"[a-z0-9]+", u) if w not in stop}
    if not e_words:
        return u == e
    overlap = len(e_words & u_words) / len(e_words)
    return overlap >= 0.5


# ---------- Auth Routes ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if "user" in session:
        return redirect(url_for("home"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        data = load_data()

        if email in data["users"] and data["users"][email] == password:
            session["user"] = email
            record_activity(data, points=5)
            save_data(data)
            flash(f"Welcome back, {email}!", "success")
            return redirect(url_for("home"))

        flash("Invalid email ID or password. Please try again!", "error")

    return render_template("login.html")


@app.route("/register", methods=["POST"])
def register():
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    if not email or "@" not in email or not password:
        flash("Please enter a valid email ID and password.", "error")
        return redirect(url_for("login", mode="register"))

    data = load_data()
    if email in data["users"]:
        flash("This email ID is already registered. Please sign in.", "error")
        return redirect(url_for("login"))

    data["users"][email] = password
    save_data(data)
    session["user"] = email
    flash(f"Account created! Welcome to Study Hub, {email}!", "success")
    return redirect(url_for("home"))


@app.route("/logout")
def logout():
    session.pop("user", None)
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


# ---------- Dashboard & Notes ----------
@app.route("/")
def home():
    if "user" not in session:
        return redirect(url_for("login"))
    data = load_data()
    today = date.today()
    exams_view = []
    for idx, ex in enumerate(data.get("exams", [])):
        try:
            d = date.fromisoformat(ex["date"])
            days_left = (d - today).days
        except (ValueError, KeyError):
            days_left = None
        exams_view.append({
            "idx": idx,
            "subject": ex.get("subject", ""),
            "date": ex.get("date", ""),
            "days_left": days_left,
        })
    exams_view.sort(key=lambda x: (x["days_left"] is None, x["days_left"] if x["days_left"] is not None else 9999))

    return render_template(
        "index.html",
        items=data["items"],
        cards_count=len(data["cards"]),
        docs_count=len(data["docs"]),
        quiz_stats=data["quiz_stats"],
        exams=exams_view,
        gamification=data.get("gamification", {"points": 0, "streak": 1, "pomodoros": 0}),
        badges=compute_badges(data),
    )


@app.route("/add", methods=["POST"])
def add():
    if "user" not in session:
        return redirect(url_for("login"))
    item = request.form.get("item", "").strip()
    if item:
        data = load_data()
        data["items"].append(item)
        record_activity(data, points=5)
        save_data(data)
    return redirect(url_for("home"))


@app.route("/add-exam", methods=["POST"])
def add_exam():
    if "user" not in session:
        return redirect(url_for("login"))
    subject = request.form.get("subject", "").strip()
    exam_date = request.form.get("exam_date", "").strip()
    if subject and exam_date:
        data = load_data()
        data.setdefault("exams", []).append({"subject": subject, "date": exam_date})
        save_data(data)
        flash(f"Added exam countdown for '{subject}'!", "success")
    return redirect(url_for("home"))


@app.route("/delete-exam/<int:idx>", methods=["POST"])
def delete_exam(idx):
    if "user" not in session:
        return redirect(url_for("login"))
    data = load_data()
    exams = data.get("exams", [])
    if 0 <= idx < len(exams):
        exams.pop(idx)
        save_data(data)
    return redirect(url_for("home"))


@app.route("/pomodoro-complete", methods=["POST"])
def pomodoro_complete():
    if "user" not in session:
        return jsonify({"ok": False}), 401
    data = load_data()
    record_activity(data, points=15, pomodoro=True)
    save_data(data)
    return jsonify({
        "ok": True,
        "points": data["gamification"]["points"],
        "streak": data["gamification"]["streak"],
        "pomodoros": data["gamification"]["pomodoros"],
    })


@app.route("/delete-item/<int:idx>", methods=["POST"])
def delete_item(idx):
    if "user" not in session:
        return redirect(url_for("login"))
    data = load_data()
    if 0 <= idx < len(data["items"]):
        data["items"].pop(idx)
        save_data(data)
    return redirect(url_for("home"))


# ---------- Real Quiz Mode ----------
@app.route("/quiz", methods=["GET", "POST"])
def quiz():
    if "user" not in session:
        return redirect(url_for("login"))

    data = load_data()
    cards = data["cards"]
    results = None
    score = None
    total = len(cards)

    if request.method == "POST" and cards:
        results = []
        score = 0
        for idx, c in enumerate(cards):
            user_ans = request.form.get(f"answer_{idx}", "").strip()
            is_correct = grade_answer(user_ans, c["a"])
            if is_correct:
                score += 1
            results.append({
                "q": c["q"],
                "expected": c["a"],
                "user_ans": user_ans or "(No answer)",
                "correct": is_correct,
            })

        data["quiz_stats"]["attempts"] += 1
        prev_best = data["quiz_stats"].get("best_score", 0)
        if score >= prev_best:
            data["quiz_stats"]["best_score"] = score
            data["quiz_stats"]["best_total"] = total
        record_activity(data, points=10 + score * 5)
        save_data(data)

    return render_template(
        "quiz.html",
        cards=cards,
        results=results,
        score=score,
        total=total,
        quiz_stats=data["quiz_stats"],
    )


@app.route("/add-card", methods=["POST"])
def add_card():
    if "user" not in session:
        return redirect(url_for("login"))
    q = request.form.get("q", "").strip()
    a = request.form.get("a", "").strip()
    if q and a:
        data = load_data()
        data["cards"].append({"q": q, "a": a})
        save_data(data)
    return redirect(url_for("quiz"))


@app.route("/delete-card/<int:idx>", methods=["POST"])
def delete_card(idx):
    if "user" not in session:
        return redirect(url_for("login"))
    data = load_data()
    if 0 <= idx < len(data["cards"]):
        data["cards"].pop(idx)
        save_data(data)
    return redirect(url_for("quiz"))


# ---------- Class Notes / PDF Upload & Q&A ----------
@app.route("/notes-qa", methods=["GET", "POST"])
def notes_qa():
    if "user" not in session:
        return redirect(url_for("login"))

    data = load_data()
    question = ""
    answers = None
    selected_lang = request.form.get("lang", "en")
    selected_doc = request.form.get("doc_idx", "all")
    translated_preview = None
    preview_filename = None

    if request.method == "POST":
        action = request.form.get("action")
        if action == "upload":
            uploaded = request.files.get("note_file")
            if not uploaded or not uploaded.filename:
                flash("Please choose a .txt or .pdf file to upload.", "error")
            else:
                fname = uploaded.filename
                ext = Path(fname).suffix.lower()
                raw = uploaded.read()
                if ext == ".txt":
                    text = raw.decode("utf-8", errors="ignore").strip()
                elif ext == ".pdf":
                    text = extract_text_from_pdf(raw).strip()
                else:
                    flash("Only .txt and .pdf files are supported.", "error")
                    text = ""

                if text:
                    data["docs"].append({
                        "filename": fname,
                        "content": text,
                        "uploaded_at": datetime.now().strftime("%d %b %Y, %I:%M %p"),
                    })
                    record_activity(data, points=10)
                    save_data(data)
                    preview_filename = fname
                    translated_preview = translate_text(text[:600], selected_lang)
                    flash(f"Uploaded '{fname}' successfully!", "success")
                elif ext in (".txt", ".pdf"):
                    flash("No selectable text found in this PDF (it may be a scanned/image PDF). Please upload a text-based PDF or a .txt file!", "error")

        elif action == "ask":
            question = request.form.get("question", "").strip()
            if question:
                doc_filter = int(selected_doc) if selected_doc.isdigit() else None
                raw_answers = search_notes(data["docs"], question, doc_idx=doc_filter)
                answers = []
                for ans in raw_answers:
                    answers.append({
                        "filename": ans["filename"],
                        "text": translate_text(ans["text"], selected_lang),
                        "original": ans["text"],
                        "score": ans["score"],
                    })

        elif action == "translate_doc":
            doc_idx = int(request.form.get("doc_idx", -1))
            if 0 <= doc_idx < len(data["docs"]):
                doc = data["docs"][doc_idx]
                preview_filename = doc["filename"]
                translated_preview = translate_text(doc["content"][:800], selected_lang)

    return render_template(
        "notes_qa.html",
        docs=data["docs"],
        question=question,
        answers=answers,
        selected_lang=selected_lang,
        selected_doc=selected_doc,
        translated_preview=translated_preview,
        preview_filename=preview_filename,
    )


@app.route("/generate-flashcards/<int:doc_idx>", methods=["POST"])
def generate_flashcards(doc_idx):
    if "user" not in session:
        return redirect(url_for("login"))
    data = load_data()
    if 0 <= doc_idx < len(data["docs"]):
        doc = data["docs"][doc_idx]
        new_cards = generate_cards_from_text(doc["content"], max_cards=5)
        existing_q = {c["q"].lower() for c in data["cards"]}
        added = 0
        for c in new_cards:
            if c["q"].lower() not in existing_q:
                data["cards"].append(c)
                existing_q.add(c["q"].lower())
                added += 1
        if added > 0:
            record_activity(data, points=added * 3)
            save_data(data)
            flash(f"⚡ Generated {added} flashcards from '{doc['filename']}'! Check Quiz Mode.", "success")
        else:
            flash("Flashcards from this file are already in Quiz Mode!", "info")
    return redirect(url_for("notes_qa"))


@app.route("/delete-doc/<int:idx>", methods=["POST"])
def delete_doc(idx):
    if "user" not in session:
        return redirect(url_for("login"))
    data = load_data()
    if 0 <= idx < len(data["docs"]):
        data["docs"].pop(idx)
        save_data(data)
    return redirect(url_for("notes_qa"))


@app.route("/about")
def about():
    return render_template("about.html")


if __name__ == "__main__":
    app.run(debug=True, port=8000)
