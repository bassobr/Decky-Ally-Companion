import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { type Curve, CurveEditor } from "../components/CurveEditor";
import { isActive, partBlockedBy, TakenField } from "../components/ModuleRow";
import { useDebounced } from "../hooks/useDebounced";
import { confirm } from "../steamRestart";
import { mod, usePluginState } from "../store";
import type { AudioDetails, GameProfile, PerAppPreset } from "../types";
import { presetLabel } from "./Audio";
import { EMULATION_MODES, emulationLabel } from "../emulationModes";
import { MODES, pickColor, Swatch } from "./Lighting";

const LIGHT_MODES = MODES.filter((m) => m.data !== "battery");

/** "sound Movie · Warm · light static #00ff00 · vibration 30 %" */
function summary(e: GameProfile | undefined, audioEntry: PerAppPreset | undefined, audioDetails: Partial<AudioDetails>): string {
  const parts: string[] = [];
  if (e?.controller) parts.push(emulationLabel(e.controller.mode));
  if (audioEntry) parts.push(`sound ${presetLabel(audioDetails, audioEntry)}`);
  if (e?.lighting) parts.push(`light ${e.lighting.mode}${e.lighting.color ? ` ${e.lighting.color}` : ""}`);
  if (e?.vibration) parts.push(`vibration ${e.vibration.left} %`);
  if (e?.performance) parts.push(e.performance.profile);
  if (e?.cpuBoost) parts.push(`boost ${e.cpuBoost.boost ? "on" : "off"}`);
  if (e?.fan) parts.push("own fan curve");
  return parts.join(" · ");
}

const BOOST = [
  { data: "default", label: "As set on the Power page" },
  { data: "off", label: "Off (cooler, quieter)" },
  { data: "on", label: "On (faster)" },
];

/** Performance profile, CPU boost and fan curve while this game runs. */
function Performance({ appId, entry, set }: { appId: string; entry: GameProfile; set: (part: string, values: unknown) => void }) {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const boost = s?.modules.cpu_boost;
  const fan = s?.modules.fan;
  const profiles: string[] = prof?.details.performanceProfiles ?? [];
  const perf = entry.performance?.profile ?? "default";
  const boostSel = entry.cpuBoost ? (entry.cpuBoost.boost ? "on" : "off") : "default";
  const curve: Curve | null = entry.fan?.curve ?? fan?.details.curve ?? null;
  const floor = fan?.details.floorFromC ?? 85;
  const perfBy = partBlockedBy(prof, "performance");
  return (
    <>
      {profiles.length > 0 && perfBy && <TakenField label="Performance profile" by={perfBy} />}
      {profiles.length > 0 && !perfBy && (
        <DropdownItem label="Performance profile" rgOptions={[{ data: "default", label: "As set in Steam" },
          ...profiles.map((p) => ({ data: p, label: p }))]} selectedOption={perf}
          description={perf !== "default" && perf !== "performance" ? "Steam's TDP limit only works in the performance profile." : undefined}
          onChange={(o) => set("performance", o.data === "default" ? null : { profile: o.data })} />
      )}
      {boost && isActive(boost) && (
        <DropdownItem label="CPU boost" rgOptions={BOOST} selectedOption={boostSel}
          onChange={(o) => set("cpuBoost", o.data === "default" ? null : { boost: o.data === "on" })} />
      )}
      {fan && isActive(fan) && (
        <>
          <ToggleField label="Own fan curve" checked={!!entry.fan}
            description={entry.fan ? "Pinned while this game runs." : "Starts from the curve that is active now."}
            onChange={(on) => set("fan", on && curve ? { curve } : null)} />
          {entry.fan && curve && (
            <CurveEditor key={appId} curve={curve} applyLabel="Save the curve for this game"
              description={`From ${floor} °C on the curve does not go below the factory curve of the active profile.`}
              onApply={(c) => set("fan", { curve: c })} />
          )}
        </>
      )}
    </>
  );
}

