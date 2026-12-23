/**
 * Values inside Steam's own UI code, for the Steam-side patches (layoutPatch.ts, controllerArt.ts).
 *
 * Steam builds its UI as ES modules (since the stable client of December 2026; before, webpack).
 * Most of what the patches need is not exported there: the button table and the controller store
 * are module-level variables. Decky Loader 4 imports Steam's modules and resolves their scopes, and
 * @decky/ui 5 searches both: exports first (findModuleDetailsByExport), then module-level variables
 * (findScopeDetailsByVar). Names are minified and change with every client build, so every lookup
 * goes by the value's shape, never by a name.
 */
import { findModuleDetailsByExport, findScopeDetailsByVar, modules } from "@decky/ui";

export type Hit = { value: any; moduleId: string; via: "export" | "scope" };

/** Whether Decky has Steam's modules loaded (Decky Loader 4 on an ES module Steam client). */
export function moduleSystemReady(): boolean {
  try {
    return modules instanceof Map && modules.size > 0;
  } catch {
    return false;
  }
}

/** A filter that never throws: @decky/ui logs a warning for every filter exception. */
function safe(pick: (value: any, name?: string) => boolean) {
  return (value: any, name?: string) => {
    try {
      return pick(value, name);
    } catch {
      return false;
    }
  };
}

/** The first export, else module-level variable, that `pick` accepts. Keep `pick` cheap: it sees
 * every export and every module-level variable of Steam's UI. */
export function findSteamValue(pick: (value: any, name?: string) => boolean): Hit | null {
  const filter = safe(pick);
  const [, exp, , expModule] = findModuleDetailsByExport(filter);
  if (exp !== undefined) return { value: exp, moduleId: String(expModule ?? "?"), via: "export" };
  const [, v, , varModule] = findScopeDetailsByVar(filter);
  if (v !== undefined) return { value: v, moduleId: String(varModule ?? "?"), via: "scope" };
  return null;
}
