/**
 * The gamepad layout fix (ported from Ally Fix, https://github.com/lonsdaleite/Ally-Fix, MIT): take the
 * trackpads, the touch-sensitive sticks and the lower rear pair (L5/R5) out of Steam Input's screens.
 *
 * Steam's UI decides what to show from the capability bits of the controller objects in its
 * controller store. TRACKPAD and CAPJOYSTICK are simply cleared there (up to 0.5.x a native shim
 * did that in the 32-bit steamclient.so; the 64-bit client has the mask in code). Clearing GRIPS
 * alone cannot express "upper rear pair only", because Steam models the upper pair as an extension
 * of the lower one (its caps_filter is GRIPS|UPPERGRIPS) and gates the whole rear-button section on
 * the lower-left entry. So the metadata table is edited first, anchored on the entries'
 * string ids (the same ids configs use), never on offsets in the bundle:
 *   - both *_Upper entries and LeftGrip get caps_filter = UPPERGRIPS (LeftGrip keeps the
 *     section gate open), LeftGrip gets source_filter = -1 (hidden in every source),
 *   - LeftGrip and RightGrip get dupe = true: the layout editor lists every input that has a
 *     binding whatever the capabilities say (a desktop layout binds L5/R5), except "dupe" ones,
 *     and Steam reads the flag nowhere else but in the bound-inputs list of the summary,
 *   - then the GRIPS bit is cleared on the controller objects, which drops RightGrip by
 *     Steam's own rule and removes the pair from the diagram and the binding pickers.
 * The bit lives on objects Steam rebuilds on native events (game launch…), so the clamp is
 * a lazy read-wrap of the controller store's getters, not a one-shot write.
 *
 * Order matters: the table edits are all-or-nothing and self-checked first; the bit is
 * only clamped once they hold. Any failure leaves the client stock (four rear buttons).
 *
 * The self-check mirrors Steam's two row predicates (checked in the ES module client of December
 * 2026): visibility tests caps_filter (plus controller_filter/controller_exclude, which only name
 * Joy-Cons here), the source list tests source_filter; the rear-button section is shown while the
 * LeftGrip entry (55) passes the visibility test. Table and store are module-level variables in that
 * client, found by their shape through @decky/ui (steamModules.ts).
 */
import { moduleAction } from "./backend";
import { applyControllerArt, revertControllerArt } from "./controllerArt";
import { store } from "./store";
import type { UiPatchResult } from "./types";
import { findSteamValue, moduleSystemReady } from "./steamModules";

const reportGamepadLayoutUi = (result: UiPatchResult | null) => moduleAction("gamepad_layout", "report_ui", { result });

// Product ids InputPlumber's deck-uhid target presents on this device: the Ally's own, and
// the generic SteamOS-handheld one the Gyro Fix's Deck Emulation mode switches to. Steam
// applies the same capability constant to both; a real Steam Controller (which does have
// grips) never carries either id.
const PIDS = [0x12fd, 0x12f0];
const GRIPS = 1n << 10n;
const TRACKPAD = 1n << 12n;
const UPPERGRIPS = 1n << 22n;
const CAPJOYSTICK = 1n << 24n;
const HIDDEN = GRIPS | TRACKPAD | CAPJOYSTICK; // cleared on the Ally's controller objects
const STOCK_CAPS = 0x160bfffn;
const HIDE_IN_ALL_SOURCES = -1;
const IDS = ["LeftGrip", "RightGrip", "LeftGrip_Upper", "RightGrip_Upper"] as const;
const GETTERS = ["GetController", "GetControllers", "GetControllersSorted", "GetUnboundControllers"];

type GripId = (typeof IDS)[number];
type Entry = { id: string; caps_filter: number | bigint; source_filter?: number; dupe?: boolean };
type Saved = { caps_filter: number | bigint; source_filter: number | null; dupe: boolean | null };

interface Patched {
  byId: Record<GripId, Entry>;
  orig: Record<GripId, Saved>;
  store: any;
  wrapped: Record<string, (...args: any[]) => any>;
  own: Record<string, PropertyDescriptor | undefined>; // a getter's own property before the wrap, if it had one
  cleared?: WeakMap<object, bigint>; // per controller object, the bits this patch took away (missing up to 0.5.x)
  result: UiPatchResult;
}

declare global {
  interface Window {
    __allyCompanionLayout?: Patched;
  }
}

/** Cheap first test for the button table ({0: {id: "None"}, 1: {id: "Dpad_N"}, ...}): it runs on every
 * export and module-level variable of Steam's UI. */
