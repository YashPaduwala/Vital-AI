# VITAL AI

VITAL AI is a heart-health review dashboard with doctor and patient accounts. The Python backend stores user accounts and patient records in PostgreSQL. Excel is only an optional import/export format; it is not the primary database.

## Local setup

1. Install Python and PostgreSQL, create a database named `vital_ai`, then run `schema.sql` in that database. For Aiven, use its SQL editor or connect with the Aiven CA certificate and run the schema there.
2. Create a least-privilege PostgreSQL application user with access to the `vital_ai` database. Keep credentials private. Remote connections require the provider CA certificate in `DB_SSL_CA`; the app verifies the certificate chain and server hostname.

   ```sql
   CREATE USER vital_ai_app WITH PASSWORD 'choose-a-unique-password';
   GRANT CONNECT ON DATABASE vital_ai TO vital_ai_app;
   GRANT USAGE, CREATE ON SCHEMA public TO vital_ai_app;
   ```

   Run `schema.sql` as this app user, or grant it the table and sequence privileges needed by the schema. Do not use a provider admin account for the app.
3. Create and activate a virtual environment, then install dependencies:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

4. Copy `.env.example` to `.env`. Set the PostgreSQL connection values, a unique `FLASK_SECRET_KEY`, and a private `DOCTOR_INVITE_CODE`. Leave `DB_SSL_CA` blank only for local loopback PostgreSQL; for Aiven, set it to the downloaded CA certificate file. Generate random values with:

   ```powershell
   py -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   Keep `.env` private; it is excluded from Git. The browser never connects directly to PostgreSQL and never receives database credentials. Set `SESSION_COOKIE_SECURE=0` only for local HTTP development. Use `1` behind HTTPS.

5. Start the local server and open the address shown below:

   ```powershell
   py server.py
   ```

   Browse to `http://127.0.0.1:5000`.

## Account and record flow

- The public dashboard opens first and contains no patient records. Use **Profile / Sign in** to access the login and registration form. Patient records and reports are private and require authentication.
- Doctor registration requires the server-side `DOCTOR_INVITE_CODE`; the database constraint allows exactly one doctor account.
- A doctor creates patient records with **Patient check-in** or imports a CSV/Excel dataset into PostgreSQL. The CSV importer supports the `Blood_glucose`, `HbA1C`, `Systolic_BP`, `Diastolic_BP`, `LDL`, `HDL`, `Triglycerides`, `Haemoglobin`, `MCV`, and `Condition` columns in `health_markers_cleaned.csv.csv`. It generates neutral, doctor-scoped record IDs because the file contains no patient IDs or names; missing age and sex remain unknown. Condition labels are stored as supplied and are not treated as heart-disease outcomes. Doctors can access only records assigned to their account by creation or import.
- If a previous version saved a dataset in browser storage, an authorized doctor can import it from **Database** settings. The old browser copy is removed only after the PostgreSQL import succeeds.
- The doctor generates a one-time registration code for the patient and shares it through an approved clinic channel. Codes expire after seven days and are stored as hashes.
- Patient registration requires both the assigned patient ID and that one-time code. The backend enforces that patient accounts can read only their linked record.
- Login uses server-side password hashes and sessions, CSRF protection, secure cookie options, and rate limits. Database credentials are never sent to the browser.
- The VITAL assistant supports Hinglish record queries. Its language selector makes rule-based reply text and speech use English or Hindi; Auto-detect keeps Hinglish for rule-based replies and lets Ollama follow the message language. Conversational replies use local Ollama by default and are prompted to stay professional and in the selected language; uncheck Conversational mode to use rule-based replies only. General chat sends the current question and up to three recent non-sensitive turns to local Ollama for conversational context; patient-record and safety-sensitive requests stay with the local rule-based assistant, and chat history is not persisted. The assistant is not a clinician and cannot diagnose or prescribe. Voice input/output is opt-in and uses the browser's available Hindi or English speech services. Typing or starting voice input interrupts speech playback. Starting voice input enables spoken replies when a suitable voice is available; use the speaker control to disable them. Voice output reads only the assistant's answer, prefers a female-sounding installed voice, and uses subtle pacing and pitch adjustments for warmer, more conversational delivery; urgent guidance stays measured. The final sound depends on the browser and device.
- `schema.sql` creates the complete PostgreSQL schema for a new database. Existing MySQL databases are not compatible; use an empty PostgreSQL database for this deployment.

## Exploratory Condition-label model

The app loads the saved Extra Trees classifier and predicts the CSV's supplied `Condition` label from the nine numeric biomarker columns when a patient record is opened. The detail view compares the patient's values with report medians for the predicted label and, when available, compares the prediction with the record's supplied label. The prediction endpoint is served by Flask; use `http://127.0.0.1:5000`, not a static file server. The CSV is served at `health_markers_cleaned.csv.csv`.

