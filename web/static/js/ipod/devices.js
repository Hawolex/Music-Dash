// My iPods as this Music Dash knows them (devices.py): each by its FireWire
// GUID, with a name and an owner. Users do not see each other's iPods; an
// admin sees all of them. With several iPods, songs and playlists can be aimed
// at one of them by name. The list is cached for a minute.

import { api } from "../api.js";

let cache = null;   // { at, promise }
const TTL_MS = 60000;

/** { devices: [{ guid, name, user_id, user, drive, tracks, ...model }], users: [{ id, name }] }:
 *  my iPods and who I may give one to (only an admin gets other users here).
 *  The model of each: model_num, order_number, usb_product, model_type ("iPod
 *  Nano"; null when not identified), generation, generation_name, color,
 *  capacity_gb, a_number and image ({ name, width, height, exact } or null).
 *  With model_type set and order_number null only the kind is known (read
 *  over USB): colour and size are still to be chosen. size_bytes is the usable
 *  size its owner set, null when not set (space.js). */
export function known({ fresh = false } = {}) {
  if (!fresh && cache && Date.now() - cache.at < TTL_MS) return cache.promise;
  const promise = api.get("ipod/devices").catch((err) => { cache = null; throw err; });
  cache = { at: Date.now(), promise };
  return promise;
}

/** Drop the cached list, so the next `known()` asks the server again. */
export const forgetCache = () => { cache = null; };

/** Register the connected iPod (a first sighting gets a default name) with its
 *  drive and song count, and with what it reports about its model: modelNum
 *  and serial from its files (device.readModel) and usbProduct, its USB
 *  product id (usb.productOf). The server finds the model from these. */
export async function register({ guid, drive, tracks, modelNum, serial, usbProduct }) {
  const body = { drive, tracks };
  if (modelNum) body.model_num = modelNum;
  if (serial) body.serial = serial;
  if (usbProduct) body.usb_product = usbProduct;
  const d = await api.post(`ipod/devices/${guid}`, body);
  forgetCache();
  return d;
}

let modelList = null;   // the promise of models(); the list only changes with a new version of the server

/** { tiles: [{ type, generation, keys, usb_products, disk_mode, image, models: [{ order_number, color, capacity_gb, image }] }] }:
 *  every iPod model there is to choose from, by type and generation (modelpicker.js). */
export function models() {
  modelList = modelList || api.get("ipod/models").catch((err) => { modelList = null; throw err; });
  return modelList;
}

/** Send one fact about the model of an iPod of mine and resolve to the device. */
async function tellModel(guid, body) {
  const d = await api.post(`ipod/devices/${guid}`, body);
  forgetCache();
  return d;
}

/** Say which model an iPod of mine is: `orderNumber` of a model from models(). */
export const pickModel = (guid, orderNumber) => tellModel(guid, { order_number: orderNumber });

/** Find the model of an iPod of mine from what was typed: its serial number
 *  or its model number ("MB261LL/A"). Rejects when no model matches. */
export const lookUpModel = (guid, typed) => tellModel(guid, { lookup: String(typed).trim() });

/** Save the USB product id read from an iPod of mine: it gives the generation. */
export const setUsbProduct = (guid, product) => tellModel(guid, { usb_product: product });

/** Save the usable size of an iPod of mine in bytes; null = from its model again. */
export async function setSize(guid, sizeBytes) {
  const d = await api.post(`ipod/devices/${guid}`, { size_bytes: sizeBytes });
  forgetCache();
  return d;
}

/** Give an iPod of mine another display name. */
export async function rename(guid, name) {
  const d = await api.post(`ipod/devices/${guid}`, { name });
  forgetCache();
  return d;
}

/** Change the owner; user_id null = nobody (the next person to connect it gets it). */
export async function setOwner(guid, user_id) {
  const d = await api.post(`ipod/devices/${guid}`, { user_id });
  forgetCache();
  return d;
}

/** Remove an iPod of mine from the list (songs queued for it go with it). */
export async function forget(guid) {
  await api.del(`ipod/devices/${guid}`);
  forgetCache();
}

/** "3rd", "1st", "22nd": a generation number as it is said. */
export function ordinal(n) {
  const tail = n % 100 >= 11 && n % 100 <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th";
  return `${n}${tail}`;
}

/** "iPod Nano (3rd generation)": a type and generation number in words. */
export const kindTitle = (type, generation) => (generation ? `${type} (${ordinal(generation)} generation)` : type);

/** "8 GB", "512 MB": a size in GB as it is printed on the box. */
export const sizeText = (gb) => (gb < 1 ? `${Math.round(gb * 1024)} MB` : `${gb} GB`);

/** What model a device from the list is, in words: { title, facts, numbers }.
 *  title "iPod Nano (3rd generation)", facts ["Black", "8 GB"], numbers
 *  ["MB261", "A1236"]: the model number the iPod reported, else the one that
 *  belongs to the chosen model. For an iPod that is not identified: title
 *  null, and numbers holds what it reported, if anything. With only the kind
 *  known (order_number null), facts is empty. */
export function modelText(d) {
  const ownNumber = d.order_number && d.order_number.length === 4 ? `M${d.order_number}` : null;
  const numbers = [d.model_num || ownNumber, d.a_number].filter(Boolean);
  if (!d.model_type) return { title: null, facts: [], numbers };
  return {
    title: kindTitle(d.model_type, d.generation),
    facts: [d.color, d.capacity_gb == null ? null : sizeText(d.capacity_gb)].filter(Boolean),
    numbers,
  };
}

/** Where the picture of a device's model is; null when it has none (the page
 *  then shows its general iPod drawing). The name comes from the server's own
 *  list of pictures, never from the iPod. */
export const imageUrl = (d) => (d.image ? `/static/img/ipods/${d.image.name}.png` : null);

/** The display name of a GUID from a devices list; "iPod" + the last digits when unknown. */
export function nameOf(guid, devices = []) {
  const d = devices.find((x) => x.guid === guid);
  return d ? d.name : `iPod ${String(guid || "").slice(-4)}`;
}
