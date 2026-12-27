# VITAL AI

## Deploy the Flask API on Render

The repository includes `render.yaml` for the Flask API. In Render, choose **New > Blueprint**, connect this repository, and select `render.yaml`. Render will create the web service and generate private Flask and doctor-invite secrets. The app currently requires MySQL; provide `DB_HOST`, `DB_USER`, and `DB_PASSWORD` from a MySQL provider that allows connections from Render. Set `DB_SSL_CA` to the provider's trusted CA certificate path when required. Render's managed database product is PostgreSQL, which this app does not currently use.

After the service deploys, copy its `https://...onrender.com` URL into the GitHub repository variable `VITAL_API_BASE_URL` under **Settings > Secrets and variables > Actions > Variables**, then rerun the Pages workflow. The Blueprint already allows the current Pages origin for credentialed API calls. Because Pages and the Render URL are separate sites, browser cookie policies can affect sign-in; use the app's HTTPS and `SameSite=None` configuration, and verify login in the browser after deployment.

VITAL AI is a Flask application with a static browser frontend, MySQL-backed account and patient features, and an anonymous public dataset preview.

## GitHub Pages

The workflow in `.github/workflows/pages.yml` publishes the frontend when changes reach `main`. It assembles only browser files into the Pages artifact; Flask source, model files, and database code are not served by Pages.

The overview, public dataset summary, background video, and daily fitness tracker run as static frontend features. The tracker saves progress in the current browser. Sign-in, patient records, model endpoints, and database features need the Flask API to be deployed separately. Add the public API origin as the repository variable `VITAL_API_BASE_URL` after the backend is hosted. The backend must allow the Pages origin and support credentialed cross-origin requests before account features can work across these domains.

## Local Flask app

The original application remains under `files/`. Follow `files/README.md` for local setup, environment variables, and database initialization. Keep secrets in `.env`; it is excluded from Git.
