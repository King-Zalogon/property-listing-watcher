// A whole listing card opens the listing, but a click on a real control, a link, or the end of a text
// selection must keep doing what it always did. The title link stays the keyboard and screen reader way in.
export const INTERACTIVE_SELECTOR =
  "a, button, input, select, textarea, label, summary, details, [role='button']";

/**
 * @param {{target?: any, button?: number, defaultPrevented?: boolean, ctrlKey?: boolean, metaKey?: boolean, shiftKey?: boolean, altKey?: boolean}} ev
 * @param {string} selectionText what window.getSelection() currently holds
 */
export function shouldOpenCard(ev, selectionText = "") {
  if (ev.defaultPrevented || (ev.button ?? 0) !== 0) return false;
  if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return false;
  if (selectionText.length > 0) return false;
  const target = ev.target;
  if (!target || typeof target.closest !== "function") return false;
  return !target.closest(INTERACTIVE_SELECTOR);
}
