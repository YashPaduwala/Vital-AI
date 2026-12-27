from __future__ import annotations

import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import csv
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Any, Iterator
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import joblib
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask import Flask, abort, g, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("FLASK_SECRET_KEY"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE=os.getenv("SESSION_COOKIE_SAMESITE", "Lax"),
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "1").lower() in {"1", "true", "yes"},
    SESSION_COOKIE_PARTITIONED=os.getenv("SESSION_COOKIE_PARTITIONED", "0").lower() in {"1", "true", "yes"},
    PERMANENT_SESSION_LIFETIME=60 * 60 * 8,
    MAX_CONTENT_LENGTH=8 * 1024 * 1024,
)

if (not app.config["SECRET_KEY"] or len(app.config["SECRET_KEY"]) < 32
        or any(marker in app.config["SECRET_KEY"].upper() for marker in ("REPLACE_", "CHANGE_ME", "GENERATE_", "YOUR_"))):
    raise RuntimeError("Set FLASK_SECRET_KEY to a unique random value of at least 32 characters in .env.")

condition_model_bundle = joblib.load(ROOT / "model_artifacts" / "condition_classifier.joblib")
if not isinstance(condition_model_bundle, dict) or not {
    "model",
    "feature_columns",
    "target_column",
}.issubset(condition_model_bundle):
    raise RuntimeError("The condition classifier bundle is invalid.")


def load_condition_feature_ranges() -> dict[str, tuple[float, float]]:
    columns = condition_model_bundle["feature_columns"]
    values_by_column: dict[str, list[float]] = {column: [] for column in columns}
    try:
        with (ROOT / "health_markers_cleaned.csv.csv").open(encoding="utf-8-sig", newline="") as dataset_file:
            for row in csv.DictReader(dataset_file):
                for column in columns:
                    try:
                        value = float(row[column])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if math.isfinite(value):
                        values_by_column[column].append(value)
    except OSError as error:
        app.logger.error("Could not load training data ranges: %s", error)
        return {}

    return {
        column: (min(values), max(values))
        for column, values in values_by_column.items()
        if values
    }


condition_feature_ranges = load_condition_feature_ranges()

limiter = Limiter(
    get_remote_address,
    app=app,
    storage_uri=os.getenv("RATE_LIMIT_STORAGE_URI", "memory://"),
    default_limits=[],
)


class DatabaseUnavailable(RuntimeError):
    pass


class OllamaUnavailable(RuntimeError):
    pass


def connect_database():
    required = ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD")
    if any(not os.getenv(key) for key in required):
        raise DatabaseUnavailable("Set DB_HOST, DB_NAME, DB_USER, and DB_PASSWORD in .env.")
    db_host = os.environ["DB_HOST"].strip()
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    ssl_ca = os.getenv("DB_SSL_CA", "").strip()
    if not ssl_ca and db_host.lower() not in local_hosts:
        raise DatabaseUnavailable(
            "Set DB_SSL_CA to the PostgreSQL server's trusted CA certificate for remote database connections."
        )

    try:
        options = {
            "host": db_host,
            "port": int(os.getenv("DB_PORT", "5432")),
            "dbname": os.environ["DB_NAME"],
            "user": os.environ["DB_USER"],
            "password": os.environ["DB_PASSWORD"],
            "connect_timeout": 5,
        }
        if ssl_ca:
            ca_path = Path(ssl_ca).expanduser()
            if not ca_path.is_absolute():
                ca_path = ROOT / ca_path
            if not ca_path.is_file():
                raise DatabaseUnavailable("DB_SSL_CA must point to an existing PostgreSQL CA certificate file.")
            options.update(
                sslmode="verify-full",
                sslrootcert=str(ca_path.resolve()),
            )
        else:
            options["sslmode"] = "disable"
        return psycopg.connect(**options)
    except DatabaseUnavailable:
        raise
    except (psycopg.Error, ValueError) as error:
        raise DatabaseUnavailable("Could not connect to PostgreSQL. Check the server and .env settings.") from error


@contextmanager
def database_cursor() -> Iterator[tuple[Any, Any]]:
    connection = connect_database()
    cursor = None
    try:
        cursor = connection.cursor(row_factory=dict_row)
        yield connection, cursor
        connection.commit()
    except Exception:
        try:
            connection.rollback()
        except psycopg.Error:
            app.logger.exception("PostgreSQL transaction rollback failed")
        raise
    finally:
        try:
            if cursor is not None:
                cursor.close()
        finally:
            connection.close()


def api_error(message: str, status: int):
    return jsonify({"error": message}), status


