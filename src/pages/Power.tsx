import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { type Curve, CurveEditor } from "../components/CurveEditor";
import { FocusStop } from "../components/FocusStop";
import { InfoField, isActive, ModuleToggle, partBlockedBy, TakenField } from "../components/ModuleRow";
import { useDebounced } from "../hooks/useDebounced";
import { batteryPower, useLive } from "../hooks/useLive";
import { mod, useModule } from "../store";
import type { BatteryDetails, CpuBoostDetails, FanDetails, HealthSample, LiveValues, ModuleStatus, PowerDetails, PptBound, PptValues } from "../types";

const PROFILE_LABELS: Record<string, string> = {
  "low-power": "Silent (low-power)",
  balanced: "Balanced",
  performance: "Performance",
};

export const OPERATING_MODE_OPTIONS = [
  { data: "silent", label: "Silent" },
  { data: "balanced", label: "Balanced" },
  { data: "performance", label: "Performance" },
  { data: "turbo", label: "Turbo (max PPT)" },
  { data: "custom", label: "Custom PPT" },
];

export const GPU_LEVEL_LABELS: Record<string, string> = {
  auto: "Auto",
  low: "Low (power saving)",
  high: "High (max clocks)",
  manual: "Manual clock",
  profile_peak: "Profile peak",
};

export function clampOrderedPpt(next: PptValues, changed: keyof PptValues, bounds?: Record<string, PptBound>): PptValues {
  const b = (k: keyof PptValues, lo: number, hi: number): [number, number] => [bounds?.[k]?.min ?? lo, bounds?.[k]?.max ?? hi];
  const [splMin, splMax] = b("spl", 7, 35);
  const [spptMin, spptMax] = b("sppt", 14, 45);
  const [fpptMin, fpptMax] = b("fppt", 19, 55);
  let spl = Math.max(splMin, Math.min(splMax, next.spl));
  let sppt = Math.max(spptMin, Math.min(spptMax, next.sppt));
  let fppt = Math.max(fpptMin, Math.min(fpptMax, next.fppt));
  if (changed === "spl") {
    sppt = Math.max(sppt, Math.min(spptMax, spl));
    fppt = Math.max(fppt, Math.min(fpptMax, sppt));
  } else if (changed === "sppt") {
    spl = Math.min(spl, Math.max(splMin, sppt));
    fppt = Math.max(fppt, Math.min(fpptMax, sppt));
  } else {
    sppt = Math.min(sppt, Math.max(spptMin, fppt));
    spl = Math.min(spl, Math.max(splMin, sppt));
  }
  return { spl, sppt, fppt };
}

function PptSliders({ title, value, bounds, onChange, cancelSeq }: {
  title?: string; value: PptValues; bounds?: Record<string, PptBound>; onChange: (v: PptValues) => void; cancelSeq: number;
}) {
  const [local, setLocal] = useState<PptValues>(value);
  useEffect(() => setLocal(value), [value.spl, value.sppt, value.fppt]);
  const send = useDebounced((v: PptValues) => onChange(v));
  useEffect(() => { if (cancelSeq > 0) send.cancel(); }, [cancelSeq]);
  const update = (k: keyof PptValues, v: number) => {
    const next = clampOrderedPpt({ ...local, [k]: v }, k, bounds);
    setLocal(next);
    send(next);
  };
  const splMin = bounds?.spl?.min ?? 7, splMax = bounds?.spl?.max ?? 35;
  const spptMin = bounds?.sppt?.min ?? 14, spptMax = bounds?.sppt?.max ?? 45;
  const fpptMin = bounds?.fppt?.min ?? 19, fpptMax = bounds?.fppt?.max ?? 55;
  return (
    <>
      {title && <Field label={title} focusable description={`${local.spl} / ${local.sppt} / ${local.fppt} W`} />}
      <SliderField label="SPL (sustained TDP)" value={local.spl} min={splMin} max={splMax} step={1} showValue valueSuffix=" W"
        onChange={(v) => update("spl", v)} />
      <SliderField label="SPPT (2-min boost)" value={local.sppt} min={spptMin} max={spptMax} step={1} showValue valueSuffix=" W"
        onChange={(v) => update("sppt", v)} />
      <SliderField label="FPPT (10-sec boost)" value={local.fppt} min={fpptMin} max={fpptMax} step={1} showValue valueSuffix=" W"
        onChange={(v) => update("fppt", v)} />
    </>
  );
}

