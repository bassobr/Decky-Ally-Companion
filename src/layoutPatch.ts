/**
 * The gamepad layout fix (ported from Ally Fix, https://github.com/lonsdaleite/Ally-Fix, MIT): take the
 * trackpads, the touch-sensitive sticks and the rear buttons the Ally does not have out of Steam
 * Input's screens.
 *
 * Steam's UI decides what to show from the capability bits of the controller objects in its
 * controller store and from its button metadata table:
 *   - TRACKPAD and CAPJOYSTICK are cleared on the controller objects (up to 0.5.x a native shim did
 *     that in the 32-bit steamclient.so; the 64-bit client has the mask in code). The bits live on
 *     objects Steam rebuilds on native events (game launch…), so this is a lazy read-wrap of the
 *     controller store's getters, not a one-shot write.
 *   - Steam presents the Deck's four rear buttons: LeftGrip_Upper/RightGrip_Upper (L4/R4) and
 *     LeftGrip/RightGrip (L5/R5). The Ally has two, and which pair they reach is InputPlumber's
 *     choice per model and version (the backend reads its capability map: details.rear.used). Each
 *     entry nothing reaches gets source_filter = -1 (hidden in every source list) and dupe = true (the
 *     layout editor lists every bound input whatever the filters say, except "dupe" ones; Steam reads
 *     the flag nowhere else but in the summary's bound-inputs list). The GRIPS and UPPERGRIPS bits
 *     stay: the rear-button section is gated on LeftGrip passing caps_filter, and the upper pair
 *     needs both bits.
 *   - When the upper pair is hidden and the lower one stays, LeftGrip loses its subheader_caps_filter:
 *     with both grip bits set Steam leaves the section header to LeftGrip_Upper, which is hidden.
 *
 * The table edits are all-or-nothing and self-checked against Steam's predicates (checked in the
 * ES module client of December 2026): rows test caps_filter (plus controller_filter/
 * controller_exclude, which only name Joy-Cons here) and source_filter, the editor's bound-inputs
 * list tests dupe, the section shows while LeftGrip passes caps_filter. The bits are only cleared
 * once the table holds. Any failure leaves the client stock. Table and store are module-level
 * variables in that client, found by their shape through @decky/ui (steamModules.ts).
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
const CAPJOYSTICK = 1n << 24n;
const HIDDEN = TRACKPAD | CAPJOYSTICK; // cleared on the Ally's controller objects
const STOCK_CAPS = 0x160bfffn;
const HIDE_IN_ALL_SOURCES = -1;
const IDS = ["LeftGrip", "RightGrip", "LeftGrip_Upper", "RightGrip_Upper"] as const;
const GETTERS = ["GetController", "GetControllers", "GetControllersSorted", "GetUnboundControllers"];
const FIELDS = ["caps_filter", "source_filter", "dupe", "subheader_caps_filter"] as const;
const VERSION = 3; // the shape of Patched; an older one (an in-app update in this Steam session) is reverted first

export type GripId = (typeof IDS)[number];
type Field = (typeof FIELDS)[number];
type Entry = { id: string; caps_filter?: number | bigint; source_filter?: number; dupe?: boolean;
  subheader?: string; subheader_caps_filter?: number | bigint };
type Saved = Record<Field, { has: boolean; value: unknown }>;

interface Patched {
  v?: number;
  rearKey?: string; // the rear-button set this patch was made for
  byId: Record<GripId, Entry>;
  orig: Record<GripId, any>; // Saved; up to 0.6.1 plain values with null for a missing field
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

const bits = (v: unknown) => BigInt((v as number | bigint | undefined) ?? 0);
const hasAll = (caps: bigint, filter: unknown) => (caps & bits(filter)) === bits(filter);

/** Steam's rear-button row predicates: caps_filter (visibility), source_filter (source lists) and
 * dupe (the editor's bound-inputs list). */
function shown(e: Entry, caps: bigint): boolean {
  return hasAll(caps, e.caps_filter) && (e.source_filter ?? 0) !== HIDE_IN_ALL_SOURCES && !e.dupe;
}

