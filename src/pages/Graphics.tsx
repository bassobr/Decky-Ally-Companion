import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, Navigation, ProgressBarWithInfo, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { useEffect, useRef, useState } from "react";
import { formatVram } from "../components/LiveValues";
import { InfoField, isActive, ModuleToggle, TakenField } from "../components/ModuleRow";
import { useLive } from "../hooks/useLive";
import { readLaunchOptions, writeLaunchOptions } from "../steamLaunchOptions";
import { confirm } from "../steamRestart";
import { mod, useModule } from "../store";
import type { DisplayDetails, Fsr4Details, Fsr4Game, ModuleStatus } from "../types";

const VARI_BRIGHT_LEVELS = [
  { data: 0, label: "0 · Off (best colour accuracy)" },
  { data: 1, label: "1 · Minimal" },
  { data: 2, label: "2 · Normal" },
  { data: 3, label: "3 · High" },
  { data: 4, label: "4 · Maximum (strongest power saving)" },
];

function DisplaySection({ m }: { m: ModuleStatus<DisplayDetails> }) {
  const d = m.details;
  const live = useLive();
  const vram = live?.vram ?? d.vram;
  const vramText = formatVram(vram);
  const active = isActive(m);
  const locked = !!d.variBrightLocked;
  const split = !!d.splitAcBattery;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Display &amp; VRAM</DialogControlsSectionHeader>
      {locked ? (
        <>
          <Field focusable label="AMD Vari-Bright (Panel Power Saver)"
            description={d.variBrightReason || "Unavailable while the compositor owns AMD ABM."}>
            Locked
          </Field>
          {m.enabled && (
            <ButtonItem layout="below" onClick={() => void mod.enable("display", false)}>
              Turn off Vari-Bright
            </ButtonItem>
          )}
        </>
      ) : (
        <ModuleToggle m={m} label="AMD Vari-Bright (Panel Power Saver)"
          description="Adaptive backlight and contrast management on the built-in display to save battery power."
          onChange={(on) => void mod.enable("display", on)} />
      )}
      {active && !locked && m.enabled && (
        <>
          <ToggleField label="Different levels for AC and battery" checked={split}
            description={d.onAc === true ? "Currently on AC power." : d.onAc === false ? "Currently on battery." : undefined}
            onChange={(v) => void mod.options("display", { splitAcBattery: v })} />
          {!split ? (
            <DropdownItem label="Vari-Bright level" rgOptions={VARI_BRIGHT_LEVELS} selectedOption={d.variBright ?? 0}
              onChange={(o) => void mod.options("display", { variBright: o.data })} />
          ) : (
            <>
              <DropdownItem label="Level on AC power" rgOptions={VARI_BRIGHT_LEVELS} selectedOption={d.variBrightAc ?? 0}
                onChange={(o) => void mod.options("display", { variBrightAc: o.data })} />
              <DropdownItem label="Level on battery" rgOptions={VARI_BRIGHT_LEVELS} selectedOption={d.variBrightBattery ?? 2}
                onChange={(o) => void mod.options("display", { variBrightBattery: o.data })} />
            </>
          )}
        </>
      )}
      {vramText && (
        <Field focusable label="VRAM / GTT" description="Dedicated UMA VRAM size is configured in BIOS; Linux cannot resize it at runtime.">
          {vramText}
        </Field>
      )}
    </DialogControlsSection>
  );
}

function gameDescription(g: Fsr4Game): string {
  const parts: string[] = [];
  if (g.anticheat) parts.push("Anti-cheat detected (online ban risk)");
  if (!g.ffxByAmd) parts.push("FidelityFX DLL not signed by AMD (FSR 4 may refuse it)");
  if (g.enabled) {
    if (g.missing.length) parts.push(`Missing files after update (${g.missing.join(", ")})`);
    else if (g.verdict === "ok") parts.push(`Verified: ${g.reason}`);
    else if (g.verdict === "failed") parts.push(`Failed: ${g.reason}`);
    else if (g.reason) parts.push(g.reason);
    if (!g.managed) parts.push("Manual launch options");
  } else {
    parts.push(g.nonSteam ? "Non-Steam · DX12 FSR 3.1+" : "DX12 FSR 3.1+");
  }
  return parts.join(" · ");
}