function OperatingMode({ m }: { m: ModuleStatus<PowerDetails> }) {
  const d = m.details;
  const game = useModule("profiles")?.details.runningApp ?? null;
  const profiles = (d.availableProfiles ?? []).map((p) => ({ data: p, label: PROFILE_LABELS[p] ?? p }));
  const gpuLevels = (d.gpuAvailableLevels ?? []).map((lvl) => ({ data: lvl, label: GPU_LEVEL_LABELS[lvl] ?? lvl }));
  const [gpuClock, setGpuClock] = useState<number>(d.gpuClockMHz ?? 1600);
  const [pptCancelSeq, setPptCancelSeq] = useState(0);
  useEffect(() => setGpuClock(d.gpuClockMHz ?? 1600), [d.gpuClockMHz]);
  const sendGpuClock = useDebounced((v: number) => void mod.options("power", { gpuClockMHz: v }));

  if (m.state === "blocked" && m.blockedBy) {
    return (
      <DialogControlsSection>
        <DialogControlsSectionHeader>Operating mode &amp; TDP</DialogControlsSectionHeader>
        <TakenField label="Operating mode, TDP & GPU control" by={m.blockedBy} />
      </DialogControlsSection>
    );
  }
  if (!m.supported) return null;
  const modeOptions = d.pptSupported ? OPERATING_MODE_OPTIONS : OPERATING_MODE_OPTIONS.slice(0, 3);
  const pptVal: PptValues = d.ppt ?? { spl: 25, sppt: 30, fppt: 35 };
  const pptAcVal: PptValues = d.pptAc ?? { spl: 30, sppt: 40, fppt: 50 };
  const pptBatVal: PptValues = d.pptBattery ?? { spl: 17, sppt: 22, fppt: 28 };
  return (
    <>
      {profiles.length > 0 && (
        <DialogControlsSection>
          <DialogControlsSectionHeader>Operating mode</DialogControlsSectionHeader>
          <DropdownItem label="Active mode" rgOptions={modeOptions} selectedOption={d.activeMode ?? "balanced"}
            description={d.pptOverride
              ? "Running game sets its own PPT limits."
              : d.onAc === true ? `On AC power · profile: ${d.currentProfile ?? "–"}`
                : d.onAc === false ? `On battery · profile: ${d.currentProfile ?? "–"}`
                  : undefined}
            onChange={(o) => { setPptCancelSeq((n) => n + 1); void mod.action("power", "set_mode", { mode: o.data }); }} />
          <ToggleField label="Switch profile automatically on charger plug/unplug"
            description={d.gameOverride
              ? "Paused while the running game uses its own performance profile."
              : "Matches Armoury Crate SE by switching SteamOS performance profiles between AC and battery."}
            checked={!!d.autoProfile}
            onChange={(v) => void mod.options("power", { autoProfile: v })} />
          {d.autoProfile && (
            <>
              <DropdownItem label="Profile on AC power" rgOptions={profiles} selectedOption={d.acProfile ?? "performance"}
                onChange={(o) => void mod.options("power", { acProfile: o.data })} />
              <DropdownItem label="Profile on battery" rgOptions={profiles} selectedOption={d.batteryProfile ?? "balanced"}
                onChange={(o) => void mod.options("power", { batteryProfile: o.data })} />
            </>
          )}
        </DialogControlsSection>
      )}
      {d.pptSupported && (
        <DialogControlsSection>
          <DialogControlsSectionHeader>Manual TDP / PPT limits</DialogControlsSectionHeader>
          {d.pptOverride && (
            <Field focusable label={`${game ? appName(game) : "The running game"} has its own PPT limits`}
              description="Change it under Game profiles. The sliders below apply when the game exits." />
          )}
          <ToggleField label="Manual PPT wattage limits"
            description="Sets SPL, SPPT and FPPT directly through asus-armoury and re-applies them after sleep or charger changes."
            checked={!!d.manualPpt}
            onChange={(v) => { if (!v) setPptCancelSeq((n) => n + 1); void mod.options("power", { manualPpt: v }); }} />
          {d.manualPpt && (
            <>
              <ToggleField label="Different PPT limits for AC and battery" checked={!!d.splitPptAcBattery}
                onChange={(v) => { setPptCancelSeq((n) => n + 1); void mod.options("power", { splitPptAcBattery: v }); }} />
              {!d.splitPptAcBattery ? (
                <PptSliders value={pptVal} bounds={d.pptBounds} cancelSeq={pptCancelSeq}
                  onChange={(v) => void mod.options("power", { ppt: v })} />
              ) : (
                <>
                  <PptSliders title="On AC power" value={pptAcVal} bounds={d.pptBounds} cancelSeq={pptCancelSeq}
                    onChange={(v) => void mod.options("power", { pptAc: v })} />
                  <PptSliders title="On battery" value={pptBatVal} bounds={d.pptBounds} cancelSeq={pptCancelSeq}
                    onChange={(v) => void mod.options("power", { pptBattery: v })} />
                </>
              )}
              <ButtonItem layout="below" onClick={() => { setPptCancelSeq((n) => n + 1); void mod.action("power", "restore_ppt_defaults"); }}>
                Restore firmware PPT defaults
              </ButtonItem>
            </>
          )}
        </DialogControlsSection>
      )}
      {d.gpuSupported && gpuLevels.length > 0 && (
        <DialogControlsSection>
          <DialogControlsSectionHeader>GPU performance</DialogControlsSectionHeader>
          {d.gpuOverride && (
            <Field focusable label={`${game ? appName(game) : "The running game"} has its own GPU setting`}
              description="Change it under Game profiles. The controls below apply when the game exits." />
          )}
          <ToggleField label="Control GPU performance level"
            description={`Active: ${d.gpuCurrentLevel ?? "auto"}${d.gpuCurrentLevel === "manual" && d.gpuCurrentClockMHz ? ` (${d.gpuCurrentClockMHz} MHz)` : ""}`}
            checked={!!d.gpuControl}
            onChange={(v) => { if (!v) sendGpuClock.cancel(); void mod.options("power", { gpuControl: v }); }} />
          {d.gpuControl && (
            <>
              <DropdownItem label="GPU performance level" rgOptions={gpuLevels} selectedOption={d.gpuLevel ?? "auto"}
                onChange={(o) => { if (o.data !== "manual") sendGpuClock.cancel(); void mod.options("power", { gpuLevel: o.data }); }} />
              {d.gpuLevel === "manual" && (
                <SliderField label="Manual GPU clock" value={gpuClock}
                  min={d.gpuClockMinMHz ?? 600} max={d.gpuClockMaxMHz ?? 2900} step={50} showValue valueSuffix=" MHz"
                  onChange={(v) => { setGpuClock(v); sendGpuClock(v); }} />
              )}
            </>
          )}
        </DialogControlsSection>
      )}
    </>
  );
}


