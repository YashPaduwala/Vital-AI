# VITAL AI

VITAL AI is a heart-health review dashboard with doctor and patient accounts. The Python backend stores user accounts and patient records in MySQL. Excel is only an optional import/export format; it is not the primary database.

## Local setup

1. Install Python and MySQL, then create the database and tables by running `schema.sql` in your MySQL client.
2. Create a least-privilege MySQL application user with access to the `vital_ai` database. For a local `DB_HOST=127.0.0.1` setup, run this in MySQL with a unique password:

   ```sql
   CREATE USER 'vital_ai_app'@'127.0.0.1' IDENTIFIED BY 'choose-a-unique-password';
   GRANT SELECT, INSERT, UPDATE, DELETE ON vital_ai.* TO 'vital_ai_app'@'127.0.0.1';
   ```

   Do not use the MySQL root account for the app. For a remote MySQL server, use a trusted CA certificate and set `DB_SSL_CA` to its path. Remote connections fail closed without this certificate; the app verifies both the certificate chain and server hostname.
3. Create and activate a virtual environment, then install dependencies:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

4. Copy `.env.example` to `.env`. Set the MySQL connection values, a unique `FLASK_SECRET_KEY`, and a private `DOCTOR_INVITE_CODE`. Leave `DB_SSL_CA` blank only for a local loopback database; for a remote database, set it to the trusted CA certificate file. Generate random values with:

   ```powershell
   py -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   Keep `.env` private; it is excluded from Git. The browser never connects directly to MySQL and never receives database credentials. Set `SESSION_COOKIE_SECURE=0` only for local HTTP development. Use `1` behind HTTPS.

5. Start the local server and open the address shown below:

   ```powershell
   py server.py
   ```

   Browse to `http://127.0.0.1:5000`.

## Account and record flow

- The public dashboard opens first and contains no patient records. Use **Profile / Sign in** to access the login and registration form. Patient records and reports are private and require authentication.
- Doctor registration requires the server-side `DOCTOR_INVITE_CODE`; the database constraint allows exactly one doctor account.
- A doctor creates a patient record with **Patient check-in** or imports a CSV/Excel dataset into MySQL. The CSV importer supports the `Blood_glucose`, `HbA1C`, `Systolic_BP`, `Diastolic_BP`, `LDL`, `HDL`, `Triglycerides`, `Haemoglobin`, `MCV`, and `Condition` columns in `health_markers_cleaned.csv.csv`. It generates neutral, doctor-scoped record IDs because the file contains no patient IDs or names; missing age and sex remain unknown. Condition labels are stored as supplied and are not treated as heart-disease outcomes. Risk Analysis shows anonymous aggregate counts for selected biomarker review prompts, and patient details clearly state when heart-disease status cannot be determined while providing general, non-predictive context about supplied conditions. These summaries do not infer causation or predict future heart disease. Doctors can access only records assigned to their account by creation or import.
- If the previous version saved a dataset in browser storage, an authorized doctor can import it from **MySQL database** settings. The old browser copy is removed only after the MySQL import succeeds.
- The doctor generates a one-time registration code for the patient and shares it through an approved clinic channel. Codes expire after seven days and are stored as hashes.
- Patient registration requires both the assigned patient ID and that one-time code. The backend enforces that patient accounts can read only their linked record.
- Login uses server-side password hashes and sessions, CSRF protection, secure cookie options, and rate limits. Database credentials are never sent to the browser.
- The VITAL assistant supports Hinglish record queries. Its language selector makes rule-based reply text and speech use English or Hindi; Auto-detect keeps Hinglish for rule-based replies and lets Ollama follow the message language. Conversational replies use local Ollama by default and are prompted to stay professional and in the selected language; uncheck Conversational mode to use rule-based replies only. General chat sends the current question and up to three recent non-sensitive turns to local Ollama for conversational context; patient-record and safety-sensitive requests stay with the local rule-based assistant, and chat history is not persisted. The assistant is not a clinician and cannot diagnose or prescribe. Voice input/output is opt-in and uses the browser's available Hindi or English speech services. Typing or starting voice input interrupts speech playback. Starting voice input enables spoken replies when a suitable voice is available; use the speaker control to disable them. Voice output reads only the assistant's answer, prefers a female-sounding installed voice, and uses subtle pacing and pitch adjustments for warmer, more conversational delivery; urgent guidance stays measured. The final sound depends on the browser and device.
- Existing databases created before the single-doctor change must first be reduced to one doctor account, then upgraded with `migrations/001_single_doctor.sql`.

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

Put Nginx or another TLS reverse proxy in front of Gunicorn. Do not expose the Flask development server. Keep the MySQL port private; only the application host should connect. A single Gunicorn worker is intentional for this initial configuration because the default limiter uses process memory. For multiple workers or instances, configure a shared Redis rate-limit store first. The `/healthz` endpoint checks that the web process is responding; it does not claim that MySQL or Ollama is healthy.

The checked-in `model_artifacts/` folder contains the model and diagnostics generated from the included CSV with scikit-learn 1.8.0. Keep the runtime scikit-learn version aligned with `requirements.txt`; serialized joblib models are version-sensitive. To retrain, use the same version from `requirements-model.txt`.

### Existing database migration

`schema.sql` is for a new database. For an older database, back it up first and inspect `SELECT user_id, email FROM users WHERE role = 'doctor';`. The single-doctor constraint migration is in `migrations/001_single_doctor.sql`. It intentionally stops for manual review if more than one doctor account exists; choose which account to retain and reconcile its patient access before applying the ALTER statements. Do not run the migration against a live database without a tested backup.

### Secrets previously supplied with the project

The uploaded project included a local `.env`. It is deliberately excluded from this corrected package. Generate a new Flask secret, MySQL password, and doctor invite code; update the local `.env` and database credentials before using the corrected project. Never commit `.env` or paste its contents into chat.

## Deployment and clinical-use warning

This project is a prototype, not a certified clinical system. Before any real patient information is used, obtain an appropriate security and privacy review and implement the required operational controls, including HTTPS, database encryption at rest, a shared production rate-limit store (for example Redis via `RATE_LIMIT_STORAGE_URI`), database backups, audit logging, monitoring, account recovery, and applicable healthcare compliance safeguards. The default in-memory rate limiter is intended only for local development. Do not expose Flask's development server directly to the internet.

The dashboard's biomarker and history flags are review prompts, not diagnoses or validated heart-disease predictions. The chat's **Add health details** form accepts optional profile context and the nine required numeric model biomarkers. Only the biomarkers are sent to the local dataset-label classifier; profile details remain in the browser, and nothing is saved to a patient record. **New chat** clears the temporary values and result. Age and sex do not affect the model's label; selected lifestyle answers may add one broad prewritten follow-up suggestion. The report shows raw comparisons with loaded records carrying the dataset's “Fit” label, without clinical ranges or interpretation. The classifier cannot diagnose, estimate personal risk, prescribe, or replace emergency services. Voice recognition may use the browser's speech service; use fictional or de-identified data only.
