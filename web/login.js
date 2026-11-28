const form = document.getElementById("login-form");
const field = document.getElementById("password");
const message = document.getElementById("login-error");
const button = document.getElementById("login-submit");

form.addEventListener("submit", async event => {
  event.preventDefault();
  message.textContent = "";
  button.disabled = true;
  try {
    const response = await fetch("/api/login", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({password: field.value})});
    if (response.ok) {
      window.location.assign("/");
      return;
    }
    const body = await response.json().catch(() => ({}));
    message.textContent = body.error || "Không đăng nhập được. Hãy thử lại.";
    field.select();
  } catch (error) {
    message.textContent = "Không kết nối được máy chủ. Hãy thử lại.";
  } finally {
    button.disabled = false;
  }
});