const looksLikeButtonTable = (t: any) => !!t && typeof t === "object" && !Array.isArray(t) && t[0]?.id === "None";

/** The controller store: lists of connected and unbound controllers and their getters. */
const isControllerStore = (v: any) => !!v && typeof v === "object" && !Array.isArray(v)
  && "m_unboundControllerList" in v && v.m_controllerList !== undefined && typeof v.GetControllers === "function";

function gripEntries(table: any): Partial<Record<GripId, Entry>> {
  const byId: Partial<Record<GripId, Entry>> = {};
  for (const i of Object.keys(table)) {
    let e: any;
    try { e = table[i]; } catch { continue; }
    if (e && typeof e === "object" && (IDS as readonly string[]).includes(e.id)) byId[e.id as GripId] = e;
  }
  return byId;
}

/** Steam's row predicate as far as the grips are concerned: every caps_filter bit set, not hidden everywhere. */
function passes(e: Entry, caps: bigint): boolean {
  const cf = BigInt(e.caps_filter ?? 0);
  return (caps & cf) === cf && (e.source_filter ?? 0) !== HIDE_IN_ALL_SOURCES;
}

function restore(byId: Record<GripId, Entry>, orig: Record<GripId, Saved>) {
  for (const id of IDS) {
    byId[id].caps_filter = orig[id].caps_filter;
    if (orig[id].source_filter === null) delete byId[id].source_filter;
    else byId[id].source_filter = orig[id].source_filter;
    if (orig[id].dupe === null || orig[id].dupe === undefined) delete byId[id].dupe; // 0.5.x saved no dupe
    else byId[id].dupe = orig[id].dupe!;
  }
}

const isAlly = (c: any) => c && PIDS.includes(c.unProductID) && typeof c.unCapabilities === "bigint";

/** Clears HIDDEN on the Ally's controller objects, remembering per object what it took away. Steam
 * replaces the objects on native events (game launch, re-enumeration); new ones come in stock. */
function clamper(cleared: WeakMap<object, bigint>) {
  const one = (c: any) => {
    if (!isAlly(c)) return;
    const bits = c.unCapabilities & HIDDEN;
    if (!bits) return;
    cleared.set(c, (cleared.get(c) ?? 0n) | bits);
    c.unCapabilities &= ~HIDDEN;
  };
  return { one, list: (l: any) => { if (Array.isArray(l)) for (const c of l) one(c); } };
}

const fail = (stage: string, error: string): UiPatchResult => ({ ok: false, stage, error });

