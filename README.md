# VITAL AI

VITAL AI is a Flask application with a static browser frontend, MySQL-backed account and patient features, and an anonymous public dataset preview.

## GitHub Pages

The workflow in `.github/workflows/pages.yml` publishes the frontend when changes reach `main`. It assembles only browser files into the Pages artifact; Flask source, model files, and database code are not served by Pages.

The overview, public dataset summary, background video, and daily fitness tracker run as static frontend features. The tracker saves progress in the current browser. Sign-in, patient records, model endpoints, and database features need the Flask API to be deployed separately. Add the public API origin as the repository variable `VITAL_API_BASE_URL` after the backend is hosted. The backend must allow the Pages origin and support credentialed cross-origin requests before account features can work across these domains.

## Local Flask app

The original application remains under `files/`. Follow `files/README.md` for local setup, environment variables, and database initialization. Keep secrets in `.env`; it is excluded from Git.