The classifier predicts the dataset-provided classes (Anemia, Diabetes, Fit, High_Cholesterol, and Hypertension). These labels are not independently verified diagnoses or heart-disease outcomes. Training uses a stratified grouped holdout plus randomized hyperparameter search with three-fold cross-validation; the Advanced model mode displays aggregate, per-label, and confusion-matrix diagnostics. Because evaluation still uses this same CSV, metrics show only how well the model reproduces its supplied labels—not independent or clinical validation. No patient-level confidence or risk probability is displayed. Predictions are exploratory and must not be used for diagnosis, treatment, triage, or medical decisions.

## Local Ollama integration

Install Ollama on the same machine as the Flask server and pull the configured model:

```powershell
winget install --id Ollama.Ollama --exact --source winget
ollama pull gemma4:e2b
```

Set `OLLAMA_MODEL` in `.env` if you use a different local model, and keep the Ollama service running alongside Flask. Conversational mode is on by default and can be turned off in chat controls. Dataset-label results send Ollama only the predicted dataset label and an allowlist of prewritten follow-up sentences; raw biomarkers, age, sex, and free-form profile answers are not sent. The UI accepts only an exact allowlisted sentence of at most 35 words. General conversation sends the current question and up to three recent non-sensitive turns to local Ollama; patient-record and safety-sensitive requests stay with local rule-based replies. Conversation context remains in memory only. Ollama runs locally, is not validated for clinical use, and may produce output that the UI rejects.

```powershell
py -m venv .venv-model
.\.venv-model\Scripts\python.exe -m pip install -r requirements-model.txt
.\.venv-model\Scripts\python.exe train_condition_model.py --input "C:\path\to\health_markers_cleaned.csv"
```

Only load model bundles from trusted sources; joblib model files use Python object serialization.


## Production entry point (prepared; not deployed)

The production WSGI entry point is `wsgi:app`. On a Linux host, install the pinned dependencies and run one Gunicorn worker initially:

```bash
python3 -m pip install -r requirements-production.txt
SESSION_COOKIE_SECURE=1 gunicorn --workers 1 --threads 4 --bind 0.0.0.0:${PORT:-8000} wsgi:app
```

Do not expose the Flask development server. Restrict PostgreSQL network access to the application host where the provider allows it. A single Gunicorn worker is intentional for this initial configuration because the default limiter uses process memory. For multiple workers or instances, configure a shared Redis rate-limit store first. The `/healthz` endpoint checks that the web process is responding; it does not claim that PostgreSQL or Ollama is healthy.

The checked-in `model_artifacts/` folder contains the model and diagnostics generated from the included CSV with scikit-learn 1.8.0. Keep the runtime scikit-learn version aligned with `requirements.txt`; serialized joblib models are version-sensitive. To retrain, use the same version from `requirements-model.txt`.

### Existing database migration

`schema.sql` is for a new PostgreSQL database. It includes the single-doctor constraint and all current application tables. It does not migrate existing MySQL data. Export and migrate old data separately before using this schema with existing records.

### Secrets previously supplied with the project

The uploaded project included a local `.env`. It is deliberately excluded from this corrected package. Generate a new Flask secret, PostgreSQL password, and doctor invite code; update the local `.env` and database credentials before using the corrected project. Never commit `.env` or paste its contents into chat.

## Deployment and clinical-use warning

This project is a prototype, not a certified clinical system. Before any real patient information is used, obtain an appropriate security and privacy review and implement the required operational controls, including HTTPS, database encryption at rest, a shared production rate-limit store (for example Redis via `RATE_LIMIT_STORAGE_URI`), database backups, audit logging, monitoring, account recovery, and applicable healthcare compliance safeguards. The default in-memory rate limiter is intended only for local development. Do not expose Flask's development server directly to the internet.

The dashboard's biomarker and history flags are review prompts, not diagnoses or validated heart-disease predictions. The chat's **Add health details** form accepts optional profile context and the nine required numeric model biomarkers. Only the biomarkers are sent to the local dataset-label classifier; profile details remain in the browser, and nothing is saved to a patient record. **New chat** clears the temporary values and result. Age and sex do not affect the model's label; selected lifestyle answers may add one broad prewritten follow-up suggestion. The report shows raw comparisons with loaded records carrying the dataset's “Fit” label, without clinical ranges or interpretation. The classifier cannot diagnose, estimate personal risk, prescribe, or replace emergency services. Voice recognition may use the browser's speech service; use fictional or de-identified data only.
