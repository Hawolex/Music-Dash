// Profile page, "Security" panel: change (or set) the password. Users who came
// in through single sign-on and have no password yet are not asked for the current one.

import { api } from "../api.js";
import { setUser, ssoName } from "../auth.js";
import { h, icon, mount, toast, withReveal } from "../dom.js";

const MIN_LENGTH = 10;

/** The panel element for `me` (a USER object). */
export function securitySection(me) {
  const current = h("input.input", { type: "password", autocomplete: "current-password" });
  const next = h("input.input", { type: "password", autocomplete: "new-password", minlength: String(MIN_LENGTH) });
  const repeat = h("input.input", { type: "password", autocomplete: "new-password" });
  const error = h("p.form-error", { role: "alert", hidden: true });
  const submit = h("button.btn.btn-primary.btn-small", { type: "submit" }, "Change password");
  const currentField = h("label.field", h("span", "Current password"), withReveal(current));
  const noPassword = h("p.ipod-muted", `You log in with ${ssoName()} and have no password yet. Set one to also log in by name.`);

  // Set the form up for an account with or without a password: the "current
  // password" field only when there is one, otherwise the explanation and a
  // "Set password" button.
  const paint = (hasPassword) => {
    currentField.hidden = !hasPassword;
    noPassword.hidden = hasPassword;
    submit.textContent = hasPassword ? "Change password" : "Set password";
  };
  paint(!!me.has_password);

  const fail = (msg) => { error.hidden = false; mount(error, icon("warning-circle"), h("span", msg)); };

  // Check the fields (current password when the account has one, minimum
  // length, both new entries equal) and post the change. Problems, also the
  // server's, are shown inside the form. After a first password is set, the
  // stored user is updated and the form switches to "change password".
  async function onSubmit(ev) {
    ev.preventDefault();
    error.hidden = true;
    const hasPassword = !currentField.hidden;
    if (hasPassword && !current.value) return fail("Enter your current password.");
    if (next.value.length < MIN_LENGTH) return fail(`The new password needs at least ${MIN_LENGTH} characters.`);
    if (next.value !== repeat.value) return fail("The two new passwords do not match.");
    submit.disabled = true;
    try {
      await api.post("auth/password", { current: hasPassword ? current.value : "", new: next.value });
      current.value = next.value = repeat.value = "";
      toast(hasPassword ? "Password changed" : "Password set");
      if (!hasPassword) {
        setUser({ ...me, has_password: true });
        paint(true);
      }
    } catch (err) {
      fail(err.message);
    } finally {
      submit.disabled = false;
    }
  }

  return h("section.ipod-panel",
    h("h2.section-title", icon("lock-key"), "Security"),
    noPassword,
    h("form.pw-form", { onsubmit: onSubmit, novalidate: true },
      currentField,
      h("label.field", h("span", "New password"), withReveal(next)),
      h("label.field", h("span", "Repeat new password"), withReveal(repeat)),
      error,
      h("div", submit)),
    h("p.profile-note", icon("info"), h("span", "Your session ends when you close the browser.")));
}
