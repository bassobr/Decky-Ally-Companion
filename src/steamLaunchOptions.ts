/** Read and update Steam's per-game launch options live via SteamClient.Apps. */

const unregister = (u: any) => {
  try {
    if (typeof u === "function") u();
    else u?.unregister?.();
  } catch {
    /* ignore */
  }
};

/** Read a game's current Steam launch options. Rejects on timeout so user options are never overwritten blindly. */
export function readLaunchOptions(appId: number, expected?: string): Promise<string> {
  const apps = (globalThis as any).SteamClient?.Apps;
  if (typeof apps?.RegisterForAppDetails !== "function") {
    return Promise.reject(new Error("SteamClient.Apps.RegisterForAppDetails is not available"));
  }
  return new Promise<string>((resolve, reject) => {
    let done = false;
    let last: string | undefined;
    let reg: any;
    let settleTimer: number | null = null;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timeout);
      if (settleTimer !== null) clearTimeout(settleTimer);
      setTimeout(() => unregister(reg), 0);
      if (last === undefined) reject(new Error("Steam did not return the launch options"));
      else resolve(last);
    };
    const timeout = setTimeout(finish, 3000);
    reg = apps.RegisterForAppDetails(appId, (details: { strLaunchOptions?: string } | undefined) => {
      if (done) return;
      last = details?.strLaunchOptions ?? "";
      if (expected === undefined || last === expected) {
        finish();
      } else if (settleTimer === null) {
        // Non-Steam shortcuts sometimes emit the old options first and the updated ones a moment later.
        settleTimer = setTimeout(finish, 1000) as unknown as number;
      }
    });
  });
}

/** Write launch options to Steam and return what Steam kept on read-back. */
export async function writeLaunchOptions(appId: number, options: string): Promise<string> {
  const apps = (globalThis as any).SteamClient?.Apps;
  if (typeof apps?.SetAppLaunchOptions !== "function") {
    throw new Error("SteamClient.Apps.SetAppLaunchOptions is not available");
  }
  apps.SetAppLaunchOptions(appId, options);
  return readLaunchOptions(appId, options);
}
