"use strict";
document.querySelectorAll("form.language select").forEach(select => {
  select.addEventListener("change", () => select.form.requestSubmit());
});
// Native details retain their toggle, touch and keyboard behavior.
document.addEventListener("click", event => {
  document.querySelectorAll("details.field-help[open]").forEach(help => {
    if (!help.contains(event.target)) help.open = false;
  });
});
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  document.querySelectorAll("details.field-help[open]").forEach(help => {
    if (help.contains(document.activeElement)) help.querySelector("summary").focus();
    help.open = false;
  });
});
