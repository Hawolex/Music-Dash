// Profile page, admin-only "Users" panel: every account with its role, dates
// and what it owns, per-row actions (reset password, toggle admin, delete)
// and a form to add a user. API errors come back as toasts.

import { ssoName } from "../auth.js";
import { api } from "../api.js";
import { avatar } from "../avatar.js";
import { attachMenu } from "../contextmenu.js";
import { askText, confirmBox } from "../dialog.js";
import { h, icon, mount, skeletonRows, toast, withReveal } from "../dom.js";
import { ago, num } from "../format.js";

const shortDate = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const onDate = (iso) => (iso ? shortDate.format(new Date(iso)) : "—");

/** The panel element; `me` is the logged-in admin (its own row cannot be deleted or demoted). */
export function usersSection(me) {
  const count = h("span.count");
  const body = h("div.users-table-wrap", skeletonRows(3));
  const panel = h("section.ipod-panel.users-panel",
    h("h2.section-title", icon("users-three"), "Users", count),
    body,
    addUserForm(() => load()));

  /** Fetch every user and draw the count and the table; a failure shows its
   *  message where the table would be. */
  async function load() {
    try {
      const { users } = await api.get("users");
      count.textContent = num(users.length);
      mount(body, table(users));
    } catch (err) {
      mount(body, h("p.ipod-muted", err.message));
    }
  }

  /** The users table: the header and one row per user. */
  function table(users) {
    return h("table.users-table",
      h("thead", h("tr",
        h("th", "User"), h("th", "Role"), h("th", "Created"), h("th", "Last login"),
        h("th.r", "iPods"), h("th.r", "Playlists"), h("th.r", "Favourites"), h("th", ""))),
      h("tbody", users.map((u) => row(u))));
  }

  /** One user's row: name with avatar and email, role, created and last-login
   *  dates, what they own, and the action buttons (the same actions are in the
   *  right-click menu). "Admin" and "Delete" are disabled on my own row. */
  function row(u) {
    const self = u.id === me.id;
    const act = (title, iconName, onclick, { danger = false, disabled = false } = {}) =>
      h(`button.icon-btn${danger ? ".is-danger" : ""}`, { type: "button", title, "aria-label": `${title}: ${u.name}`, disabled, onclick }, icon(iconName));

    const tr = h("tr", { dataset: { user: String(u.id) } },
      h("td", h("span.users-name", avatar(u.name, "sm"),
        h("span.users-name-text", h("span", u.name, self ? h("span.ipod-muted", " (you)") : null), u.email ? h("span.users-email", u.email) : null))),
      h("td", h(`span.role-badge${u.is_admin ? ".is-admin" : ""}`, u.is_admin ? "Admin" : "Member"),
        u.sso ? h("span.role-badge.is-sso", { title: `Has logged in with ${ssoName()}` }, icon("key")) : null,
        u.locked ? h("span.role-badge.is-locked", { title: "Too many wrong passwords in the last 10 minutes (the web or a music app). Unlock lets them in now." }, icon("lock"), "Locked out") : null),
      h("td.num", onDate(u.created_at)),
      h("td", u.last_login ? ago(u.last_login) : h("span.ipod-muted", "never")),
      h("td.r.num", num(u.devices || 0)),
      h("td.r.num", num(u.playlists || 0)),
      h("td.r.num", num(u.favorites || 0)),
      h("td", h("div.users-actions",
        u.locked ? act("Unlock", "lock-open", () => unlock(u)) : null,
        act("Reset password", "key", () => resetPassword(u)),
        act(u.email ? "Change e-mail" : "Add e-mail", "envelope-simple", () => changeEmail(u)),
        act(u.is_admin ? "Remove admin" : "Make admin", u.is_admin ? "shield-slash" : "shield-check", () => toggleAdmin(u), { disabled: self }),
        act("Delete user", "trash", () => remove(u), { danger: true, disabled: self }))));
    // Right-click (long-press on touch): the same actions as the row's buttons.
    return attachMenu(tr, () => [
      u.locked ? { label: "Unlock", icon: "lock-open", note: "too many wrong passwords", onclick: () => unlock(u) } : null,
      { label: "Reset password", icon: "key", onclick: () => resetPassword(u) },
      { label: u.email ? "Change e-mail" : "Add e-mail", icon: "envelope-simple", onclick: () => changeEmail(u) },
      { label: u.is_admin ? "Remove admin" : "Make admin", icon: u.is_admin ? "shield-slash" : "shield-check", disabled: self || null, onclick: () => toggleAdmin(u) },
      { sep: true },
      { label: "Delete user", icon: "trash", disabled: self || null, note: self ? "not yourself" : "their playlists and favourites go too", onclick: () => remove(u) },
    ], { title: u.name });
  }

  /** Let a locked-out user in again now (their wrong passwords are forgotten), then reload the table. */
  async function unlock(u) {
    try {
      await api.post(`users/${u.id}/unlock`, {});
      toast(`${u.name} can log in again`);
      load();
    } catch (err) {
      toast(err.message);
    }
  }

  /** Ask for a new password for the user (at least 10 characters) and save it. */
  async function resetPassword(u) {
    const pw = await askText({ title: `New password for ${u.name}`, text: "At least 10 characters.", type: "password", okLabel: "Change password" });
    if (pw === null) return;
    if (pw.length < 10) return toast("The password needs at least 10 characters.");
    try {
      await api.patch(`users/${u.id}`, { password: pw });
      toast(`Password for ${u.name} changed`);
    } catch (err) {
      toast(err.message);
    }
  }

  /** Ask for the user's e-mail (used to match a single sign-on login) and save
   *  it; an empty field removes it. Reloads the table so the row shows it. */
  async function changeEmail(u) {
    const v = await askText({ title: `E-mail for ${u.name}`, text: "Used to match their single sign-on login. Leave it empty to remove it.",
      type: "email", value: u.email || "", placeholder: "name@example.com" });
    if (v === null || v === (u.email || "")) return;
    try {
      await api.patch(`users/${u.id}`, { email: v });
      toast(v ? `E-mail for ${u.name} saved` : `E-mail for ${u.name} removed`);
      load();
    } catch (err) {
      toast(err.message);
    }
  }

  /** After a confirm, give the user admin rights or take them away, then reload the table. */
  async function toggleAdmin(u) {
    const q = u.is_admin
      ? { title: `Remove admin rights from ${u.name}?`, text: "They keep their lists and iPods.", okLabel: "Remove admin rights", danger: true }
      : { title: `Make ${u.name} an admin?`, text: "Admins manage users and every iPod.", okLabel: "Make admin" };
    if (!await confirmBox(q)) return;
    try {
      await api.patch(`users/${u.id}`, { is_admin: !u.is_admin });
      toast(u.is_admin ? `${u.name} is no longer an admin` : `${u.name} is now an admin`);
      load();
    } catch (err) {
      toast(err.message);
    }
  }

  /** After a confirm, delete the user on the server, then reload the table. */
  async function remove(u) {
    if (!await confirmBox({ title: `Delete the user ${u.name}?`, text: "Their playlists and favourites go with them, also for the people they shared a playlist with; iPods stay and become nobody's.",
      okLabel: "Delete user", danger: true })) return;
    try {
      await api.del(`users/${u.id}`);
      toast(`${u.name} deleted`);
      load();
    } catch (err) {
      toast(err.message);
    }
  }

  load();
  return panel;
}

