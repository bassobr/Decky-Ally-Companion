import { ButtonItem, DropdownItem, Field, PanelSection, PanelSectionRow, SliderField } from "@decky/ui";
import { toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { installUpdate } from "../backend";
import { useDebounced } from "../hooks/useDebounced";
import { openPage } from "../navigation";
import { EMULATION_MODES, emulationLabel } from "../emulationModes";
import { OPERATING_MODE_OPTIONS } from "../pages/Power";
import { warnings } from "../status";
import { restartSteam } from "../steamRestart";
import { mod, usePluginState } from "../store";
import { t } from "../strings";
import { FRONTEND_VERSION } from "../version";
import { isActive } from "./ModuleRow";

let reopenTried = false;

/** After an update Decky has loaded the new bundle but keeps showing this old panel; select the plugin again
 * once Decky is done (it loads a fresh install twice, about 2 s apart). */
function reopenWithNewUi(): void {
  if (reopenTried) return;
  reopenTried = true;
  window.setTimeout(() => {
    try {
      window.DeckyPluginLoader?.deckyState?.setActivePlugin?.(t.title);
    } catch {
      /* the hint stays */
    }
  }, 3000);
}

/** Decky keeps the replaced plugin selected in Quick Access after an update, also when that version
 * predates the hint above: select the current one when the selected entry is not it. */
export function selectCurrentPanel(): void {
  try {
    const ds = window.DeckyPluginLoader?.deckyState;
    const st = ds?.publicState?.();
    if (st?.activePlugin?.name === t.title && st.activePlugin !== st.plugins.find((p) => p.name === t.title)) {
      ds?.setActivePlugin?.(t.title);
    }
  } catch {
    /* the old panel stays until it is reopened */
  }
}

/** Armoury Crate-style quick operating mode switch (Silent / Balanced / Performance / Turbo / Custom). */
function OperatingMode() {
  const m = usePluginState().state?.modules.power;
  if (!m || !isActive(m) || !(m.details.availableProfiles?.length)) return null;
  const options = m.details.pptSupported ? OPERATING_MODE_OPTIONS : OPERATING_MODE_OPTIONS.slice(0, 3);
  const active = m.details.activeMode ?? "balanced";
  return (
    <PanelSectionRow>
      <DropdownItem layout="below" label="Operating mode"
        description={m.details.pptOverride ? "Running game sets its own PPT limits." : undefined}
        rgOptions={options} selectedOption={active}
        onChange={(o) => void mod.action("power", "set_mode", { mode: o.data })} />
    </PanelSectionRow>
  );
}

/** Speaker preset for what is running now: off, the default, or a profile (per game while one runs). */
function Sound() {
  const m = usePluginState().state?.modules.audio;
  if (!m || !isActive(m) || !m.details.setup?.done) return null;
  const d = m.details;
  const appId: string | null = d.runningApp ?? null;
  const rawPer = appId ? d.perApp?.[appId] : undefined;
  const per = rawPer && rawPer.enabled !== false ? rawPer : undefined;
  const profiles: { id: string; label: string }[] = d.profiles ?? [];
  const OFF = "__off", DEFAULT = "__default";
  const options = [
    { data: OFF, label: "Off" },
    ...(appId ? [{ data: DEFAULT, label: `Default (${profiles.find((p) => p.id === d.global?.profile)?.label ?? "–"})` }] : []),
    ...profiles.map((p) => ({ data: p.id, label: p.label })),
  ];
  const selected = !m.enabled ? OFF : appId ? (per ? per.profile : DEFAULT) : d.global?.profile;
  const pick = async (v: string) => {
    if (v === OFF) return void mod.enable("audio", false);
    if (!m.enabled) await mod.enable("audio", true);
    if (v === DEFAULT) return void mod.action("audio", "set_per_app", { appId, entry: null });
    if (appId) {
      const voicing = per?.voicing ?? d.global?.voicing;
      return void mod.action("audio", "set_per_app", { appId, entry: { profile: v, voicing, enabled: true, name: appName(appId) } });
    }
    return void mod.action("audio", "set_global", { profile: v, voicing: d.global?.voicing });
  };
  return (
    <PanelSectionRow>
      <DropdownItem label={appId ? `Sound: ${appName(appId)}` : "Sound"} rgOptions={options} selectedOption={selected}
        onChange={(o) => void pick(o.data)} />
    </PanelSectionRow>
  );
}

/** Controller type for what is running now: the game's own (a game profile) or the global one. */
function Controller() {
  const s = usePluginState().state;
  const m = s?.modules.emulation;
  if (!m || !m.supported || m.blockedBy) return null;
  const appId: string | null = s?.modules.profiles?.details.runningApp ?? null;
  const own = appId ? s?.modules.profiles?.details.apps?.[appId]?.controller?.mode : undefined;
  const DEFAULT = "__default";
  const options = [
    ...(appId ? [{ data: DEFAULT, label: `Default (${emulationLabel(m.details.mode)})` }] : []),
    ...EMULATION_MODES.map((x) => ({ data: x.data, label: x.label })),
  ];
  const selected = appId ? (own ?? DEFAULT) : m.details.mode;
  const pick = (v: string) => {
    if (appId) {
      return void mod.action("profiles", "set_app", { appId, part: "controller", values: v === DEFAULT ? null : { mode: v },
        name: appName(appId) });
    }
    return void mod.options("emulation", { mode: v });
  };
  return (
    <PanelSectionRow>
      <DropdownItem layout="below" label={appId ? `Controller: ${appName(appId)}` : "Controller"} rgOptions={options}
        selectedOption={selected} onChange={(o) => pick(o.data)} />
    </PanelSectionRow>
  );
}

function LightBrightness() {
  const s = usePluginState().state;
  const m = s?.modules.lighting;
  const appId = s?.modules.profiles?.details.runningApp ?? null;
  // a running game with its own lighting: its profile wins, so the slider changes that profile
  const own = appId && m?.details.override ? s?.modules.profiles?.details.apps?.[appId]?.lighting : undefined;
  const onBatteryDim = !own && !!m?.details.dimOnBattery && m?.details.onAc === false;
  const current = onBatteryDim ? (m?.details.batteryBrightness ?? 20) : (m?.details.brightness ?? 60);
  const [value, setValue] = useState<number>(current);
  useEffect(() => setValue(current), [current]);
  // Capture target metadata with the value so a game exit or AC/battery switch during debounce cannot hit the wrong target
  const send = useDebounced((req: { v: number; appId: string | null; own?: typeof own; onBatteryDim: boolean }) => void (
    req.own && req.appId
      ? mod.action("profiles", "set_app", { appId: req.appId, part: "lighting", values: { ...req.own, brightness: req.v }, name: appName(req.appId) })
      : req.onBatteryDim
        ? mod.options("lighting", { batteryBrightness: req.v })
        : mod.options("lighting", { brightness: req.v })
  ));
  if (!m || !m.enabled || !isActive(m) || m.details.mode === "off") return null;
  return (
    <PanelSectionRow>
      <SliderField label={onBatteryDim ? `${t.lighting} (battery)` : t.lighting} value={value} min={0} max={100} step={5} showValue valueSuffix=" %"
        onChange={(v) => { setValue(v); send({ v, appId, own, onBatteryDim }); }} />
    </PanelSectionRow>
  );
}

// The sidebar holds only what changes during a game; everything else is in the fullscreen view.
export function QuickAccess() {
  const { state, error, refresh, unloaded } = usePluginState();
  const [busy, setBusy] = useState(false);
  const stale = unloaded || (!!state && state.version !== FRONTEND_VERSION);

  useEffect(() => {
    if (stale) reopenWithNewUi();
  }, [stale]);

  if (stale) { // its buttons would act on frozen state, such as an update that is already installed
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label={t.staleUi} />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  if (error || !state) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label={error ? t.backendError : t.title} description={error ?? undefined} />
        </PanelSectionRow>
        {error && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => void refresh()}>{t.retry}</ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>
    );
  }

  const w = warnings(state);
  const restartPending = Object.values(state.modules).some((m) => m.state === "restart_pending");
  const onUpdate = async () => {
    setBusy(true);
    try {
      await installUpdate();
    } catch (e) {
      toaster.toast({ title: t.title, body: `${t.updateFailed}: ${String(e)}` });
    } finally {
      setBusy(false);
    }
  };

  return (
    <PanelSection>
      <PanelSectionRow>
        <Field label={state.device.model ?? t.unsupported} description={w.length ? w.join(" · ") : t.allGood}
          focusable onActivate={() => openPage("overview")} />
      </PanelSectionRow>
      {restartPending && (
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => void restartSteam()}>Restart Steam to apply</ButtonItem>
        </PanelSectionRow>
      )}
      <OperatingMode />
      <Sound />
      <Controller />
      <LightBrightness />
      {state.update.updateAvailable && state.update.latestVersion && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={() => void onUpdate()}>
            {t.updateTo(state.update.latestVersion)}
          </ButtonItem>
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={() => openPage("overview")}>{t.allSettings}</ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
}
