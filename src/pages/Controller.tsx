import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { repairController } from "../backend";
import { InfoField, isActive, ModuleToggle, partBlockedBy, TakenField } from "../components/ModuleRow";
import { useDebounced } from "../hooks/useDebounced";
import { restartSteam, withSteamRestart } from "../steamRestart";
import { mod, useModule } from "../store";
import { EMULATION_MODES, emulationKind, emulationLabel } from "../emulationModes";
import { t } from "../strings";
import type { EmulationDetails, GamepadLayoutDetails, GyroDetails, ModuleStatus, VibrationDetails } from "../types";

const GYRO_MODES = [
  { data: "simple", label: "Simple", description: "Right in regular games. In Valve's Source games (Portal 2, Half-Life 2) Yaw and Roll stay swapped." },
  { data: "complex", label: "Complex", description: "Right everywhere. Steam restarts when this mode is switched on or off." },
  { data: "deck", label: "Deck emulation", description: "Right everywhere by presenting a generic controller to Steam. Layouts saved for the ROG Ally no longer apply." },
];

function Emulation({ m }: { m: ModuleStatus<EmulationDetails> }) {
  const d = m.details;
  const game = useModule("profiles")?.details.runningApp ?? null;
  if (m.state === "blocked" || !m.supported) {
    return (
      <DialogControlsSection>
        <DialogControlsSectionHeader>Controller emulation</DialogControlsSectionHeader>
        {m.blockedBy ? <TakenField label="Controller type" by={m.blockedBy} />
          : <Field focusable label="Controller type" description={`Not available: ${m.message}`} />}
      </DialogControlsSection>
    );
  }
  const mode = d.mode ?? "deck";
  const desc = EMULATION_MODES.find((x) => x.data === mode)?.description;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Controller emulation</DialogControlsSectionHeader>
      <DropdownItem label="Controller type"
        description={`${desc ?? ""} Steam keeps separate layouts for each type, and a running game may only notice the change after a restart.`}
        rgOptions={EMULATION_MODES.map((x) => ({ data: x.data, label: x.label }))} selectedOption={mode}
        onChange={(o) => void mod.options("emulation", { mode: o.data })} />
      {d.override && (
        <Field focusable label={`${game ? appName(game) : "The running game"} uses ${emulationLabel(d.override)}`}
          description="Change it under Game profiles. The setting above applies to everything else." />
      )}
      {m.state === "error" && <Field focusable label="Not working" description={m.message} />}
      {m.state === "info" && m.message.startsWith("Switching") && <Field focusable label={m.message} />}
    </DialogControlsSection>
  );
}