function ThisGame({ appId }: { appId: string }) {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const light = s?.modules.lighting;
  const vib = s?.modules.vibration;
  const emu = s?.modules.emulation;
  const fsr4 = s?.modules.fsr4;
  const fsr4Game = fsr4?.details.games?.find((g) => g.appId === appId);
  const entry: GameProfile = prof?.details.apps?.[appId] ?? {};
  const name = appName(appId);
  const set = (part: string, values: unknown) => void mod.action("profiles", "set_app", { appId, part, values, name });
  const l = entry.lighting;
  // the game's own value, else the current one: switching a part on starts from what is set now
  const brightNow = l?.brightness ?? light?.details.brightness ?? 60;
  const strengthNow = entry.vibration?.left ?? vib?.details.left ?? 50;
  const [bright, setBright] = useState<number>(brightNow);
  const [strength, setStrength] = useState<number>(strengthNow);
  useEffect(() => setBright(brightNow), [brightNow]);
  useEffect(() => setStrength(strengthNow), [strengthNow]);
  const sendBright = useDebounced((v: number) => {
    if (l) set("lighting", { ...l, brightness: v });
  });
  const sendStrength = useDebounced((v: number) => {
    if (entry.vibration) set("vibration", { left: v, right: v });
  });
  const baseLight = () => ({ mode: light?.details.mode ?? "static", color: light?.details.color ?? "#ffffff",
    color2: light?.details.color2 ?? "#000000", brightness: light?.details.brightness ?? 60, speed: light?.details.speed ?? "medium" });
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>{`This game: ${name}`}</DialogControlsSectionHeader>
      {emu && emu.supported && emu.blockedBy && <TakenField label="Controller type" by={emu.blockedBy} />}
      {emu && emu.supported && !emu.blockedBy && (
        <DropdownItem label="Controller type" selectedOption={entry.controller?.mode ?? "default"}
          description={entry.controller ? "Restart the game if it still shows the old button prompts." : undefined}
          rgOptions={[{ data: "default", label: `As set on the Controller page (${emulationLabel(emu.details.mode)})` },
            ...EMULATION_MODES.map((x) => ({ data: x.data, label: x.label }))]}
          onChange={(o) => set("controller", o.data === "default" ? null : { mode: o.data })} />
      )}
      {light && isActive(light) && (
        <>
          <ToggleField label="Own lighting" checked={!!l} description={!light.enabled ? "Lighting control is off on the Lighting page." : undefined}
            onChange={(on) => { if (!on) sendBright.cancel(); set("lighting", on ? baseLight() : null); }} />
          {l && (
            <>
              <DropdownItem label="Mode" rgOptions={LIGHT_MODES} selectedOption={l.mode ?? "static"} onChange={(o) => set("lighting", { ...l, mode: o.data })} />
              {["static", "breathing", "cycle"].includes(l.mode ?? "static") && (
                <ButtonItem layout="inline" label="Colour" onClick={() => pickColor("Colour", l.color ?? "#ffffff", (c) => set("lighting", { ...l, color: c }))}>
                  <Swatch color={l.color ?? "#ffffff"} />
                </ButtonItem>
              )}
              <SliderField label="Brightness" value={bright} min={0} max={100} step={5} showValue valueSuffix=" %"
                onChange={(v) => { setBright(v); sendBright(v); }} />
            </>
          )}
        </>
      )}
      {vib && isActive(vib) && partBlockedBy(vib, "strength") && (
        <TakenField label="Own vibration strength" by={partBlockedBy(vib, "strength")!} />
      )}
      {vib && isActive(vib) && !partBlockedBy(vib, "strength") && (
        <>
          <ToggleField label="Own vibration strength" checked={!!entry.vibration}
            description={!vib.enabled ? "Lower grip vibration is off on the Controller page." : undefined}
            onChange={(on) => { if (!on) sendStrength.cancel(); set("vibration", on ? { left: strength, right: strength } : null); }} />
          {entry.vibration && (
            <SliderField label="Strength" value={strength} min={0} max={100} step={5} showValue valueSuffix=" %"
              onChange={(v) => { setStrength(v); sendStrength(v); }} />
          )}
        </>
      )}
      <Performance appId={appId} entry={entry} set={set} />
      {fsr4 && isActive(fsr4) && fsr4Game && (
        <Field focusable label="AMD FSR 4"
          description={fsr4Game.enabled
            ? (fsr4Game.verdict === "ok" ? `Enabled · ${fsr4Game.reason}` : "Enabled · configure on the Graphics page.")
            : "Compatible (DX12 FSR 3.1+) · enable on the Graphics page."} />
      )}
      <Field focusable label="Sound" description="Per-game speaker presets are set on the Audio page or in the Quick Access panel." />
    </DialogControlsSection>
  );
}

export function Profiles() {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const audio = s?.modules.audio;
  if (!prof) return null;
  const appId: string | null = prof.details.runningApp ?? null;
  const apps: Record<string, GameProfile> = prof.details.apps ?? {};
  const audioApps: Record<string, PerAppPreset> = audio?.details.perApp ?? {};
  const remove = async (id: string, label: string) => {
    if (!(await confirm("Remove game settings", `Remove the saved settings for ${label}?`, "Remove"))) return;
    await mod.action("profiles", "remove_app", { appId: id });
    if (audioApps[id]) await mod.action("audio", "set_per_app", { appId: id, entry: null });
  };
  const ids = Array.from(new Set([...Object.keys(apps), ...Object.keys(audioApps)])).filter((id) => id !== appId);
  return (
    <DialogBody>
      {appId ? <ThisGame appId={appId} /> : (
        <DialogControlsSection>
          <Field focusable label="No game is running"
            description="Start a game and open this page to give it its own controller type, lighting, vibration, performance profile, CPU boost and fan curve." />
        </DialogControlsSection>
      )}
      <DialogControlsSection>
        <DialogControlsSectionHeader>Saved games</DialogControlsSectionHeader>
        {ids.length === 0 && <Field focusable label="None yet" />}
        {ids.map((id) => {
          const audioEntry = audioApps[id];
          const label = apps[id]?.name || audioEntry?.name || appName(id);
          return (
            <ButtonItem key={id} layout="inline" label={label} description={summary(apps[id], audioEntry, audio?.details ?? {})}
              onClick={() => void remove(id, label)}>
              Remove
            </ButtonItem>
          );
        })}
      </DialogControlsSection>
    </DialogBody>
  );
}