/** "Add user": name, password, optional email, admin switch. Calls `after()` once created. */
function addUserForm(after) {
  const name = h("input.input", { type: "text", autocomplete: "off", required: true, placeholder: "name" });
  const password = h("input.input", { type: "password", autocomplete: "new-password", placeholder: "password" });
  const email = h("input.input", { type: "email", autocomplete: "off", placeholder: "optional" });
  const admin = h("input.switch-input", { type: "checkbox" });
  const submit = h("button.btn.btn-primary.btn-small", { type: "submit" }, icon("user-plus"), "Add user");

  /** Create the user from the form. A name is required; the password may be left
   *  empty (the user then logs in with single sign-on) but needs 10 characters when
   *  given. On success the form is cleared and `after()` is called. */
  async function onSubmit(ev) {
    ev.preventDefault();
    const n = name.value.trim();
    if (!n) return toast("Give the user a name.");
    if (password.value && password.value.length < 10) return toast("The password needs at least 10 characters.");
    submit.disabled = true;
    try {
      const body = { name: n, is_admin: admin.checked };
      if (password.value) body.password = password.value;
      if (email.value.trim()) body.email = email.value.trim();
      await api.post("users", body);
      toast(`${n} added${password.value ? "" : ` (no password: they log in with ${ssoName()})`}`);
      name.value = password.value = email.value = "";
      admin.checked = false;
      after();
    } catch (err) {
      toast(err.message);
    } finally {
      submit.disabled = false;
    }
  }

  return h("form.add-user", { onsubmit: onSubmit, novalidate: true },
    h("label.field", h("span", "Name"), name),
    h("label.field", h("span", "Password"), withReveal(password)),
    h("label.field", h("span", "Email"), email),
    h("label.switch", admin, h("span.switch-track"), h("span.switch-label", "Admin")),
    h("div", submit));
}
