// Set this to the public Flask API origin when the backend is deployed.
// Leave it empty for local Flask, where the frontend and API share an origin.
window.VITAL_API_BASE_URL = window.VITAL_API_BASE_URL || "";

window.vitalApiUrl = (path) => {
  const apiBase = String(window.VITAL_API_BASE_URL || "").trim().replace(/\/+$/, "");
  const route = String(path || "");
  if (!apiBase && window.location.hostname.endsWith("github.io") && route.startsWith("/api/")) {
    throw new Error("The Flask API is not connected to this GitHub Pages site yet.");
  }
  if (!apiBase) return route;
  return `${apiBase}${route.startsWith("/") ? route : `/${route}`}`;
};

window.vitalApiCredentials = () => window.VITAL_API_BASE_URL ? "include" : "same-origin";