function Library({ m }: { m: ModuleStatus<Fsr4Details> }) {
  const d = m.details;
  const g = d.gpu;
  const recipe = d.recipe;
  const fetching = !!d.fetching;
  const last = d.fetchLast;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>AMD FSR 4</DialogControlsSectionHeader>
      <InfoField label="GPU" value={g ? `${g.arch} · ${g.modelName || g.model || "unsupported"}` : "Not detected"} />
      {d.dllReady ? (
        <InfoField label="AMD library" value={recipe ? `FSR ${recipe.fsr} (${recipe.driver})` : "Ready"} />
      ) : (
        <>
          {!fetching && (
            <Field focusable label="AMD FSR 4 library required"
              description={`Downloads AMD's unmodified amdxcffx64.dll (${recipe?.downloadMb ?? 45} MB range from ${recipe?.driver ?? "AMD Adrenalin"}) directly onto this device. Nothing from AMD is bundled with this plugin.`} />
          )}
          {fetching && last && (
            <>
              <ProgressBarWithInfo nProgress={last.percent} sOperationText={last.message || "Downloading…"} />
              <ButtonItem layout="below" onClick={() => void mod.action("fsr4", "cancel_fetch")}>Cancel</ButtonItem>
            </>
          )}
          {!fetching && last?.status === "error" && (
            <Field focusable label="Download failed" description={last.message} />
          )}
          {!fetching && (
            <>
              {d.eulaUrl && (
                <ButtonItem layout="below" onClick={() => Navigation.NavigateToExternalWeb(d.eulaUrl!)}>
                  Read AMD Software EULA
                </ButtonItem>
              )}
              <ButtonItem layout="below" onClick={() => void mod.action("fsr4", "fetch_dll")}>
                Accept AMD EULA and download
              </ButtonItem>
            </>
          )}
        </>
      )}
      {d.dllReady && (
        <>
          <ToggleField label="Manage Steam launch options"
            description={d.autoLaunchOptions
              ? "Adds and removes WINEDLLOVERRIDES=amdxc64=n,b automatically."
              : `Manual mode: put ${(d.watermark ? d.copyOptions?.watermark : d.copyOptions?.plain) ?? "WINEDLLOVERRIDES=amdxc64=n,b %command%"} in the game's launch options.`}
            checked={!!d.autoLaunchOptions}
            onChange={(v) => void mod.options("fsr4", { autoLaunchOptions: v })} />
          <ToggleField label="AMD FSR 4 watermark" description="Shows AMD's on-screen FSR 4 overlay in games enabled afterwards."
            checked={!!d.watermark}
            onChange={(v) => void mod.options("fsr4", { watermark: v })} />
          <ToggleField label="Session notification" description="Shows a toast after a game exits confirming whether FSR 4 ran."
            checked={!!d.sessionToast}
            onChange={(v) => void mod.options("fsr4", { sessionToast: v })} />
        </>
      )}
    </DialogControlsSection>
  );
}