def request_local_ollama_reply(
    message: str,
    language: str,
    history: list[dict[str, str]] | None = None,
) -> tuple[str, str]:
    model = os.getenv("OLLAMA_MODEL", "qwen2.5:3b").strip()
    if not model or len(model) > 100 or any(ord(character) < 33 for character in model):
        raise OllamaUnavailable("OLLAMA_MODEL must be a non-empty model name of at most 100 characters.")

    language_instructions = {
        "auto": (
            "Reply in the same language as the user. For Hindi, use clear Hindi in Devanagari; "
            "for English, use clear English. For mixed Hindi and English, use natural Hinglish."
        ),
        "en": "Reply entirely in clear, plain English. Do not include Hindi or Hinglish.",
        "hi": (
            "Reply entirely in clear Hindi using Devanagari script. Keep standard medical names "
            "and abbreviations where appropriate; do not use Hinglish or switch to English."
        ),
    }
    if language not in language_instructions:
        raise ValueError("language must be auto, en, or hi.")

    system_prompt = (
        "You are VITAL, a cautious health-information assistant, not a clinician. "
        "Use a warm, calm, professional tone and answer the general question directly in simple "
        "language. Keep the reply conversational and concise, acknowledge the user's concern, and ask "
        "at most one natural follow-up question when it would help; do not force a question. When useful, "
        "organize the reply into a short explanation and practical questions to discuss with a clinician. "
        "Avoid alarmist or falsely reassuring language, and never invent "
        "citations or sources. Provide brief general education only. Do not diagnose, estimate an "
        "individual's disease probability, interpret a patient's record, or prescribe, start, stop, "
        "or change medicines or doses. The current message and supplied recent messages in this chat "
        "are the only context; do not claim access to records. "
        "Do not repeat names or other identifiers from the message. If the user reports current "
        "chest pain or pressure, severe breathing difficulty, fainting, or stroke signs, tell them "
        "to call their local emergency number now and not wait for this chat. For other new or "
        "worsening symptoms, advise contacting a qualified clinician promptly. If uncertain, say "
        "so and suggest an appropriate clinician. Never invent test values, sources, or certainty. "
        + language_instructions[language]
    )
    request_body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            *(history or []),
            {"role": "user", "content": message},
        ],
        "stream": False,
        "options": {"temperature": 0.2, "num_predict": 320},
    }).encode("utf-8")
    ollama_request = Request(
        "http://127.0.0.1:11434/api/chat",
        data=request_body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urlopen(ollama_request, timeout=45) as response:
            response_body = response.read(1_000_001)
    except HTTPError as error:
        if error.code == 404:
            raise OllamaUnavailable(
                f"Ollama could not find model '{model}'. Start Ollama and run `ollama pull {model}`."
            ) from error
        raise OllamaUnavailable(f"Ollama returned HTTP {error.code}.") from error
    except (URLError, TimeoutError, OSError) as error:
        raise OllamaUnavailable(
            "Could not reach local Ollama at 127.0.0.1:11434. Start Ollama and try again."
        ) from error

    if len(response_body) > 1_000_000:
        raise OllamaUnavailable("Ollama returned an unexpectedly large response.")
    try:
        payload = json.loads(response_body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OllamaUnavailable("Ollama returned invalid JSON.") from error
    assistant_message = payload.get("message") if isinstance(payload, dict) else None
    reply = assistant_message.get("content") if isinstance(assistant_message, dict) else None
    if not isinstance(reply, str) or not reply.strip():
        raise OllamaUnavailable("Ollama returned an empty response.")
    return reply.strip(), model


def ollama_request_needs_rule_engine(message: str) -> bool:
    rule_only_topics = re.compile(
        r"\b(?:patient|record|profile|summary|missing|review flags?|diagnos\w*|"
        r"prescri\w*|medication|medicine|dosage|dose|pill|दवा|गोली|start taking|stop taking|"
        r"risk score|probability|palpitations?|fainting|dizziness|swelling)\b|"
        r"\b(?:should|can|may)\s+i\s+(?:start|stop|take|change|increase|reduce)\b|"
        r"\bis it safe to\s+(?:start|stop|take)\b|"
        r"\b(my|personal|mera|meri|mere)\b.{0,35}\b(risk|chance|probability)\b|"
        r"(?:मेरा|मेरी|मेरे|मुझे|मैं).{0,35}(?:जोखिम|संभावना|रिस्क)|"
        r"\b(?:my|i have|i've|i am|i'm|mera|meri|mere)\b.{0,80}\b(?:symptoms?|blood pressure|bp|ldl|hdl|cholesterol|triglycerides|glucose|hba1c|a1c|bmi)\b|"
        r"\b(?:blood pressure|bp|ldl|hdl|cholesterol|triglycerides|glucose|hba1c|a1c|bmi)\b.{0,80}\b(?:my|i have|i've|i am|i'm|mera|meri|mere)\b|"
        r"(?:मेरा|मेरी|मेरे|मुझे|मैं).{0,80}(?:symptoms?|blood pressure|bp|ldl|hdl|cholesterol|triglycerides|glucose|hba1c|a1c|bmi|लक्षण|ब्लड प्रेशर|एलडीएल|एचडीएल|कोलेस्ट्रॉल|ट्राइग्लिसराइड|ग्लूकोज़|शुगर|एचबीए1सी|बीएमआई)|"
        r"chest pain|chest pressure|chest discomfort|shortness of breath|"
        r"trouble breathing|difficulty breathing|stroke signs|heart attack|one-sided weakness|"
        r"sudden confusion|सीने में दर्द|छाती में दर्द|सीने पर दबाव|सांस लेने में तकलीफ|"
        r"सांस फूलना|बेहोशी|हार्ट अटैक|स्ट्रोक के संकेत",
        re.IGNORECASE,
    )
    return bool(rule_only_topics.search(message))


def login_required(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        user_id = session.get("user_id")
        if not user_id:
            return api_error("Please sign in to continue.", 401)
        try:
            with database_cursor() as (_, cursor):
                cursor.execute(
                    "SELECT user_id, email, display_name, role, patient_id FROM users WHERE user_id = %s",
                    (user_id,),
                )
                user = cursor.fetchone()
        except DatabaseUnavailable:
            raise
        if not user:
            session.clear()
            return api_error("Your session has expired. Please sign in again.", 401)
        g.vital_user = user
        return handler(*args, **kwargs)

    return wrapped


def role_required(role: str):
    def decorate(handler):
        @wraps(handler)
        @login_required
        def wrapped(*args, **kwargs):
            if g.vital_user["role"] != role:
                return api_error("You do not have permission to perform this action.", 403)
            return handler(*args, **kwargs)

        return wrapped

    return decorate


@app.before_request
def verify_csrf_token():
    if request.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        expected = session.get("csrf_token")
        supplied = request.headers.get("X-CSRF-Token", "")
        if not expected or not hmac.compare_digest(expected, supplied):
            return api_error("This request could not be verified. Refresh the page and try again.", 403)
    return None


@app.after_request
def set_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=()"
    allowed_origins = {
        origin.strip().rstrip("/")
        for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    }
    request_origin = request.headers.get("Origin", "").rstrip("/")
    if request.path.startswith("/api/") and request_origin in allowed_origins:
        response.headers["Access-Control-Allow-Origin"] = request_origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-CSRF-Token"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        response.headers.add("Vary", "Origin")
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(DatabaseUnavailable)
def handle_database_unavailable(error):
    app.logger.warning("Database unavailable: %s", error)
    return api_error(str(error), 503)


@app.errorhandler(psycopg.Error)
def handle_database_error(error):
    app.logger.exception("PostgreSQL request failed")
    return api_error("The database request failed. Check the server logs for details.", 503)


@app.errorhandler(413)
def handle_large_request(_error):
    return api_error("The uploaded dataset is too large. Split it into smaller workbooks and try again.", 413)


@app.errorhandler(429)
def handle_rate_limit(_error):
    return api_error("Too many attempts. Wait a little while before trying again.", 429)


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": user["user_id"],
        "email": user["email"],
        "display_name": user["display_name"],
        "role": user["role"],
        "patient_id": user["patient_id"],
    }


def normalize_patient(record: Any) -> tuple[str, str, dict[str, Any]]:
    if not isinstance(record, dict):
        raise ValueError("Each patient record must be an object.")
    patient = dict(record)
    name = str(patient.get("name") or "").strip()
    if not name or len(name) > 150:
        raise ValueError("Each patient needs a name of 1–150 characters.")
    patient_id = str(patient.get("patient_id") or patient.get("id") or "").strip()
    if not patient_id:
        patient_id = f"VT-{secrets.token_hex(5).upper()}"
    if len(patient_id) > 64:
        raise ValueError("Patient IDs must be 64 characters or fewer.")
    patient["id"] = patient_id
    patient["patient_id"] = patient_id
    patient["name"] = name
    return patient_id, name, patient


CSV_FIELD_ALIASES = {
    "glucose": {"bloodglucose", "glucose", "fastingglucose"},
    "hba1c": {"hba1c"},
    "systolic": {"systolicbp", "systolic"},
    "diastolic": {"diastolicbp", "diastolic"},
    "ldl": {"ldl"},
    "hdl": {"hdl"},
    "triglycerides": {"triglycerides", "triglyceride"},
    "hemoglobin": {"haemoglobin", "hemoglobin"},
    "mcv": {"mcv"},
    "targetCondition": {"condition", "target", "targetcondition", "label"},
}
CSV_REQUIRED_FIELDS = set(CSV_FIELD_ALIASES)
CSV_NUMERIC_FIELDS = {
    "glucose", "hba1c", "systolic", "diastolic", "ldl", "hdl",
    "triglycerides", "hemoglobin", "mcv",
}


def parse_marker_csv(file_storage: Any, doctor_id: int) -> list[tuple[str, str, dict[str, Any]]]:
    content = file_storage.read()
    if not content:
        raise ValueError("The selected CSV file is empty.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("The CSV must be encoded as UTF-8.") from error

    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not reader.fieldnames:
        raise ValueError("The CSV must include a header row.")
    if len(reader.fieldnames) > 100 or any(header is None for header in reader.fieldnames):
        raise ValueError("The CSV header row is invalid.")

    column_for_field: dict[str, str] = {}
    for header in reader.fieldnames:
        canonical = re.sub(r"[^a-z0-9]", "", (header or "").lower())
        for field, aliases in CSV_FIELD_ALIASES.items():
            if canonical in aliases:
                if field in column_for_field:
                    raise ValueError(f"The CSV contains more than one column for {field}.")
                column_for_field[field] = header
                break
    missing = CSV_REQUIRED_FIELDS.difference(column_for_field)
    if missing:
        raise ValueError(
            "CSV is missing required health-marker columns: "
            + ", ".join(sorted(missing))
            + "."
        )

    file_digest = hashlib.sha256(content).hexdigest()[:12].upper()
    imported: list[tuple[str, str, dict[str, Any]]] = []
    for row_number, row in enumerate(reader, start=2):
        if None in row:
            raise ValueError(f"CSV row {row_number} has more values than the header.")
        values = {
            field: (row.get(column) or "").strip()
            for field, column in column_for_field.items()
        }
        if not any(values.values()):
            continue
        patient: dict[str, Any] = {
            "id": f"HM-{doctor_id}-{file_digest}-{row_number - 1:05d}",
            "name": f"Record {row_number - 1:05d}",
            "initials": "R",
            "age": None,
            "sex": None,
            "targetCondition": values["targetCondition"] or None,
        }
        for field in CSV_NUMERIC_FIELDS:
            raw_value = values[field]
            if not raw_value:
                patient[field] = None
                continue
            try:
                number = float(raw_value.replace(",", ""))
            except ValueError as error:
                raise ValueError(
                    f"CSV row {row_number} has an invalid number in {column_for_field[field]}."
                ) from error
            if not math.isfinite(number):
                raise ValueError(
                    f"CSV row {row_number} has a non-finite value in {column_for_field[field]}."
                )
            patient[field] = number
        if len(imported) >= 30000:
            raise ValueError("This import supports at most 30,000 data rows per file.")
        imported.append(normalize_patient(patient))
    if not imported:
        raise ValueError("The CSV has headers but no health-marker data rows.")
    return imported


def serialize_patient(row: dict[str, Any]) -> dict[str, Any]:
    payload = row["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    result = dict(payload)
    result["id"] = row["patient_id"]
    result["patient_id"] = row["patient_id"]
    result["name"] = row["name"]
    return result


def create_registration_code() -> tuple[str, str]:
    code = secrets.token_urlsafe(24)
    digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
    return code, digest


@app.get("/")
def home():
    return send_from_directory(ROOT, "index.html")


@app.get("/<path:asset>")
def static_asset(asset: str):
    if asset not in {
        "app.js", "portal.js", "styles.css", "favicon.svg", "health_markers_cleaned.csv.csv",
        "heart-background.mp4", "heart-background-poster.jpg",
        "login.html", "signup.html", "config.js", "auth.js", "auth.css",
    }:
        abort(404)
    return send_from_directory(ROOT, asset)


@app.get("/api/model-metrics")
def model_metrics():
    metrics_path = ROOT / "model_artifacts" / "condition_classifier_metrics.json"
    try:
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        app.logger.error("Could not load condition classifier metrics: %s", error)
        return api_error("Model diagnostics are unavailable.", 503)
    if not isinstance(metrics, dict):
        app.logger.error("Condition classifier metrics must be a JSON object.")
        return api_error("Model diagnostics are unavailable.", 503)

    fields = (
        "task",
        "clinical_use",
        "evaluation_limitations",
        "dataset_rows",
        "unique_biomarker_profiles",
        "train_rows",
        "test_rows",
        "validation_method",
        "cross_validation",
        "class_counts",
        "test_class_counts",
        "majority_class_baseline_accuracy",
        "test_majority_class_baseline_accuracy",
        "accuracy",
        "balanced_accuracy",
        "macro_f1",
        "per_class",
        "confusion_matrix_labels",
        "confusion_matrix",
        "features",
        "target",
        "model",
        "model_selection",
        "best_parameters",
        "scikit_learn_version",
    )
    missing_fields = set(fields).difference(metrics)
    if missing_fields:
        app.logger.error(
            "Condition classifier metrics are missing required fields: %s",
            ", ".join(sorted(missing_fields)),
        )
        return api_error("Model diagnostics are unavailable.", 503)
    return jsonify({field: metrics[field] for field in fields if field in metrics})


@app.post("/api/predict-condition")
@limiter.limit("30 per minute")
def predict_condition():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error("Provide biomarker values as a JSON object.", 400)

    feature_columns = condition_model_bundle["feature_columns"]
    values = []
    for column in feature_columns:
        value = body.get(column)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return api_error(f"{column} must be a finite number.", 400)
        values.append(float(value))

    if any(column not in condition_feature_ranges for column in feature_columns):
        return api_error("The model's training data ranges are unavailable, so a safe dataset-label comparison cannot be made.", 503)
    out_of_range = [
        f"{column} ({value:g}; training range {condition_feature_ranges[column][0]:g}–{condition_feature_ranges[column][1]:g})"
        for column, value in zip(feature_columns, values)
        if not condition_feature_ranges[column][0] <= value <= condition_feature_ranges[column][1]
    ]
    if out_of_range:
        return api_error(
            "No dataset label was generated because these values fall outside the model's training data range: "
            + "; ".join(out_of_range)
            + ". Check decimal placement and units, then enter values on the dataset's scale.",
            422,
        )

    features_by_column = dict(zip(feature_columns, values))
    if (
        "Systolic_BP" in features_by_column
        and "Diastolic_BP" in features_by_column
        and features_by_column["Systolic_BP"] < features_by_column["Diastolic_BP"]
    ):
        return api_error(
            "No dataset label was generated because the entered systolic pressure is lower than the diastolic pressure. Check that the two values were not reversed.",
            422,
        )

    prediction = str(condition_model_bundle["model"].predict([values])[0])
    return jsonify({
        "prediction": prediction,
        "target": condition_model_bundle["target_column"],
        "notice": "This predicts the dataset-provided Condition label, not a medical diagnosis or heart-disease outcome.",
    })


@app.post("/api/assistant/ollama")
@limiter.limit("6 per minute")
def ollama_assistant():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error("Provide a JSON object with a message and language.", 400)
    message = body.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > 1200:
        return api_error("Message must contain 1 to 1,200 characters.", 400)
    language = body.get("language", "auto")
    if not isinstance(language, str) or language not in {"auto", "en", "hi"}:
        return api_error("Language must be auto, en, or hi.", 400)
    if ollama_request_needs_rule_engine(message):
        return api_error(
            "This topic stays with the local safety-aware assistant. Do not send patient-record or urgent-care questions to Ollama.",
            400,
        )

    history = body.get("history", [])
    if not isinstance(history, list) or len(history) > 6 or len(history) % 2:
        return api_error("Recent conversation history must contain up to three complete turns.", 400)
    safe_history = []
    for index, turn in enumerate(history):
        expected_role = "user" if index % 2 == 0 else "assistant"
        if (
            not isinstance(turn, dict)
            or set(turn) != {"role", "content"}
            or turn.get("role") != expected_role
            or not isinstance(turn.get("content"), str)
        ):
            return api_error("Recent conversation history has an invalid message.", 400)
        content = turn["content"].strip()
        if not content or len(content) > 1200:
            return api_error("Recent conversation messages must contain 1 to 1,200 characters.", 400)
        if expected_role == "user" and (
            ollama_request_needs_rule_engine(content)
            or re.search(r"\b(?:my name|name is|patient id|email|phone|address)\b|@", content, re.IGNORECASE)
        ):
            return api_error(
                "Sensitive or identifying conversation history stays with the local safety-aware assistant.",
                400,
            )
        safe_history.append({"role": expected_role, "content": content})
    if sum(len(turn["content"]) for turn in safe_history) > 3600:
        return api_error("Recent conversation history is too long.", 400)

    try:
        reply, model = request_local_ollama_reply(message.strip(), language, safe_history)
    except OllamaUnavailable as error:
        app.logger.warning("Local Ollama request failed: %s", error)
        return api_error(str(error), 503)
    return jsonify({"reply": reply, "model": model, "language": language})


@app.get("/healthz")
def health_check():
    """Liveness check only; intentionally does not expose dependency details."""
    return jsonify({"status": "ok"})


DOCTOR_PROFILE_TEXT = {"specialty": 120, "qualification": 150, "clinic": 150, "contact": 120, "about": 600}
REPORT_MARKERS = (
    "glucose", "hba1c", "systolic", "diastolic", "ldl", "hdl", "triglycerides", "hemoglobin", "mcv",
)


def read_doctor_profile(body: dict[str, Any]) -> dict[str, Any]:
    profile: dict[str, Any] = {}
    for field, limit in DOCTOR_PROFILE_TEXT.items():
        value = str(body.get(field) or "").strip()
        if len(value) > limit:
            raise ValueError(f"{field.title()} must be {limit} characters or fewer.")
        profile[field] = value
    if not profile["specialty"]:
        raise ValueError("Enter your speciality.")
    years = str(body.get("experience_years") or "").strip()
    if years and not (years.isdigit() and int(years) <= 80):
        raise ValueError("Experience must be a whole number of years from 0 to 80.")
    profile["experience_years"] = int(years) if years else None
    return profile


def save_doctor_profile(cursor: Any, user_id: int, profile: dict[str, Any]) -> None:
    columns = [*DOCTOR_PROFILE_TEXT, "experience_years"]
    cursor.execute(
        f"INSERT INTO doctor_profiles (user_id, {', '.join(columns)}) "
        f"VALUES ({', '.join(['%s'] * (len(columns) + 1))}) "
        f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(f'{c} = EXCLUDED.{c}' for c in columns)}",
        (user_id, *[profile[c] for c in columns]),
    )


def patients_for(cursor: Any, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Doctors see every patient; a patient sees only their own record."""
    where, params = "", ()
    if user["role"] != "doctor":
        where, params = "WHERE p.patient_id = %s", (user["patient_id"],)
    cursor.execute(
        "SELECT p.patient_id, p.name, p.payload, u.user_id IS NOT NULL AS has_account "
        f"FROM patients p LEFT JOIN users u ON u.patient_id = p.patient_id {where} ORDER BY p.name",
        params,
    )
    rows = cursor.fetchall()
    cursor.execute(
        "SELECT p.patient_id, d.user_id, d.display_name, COALESCE(dp.specialty, '') AS specialty "
        "FROM doctor_patient_access p "
        "JOIN users d ON d.user_id = p.doctor_user_id "
        f"LEFT JOIN doctor_profiles dp ON dp.user_id = d.user_id {where} ORDER BY d.display_name",
        params,
    )
    teams: dict[str, list[dict[str, Any]]] = {}
    for link in cursor.fetchall():
        teams.setdefault(link["patient_id"], []).append(
            {"user_id": link["user_id"], "name": link["display_name"], "specialty": link["specialty"]}
        )
    result = []
    for row in rows:
        patient = serialize_patient(row)
        team = teams.get(row["patient_id"], [])
        patient["care_team"] = team
        patient["is_mine"] = any(doctor["user_id"] == user["user_id"] for doctor in team)
        patient["has_account"] = bool(row["has_account"])
        result.append(patient)
    return result


def in_my_care(cursor: Any, doctor_id: int, patient_id: str) -> bool:
    cursor.execute(
        "SELECT 1 AS found FROM doctor_patient_access WHERE doctor_user_id = %s AND patient_id = %s",
        (doctor_id, patient_id),
    )
    return cursor.fetchone() is not None


def patient_exists(cursor: Any, patient_id: str) -> bool:
    cursor.execute("SELECT 1 AS found FROM patients WHERE patient_id = %s", (patient_id,))
    return cursor.fetchone() is not None


def other_doctors_patients(cursor: Any, doctor_id: int, ids: list[str]) -> bool:
    """True if an import would overwrite a record this doctor does not look after."""
    for start in range(0, len(ids), 1000):
        chunk = ids[start:start + 1000]
        cursor.execute(
            f"SELECT p.patient_id FROM patients p WHERE p.patient_id IN ({', '.join(['%s'] * len(chunk))}) "
            "AND NOT EXISTS (SELECT 1 FROM doctor_patient_access a "
            "WHERE a.patient_id = p.patient_id AND a.doctor_user_id = %s) LIMIT 1",
            (*chunk, doctor_id),
        )
        if cursor.fetchall():
            return True
    return False


@app.get("/api/doctors")
@login_required
def list_doctors():
    user = g.vital_user
    with database_cursor() as (_, cursor):
        cursor.execute(
            "SELECT u.user_id, u.display_name, COALESCE(dp.specialty, '') AS specialty, "
            "COALESCE(dp.qualification, '') AS qualification, dp.experience_years, "
            "COALESCE(dp.clinic, '') AS clinic, COALESCE(dp.contact, '') AS contact, "
            "COALESCE(dp.about, '') AS about "
            "FROM users u LEFT JOIN doctor_profiles dp ON dp.user_id = u.user_id "
            "WHERE u.role = 'doctor' ORDER BY u.display_name"
        )
        doctors = cursor.fetchall()
        mine: set[int] = set()
        if user["role"] == "patient":
            cursor.execute(
                "SELECT doctor_user_id FROM doctor_patient_access WHERE patient_id = %s",
                (user["patient_id"],),
            )
            mine = {row["doctor_user_id"] for row in cursor.fetchall()}
    for doctor in doctors:
        doctor["is_me"] = doctor["user_id"] == user["user_id"]
        doctor["is_my_doctor"] = doctor["user_id"] in mine
    return jsonify({"doctors": doctors})


@app.put("/api/doctors/me")
@role_required("doctor")
def update_my_profile():
    body = request.get_json(silent=True) or {}
    name = str(body.get("display_name") or "").strip()
    if not name or len(name) > 150:
        return api_error("Enter your name (up to 150 characters).", 400)
    try:
        profile = read_doctor_profile(body)
    except ValueError as error:
        return api_error(str(error), 400)
    # The account is always taken from the session, so a doctor can only edit their own.
    with database_cursor() as (_, cursor):
        cursor.execute("UPDATE users SET display_name = %s WHERE user_id = %s", (name, g.vital_user["user_id"]))
        save_doctor_profile(cursor, g.vital_user["user_id"], profile)
    return jsonify({"ok": True})


@app.post("/api/patients/<patient_id>/care")
@role_required("doctor")
def join_care_team(patient_id: str):
    with database_cursor() as (_, cursor):
        if not patient_exists(cursor, patient_id):
            return api_error("No patient with that ID was found.", 404)
        cursor.execute(
            "INSERT INTO doctor_patient_access (doctor_user_id, patient_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (g.vital_user["user_id"], patient_id),
        )
    return jsonify({"ok": True})


@app.delete("/api/patients/<patient_id>/care")
@role_required("doctor")
def leave_care_team(patient_id: str):
    with database_cursor() as (_, cursor):
        cursor.execute(
            "SELECT doctor_user_id FROM doctor_patient_access WHERE patient_id = %s FOR UPDATE",
            (patient_id,),
        )
        doctors = {row["doctor_user_id"] for row in cursor.fetchall()}
        if doctors == {g.vital_user["user_id"]}:
            return api_error("You are this patient's only doctor. Another doctor must add them first.", 409)
        cursor.execute(
            "DELETE FROM doctor_patient_access WHERE doctor_user_id = %s AND patient_id = %s",
            (g.vital_user["user_id"], patient_id),
        )
    return jsonify({"ok": True})


@app.get("/api/patients/<patient_id>/reports")
@login_required
def list_reports(patient_id: str):
    user = g.vital_user
    if user["role"] != "doctor" and user["patient_id"] != patient_id:
        return api_error("You can only view your own reports.", 403)
    with database_cursor() as (_, cursor):
        cursor.execute(
            "SELECT r.report_id, r.markers, EXTRACT(EPOCH FROM r.created_at)::BIGINT AS created_ts, r.created_by, u.display_name AS added_by "
            "FROM lab_reports r LEFT JOIN users u ON u.user_id = r.created_by "
            "WHERE r.patient_id = %s ORDER BY r.created_at DESC, r.report_id DESC",
            (patient_id,),
        )
        rows = cursor.fetchall()
    return jsonify({"reports": [{
        "report_id": row["report_id"],
        "markers": json.loads(row["markers"]) if isinstance(row["markers"], (str, bytes, bytearray)) else row["markers"],
        "created_at": int(row["created_ts"]) * 1000,
        "added_by": row["added_by"] or "Unknown",
        "can_delete": row["created_by"] == user["user_id"],
    } for row in rows]})


@app.post("/api/reports")
@login_required
def add_report():
    user = g.vital_user
    body = request.get_json(silent=True) or {}
    supplied = body.get("markers")
    if not isinstance(supplied, dict):
        return api_error("Provide the report values.", 400)
    markers = {}
    for key in REPORT_MARKERS:
        value = supplied.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 100000:
            return api_error(f"{key} must be a sensible number.", 400)
        markers[key] = value
    if not markers:
        return api_error("Scan a report or enter at least one value before saving.", 400)
    # A patient can only ever save to their own record, whatever the request says.
    patient_id = user["patient_id"] if user["role"] == "patient" else str(body.get("patient_id") or "")
    with database_cursor() as (_, cursor):
        if user["role"] == "doctor" and not in_my_care(cursor, user["user_id"], patient_id):
            return api_error("Choose one of your own patients.", 403)
        cursor.execute(
            "INSERT INTO lab_reports (patient_id, created_by, markers) VALUES (%s, %s, %s)",
            (patient_id, user["user_id"], Jsonb(markers)),
        )
    return jsonify({"ok": True}), 201


@app.delete("/api/reports/<int:report_id>")
@login_required
def delete_report(report_id: int):
    with database_cursor() as (_, cursor):
        cursor.execute(
            "DELETE FROM lab_reports WHERE report_id = %s AND created_by = %s",
            (report_id, g.vital_user["user_id"]),
        )
        if cursor.rowcount == 0:
            return api_error("Only the person who added a report can delete it.", 403)
    return jsonify({"ok": True})


@app.get("/api/auth/csrf")
def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return jsonify({"csrf_token": token})


@app.get("/api/auth/me")
@login_required
def who_am_i():
    return jsonify({"user": public_user(g.vital_user)})


@app.post("/api/auth/register")
@limiter.limit("5 per hour")
def register():
    body = request.get_json(silent=True) or {}
    role = str(body.get("role") or "").strip().lower()
    email = str(body.get("email") or "").strip().lower()
    password = body.get("password")
    if role not in {"doctor", "patient"}:
        return api_error("Choose Doctor or Patient registration.", 400)
    if "@" not in email or len(email) > 254:
        return api_error("Enter a valid email address.", 400)
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        return api_error("Use a password between 12 and 128 characters.", 400)

    display_name = ""
    patient_id = None
    code_digest = None
    if role == "doctor":
        display_name = str(body.get("display_name") or "").strip()
        configured_code = os.getenv("DOCTOR_INVITE_CODE", "")
        supplied_code = str(body.get("doctor_invite_code") or "")
        if (
            len(configured_code) < 24
            or any(marker in configured_code.upper() for marker in ("REPLACE_", "CHANGE_ME", "GENERATE_", "YOUR_"))
        ):
            return api_error("Doctor registration is disabled until DOCTOR_INVITE_CODE is configured on the server.", 503)
        if not hmac.compare_digest(configured_code, supplied_code):
            return api_error("The doctor access code is invalid.", 403)
        if not display_name or len(display_name) > 150:
            return api_error("Enter your name (up to 150 characters).", 400)
        try:
            profile = read_doctor_profile(body)
        except ValueError as error:
            return api_error(str(error), 400)
    else:
        patient_id = str(body.get("patient_id") or "").strip()
        code = str(body.get("registration_code") or "").strip()
        if not patient_id or not code or len(code) > 128:
            return api_error("Enter your patient ID and the one-time registration code from your clinic.", 400)
        code_digest = hashlib.sha256(code.encode("utf-8")).hexdigest()

    password_hash = generate_password_hash(password)
    try:
        with database_cursor() as (_, cursor):
            if role == "patient":
                cursor.execute(
                    "SELECT patient_id, name FROM patients "
                    "WHERE patient_id = %s AND registration_code_hash = %s "
                    "AND registration_code_expires_at > CURRENT_TIMESTAMP FOR UPDATE",
                    (patient_id, code_digest),
                )
                patient = cursor.fetchone()
                if not patient:
                    return api_error("The patient ID or registration code is invalid or expired. Contact your clinic for a new code.", 400)
                display_name = patient["name"]
                cursor.execute(
                    "UPDATE patients SET registration_code_hash = NULL, registration_code_expires_at = NULL WHERE patient_id = %s",
                    (patient_id,),
                )
            cursor.execute(
                "INSERT INTO users (email, display_name, password_hash, role, patient_id) VALUES (%s, %s, %s, %s, %s) RETURNING user_id",
                (email, display_name, password_hash, role, patient_id),
            )
            user_id = cursor.fetchone()["user_id"]
            if role == "doctor":
                save_doctor_profile(cursor, user_id, profile)
    except psycopg.Error as error:
        if error.sqlstate == "23505":
            return api_error("That email or patient account is already registered.", 409)
        raise

    csrf = secrets.token_urlsafe(32)
    session.clear()
    session["csrf_token"] = csrf
    session["user_id"] = user_id
    session.permanent = True
    user = {
        "user_id": user_id,
        "email": email,
        "display_name": display_name,
        "role": role,
        "patient_id": patient_id,
    }
    return jsonify({"user": public_user(user), "csrf_token": csrf}), 201


@app.post("/api/auth/login")
@limiter.limit("10 per minute")
def login():
    body = request.get_json(silent=True) or {}
    email = str(body.get("email") or "").strip().lower()
    password = body.get("password")
    expected_role = str(body.get("role") or "").strip().lower()
    if (
        expected_role not in {"doctor", "patient"}
        or not isinstance(password, str)
        or len(password) > 128
        or len(email) > 254
    ):
        return api_error("Enter your email, password, and account type.", 400)
    with database_cursor() as (_, cursor):
        cursor.execute(
            "SELECT user_id, email, display_name, password_hash, role, patient_id FROM users WHERE email = %s",
            (email,),
        )
        user = cursor.fetchone()
    if not user or user["role"] != expected_role or not check_password_hash(user["password_hash"], password):
        return api_error("Email, password, or account type is incorrect.", 401)

    csrf = secrets.token_urlsafe(32)
    session.clear()
    session["csrf_token"] = csrf
    session["user_id"] = user["user_id"]
    session.permanent = True
    return jsonify({"user": public_user(user), "csrf_token": csrf})


@app.post("/api/auth/logout")
@login_required
def logout():
    session.clear()
    csrf = secrets.token_urlsafe(32)
    session["csrf_token"] = csrf
    return jsonify({"ok": True, "csrf_token": csrf})


@app.get("/api/database/status")
@role_required("doctor")
def database_status():
    with database_cursor() as (_, cursor):
        cursor.execute("SELECT 1 AS connected")
        cursor.fetchone()
    return jsonify({"connected": True, "database": os.getenv("DB_NAME", "configured PostgreSQL database")})


@app.get("/api/patients")
@login_required
def list_patients():
    with database_cursor() as (_, cursor):
        patients = patients_for(cursor, g.vital_user)
    return jsonify({"patients": patients})


@app.post("/api/patients")
@role_required("doctor")
def add_patient():
    body = request.get_json(silent=True) or {}
    try:
        patient_id, name, patient = normalize_patient(body.get("patient"))
    except ValueError as error:
        return api_error(str(error), 400)
    code, digest = create_registration_code()
    with database_cursor() as (_, cursor):
        cursor.execute(
            "INSERT INTO patients (patient_id, name, payload, registration_code_hash, registration_code_expires_at) "
            "VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP + INTERVAL '7 days')",
            (patient_id, name, Jsonb(patient), digest),
        )
        cursor.execute(
            "INSERT INTO doctor_patient_access (doctor_user_id, patient_id) VALUES (%s, %s)",
            (g.vital_user["user_id"], patient_id),
        )
    return jsonify({
        "patient": patient,
        "registration_code": code,
        "registration_code_expires_in_days": 7,
    }), 201


@app.post("/api/patients/<patient_id>/registration-code")
@role_required("doctor")
def issue_registration_code(patient_id: str):
    code, digest = create_registration_code()
    with database_cursor() as (_, cursor):
        cursor.execute(
            "UPDATE patients p SET registration_code_hash = %s, "
            "registration_code_expires_at = CURRENT_TIMESTAMP + INTERVAL '7 days' "
            "FROM doctor_patient_access a "
            "WHERE a.patient_id = p.patient_id AND p.patient_id = %s AND a.doctor_user_id = %s",
            (digest, patient_id, g.vital_user["user_id"]),
        )
        if cursor.rowcount == 0:
            return api_error("No patient with that ID was found.", 404)
    return jsonify({"registration_code": code, "registration_code_expires_in_days": 7})


@app.post("/api/patients/import")
@role_required("doctor")
def import_patients():
    body = request.get_json(silent=True) or {}
    records = body.get("patients")
    mode = str(body.get("mode") or "replace")
    if not isinstance(records, list) or len(records) > 10000:
        return api_error("Provide a patient list containing no more than 10,000 rows.", 400)
    if mode not in {"replace", "append"}:
        return api_error("Import mode must be replace or append.", 400)
    try:
        patients = [normalize_patient(record) for record in records]
    except ValueError as error:
        return api_error(str(error), 400)

    with database_cursor() as (_, cursor):
        if other_doctors_patients(cursor, g.vital_user["user_id"], [patient[0] for patient in patients]):
            return api_error("The file contains record IDs of patients who are not yours. Nothing was imported.", 409)
        if mode == "replace":
            ids = [patient[0] for patient in patients]
            doctor_id = g.vital_user["user_id"]
            if ids:
                placeholders = ", ".join(["%s"] * len(ids))
                cursor.execute(
                    f"DELETE FROM doctor_patient_access WHERE doctor_user_id = %s "
                    f"AND patient_id NOT IN ({placeholders})",
                    (doctor_id, *ids),
                )
            else:
                cursor.execute(
                    "DELETE FROM doctor_patient_access WHERE doctor_user_id = %s",
                    (doctor_id,),
                )
            cursor.execute(
                "DELETE FROM patients p "
                "WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.patient_id = p.patient_id) "
                "AND NOT EXISTS (SELECT 1 FROM doctor_patient_access a WHERE a.patient_id = p.patient_id) "
                "AND NOT EXISTS (SELECT 1 FROM lab_reports r WHERE r.patient_id = p.patient_id)"
            )
        cursor.executemany(
            "INSERT INTO patients (patient_id, name, payload) VALUES (%s, %s, %s) "
            "ON CONFLICT (patient_id) DO UPDATE SET name = EXCLUDED.name, payload = EXCLUDED.payload, updated_at = CURRENT_TIMESTAMP",
            [(patient_id, name, Jsonb(patient)) for patient_id, name, patient in patients],
        )
        if patients:
            cursor.executemany(
                "INSERT INTO doctor_patient_access (doctor_user_id, patient_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [(g.vital_user["user_id"], patient_id) for patient_id, _, _ in patients],
            )
        rows = patients_for(cursor, g.vital_user)
    return jsonify({
        "patients": rows,
        "imported_count": len(patients),
        "mode": mode,
    })


@app.post("/api/patients/import-csv")
@role_required("doctor")
def import_marker_csv():
    upload = request.files.get("file")
    mode = str(request.form.get("mode") or "replace")
    if upload is None or not upload.filename:
        return api_error("Choose a CSV file to import.", 400)
    if not upload.filename.lower().endswith(".csv"):
        return api_error("This import endpoint accepts CSV files only.", 400)
    if mode not in {"replace", "append"}:
        return api_error("Import mode must be replace or append.", 400)
    try:
        patients = parse_marker_csv(upload, g.vital_user["user_id"])
    except ValueError as error:
        return api_error(str(error), 400)

    with database_cursor() as (_, cursor):
        doctor_id = g.vital_user["user_id"]
        if other_doctors_patients(cursor, doctor_id, [patient[0] for patient in patients]):
            return api_error("The file contains record IDs of patients who are not yours. Nothing was imported.", 409)
        if mode == "replace":
            ids = [patient[0] for patient in patients]
            placeholders = ", ".join(["%s"] * len(ids))
            cursor.execute(
                f"DELETE FROM doctor_patient_access WHERE doctor_user_id = %s "
                f"AND patient_id NOT IN ({placeholders})",
                (doctor_id, *ids),
            )
            cursor.execute(
                "DELETE FROM patients p "
                "WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.patient_id = p.patient_id) "
                "AND NOT EXISTS (SELECT 1 FROM doctor_patient_access a WHERE a.patient_id = p.patient_id) "
                "AND NOT EXISTS (SELECT 1 FROM lab_reports r WHERE r.patient_id = p.patient_id)"
            )
        cursor.executemany(
            "INSERT INTO patients (patient_id, name, payload) VALUES (%s, %s, %s) "
            "ON CONFLICT (patient_id) DO UPDATE SET name = EXCLUDED.name, payload = EXCLUDED.payload, updated_at = CURRENT_TIMESTAMP",
            [
                (patient_id, name, Jsonb(patient))
                for patient_id, name, patient in patients
            ],
        )
        cursor.executemany(
            "INSERT INTO doctor_patient_access (doctor_user_id, patient_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            [(doctor_id, patient_id) for patient_id, _, _ in patients],
        )
    return jsonify({"imported_count": len(patients), "mode": mode})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=False)