function CpuBoost({ m }: { m: ModuleStatus<CpuBoostDetails> }) {
  const d = m.details;
  const game = useModule("profiles")?.details.runningApp ?? null;
  const slips = d.capSlips !== false; // false: the cap survives charger events on this device
  const active = d.override != null ? d.override : m.enabled;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>CPU</DialogControlsSectionHeader>
      <ModuleToggle m={m} label="Keep CPU boost off"
        description={slips
          ? "Cooler and quieter. The firmware drops the frequency cap on every charger plug; this re-sends it."
          : "Cooler and quieter: the CPU stays at its base clock."}
        onChange={(on) => void mod.enable("cpu_boost", on)} />
      {isActive(m) && d.override != null && (
        <Field focusable label={`${game ? appName(game) : "The running game"} sets CPU boost ${d.override ? "off" : "on"}`}
          description="Change it under Game profiles. The switch above applies when the game exits." />
      )}
      {isActive(m) && active && (
        <>
          <ToggleField label="Re-send the cap on charger events" checked={slips && !!d.refreshOnCharger} disabled={!slips}
            description={slips ? undefined : "Not needed on this device: the cap survives charger events."}
            onChange={(on) => void mod.options("cpu_boost", { refreshOnCharger: on })} />
          <InfoField label="Cores above the cap" value={`${d.overCapCores ?? "–"} of ${d.policies ?? "–"}`} />
          <ButtonItem layout="below" disabled={!slips}
            description={d.lastKick ? `Last: ${d.lastKick} (${d.kicks} total)` : undefined}
            onClick={() => void mod.action("cpu_boost", "refresh_now")}>
            Re-send the cap now
          </ButtonItem>
        </>
      )}
    </DialogControlsSection>
  );
}

