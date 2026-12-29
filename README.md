# VITAL AI

**Try the live demo:** [Open VITAL AI on GitHub Pages](https://yashpaduwala.github.io/Vital-AI/)

## Deploy the Flask API on Render

The repository includes `render.yaml` for the Flask API on Render's free web service plan. Connect this repository as a Blueprint. The API uses PostgreSQL; set `DB_HOST`, `DB_PORT`, `DB_USER`, and `DB_PASSWORD` from Aiven. The Blueprint uses Aiven's default database name, `defaultdb`. Upload Aiven's CA certificate as a Render secret file named `ca.pem`; the Blueprint points `DB_SSL_CA` to `/etc/secrets/ca.pem`. Run `files/schema.sql` in Aiven's `defaultdb` before using account and patient features. Keep all credentials in Render environment settings, not GitHub.

After the service deploys, copy its `https://...onrender.com` URL into the GitHub repository variable `VITAL_API_BASE_URL` under **Settings > Secrets and variables > Actions > Variables**, then rerun the Pages workflow. The Blueprint allows the current Pages origin for credentialed API calls and uses HTTPS cross-site cookies.

VITAL AI is a Flask application with a static browser frontend, PostgreSQL-backed account and patient features, and an anonymous public dataset preview.

## GitHub Pages

The workflow in `.github/workflows/pages.yml` publishes the frontend when changes reach `main`. It assembles only browser files into the Pages artifact; Flask source, model files, and database code are not served by Pages.

The overview, public dataset summary, background video, and daily fitness tracker run as static frontend features. The tracker saves progress in the current browser. Sign-in, patient records, model endpoints, and database features need the Flask API to be deployed separately. Add the public API origin as the repository variable `VITAL_API_BASE_URL` after the backend is hosted. The backend must allow the Pages origin and support credentialed cross-origin requests before account features can work across these domains.

## Local Flask app

The original application remains under `files/`. Follow `files/README.md` for local setup, environment variables, and database initialization. Keep secrets in `.env`; it is excluded from Git.
