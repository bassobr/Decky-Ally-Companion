import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { type Curve, CurveEditor } from "../components/CurveEditor";
import { isActive, partBlockedBy, TakenField } from "../components/ModuleRow";
import { useDebounced } from "../hooks/useDebounced";
import { openPage } from "../navigation";
import { confirm } from "../steamRestart";
import { mod, usePluginState } from "../store";
import type { AudioDetails, GameProfile, Option, PerAppPreset } from "../types";
import { presetLabel } from "./Audio";
import { EMULATION_MODES, emulationLabel } from "../emulationModes";
import { MODES, pickColor, SPEEDS, Swatch, ZONE_LABELS } from "./Lighting";
import { clampOrderedPpt, GPU_LEVEL_LABELS } from "./Power";

const LIGHT_MODES = MODES.filter((m) => m.data !== "battery");

/** "sound Movie · Warm · light static #00ff00 · vibration 30 %" */
export function summary(e: GameProfile | undefined, audioEntry: PerAppPreset | undefined, audioDetails: Partial<AudioDetails>): string {
  const parts: string[] = [];
  if (e?.controller) parts.push(emulationLabel(e.controller.mode));
  if (audioEntry && audioEntry.enabled !== false) parts.push(`sound ${presetLabel(audioDetails, audioEntry)}`);
  if (e?.lighting) {
    const lm = e.lighting.mode ?? "static";
    if (lm === "static" && e.lighting.perZone) parts.push("light 4-zone");
    else if (["static", "breathing", "cycle"].includes(lm) && e.lighting.color) parts.push(`light ${lm} ${e.lighting.color}`);
    else parts.push(`light ${lm}`);
  }
  if (e?.vibration) {
    parts.push(e.vibration.left === e.vibration.right
      ? `vibration ${e.vibration.left} %`
      : `vibration ${e.vibration.left}/${e.vibration.right} %`);
  }
  if (e?.performance) parts.push(e.performance.profile);
  if (e?.ppt) parts.push(`PPT ${e.ppt.spl}/${e.ppt.sppt}/${e.ppt.fppt} W`);
  if (e?.gpu) parts.push(`GPU ${e.gpu.level === "manual" && e.gpu.clockMHz ? `${e.gpu.clockMHz} MHz` : e.gpu.level}`);
  if (e?.cpuBoost) parts.push(`boost ${e.cpuBoost.boost ? "on" : "off"}`);
  if (e?.fan) parts.push("own fan curve");
  return parts.join(" · ");
}

const BOOST = [
  { data: "default", label: "As set on the Power page" },
  { data: "off", label: "Off (cooler, quieter)" },
  { data: "on", label: "On (faster)" },
];