/** Whether Steam draws the section header at this entry (its subheader rule). */
function headerAt(e: Entry, caps: bigint): boolean {
  if (!e.subheader) return false;
  return !(e.subheader_caps_filter != null && hasAll(caps, e.subheader_caps_filter));
}

function snapshot(e: Entry): Saved {
  const out = {} as Saved;
  for (const f of FIELDS) out[f] = { has: f in e, value: (e as any)[f] };
  return out;
}

function restore(byId: Record<GripId, Entry>, orig: Record<GripId, any>) {
  for (const id of IDS) {
    const e: any = byId[id];
    const o = orig[id];
    if (!e || !o) continue;
    for (const f of FIELDS) {
      const s = o[f];
      if (s && typeof s === "object" && "has" in s) { // this version
        if (s.has) e[f] = s.value;
        else delete e[f];
      } else if (f in o) { // up to 0.6.1: the value itself, null for a field that was missing
        if (s === null || s === undefined) delete e[f];
        else e[f] = s;
      }
    }
  }
}

const isAlly = (c: any) => c && PIDS.includes(c.unProductID) && typeof c.unCapabilities === "bigint";

/** Clears HIDDEN on the Ally's controller objects, remembering per object what it took away. Steam
 * replaces the objects on native events (game launch, re-enumeration); new ones come in stock. */
function clamper(cleared: WeakMap<object, bigint>) {
  const one = (c: any) => {
    if (!isAlly(c)) return;
    const b = c.unCapabilities & HIDDEN;
    if (!b) return;
    cleared.set(c, (cleared.get(c) ?? 0n) | b);
    c.unCapabilities &= ~HIDDEN;
  };
  return { one, list: (l: any) => { if (Array.isArray(l)) for (const c of l) one(c); } };
}

const fail = (stage: string, error: string): UiPatchResult => ({ ok: false, stage, error });

const rearKeyOf = (used: readonly string[] | null) => JSON.stringify(used ? [...used].sort() : null);

/** `used`: the rear-button entries InputPlumber reaches on this device; null when unknown (then the
 * rear buttons stay as Steam shows them). */
export function applyLayoutPatch(used: readonly string[] | null): UiPatchResult {
  const prev = window.__allyCompanionLayout;
  if (prev && (prev.v !== VERSION || prev.rearKey !== rearKeyOf(used))) revertLayoutPatch(); // older patch or other buttons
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
  if (IDS.filter((id) => shown(byId[id], STOCK_CAPS)).length !== 4) return fail("metadata", "stock filters look different");
  const orig = {} as Record<GripId, Saved>;
  for (const id of IDS) orig[id] = snapshot(byId[id]);

  const keep = used ? IDS.filter((id) => used.includes(id)) : [...IDS];
  const hide = IDS.filter((id) => !keep.includes(id));
  for (const id of hide) {
    byId[id].source_filter = HIDE_IN_ALL_SOURCES;
    byId[id].dupe = true;
  }
  if (hide.includes("LeftGrip_Upper") && keep.includes("LeftGrip")) delete byId.LeftGrip.subheader_caps_filter;

  // Self-check: with the bits cleared exactly the kept entries must pass, the section gate must stay
  // open and one kept entry must carry the header. Anything else means Steam's predicates changed
  // under us: put the table back.
  const caps = STOCK_CAPS & ~HIDDEN;
  const visible = IDS.filter((id) => shown(byId[id], caps));
  const gate = hasAll(caps, byId.LeftGrip.caps_filter);
  const header = keep.length === 0 || keep.some((id) => headerAt(byId[id], caps));
  if (visible.join() !== keep.join() || (keep.length > 0 && !gate) || !header) {
    restore(byId, orig);
    return fail("selfcheck", `rows after patch: ${visible.join(",") || "none"}, gate ${gate}, header ${header}`);
  }

  // ---- stage 2: clear the bits, only now -----------------------------------------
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
    const getter = cstore[name];
    if (typeof getter !== "function") continue;
    own[name] = Object.getOwnPropertyDescriptor(cstore, name);
    const fn = function (this: any, ...args: any[]) {
      const res = getter.apply(this, args);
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

  const capsNow = (cstore.m_controllerList ?? []).filter(isAlly).map((c: any) => "0x" + c.unCapabilities.toString(16));
  // The picture rides along: its failure only shows in the details, never fails the fix.
  let art = "skipped";
  try { art = applyControllerArt(); } catch (e) { art = `failed: ${e}`; }
  const result: UiPatchResult = { ok: true, module: found.moduleId, wrapped: Object.keys(wrapped), caps: capsNow, art,
    rear: used ? [...keep] : null };
  window.__allyCompanionLayout = { v: VERSION, rearKey: rearKeyOf(used), byId, orig, store: cstore, wrapped, own,
    cleared, result };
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
      const b = p.cleared ? p.cleared.get(c) : (c.unCapabilities & GRIPS ? 0n : GRIPS);
      if (b) c.unCapabilities |= b;
    }
  }
  delete window.__allyCompanionLayout;
  return true;
}