function Games({ m }: { m: ModuleStatus<Fsr4Details> }) {
  const d = m.details;
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);
  const setBusySafe = (v: boolean) => { if (mounted.current) setBusy(v); };
  const games = d.games ?? [];

  const scan = async () => {
    setBusySafe(true);
    try {
      await mod.action("fsr4", "scan");
    } finally {
      setBusySafe(false);
    }
  };

  const toggleGame = async (g: Fsr4Game, on: boolean) => {
    if (on && g.anticheat) {
      const ok = await confirm(
        "Anti-cheat warning",
        `${g.name} contains anti-cheat files. Placing DLLs into an online game's folder can cause bans. Enable FSR 4 anyway?`,
        "Enable anyway",
      );
      if (!ok) return;
    }
    setBusySafe(true);
    try {
      const appNum = Number(g.appId);
      const managed = on ? !!d.autoLaunchOptions : g.managed;
      let currentOpts = "";
      if (managed && Number.isFinite(appNum)) {
        try {
          currentOpts = await readLaunchOptions(appNum);
        } catch (e) {
          toaster.toast({ title: "FSR 4", body: `Could not read Steam launch options: ${String(e)}` });
          return;
        }
      }
      if (on) {
        const r = await mod.action("fsr4", "enable_game", { appId: g.appId, targetDir: g.targetDir, launchOptions: currentOpts });
        if (!r.ok) return;
        const nextOpts = (r.result as { launchOptions?: string } | null)?.launchOptions ?? "";
        if (managed && Number.isFinite(appNum)) {
          try {
            const actual = await writeLaunchOptions(appNum, nextOpts);
            await mod.action("fsr4", "save_launch_options", { appId: g.appId, options: actual });
          } catch (e) {
            toaster.toast({ title: "FSR 4", body: `DLLs placed, but Steam launch options could not be saved: ${String(e)}` });
          }
        }
      } else {
        const r = await mod.action("fsr4", "disable_game", { appId: g.appId, launchOptions: currentOpts });
        if (!r.ok) return;
        const res = r.result as { launchOptions?: string; kept?: string[] } | null;
        if (managed && Number.isFinite(appNum) && res?.launchOptions !== undefined) {
          try {
            await writeLaunchOptions(appNum, res.launchOptions);
          } catch (e) {
            toaster.toast({ title: "FSR 4", body: `Files removed, but launch options could not be restored: ${String(e)}` });
          }
        }
        if (res?.kept?.length) {
          toaster.toast({ title: "FSR 4", body: `Kept modified files: ${res.kept.join(", ")}` });
        }
      }
    } finally {
      setBusySafe(false);
    }
  };

  const repairAll = async () => {
    setBusySafe(true);
    try {
      const r = await mod.action("fsr4", "repair_all");
      if (r.ok) {
        const res = r.result as { repaired: string[]; failed: Record<string, string> };
        const failCount = Object.keys(res.failed ?? {}).length;
        toaster.toast({ title: "FSR 4", body: `Repaired ${res.repaired.length} game(s)${failCount ? `, ${failCount} failed` : ""}` });
      }
    } finally {
      setBusySafe(false);
    }
  };

  const restoreAll = async () => {
    if (!(await confirm("Restore all games", "Remove FSR 4 files and restore launch options for every enabled game?", "Restore all"))) return;
    setBusySafe(true);
    try {
      const currentOptions: Record<string, string> = {};
      for (const g of games) {
        const appNum = Number(g.appId);
        if (g.enabled && g.managed && Number.isFinite(appNum)) {
          try {
            currentOptions[g.appId] = await readLaunchOptions(appNum);
          } catch { /* fallback to manifest launch_applied */ }
        }
      }
      const r = await mod.action("fsr4", "restore_all", { currentOptions });
      if (r.ok) {
        const res = r.result as { restored: Record<string, string>; kept: Record<string, string[]> };
        let optFails = 0;
        for (const [id, opts] of Object.entries(res.restored ?? {})) {
          const appNum = Number(id);
          if (Number.isFinite(appNum)) {
            try { await writeLaunchOptions(appNum, opts); } catch { optFails++; }
          }
        }
        const keptCount = Object.keys(res.kept ?? {}).length;
        const notes: string[] = [];
        if (keptCount) notes.push(`${keptCount} game(s) had modified files kept`);
        if (optFails) notes.push(`${optFails} launch option restore(s) failed`);
        toaster.toast({ title: "FSR 4", body: notes.length ? `Restored (${notes.join("; ")})` : "All games restored" });
      }
    } finally {
      setBusySafe(false);
    }
  };

  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Compatible games (DX12 · FSR 3.1+)</DialogControlsSectionHeader>
      <ButtonItem layout="below" disabled={busy} onClick={() => void scan()}>
        {d.scanned ? "Scan games again" : "Scan games"}
      </ButtonItem>
      {d.scanned && games.length === 0 && (
        <Field focusable label="No compatible games found" description="Only installed DX12 games shipping an FSR 3.1+ FidelityFX DLL can use the AMD FSR 4 upgrade." />
      )}
      {games.map((g) => (
        <ToggleField key={g.appId} label={g.name} description={gameDescription(g)} checked={g.enabled}
          disabled={busy || (!g.enabled && !d.dllReady)}
          onChange={(on) => void toggleGame(g, on)} />
      ))}
      {(d.enabledCount ?? 0) > 0 && (
        <>
          <ButtonItem layout="below" disabled={busy || !d.dllReady} description="Re-places missing shim or AMD files after a game update."
            onClick={() => void repairAll()}>
            Repair all enabled games
          </ButtonItem>
          <ButtonItem layout="below" disabled={busy} description="Removes all placed files (only while their SHA-256 still matches) and restores Steam launch options."
            onClick={() => void restoreAll()}>
            Restore all games
          </ButtonItem>
        </>
      )}
    </DialogControlsSection>
  );
}

export function Graphics() {
  const disp = useModule("display");
  const m = useModule("fsr4");
  return (
    <DialogBody>
      {disp && <DisplaySection m={disp} />}
      {m && m.state === "blocked" && m.blockedBy && (
        <DialogControlsSection>
          <DialogControlsSectionHeader>AMD FSR 4</DialogControlsSectionHeader>
          <TakenField label="AMD FSR 4 upgrade" by={m.blockedBy} />
        </DialogControlsSection>
      )}
      {m && !(m.state === "blocked" && m.blockedBy) && !isActive(m) && (
        <DialogControlsSection>
          <DialogControlsSectionHeader>AMD FSR 4</DialogControlsSectionHeader>
          <Field focusable label="Not available on this device" description={m.message} />
        </DialogControlsSection>
      )}
      {m && isActive(m) && (
        <>
          <Library m={m} />
          <Games m={m} />
        </>
      )}
    </DialogBody>
  );
}