export function applyLayoutPatch(): UiPatchResult {
  const prev = window.__allyCompanionLayout;
  if (prev && !prev.cleared) revertLayoutPatch(); // left by 0.5.x in this Steam session (an in-app update)
  else if (prev) return prev.result;
  if (!moduleSystemReady()) return fail("modules", "Steam's modules not reachable (needs Decky Loader 4)");

  // ---- stage 1: metadata table, all-or-nothing ---------------------------------
  const found = findSteamValue((t) => {
    if (!looksLikeButtonTable(t)) return false;
    const g = gripEntries(t);
    return IDS.every((id) => g[id]);
  });
  if (!found) return fail("metadata", "button table not found");
  const byId = gripEntries(found.value) as Record<GripId, Entry>;
  if (IDS.filter((id) => passes(byId[id], STOCK_CAPS)).length !== 4) return fail("metadata", "stock filters look different");
  const orig = {} as Record<GripId, Saved>;
  for (const id of IDS) {
    orig[id] = { caps_filter: byId[id].caps_filter, source_filter: byId[id].source_filter ?? null, dupe: byId[id].dupe ?? null };
  }

  byId.LeftGrip_Upper.caps_filter = UPPERGRIPS;
  byId.RightGrip_Upper.caps_filter = UPPERGRIPS;
  byId.LeftGrip.caps_filter = UPPERGRIPS; // keeps the section gate true…
  byId.LeftGrip.source_filter = HIDE_IN_ALL_SOURCES; // …without showing its row
  byId.LeftGrip.dupe = true; // not listed in the editor even when a layout binds it
  byId.RightGrip.dupe = true;

  // Self-check: with the bits clamped exactly the upper pair must survive the filters.
  // Anything else means Steam's predicates changed under us — put the table back.
  const visible = IDS.filter((id) => passes(byId[id], STOCK_CAPS & ~HIDDEN));
  if (visible.length !== 2 || !visible.every((id) => id.endsWith("_Upper"))) {
    restore(byId, orig);
    return fail("selfcheck", `rows after patch: ${visible.join(",") || "none"}`);
  }

  // ---- stage 2: clamp the bits, only now -----------------------------------------
  const storeHit = findSteamValue(isControllerStore);
  if (!storeHit) {
    restore(byId, orig);
    return fail("clamp", "controller store not found");
  }
  const cstore = storeHit.value;
  const cleared = new WeakMap<object, bigint>();
  const clamp = clamper(cleared);
  const wrapped: Record<string, (...args: any[]) => any> = {};
  const own: Record<string, PropertyDescriptor | undefined> = {};
  for (const name of GETTERS) {
    const orig = cstore[name];
    if (typeof orig !== "function") continue;
    own[name] = Object.getOwnPropertyDescriptor(cstore, name);
    const fn = function (this: any, ...args: any[]) {
      const res = orig.apply(this, args);
      clamp.list(this?.m_controllerList);
      if (Array.isArray(res)) clamp.list(res);
      else clamp.one(res);
      return res;
    };
    Object.defineProperty(cstore, name, { value: fn, writable: true, configurable: true, enumerable: false });
    wrapped[name] = fn;
  }
  clamp.list(cstore.m_controllerList);
  clamp.list(cstore.m_unboundControllerList);

  const caps = (cstore.m_controllerList ?? []).filter(isAlly).map((c: any) => "0x" + c.unCapabilities.toString(16));
  // The picture rides along: its failure only shows in the details, never fails the fix.
  let art = "skipped";
  try { art = applyControllerArt(); } catch (e) { art = `failed: ${e}`; }
  const result: UiPatchResult = { ok: true, module: found.moduleId, wrapped: Object.keys(wrapped), caps, art };
  window.__allyCompanionLayout = { byId, orig, store: cstore, wrapped, own, cleared, result };
  return result;
}

export function revertLayoutPatch(): boolean {
  const p = window.__allyCompanionLayout;
  if (!p) return false;
  revertControllerArt();
  restore(p.byId, p.orig);
  for (const [name, fn] of Object.entries(p.wrapped)) {
    if (Object.getOwnPropertyDescriptor(p.store, name)?.value !== fn) continue; // replaced since: not ours to undo
    const before = p.own[name];
    if (before) Object.defineProperty(p.store, name, before); // it was an own property: put it back
    else delete p.store[name]; // it lives on the prototype: deleting ours uncovers it
  }
  for (const l of [p.store.m_controllerList, p.store.m_unboundControllerList]) {
    if (!Array.isArray(l)) continue;
    for (const c of l) {
      if (!isAlly(c)) continue;
      // 0.5.x cleared GRIPS alone and kept no record
      const bits = p.cleared ? p.cleared.get(c) : (c.unCapabilities & GRIPS ? 0n : GRIPS);
      if (bits) c.unCapabilities |= bits;
    }
  }
  delete window.__allyCompanionLayout;
  return true;
}

// ---- keeping the UI half in step with the toggle -------------------------------------
let syncing = false;
let again = false;
let lastWant: boolean | null = null;
let failed = false; // a failed attempt is not retried until the wanted state flips

/** Apply or revert to match the fix's enabled flag in the store; report the outcome to the backend. */
export async function syncLayoutPatch(): Promise<void> {
  if (syncing) {
    again = true;
    return;
  }
  syncing = true;
  try {
    do {
      again = false;
      const st = store.get()?.modules.gamepad_layout;
      if (!st) continue;
      const want = st.enabled && st.supported && st.state !== "blocked";
      const have = !!window.__allyCompanionLayout;
      if (want !== lastWant) {
        lastWant = want;
        failed = false;
      }
      if (want === have || failed) continue;
      if (want) {
        const result = applyLayoutPatch();
        failed = !result.ok;
        console.log("[Ally Companion] gamepad layout UI patch", result);
        await reportGamepadLayoutUi(result);
      } else {
        revertLayoutPatch();
        await reportGamepadLayoutUi(null);
      }
    } while (again);
  } catch (e) {
    console.error("[Ally Companion] gamepad layout sync failed", e);
  } finally {
    syncing = false;
  }
}

/** Plugin unload: leave Steam as we found it (a reload applies again from the settings). */
export function stopLayoutPatch(): void {
  if (revertLayoutPatch()) void reportGamepadLayoutUi(null).catch(() => undefined);
}
