// The iPod as the browser's USB support sees it (WebUSB: Chromium browsers on
// a computer, the same ones that can open the iPod's drive). Nothing is opened
// or written here: only what the iPod announces about itself on the bus is
// read. That is its product id, which says which generation it is, and its
// serial string, which on an iPod in disk mode is the FireWire GUID.
//
// An iPod from the classic and the third nano on has neither in a file on its
// drive, so this is how the page learns them without anybody typing. The
// browser shows its own list of devices once (request); after that the iPod is
// seen without a question whenever it is plugged in (attached).

const APPLE = 0x05ac;
const GUID = /^[0-9A-F]{16}$/i;

/** True when this browser can list USB devices. */
export const supported = () => !!navigator.usb;

/** { guid, product } of a USB device: its FireWire GUID and its product id. */
const describe = (d) => ({ guid: d.serialNumber.toUpperCase(), product: d.productId });

/** The plugged-in iPods this browser has been allowed to see: [{ guid, product }].
 *  Empty without USB support, and never a question to the user. */
export async function attached() {
  if (!supported()) return [];
  try {
    return (await navigator.usb.getDevices()).filter((d) => d.vendorId === APPLE && GUID.test(d.serialNumber || "")).map(describe);
  } catch {
    return [];
  }
}

/** Let the user point out the iPod in the browser's list of USB devices (call
 *  from a click). Resolves to { guid, product }, or null when the list was
 *  closed without a choice. Throws when the chosen device is no iPod in disk mode. */
export async function request() {
  let chosen;
  try {
    chosen = await navigator.usb.requestDevice({ filters: [{ vendorId: APPLE }] });
  } catch (err) {
    if (err.name === "NotFoundError") return null;   // the list was closed
    throw new Error(`The browser could not list the USB devices: ${err.message}`);
  }
  if (!GUID.test(chosen.serialNumber || "")) {
    throw new Error(`"${chosen.productName || "That device"}" is not an iPod in disk mode. Choose the one called iPod.`);
  }
  return describe(chosen);
}

/** The USB product id of the plugged-in iPod with this GUID; null when the
 *  browser has not been allowed to see it. */
export async function productOf(guid) {
  const found = (await attached()).find((d) => d.guid === guid);
  return found ? found.product : null;
}
