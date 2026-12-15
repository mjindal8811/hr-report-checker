const form = document.querySelector("#login-form");
const message = document.querySelector("#login-message");
const button = document.querySelector("#login-button");
const setupNote = document.querySelector("#setup-note");

fetch("/auth/status")
  .then((response) => response.json())
  .then((status) => {
    if (!status.usersConfigured) {
      setupNote.innerHTML = "No accounts are configured yet. On the app computer, create the first administrator with:<br><code>python manage_users.py add-user admin --role admin</code>";
      setupNote.classList.remove("hidden");
    }
  })
  .catch(() => {});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  button.disabled = true;
  button.textContent = "Signing in…";
  message.textContent = "";
  try {
    const response = await fetch("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: document.querySelector("#username").value,
        password: document.querySelector("#password").value,
      }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Sign-in failed.");
    window.location.replace("/");
  } catch (error) {
    message.textContent = error.message;
    message.className = "message error";
  } finally {
    button.disabled = false;
    button.innerHTML = 'Sign in <span aria-hidden="true">→</span>';
  }
});
