// Shared by login.html and signup.html.
const form = document.getElementById("authForm");
const statusLine = document.getElementById("authStatus");
const isSignup = Boolean(form.elements.namedItem("confirm_password"));

// Only the chosen role's fields are shown, required and submitted.
function showRoleFields() {
  const role = new FormData(form).get("role");
  form.querySelectorAll("[data-role]").forEach((group) => {
    const active = group.dataset.role === role;
    group.hidden = !active;
    group.querySelectorAll("input").forEach((input) => { input.disabled = !active; });
  });
}

async function readJson(response) {
  if (response.status === 429) throw new Error("Too many attempts. Wait a while, then try again.");
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error("The server did not respond properly. Check that server.py is running.");
  }
  if (!response.ok) throw new Error(payload.error || `The request failed (${response.status}).`);
  return payload;
}

form.addEventListener("change", (event) => {
  if (event.target.name === "role") showRoleFields();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = Object.fromEntries(new FormData(form));
  if (isSignup && body.password !== body.confirm_password) {
    statusLine.textContent = "The two passwords do not match.";
    return;
  }
  delete body.confirm_password;
  const button = form.querySelector("button[type='submit']");
  button.disabled = true;
  statusLine.textContent = "";
  try {
    const requestCredentials = window.vitalApiCredentials();
    const { csrf_token: token } = await readJson(await fetch(window.vitalApiUrl("/api/auth/csrf"), { credentials: requestCredentials }));
    await readJson(await fetch(window.vitalApiUrl(isSignup ? "/api/auth/register" : "/api/auth/login"), {
      method: "POST",
      credentials: requestCredentials,
      headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
      body: JSON.stringify(body)
    }));
    // Confirm the browser kept the session cookie before leaving the page.
    const check = await fetch(window.vitalApiUrl("/api/auth/me"), { credentials: requestCredentials });
    if (check.status === 401) throw new Error("Signed in, but the browser did not keep the session. For local use, set SESSION_COOKIE_SECURE=0 in .env and restart the server.");
    await readJson(check);
    window.location.assign("./");
  } catch (error) {
    statusLine.textContent = error.message;
    button.disabled = false;
  }
});

showRoleFields();