function FanCurve({ m }: { m: ModuleStatus<FanDetails> }) {
  const curve: Curve | null = m.details.curve ?? null;
  if (!curve) return null;
  return (
    <CurveEditor curve={curve} applyLabel="Apply this curve"
      description={`Both fans, for the current thermal profile. From ${m.details.floorFromC ?? 85} °C on the curve does not go below the factory curve of this profile.`}
      onApply={(c) => void mod.action("fan", "set_curve", { curve: c })} />
  );
}

function Fan({ m, live }: { m: ModuleStatus<FanDetails>; live: LiveValues | null }) {
  const d = m.details;
  const game = useModule("profiles")?.details.runningApp ?? null;
  const [edit, setEdit] = useState(false);
  const canEditGlobal = isActive(m) && !d.override && (d.fixedByOs || m.enabled);
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Fans</DialogControlsSectionHeader>
      {d.fixedByOs ? (
        <ToggleField label="Pin the fan curve after sleep" checked={false} disabled
          description={d.hasCustom ? `Custom curve active for ${d.profile ?? "profile"}. Sleep failsafe pinning is not needed on SteamOS 3.9.2+.` : (m.message || "Not needed on SteamOS 3.9.2+")}
          onChange={() => undefined} />
      ) : (
        <ModuleToggle m={m} label="Pin the fan curve"
          description="Stops both fans from getting stuck at full speed after sleep. Keeps each profile's curve."
          onChange={(on) => void mod.enable("fan", on)} />
      )}
      {isActive(m) && d.override && (
        <Field focusable label={`${game ? appName(game) : "The running game"} uses its own fan curve`}
          description="Change it under Game profiles. Global curves apply when the game exits." />
      )}
      {isActive(m) && (
        <>
          <InfoField label="Thermal profile" value={live?.platformProfile ?? d.profile} />
          <InfoField label="Fans" value={live?.fansRpm.length ? `${live.fansRpm.map((r) => r ?? "–").join(" / ")} rpm` : null} />
          <InfoField label="CPU temperature" value={live?.cpu.tempC != null ? `${Math.round(live.cpu.tempC)} °C` : null} />
        </>
      )}
      {canEditGlobal && (
        <>
          <ToggleField label={`Custom fan curve for ${d.profile ?? "this profile"}`} checked={edit}
            description={d.hasCustom ? "Custom curve active for this profile." : "Starts from the current curve; safe floor enforced from 85 °C."}
            onChange={setEdit} />
          {edit && <FanCurve m={m} />}
          {(d.hasCustom || (!d.fixedByOs && m.enabled)) && (
            <ButtonItem layout="below" onClick={() => void mod.action("fan", "restore_factory")}>
              Restore the factory curve for this profile
            </ButtonItem>
          )}
        </>
      )}
    </DialogControlsSection>
  );
}

