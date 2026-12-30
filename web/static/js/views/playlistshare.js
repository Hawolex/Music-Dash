// Sharing a playlist with other people on this server (the API is
// web/app/playlistshare.py). Two ways, picked in the Share box:
//
//   - together: the people picked see the list among their own and may add,
//     remove and move songs; only the owner renames, shares or deletes it;
//   - a copy: each person gets a list of their own with the same songs.
//
// Someone a list is shared with sees "Shared by <owner>" and may leave it,
// or send a copy on to others; they cannot share the list itself.
//
// The owner may also make a list public: everyone on the server sees and plays
// it (also in music apps), but only the owner and the people in it change it.

import { api } from "../api.js";
import { currentUser } from "../auth.js";
import { confirmBox, customBox } from "../dialog.js";
import { h, icon, toast } from "../dom.js";
import { plural } from "../format.js";
import { changed } from "../playlists.js";

/** The people on a list, as words: "Ann", "Ann and Bo", "Ann, Bo and 2 more". */
export function namesOf(members) {
  const names = members.map((m) => m.name);
  if (names.length <= 2) return names.join(" and ");
  if (names.length === 3) return `${names[0]}, ${names[1]} and ${names[2]}`;
  return `${names[0]}, ${names[1]} and ${names.length - 2} more`;
}

/** One line on who a list is shared with or by, or "" for a list that is only mine. */
export function sharedLine(p) {
  if (!p.mine) return p.can_edit ? `Shared by ${p.owner}` : `Public list by ${p.owner}`;
  const parts = [p.public ? "Public" : null, p.members?.length ? `shared with ${namesOf(p.members)}` : null].filter(Boolean);
  const line = parts.join(", ");
  return line.charAt(0).toUpperCase() + line.slice(1);
}

/** Whether anyone besides me sees this list (or it is someone else's). */
export const isShared = (p) => !p.mine || !!p.public || !!p.members?.length;

/** Whether I am in a list someone else shared with me (and so may leave it). */
export const isMember = (p) => !p.mine && !!p.can_edit;

/** The Share box of playlist `p`. The owner picks how (together or a copy) and
 *  whom, and can take people out of the list; someone the list is shared with
 *  can only send copies. Resolves when the box is closed; the playlists are
 *  reloaded (changed()) after anything was saved. */