function Vibration({ m }: { m: ModuleStatus<VibrationDetails> }) {
  const d = m.details;
  const game = useModule("profiles")?.details.runningApp ?? null;
  const [left, setLeft] = useState<number>(d.left ?? 50);
  const [right, setRight] = useState<number>(d.right ?? 50);
  const [testing, setTesting] = useState(false);
  useEffect(() => { setLeft(d.left ?? 50); setRight(d.right ?? 50); }, [d.left, d.right]);
  // one sender per slider: a shared one would drop the left value when the right one follows quickly
  const sendLeft = useDebounced((v: number) => void mod.options("vibration", { left: v }));
  const sendRight = useDebounced((v: number) => void mod.options("vibration", { right: v }));
  const testMotor = async (side: "both" | "left" | "right", duration_ms: number) => {
    setTesting(true);
    try {
      await mod.action("vibration", "test", { duration_ms, side });
    } finally {
      setTesting(false);
    }
  };
  const usable = isActive(m);
  const strengthBy = partBlockedBy(m, "strength");
  const triggersBy = partBlockedBy(m, "triggers");
  const strength = usable && !strengthBy;
  const ovText = d.override
    ? (d.override[0] === d.override[1] ? `${d.override[0]} %` : `${d.override[0]} % / ${d.override[1]} %`)
    : "";
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Vibration</DialogControlsSectionHeader>
      {usable && strengthBy ? <TakenField label="Lower grip vibration" by={strengthBy} /> : (
        <ModuleToggle m={m} label="Lower grip vibration" description="The factory setting is 100 %, which most games overdo."
          onChange={(on) => void mod.enable("vibration", on)} />
      )}
      {m.enabled && strength && d.override && (
        <Field focusable label={`${game ? appName(game) : "The running game"} has its own strength (${ovText})`}
          description="Change it under Game profiles. The sliders below set the strength for everything else." />
      )}
      {m.enabled && strength && (
        <>
          <ToggleField label="Same strength for both grips" checked={!!d.linked}
            onChange={(on) => {
              if (on) {
                sendRight.cancel();
                setRight(left);
                void mod.options("vibration", { linked: true, left });
              } else {
                void mod.options("vibration", { linked: false });
              }
            }} />
          <SliderField label={d.linked ? "Strength" : "Left grip"} value={left} min={0} max={100} step={5} showValue valueSuffix=" %"
            onChange={(v) => { setLeft(v); if (d.linked) setRight(v); sendLeft(v); }} />
          {!d.linked && (
            <SliderField label="Right grip" value={right} min={0} max={100} step={5} showValue valueSuffix=" %"
              onChange={(v) => { setRight(v); sendRight(v); }} />
          )}
        </>
      )}
      {usable && (
        <>
          <ButtonItem layout="below" disabled={testing} onClick={() => void testMotor("both", 500)}>
            Test both grips
          </ButtonItem>
          <ButtonItem layout="inline" label="Left grip motor" disabled={testing} onClick={() => void testMotor("left", 450)}>
            Test
          </ButtonItem>
          <ButtonItem layout="inline" label="Right grip motor" disabled={testing} onClick={() => void testMotor("right", 450)}>
            Test
          </ButtonItem>
        </>
      )}
      {usable && d.enhancedSupported && (
        <ToggleField label="Enhanced Vibration" checked={!!d.enhanced}
          description="Armoury Crate's Xbox-recommended waveform. Rumble from games is capped to the controller's range while it is on."
          onChange={(on) => void mod.action("vibration", "set_enhanced", { on })} />
      )}
      {usable && d.mirrorSupported && triggersBy && <TakenField label="Rumble on the triggers" by={triggersBy} />}
      {usable && d.mirrorSupported && !triggersBy && (
        <ToggleField label="Rumble on the triggers" checked={!!d.mirrorTriggers}
          description={d.ffError || "Copies grip rumble onto the impulse triggers, which SteamOS never drives otherwise."}
          onChange={(on) => void mod.action("vibration", "set_mirror", { on })} />
      )}
    </DialogControlsSection>
  );
}

function Gyro({ m }: { m: ModuleStatus<GyroDetails> }) {
  const d = m.details;
  const emulated = useModule("emulation")?.details.effective;
  const mode = d.mode ?? "simple";
  const needsRestart = (on: boolean, md: string) => (on && md === "complex") !== !!d.steamCfgPresent;
  const toggle = async (on: boolean) => {
    if (needsRestart(on, mode)) {
      await withSteamRestart("Steam reads this gyro setting only when it starts. Apply and restart Steam now?",
        () => mod.enable("gyro", on));
    } else {
      await mod.enable("gyro", on);
    }
  };
  const setMode = async (md: string) => {
    if (m.enabled && needsRestart(true, md)) {
      await withSteamRestart("Steam reads this gyro setting only when it starts. Apply and restart Steam now?",
        () => mod.options("gyro", { mode: md }));
    } else {
      await mod.options("gyro", { mode: md });
    }
  };
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Gyro</DialogControlsSectionHeader>
      <ModuleToggle m={m} label="Fix gyro axes" description="Steam Input reads the Ally's gyro axes tilted."
        onChange={(on) => void toggle(on)} />
      {isActive(m) && (
        <DropdownItem label="Mode" description={GYRO_MODES.find((x) => x.data === mode)?.description}
          rgOptions={GYRO_MODES.map((x) => ({ data: x.data, label: x.label }))} selectedOption={mode}
          onChange={(o) => void setMode(o.data)} />
      )}
      {isActive(m) && m.enabled && (d.targets?.length ?? 0) > 0 && !d.deckUhid && (emulated && emulated !== "deck" ? (
        <Field focusable label="Made for the Steam Deck controller"
          description={`Steam sees the ${emulationKind(emulated)} now. Turn the fix off if the gyro moves the wrong way there.`} />
      ) : (
        <Field label="InputPlumber does not use the deck-uhid target" description={`Targets: ${(d.targets ?? []).join(", ")}. The fix assumes deck-uhid.`} focusable />
      ))}
    </DialogControlsSection>
  );
}