// ---- keeping the UI half in step with the toggle -------------------------------------
let syncing = false;
let again = false;
let stopped = false;
let lastWant: string | null = null;
let failed = false; // a failed attempt is not retried until the wanted state or the rear buttons change

export function startLayoutPatch(): void {
  stopped = false;
  failed = false;
  lastWant = null;
}

/** Apply or revert to match the fix's enabled flag in the store; report the outcome to the backend. */
export async function syncLayoutPatch(): Promise<void> {
  if (stopped) return;
  if (syncing) {
    again = true;
    return;
  }
  syncing = true;
  try {
    do {
      again = false;
      if (stopped) break;
      const st = store.get()?.modules.gamepad_layout;
      if (!st) continue;
      const on = st.enabled && st.supported && st.state !== "blocked";
      // only for the Steam Deck controller: the other emulated types have their own rear buttons in Steam's table
      const emulated = store.get()?.modules.emulation?.details.effective;
      const paused = on && emulated && emulated !== "deck" ? emulated : null;
      const want = on && !paused;
      const rear: string[] | null = Array.isArray(st.details.rear?.used) ? st.details.rear!.used : null;
      const p = window.__allyCompanionLayout;
      const current = !!p && p.v === VERSION && p.rearKey === rearKeyOf(rear);
      const wanted = want ? rearKeyOf(rear) : paused ? `paused:${paused}` : "off";
      if (wanted !== lastWant) {
        lastWant = wanted;
        failed = false;
      }
      if (paused) {
        if (failed) continue;
        // reverted in Steam's memory; the backend shows why (reported once: its answer changes the store)
        const reverted = revertLayoutPatch();
        if (reverted || st.details.ui?.paused !== paused) {
          const r = await reportGamepadLayoutUi({ ok: true, paused });
          failed = !r?.ok;
        }
        continue;
      }
      if (want && current && (!st.details.ui || st.details.ui.paused)) {
        if (!failed && p) {
          const r = await reportGamepadLayoutUi(p.result);
          failed = !r?.ok;
        }
        continue;
      }
      if ((want ? current : !p) || failed) continue;
      if (want) {
        const result = applyLayoutPatch(rear);
        if (stopped) {
          revertLayoutPatch();
          break;
        }
        failed = !result.ok;
        console.log("[Ally Companion] gamepad layout UI patch", result);
        const r = await reportGamepadLayoutUi(result);
        if (!r?.ok) failed = true;
      } else {
        revertLayoutPatch();
        await reportGamepadLayoutUi(null);
      }
    } while (again && !stopped);
  } catch (e) {
    console.error("[Ally Companion] gamepad layout sync failed", e);
  } finally {
    syncing = false;
  }
}

/** Plugin unload: leave Steam as we found it (a reload applies again from the settings). */
export function stopLayoutPatch(): void {
  stopped = true;
  again = false;
  if (revertLayoutPatch()) void reportGamepadLayoutUi(null).catch(() => undefined);
}
