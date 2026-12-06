// Small progressive enhancements. Kept in a file (not inline) so the CSP can forbid inline script.
document.addEventListener("htmx:afterRequest", (event) => {
  const form = event.target.closest && event.target.closest("form.scan-form");
  if (!form) return;
  if (event.detail.successful) form.reset();
  const input = form.querySelector("input[name=tag]");
  if (input) input.focus();
});

// Confirm before irreversible actions (disposal, marking someone as left).
document.addEventListener("submit", (event) => {
  const button = event.submitter;
  if (button && button.classList.contains("danger")) {
    if (!window.confirm(button.textContent.trim() + "?")) event.preventDefault();
  }
});