export async function shareBox(p) {
  let people;
  try {
    people = (await api.get("playlists/people")).people;
  } catch (err) {
    toast(err.message);
    return;
  }
  // Without anyone else on the server there is nobody to share with.
  if (!people.length && !p.mine) {
    await customBox({ title: `Share "${p.name}"`, cancelLabel: "Close",
      build: () => ({ body: h("p.dialog-text", "Nobody else uses this server yet. An admin adds people under Profile, Users.") }) });
    return;
  }
  let members = p.members || [];
  const owner = p.mine;
  await customBox({ title: `Share "${p.name}"`, build: (close) => {
    const note = h("p.dialog-note", { role: "status" });
    let how = owner ? "together" : "copy";
    const ticks = new Map();   // user id -> its checkbox
    const send = h("button.btn.btn-primary", { type: "button", disabled: true }, icon("share-network"), "Share");

    // "In it now": the people the list is shared with, each with a button to take them out (owner only).
    const inList = h("div.share-in");
    // Draw that part again from `members`.
    const paintIn = () => {
      inList.replaceChildren(...(owner && members.length ? [
        h("p.share-label", "In this list now"),
        h("ul.share-people", members.map((m) => h("li.share-person",
          icon("user"), h("span.ellipsis", m.name),
          h("button.btn.btn-ghost.btn-small", { type: "button", "aria-label": `Take ${m.name} out of this list`,
            onclick: () => takeOut(m) }, "Take out")))),
      ] : []));
    };
    // Take one person out of the list and redraw; an error shows in the box.
    const takeOut = async (m) => {
      try {
        members = (await api.del(`playlists/${p.id}/members/${m.id}`, {})).members;
        p.members = members;
        changed();
        paintIn();
        paintPeople();
        toast(`${m.name} is no longer in ${p.name}`);
      } catch (err) {
        note.textContent = err.message;
      }
    };

    // The choice of how. Someone the list is shared with only sends copies.
    const way = (value, label, text) => h("label.share-way",
      h("input", { type: "radio", name: "share-how", value, checked: how === value || null,
        onchange: () => { how = value; paintPeople(); } }),
      h("span.share-way-text", h("span.share-way-label", label), h("span.dialog-note", text)));
    const ways = owner ? h("fieldset.share-ways", h("legend.share-label", "How"),
      way("together", "Work on it together", "They see this list and can add, remove and move songs. Only you rename or delete it."),
      way("copy", "Send a copy", "Each gets a list of their own with these songs. Changes are not shared.")) : null;

    // Everyone else on the server, to tick. Already in the list: no tick when sharing together.
    const list = h("ul.share-people.share-pick");
    // Draw the ticks again (after a change of how, or of who is in it); ticks made before keep their state.
    const paintPeople = () => {
      const inIds = new Set(members.map((m) => m.id));
      list.replaceChildren(...people.map((u) => {
        const already = how === "together" && inIds.has(u.id);
        const box = ticks.get(u.id) || h("input", { type: "checkbox", onchange: paintSend });
        ticks.set(u.id, box);
        box.disabled = already;
        if (already) box.checked = false;
        return h("li", h("label.share-person", box, icon("user"), h("span.ellipsis", u.name),
          already ? h("span.share-already", "in it") : null));
      }));
      paintSend();
    };
    // The send button: off until someone is ticked; its words follow the way picked.
    function paintSend() {
      const n = [...ticks.values()].filter((b) => b.checked && !b.disabled).length;
      send.disabled = !n;
      send.lastChild.textContent = how === "copy" ? (n > 1 ? `Send ${n} copies` : "Send a copy") : "Share";
    }

    send.onclick = async () => {
      const ids = [...ticks].filter(([, b]) => b.checked && !b.disabled).map(([id]) => id);
      send.disabled = true;
      try {
        if (how === "copy") {
          const r = await api.post(`playlists/${p.id}/copy`, { user_ids: ids });
          toast(`${plural(r.copies, "copy", "copies")} of ${p.name} sent`);
        } else {
          p.members = (await api.post(`playlists/${p.id}/members`, { user_ids: ids })).members;
          changed();
          toast(`${p.name} is shared with ${namesOf(p.members)}`);
        }
        close(true);
      } catch (err) {
        note.textContent = err.message;
        paintSend();
      }
    };

    // The owner's switch "Everyone on this server can listen", saved at once.
    const pub = owner ? h("label.share-way.share-public",
      h("input", { type: "checkbox", checked: p.public || null, onchange: async (ev) => {
        const on = ev.target.checked;
        try {
          p.public = (await api.patch(`playlists/${p.id}`, { public: on })).public;
          changed();
          toast(on ? `Everyone on this server can now play ${p.name}` : `${p.name} is no longer public`);
        } catch (err) {
          ev.target.checked = !on;
          note.textContent = err.message;
        }
      } }),
      h("span.share-way-text", h("span.share-way-label", "Everyone on this server can listen"),
        h("span.dialog-note", "A public list: they can play it, here and in music apps, but not change it."))) : null;

    paintIn();
    paintPeople();
    return { body: h("div.dialog-stack",
      owner ? null : h("p.dialog-text", `${p.owner} made this list. You can send others a copy of it.`),
      pub, inList, people.length ? [ways, h("p.share-label", owner ? "Share with" : "Send a copy to"), list] : null, note),
      actions: people.length ? [send] : [] };
  } });
}

/** Leave a list someone shared with me, after a confirm. Resolves to true when
 *  I left it; a server error is thrown to the caller. */
export async function leave(p) {
  const sure = await confirmBox({
    title: `Leave "${p.name}"?`,
    text: `It goes from your playlists${p.ipod ? " and from your iPod on the next sync" : ""}. ${p.owner} keeps it.`,
    okLabel: "Leave", danger: true,
  });
  if (!sure) return false;
  await api.del(`playlists/${p.id}/members/${currentUser().id}`, {});
  changed();
  return true;
}