const REAR_LABELS: Record<string, string> = { LeftGrip_Upper: "L4", RightGrip_Upper: "R4", LeftGrip: "L5", RightGrip: "R5" };

function Layout({ m }: { m: ModuleStatus<GamepadLayoutDetails> }) {
  const rear = m.details.rear;
  const paused = !!m.details.ui?.paused;
  const kept = rear?.used ? rear.used.map((id) => REAR_LABELS[id] ?? id).sort().join(", ") : null;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Steam Input layout</DialogControlsSectionHeader>
      {isActive(m) && m.enabled && rear && !paused && (
        <Field focusable label="Rear buttons in Steam" description={kept
          ? `InputPlumber sends the Ally's rear buttons to ${kept} (capability map ${rear.map}); the others are hidden.`
          : `Left as Steam shows them: ${rear.error ?? "InputPlumber's mapping is unknown"}.`}>
          {kept ?? "all four"}
        </Field>
      )}
      <ModuleToggle m={m} label="Hide inputs the Ally does not have"
        description="Trackpads, touch-sensitive sticks and the two of Steam's four rear buttons that the Ally's rear buttons do not reach disappear from Steam's controller settings."
        onChange={(on) => void mod.enable("gamepad_layout", on)} />

    </DialogControlsSection>
  );
}

async function repair() {
  try {
    const r = await repairController();
    toaster.toast({ title: t.title, body: r.ok ? "Controller reconnected" : `Repair failed: ${r.error}` });
  } catch (e) {
    toaster.toast({ title: t.title, body: `Repair failed: ${String(e)}` });
  }
}

export function Controller() {
  const emu = useModule("emulation");
  const vib = useModule("vibration");
  const gyro = useModule("gyro");
  const layout = useModule("gamepad_layout");
  const [repairing, setRepairing] = useState(false);
  const pending = gyro?.state === "restart_pending";
  const onRepair = async () => {
    setRepairing(true);
    try {
      await repair();
    } finally {
      setRepairing(false);
    }
  };
  return (
    <DialogBody>
      {pending && (
        <DialogControlsSection>
          <ButtonItem layout="below" description="A change only takes effect after Steam restarts." onClick={() => void restartSteam()}>
            Restart Steam now
          </ButtonItem>
        </DialogControlsSection>
      )}
      {emu && <Emulation m={emu} />}
      {vib && <Vibration m={vib} />}
      {gyro && <Gyro m={gyro} />}
      {layout && <Layout m={layout} />}
      <DialogControlsSection>
        <DialogControlsSectionHeader>Repair</DialogControlsSectionHeader>
        <ButtonItem layout="below" disabled={repairing} description="Restarts InputPlumber and sends vibration and lighting to the controller again. Use it when the controller hangs after sleep."
          onClick={() => void onRepair()}>
          Reconnect the controller
        </ButtonItem>
      </DialogControlsSection>
      <DialogControlsSection>
        <DialogControlsSectionHeader>Sticks, calibration &amp; buttons</DialogControlsSectionHeader>
        <InfoField label="Deadzones, response curves, remapping" value="Steam Input, per game" />
        <InfoField label="Stick &amp; button input test" value="Steam Settings → Controller → Test Device Inputs" />
      </DialogControlsSection>
    </DialogBody>
  );
}