/** One sample per day: battery health as a small line chart. */
function HealthHistory({ history }: { history: HealthSample[] }) {
  if (history.length === 0) return null;
  const first = history[0], last = history[history.length - 1];
  if (history.length < 2) return <InfoField label="Health history" value={`since ${first.d}: ${first.h} %`} />;
  const W = 600, H = 120, pad = 6;
  const hs = history.map((x) => x.h);
  const lo = Math.min(...hs) - 1, hi = Math.max(...hs) + 1;
  const pts = history.map((x, i) => `${pad + (i * (W - 2 * pad)) / (history.length - 1)},${pad + ((hi - x.h) * (H - 2 * pad)) / (hi - lo)}`);
  return (
    <FocusStop>
      <Field label="Health history" description={`${first.d}: ${first.h} % → ${last.d}: ${last.h} % (${history.length} days)`} />
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "120px" }}>
        <polyline points={pts.join(" ")} fill="none" stroke="#1a9fff" strokeWidth="2" />
      </svg>
    </FocusStop>
  );
}

function Battery({ m, live }: { m: ModuleStatus<BatteryDetails>; live: LiveValues | null }) {
  const d = m.details;
  const b = live?.battery;
  const power = batteryPower(b);
  const limitBy = partBlockedBy(m, "charge_limit");
  const mcuBy = partBlockedBy(m, "mcu_powersave");
  if (!m.supported) return null;
  const cap = b?.capacity ?? d.capacity;
  const st = b?.status ?? d.status;
  const chargeText = cap != null ? [`${cap} %`, st].filter(Boolean).join(" · ") : null;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Battery</DialogControlsSectionHeader>
      <InfoField label="Charge" value={chargeText} />
      <InfoField label="Health" value={d.healthPct != null ? `${d.healthPct} % (${d.energyFullWh} of ${d.energyDesignWh} Wh)` : null} />
      <InfoField label={power.label} value={power.value} />
      {d.chargeLimitSupported && limitBy && <TakenField label="Charge limit" by={limitBy} />}
      {d.chargeLimitSupported && !limitBy && (
        <Field label="Charge limit" focusable description="Set in Steam's power settings.">
          {d.fullOnce ? "Lifted until full" : d.chargeLimit != null ? `${d.chargeLimit} %` : "No limit"}
        </Field>
      )}
      {d.chargeLimitSupported && !limitBy && (d.chargeLimit != null || d.fullOnce) && (
        <ButtonItem layout="below"
          description={d.fullOnce ? "Charging to 100 %; the limit comes back once the battery is full." : "Lifts the limit until the battery is full, then sets it again."}
          onClick={() => void mod.action("battery", d.fullOnce ? "cancel_full_once" : "charge_full_once")}>
          {d.fullOnce ? "Cancel the full charge" : "Charge to 100 % once"}
        </ButtonItem>
      )}
      {d.mcuPowersave != null && mcuBy && <TakenField label="Controller power saving in sleep" by={mcuBy} />}
      {d.mcuPowersave != null && !mcuBy && (
        <ToggleField label="Controller power saving in sleep" checked={!!d.mcuPowersave}
          description="On: less drain in sleep, but the controller forgets vibration and lighting settings (this plugin re-sends them)."
          onChange={(on) => void mod.action("battery", "set_mcu_powersave", { on })} />
      )}
      {d.bootSound != null && (
        <ToggleField label="Boot sound" checked={!!d.bootSound} onChange={(on) => void mod.action("battery", "set_boot_sound", { on })} />
      )}
      {d.pendingReboot && <InfoField label="Firmware setting changed" value="takes effect after a reboot" />}
      <HealthHistory history={d.history ?? []} />
    </DialogControlsSection>
  );
}

export function Power() {
  const power = useModule("power");
  const cpu = useModule("cpu_boost");
  const fan = useModule("fan");
  const bat = useModule("battery");
  const live = useLive();
  return (
    <DialogBody>
      {power && <OperatingMode m={power} />}
      {cpu && <CpuBoost m={cpu} />}
      {fan && <Fan m={fan} live={live} />}
      {bat && <Battery m={bat} live={live} />}
    </DialogBody>
  );
}