/** Performance profile, PPT limits, GPU clock, CPU boost and fan curve while this game runs. */
function Performance({ appId, entry, set }: { appId: string; entry: GameProfile; set: (part: string, values: unknown) => void }) {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const power = s?.modules.power;
  const boost = s?.modules.cpu_boost;
  const fan = s?.modules.fan;
  const profiles: string[] = prof?.details.performanceProfiles ?? [];
  const perf = entry.performance?.profile ?? "default";
  const boostSel = entry.cpuBoost ? (entry.cpuBoost.boost ? "on" : "off") : "default";
  const curve: Curve | null = entry.fan?.curve ?? fan?.details.curve ?? null;
  const floor = fan?.details.floorFromC ?? 85;
  const perfBy = partBlockedBy(prof, "performance");
  const powerBy = power?.blockedBy;
  const pptBounds = power?.details.pptBounds;
  const basePpt = entry.ppt ?? power?.details.pptEffective ?? power?.details.ppt ?? { spl: 25, sppt: 30, fppt: 35 };
  const [spl, setSpl] = useState<number>(basePpt.spl);
  const [sppt, setSppt] = useState<number>(basePpt.sppt);
  const [fppt, setFppt] = useState<number>(basePpt.fppt);
  const [gpuClk, setGpuClk] = useState<number>(entry.gpu?.clockMHz ?? power?.details.gpuClockMHz ?? 1600);
  useEffect(() => { setSpl(basePpt.spl); setSppt(basePpt.sppt); setFppt(basePpt.fppt); }, [basePpt.spl, basePpt.sppt, basePpt.fppt]);
  useEffect(() => setGpuClk(entry.gpu?.clockMHz ?? power?.details.gpuClockMHz ?? 1600), [entry.gpu?.clockMHz, power?.details.gpuClockMHz]);
  const sendPpt = useDebounced((v: { spl: number; sppt: number; fppt: number }) => set("ppt", v));
  const sendGpuClk = useDebounced((clk: number) => set("gpu", { level: "manual", clockMHz: clk }));
  const gpuLevels = (power?.details.gpuAvailableLevels ?? []).map((lvl) => ({ data: lvl, label: GPU_LEVEL_LABELS[lvl] ?? lvl }));
  const updatePpt = (k: "spl" | "sppt" | "fppt", val: number) => {
    const next = clampOrderedPpt({ spl, sppt, fppt, [k]: val }, k, pptBounds);
    setSpl(next.spl); setSppt(next.sppt); setFppt(next.fppt);
    sendPpt(next);
  };
  return (
    <>
      {profiles.length > 0 && perfBy && <TakenField label="Performance profile" by={perfBy} />}
      {profiles.length > 0 && !perfBy && (
        <DropdownItem label="Performance profile" rgOptions={[{ data: "default", label: "As set in Steam" },
          ...profiles.map((p) => ({ data: p, label: p }))]} selectedOption={perf}
          description={perf !== "default" && perf !== "performance" ? "Steam's TDP limit only works in the performance profile." : undefined}
          onChange={(o) => set("performance", o.data === "default" ? null : { profile: o.data })} />
      )}
      {power && power.details.pptSupported && powerBy && <TakenField label="Own TDP / PPT limits" by={powerBy} />}
      {power && power.details.pptSupported && !powerBy && (
        <>
          <ToggleField label="Own TDP / PPT limits" checked={!!entry.ppt}
            description="Sets SPL, SPPT and FPPT while this game runs."
            onChange={(on) => { if (!on) sendPpt.cancel(); set("ppt", on ? { spl, sppt, fppt } : null); }} />
          {entry.ppt && (
            <>
              <SliderField label="SPL (sustained)" value={spl} min={pptBounds?.spl?.min ?? 7} max={pptBounds?.spl?.max ?? 35}
                step={1} showValue valueSuffix=" W" onChange={(v) => updatePpt("spl", v)} />
              <SliderField label="SPPT (2-min boost)" value={sppt} min={pptBounds?.sppt?.min ?? 14} max={pptBounds?.sppt?.max ?? 45}
                step={1} showValue valueSuffix=" W" onChange={(v) => updatePpt("sppt", v)} />
              <SliderField label="FPPT (10-sec boost)" value={fppt} min={pptBounds?.fppt?.min ?? 19} max={pptBounds?.fppt?.max ?? 55}
                step={1} showValue valueSuffix=" W" onChange={(v) => updatePpt("fppt", v)} />
            </>
          )}
        </>
      )}
      {power && power.details.gpuSupported && gpuLevels.length > 0 && !powerBy && (
        <>
          <DropdownItem label="GPU performance level"
            rgOptions={[{ data: "default", label: "As set on the Power page" }, ...gpuLevels]}
            selectedOption={entry.gpu?.level ?? "default"}
            onChange={(o) => {
              if (o.data !== "manual") sendGpuClk.cancel();
              if (o.data === "default") set("gpu", null);
              else if (o.data === "manual") set("gpu", { level: "manual", clockMHz: gpuClk });
              else set("gpu", { level: o.data });
            }} />
          {entry.gpu?.level === "manual" && (
            <SliderField label="Manual GPU clock" value={gpuClk}
              min={power.details.gpuClockMinMHz ?? 600} max={power.details.gpuClockMaxMHz ?? 2900}
              step={50} showValue valueSuffix=" MHz"
              onChange={(v) => { setGpuClk(v); sendGpuClk(v); }} />
          )}
        </>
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

/** Inline Dolby speaker preset editor inside the unified game profile hub. */
function GameAudio({ appId, name }: { appId: string; name: string }) {
  const audio = usePluginState().state?.modules.audio;
  if (!audio || !isActive(audio) || !audio.details.setup?.done) return null;
  const d = audio.details;
  const rawPer = d.perApp?.[appId];
  const per = rawPer && rawPer.enabled !== false ? rawPer : undefined;
  const g = d.global;
  const profiles = (d.profiles ?? []).map((p: Option) => ({ data: p.id, label: p.label }));
  const voicings = (d.voicings ?? []).map((v: Option) => ({ data: v.id, label: v.label }));
  const setPer = (entry: unknown) => void mod.action("audio", "set_per_app", { appId, entry });
  return (
    <>
      <ToggleField label="Own speaker preset" checked={!!per}
        description={per ? presetLabel(d, per) : `Default (${presetLabel(d, g)})`}
        onChange={(on) => setPer(on ? { profile: g?.profile ?? "game", voicing: g?.voicing ?? "balanced", enabled: true, name } : null)} />
      {per && (
        <>
          <DropdownItem label="Speaker profile" rgOptions={profiles} selectedOption={per.profile}
            onChange={(o) => setPer({ ...per, profile: o.data, name })} />
          <DropdownItem label="Speaker voicing" rgOptions={voicings} selectedOption={per.voicing}
            onChange={(o) => setPer({ ...per, voicing: o.data, name })} />
        </>
      )}
    </>
  );
}

function GameEditor({ appId, label, isRunning, onClose, onRemove }: {
  appId: string; label: string; isRunning: boolean; onClose?: () => void; onRemove?: () => void;
}) {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const light = s?.modules.lighting;
  const vib = s?.modules.vibration;
  const emu = s?.modules.emulation;
  const audio = s?.modules.audio;
  const fsr4 = s?.modules.fsr4;
  const fsr4Game = fsr4?.details.games?.find((g) => g.appId === appId);
  const entry: GameProfile = prof?.details.apps?.[appId] ?? {};
  const set = (part: string, values: unknown) => void mod.action("profiles", "set_app", { appId, part, values, name: label });
  const l = entry.lighting;
  const lMode = l?.mode ?? "static";
  const lColor = l?.color ?? "#ffffff";
  const lColor2 = l?.color2 ?? "#000000";
  const lPerZone = !!l?.perZone;
  const lZones = Array.isArray(l?.zones) && l.zones.length === 4 ? l.zones : [lColor, lColor, lColor, lColor];
  // the game's own value, else the current one: switching a part on starts from what is set now
  const brightNow = l?.brightness ?? light?.details.brightness ?? 60;
  const strengthNow = entry.vibration?.left ?? vib?.details.left ?? 50;
  const [bright, setBright] = useState<number>(brightNow);
  const [strength, setStrength] = useState<number>(strengthNow);
  const [capturing, setCapturing] = useState(false);
  useEffect(() => setBright(brightNow), [brightNow]);
  useEffect(() => setStrength(strengthNow), [strengthNow]);
  const sendBright = useDebounced((v: number) => {
    if (l) set("lighting", { ...l, brightness: v });
  });
  const sendStrength = useDebounced((v: number) => {
    if (entry.vibration) set("vibration", { left: v, right: v });
  });
  const setLight = (patch: Record<string, unknown>) => {
    sendBright.cancel();
    set("lighting", { ...l, ...patch });
  };
  const setZone = (idx: number, hex: string) => {
    const next = [...lZones];
    next[idx] = hex;
    setLight({ zones: next });
  };
  const baseLight = () => {
    const gMode = light?.details.mode ?? "static";
    return {
      mode: gMode === "battery" ? "static" : gMode,
      color: light?.details.color ?? "#ffffff",
      color2: light?.details.color2 ?? "#000000",
      perZone: light?.details.perZone ?? false,
      zones: light?.details.zones,
      brightness: light?.details.brightness ?? 60,
      speed: light?.details.speed ?? "medium",
    };
  };

  const captureCurrent = async () => {
    setCapturing(true);
    try {
      const r = await mod.action("profiles", "capture_current", { appId, name: label });
      const activeAudio = audio?.details.resolved ?? audio?.details.global;
      if (r.ok && audio && audio.enabled && isActive(audio) && audio.details.setup?.done && activeAudio) {
        await mod.action("audio", "set_per_app", {
          appId,
          entry: { profile: activeAudio.profile, voicing: activeAudio.voicing, enabled: true, name: label },
        });
      }
      if (r.ok) toaster.toast({ title: "Game profiles", body: `Captured active settings for ${label}` });
    } finally {
      setCapturing(false);
    }
  };

  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>{isRunning ? `Running game: ${label}` : `Editing: ${label}`}</DialogControlsSectionHeader>
      <ButtonItem layout="below" disabled={capturing}
        description="Snapshots active controller mode, lighting, vibration, power/PPT, GPU, CPU boost and speaker preset into this game's profile."
        onClick={() => void captureCurrent()}>
        Capture active settings
      </ButtonItem>
      {emu && emu.supported && emu.blockedBy && <TakenField label="Controller type" by={emu.blockedBy} />}
      {emu && emu.supported && !emu.blockedBy && (
        <DropdownItem label="Controller type" selectedOption={entry.controller?.mode ?? "default"}
          description={entry.controller ? "Restart the game if it still shows the old button prompts." : undefined}
          rgOptions={[{ data: "default", label: `As set on the Controller page (${emulationLabel(emu.details.mode)})` },
            ...EMULATION_MODES.map((x) => ({ data: x.data, label: x.label }))]}
          onChange={(o) => set("controller", o.data === "default" ? null : { mode: o.data })} />
      )}
      <GameAudio appId={appId} name={label} />
      {light && isActive(light) && (
        <>
          <ToggleField label="Own lighting" checked={!!l} description={!light.enabled ? "Lighting control is off on the Lighting page." : undefined}
            onChange={(on) => { if (!on) sendBright.cancel(); set("lighting", on ? baseLight() : null); }} />
          {l && (
            <>
              <DropdownItem label="Mode" rgOptions={LIGHT_MODES} selectedOption={lMode}
                onChange={(o) => setLight({ mode: o.data })} />
              {lMode === "static" && (
                <ToggleField label="Per-zone colours" checked={lPerZone}
                  onChange={(v) => setLight({ perZone: v, zones: lZones })} />
              )}
              {lMode === "static" && lPerZone && ZONE_LABELS.map((zlabel, idx) => (
                <ButtonItem key={zlabel} layout="inline" label={zlabel}
                  onClick={() => pickColor(zlabel, lZones[idx], (c) => setZone(idx, c))}>
                  <Swatch color={lZones[idx]} />
                </ButtonItem>
              ))}
              {((lMode === "static" && !lPerZone) || ["breathing", "cycle"].includes(lMode)) && (
                <ButtonItem layout="inline" label="Colour" onClick={() => pickColor("Colour", lColor, (c) => setLight({ color: c }))}>
                  <Swatch color={lColor} />
                </ButtonItem>
              )}
              {lMode === "breathing" && (
                <ButtonItem layout="inline" label="Second colour" description="Black: fade to dark"
                  onClick={() => pickColor("Second colour", lColor2, (c) => setLight({ color2: c }))}>
                  <Swatch color={lColor2} />
                </ButtonItem>
              )}
              {["breathing", "cycle", "rainbow"].includes(lMode) && (
                <DropdownItem label="Speed" rgOptions={SPEEDS} selectedOption={l.speed ?? "medium"}
                  onChange={(o) => setLight({ speed: o.data })} />
              )}
              {lMode !== "off" && (
                <SliderField label="Brightness" value={bright} min={0} max={100} step={5} showValue valueSuffix=" %"
                  onChange={(v) => { setBright(v); sendBright(v); }} />
              )}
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
        <ButtonItem layout="inline" label="AMD FSR 4"
          description={fsr4Game.enabled
            ? (fsr4Game.verdict === "ok" ? `Enabled · ${fsr4Game.reason}` : "Enabled")
            : "Compatible (DX12 FSR 3.1+)"}
          onClick={() => openPage("graphics")}>
          Graphics
        </ButtonItem>
      )}
      {onRemove && (
        <ButtonItem layout="below" onClick={onRemove}>Remove saved settings for {label}</ButtonItem>
      )}
      {onClose && (
        <ButtonItem layout="below" onClick={onClose}>Close editor</ButtonItem>
      )}
    </DialogControlsSection>
  );
}

export function Profiles() {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const audio = s?.modules.audio;
  const [selectedId, setSelectedId] = useState<string | null>(null);
  if (!prof) return null;
  const appId: string | null = prof.details.runningApp ?? null;
  const apps: Record<string, GameProfile> = prof.details.apps ?? {};
  const audioApps: Record<string, PerAppPreset> = audio?.details.perApp ?? {};
  const remove = async (id: string, label: string) => {
    if (!(await confirm("Remove game settings", `Remove the saved settings for ${label}?`, "Remove"))) return;
    await mod.action("profiles", "remove_app", { appId: id });
    if (audioApps[id]) await mod.action("audio", "set_per_app", { appId: id, entry: null });
    if (selectedId === id) setSelectedId(null);
  };
  const ids = Array.from(new Set([...Object.keys(apps), ...Object.keys(audioApps)])).filter((id) => id !== appId);
  const editingId = selectedId && selectedId !== appId && (apps[selectedId] || audioApps[selectedId]) ? selectedId : null;
  const editingLabel = editingId ? (apps[editingId]?.name || audioApps[editingId]?.name || appName(editingId)) : "";
  const runningLabel = appId ? appName(appId) : "";
  const runningHasSaved = !!(appId && (apps[appId] || audioApps[appId]));
  return (
    <DialogBody>
      {appId ? (
        <GameEditor key={appId} appId={appId} label={runningLabel} isRunning={true}
          onRemove={runningHasSaved ? () => void remove(appId, runningLabel) : undefined} />
      ) : !editingId ? (
        <DialogControlsSection>
          <Field focusable label="No game is running"
            description="Start a game to create a profile (or capture your active settings), or pick any saved game below to edit its settings." />
        </DialogControlsSection>
      ) : null}
      {editingId && (
        <GameEditor key={editingId} appId={editingId} label={editingLabel} isRunning={false}
          onClose={() => setSelectedId(null)}
          onRemove={() => void remove(editingId, editingLabel)} />
      )}
      <DialogControlsSection>
        <DialogControlsSectionHeader>Saved games</DialogControlsSectionHeader>
        {ids.length === 0 && <Field focusable label="None yet" />}
        {ids.map((id) => {
          const audioEntry = audioApps[id];
          const label = apps[id]?.name || audioEntry?.name || appName(id);
          return (
            <ButtonItem key={id} layout="inline" label={label} description={summary(apps[id], audioEntry, audio?.details ?? {})}
              onClick={() => setSelectedId(editingId === id ? null : id)}>
              {editingId === id ? "Editing" : "Edit"}
            </ButtonItem>
          );
        })}
      </DialogControlsSection>
    </DialogBody>
  );
}
