# VITAL AI – corrected package notes

## Included corrections

- Added the trained Extra Trees model bundle and matching diagnostics JSON required by `server.py`.
- Aligned the scikit-learn runtime and training requirements to version 1.8.0, which was used to create the bundled joblib model.
- Reduced the model-search workload to a reproducible 3-fold grouped validation/search configuration and corrected the reported validation description.
- Added `wsgi.py`, `gunicorn.conf.py`, a `Procfile`, and a separate `requirements-production.txt` for a production WSGI server; production WSGI forces secure session cookies.
- Added `/healthz` as a liveness endpoint that does not reveal database status or secrets.
- Added the previously referenced single-doctor migration SQL, with manual preflight/backup guidance and no automatic account deletion.
- Improved `.gitignore` and replaced `.env.example` placeholders. The real `.env` is intentionally not included.
- Updated the README with production startup, MySQL security, model-version, and migration instructions.

## Checks completed in this environment

- Python syntax compilation passed for `server.py`, `train_condition_model.py`, `wsgi.py`, and `gunicorn.conf.py`.
- `node --check app.js` passed.
- The model bundle loaded successfully with scikit-learn 1.8.0 and produced a sample prediction from the included CSV.
- Model metrics JSON parsed successfully and reports the 3-fold validation configuration.

## Checks not completed

- A full Flask integration test was not possible here because Flask, Flask-Limiter, and MySQL Connector are not installed in this execution environment.
- No live MySQL server was available to verify schema creation, authentication, patient permissions, imports, or transactions.
- Browser-only features (OCR, speech recognition, SheetJS import/export) still need a real-browser test.
- Ollama chat needs Ollama installed and the configured model downloaded on the machine running the backend. It will not work merely because the Flask app is online.

## Before local use

1. Do not copy the uploaded `.env` into this package. Generate a new Flask secret, MySQL password, and doctor invite code; rotate the old values.
2. Copy `.env.example` to `.env` and fill in your own values.
3. Create a fresh database using `schema.sql`, or back up and carefully apply the migration instructions for an existing database.
4. Install dependencies with `py -m pip install -r requirements.txt` inside your virtual environment.
5. Start MySQL and run `py server.py`; then test the complete user flows locally.
6. Keep synthetic/de-identified data only until privacy, security, backup, audit, and applicable healthcare compliance requirements have been reviewed.

The classifier predicts labels supplied in the CSV. It is not a diagnosis, clinical risk score, or heart-disease predictor. Its high held-out score is not evidence of clinical validity and may reflect how the dataset labels were generated.
