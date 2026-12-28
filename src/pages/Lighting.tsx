import { ButtonItem, ColorPickerModal, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, showModal, SliderField, ToggleField } from "@decky/ui";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { isActive, ModuleToggle } from "../components/ModuleRow";
import { useDebounced } from "../hooks/useDebounced";
import { mod, useModule } from "../store";

export const MODES = [
  { data: "static", label: "Static" },
  { data: "breathing", label: "Breathing" },
  { data: "cycle", label: "Colour cycle" },
  { data: "rainbow", label: "Rainbow" },
  { data: "battery", label: "Battery level" },
  { data: "off", label: "Off" },
];
export const SPEEDS = [
  { data: "low", label: "Slow" },
  { data: "medium", label: "Medium" },
  { data: "high", label: "Fast" },
];

/** "hsla(h, s%, l%, a)" from the colour picker -> "#rrggbb". */
export function hslToHex(hsl: string): string | null {
  const m = hsl.match(/hsla?\(\s*([\d.]+)\s*,\s*([\d.]+)%\s*,\s*([\d.]+)%/);
  if (!m) return null;
  const h = Number(m[1]) / 360, s = Number(m[2]) / 100, l = Number(m[3]) / 100;
  const f = (n: number) => {
    const k = (n + h * 12) % 12;
    const a = s * Math.min(l, 1 - l);
    const c = l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1));
    return Math.round(c * 255).toString(16).padStart(2, "0");
  };
  return `#${f(0)}${f(8)}${f(4)}`;
}

export function hexToHsl(hex: string): [number, number, number] {
  const n = parseInt(hex.replace("#", ""), 16);
  if (Number.isNaN(n)) return [0, 0, 100];
  const r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2;
  if (max === min) return [0, 0, Math.round(l * 100)];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  const h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [Math.round(h * 60), Math.round(s * 100), Math.round(l * 100)];
}

export function pickColor(title: string, current: string, onPick: (hex: string) => void) {
  const [h, s, l] = hexToHsl(current);
  showModal(
    <ColorPickerModal closeModal={() => {}} title={title} defaultH={h} defaultS={s} defaultL={l} defaultA={1}
      onConfirm={(hsl: string) => {
        const hex = hslToHex(hsl);
        if (hex) onPick(hex);
      }} />,
  );
}

export function Swatch({ color }: { color: string }) {
  return <span style={{ display: "inline-block", width: 28, height: 18, borderRadius: 4, background: color, border: "1px solid #fff4" }} />;
}

export const ZONE_LABELS = [
  "Left stick · Zone 1",
  "Left stick · Zone 2",
  "Right stick · Zone 3",
  "Right stick · Zone 4",
];

export function Lighting() {
  const m = useModule("lighting");
  const game = useModule("profiles")?.details.runningApp ?? null;
  const d = m?.details ?? {};
  const [brightness, setBrightness] = useState<number>(d.brightness ?? 60);
  const [batBrightness, setBatBrightness] = useState<number>(d.batteryBrightness ?? 20);
  useEffect(() => setBrightness(d.brightness ?? 60), [d.brightness]);
  useEffect(() => setBatBrightness(d.batteryBrightness ?? 20), [d.batteryBrightness]);
  const sendBrightness = useDebounced((v: number) => void mod.options("lighting", { brightness: v }));
  const sendBatBrightness = useDebounced((v: number) => void mod.options("lighting", { batteryBrightness: v }));
  if (!m) return null;
  const usable = isActive(m);
  const on = m.enabled && usable;
  const mode = d.mode ?? "static";
  const color = d.color ?? "#ffffff", color2 = d.color2 ?? "#000000";
  const perZone = !!d.perZone;
  const zones = Array.isArray(d.zones) && d.zones.length === 4 ? d.zones : [color, color, color, color];
  const setZone = (idx: number, hex: string) => {
    const next = [...zones];
    next[idx] = hex;
    void mod.options("lighting", { zones: next });
  };
  return (
    <DialogBody>
      <DialogControlsSection>
        <DialogControlsSectionHeader>Joystick rings</DialogControlsSectionHeader>
        <ModuleToggle m={m} label="Control the lighting" description="Off: the rings keep whatever was set last."
          onChange={(v) => void mod.enable("lighting", v)} />
        {usable && d.sleepAnimationSupported && (
          <ToggleField label="Sleep ring animation"
            description="Pulse the joystick rings while the device is suspended."
            checked={!!d.sleepAnimation}
            onChange={(v) => void mod.action("lighting", "set_sleep_animation", { on: v })} />
        )}
        {on && d.override && (
          // the game's values win: controls here would change the default and seem to do nothing
          <Field focusable label={`${game ? appName(game) : "The running game"} has its own lighting`}
            description="Change it under Game profiles. Your own settings come back when the game ends." />
        )}
        {on && !d.override && (
          <>
            <DropdownItem label="Mode" rgOptions={MODES} selectedOption={mode}
              onChange={(o) => void mod.options("lighting", { mode: o.data })} />
            {mode === "static" && (
              <ToggleField label="Per-zone colours"
                description="Set each of the four ring zones independently."
                checked={perZone}
                onChange={(v) => void mod.options("lighting", { perZone: v })} />
            )}
            {mode === "static" && perZone && ZONE_LABELS.map((label, idx) => (
              <ButtonItem key={label} layout="inline" label={label}
                onClick={() => pickColor(label, zones[idx], (c) => setZone(idx, c))}>
                <Swatch color={zones[idx]} />
              </ButtonItem>
            ))}
            {((mode === "static" && !perZone) || ["breathing", "cycle"].includes(mode)) && (
              <ButtonItem layout="inline" label="Colour" onClick={() => pickColor("Colour", color, (c) => void mod.options("lighting", { color: c }))}>
                <Swatch color={color} />
              </ButtonItem>
            )}
            {mode === "breathing" && (
              <ButtonItem layout="inline" label="Second colour" description="Black: fade to dark"
                onClick={() => pickColor("Second colour", color2, (c) => void mod.options("lighting", { color2: c }))}>
                <Swatch color={color2} />
              </ButtonItem>
            )}
            {["breathing", "cycle", "rainbow"].includes(mode) && (
              <DropdownItem label="Speed" rgOptions={SPEEDS} selectedOption={d.speed ?? "medium"}
                onChange={(o) => void mod.options("lighting", { speed: o.data })} />
            )}
            {mode !== "off" && (
              <>
                <SliderField label="Brightness" value={brightness} min={0} max={100} step={5} showValue valueSuffix=" %"
                  description={mode === "static" ? undefined : "Effects know four levels only."}
                  onChange={(v) => { setBrightness(v); sendBrightness(v); }} />
                <ToggleField label="Dim rings on battery"
                  description={d.dimOnBattery && d.onAc === false
                    ? `Active now (${d.effectiveBrightness ?? batBrightness} % on battery).`
                    : "Automatically lowers or turns off the rings when unplugged."}
                  checked={!!d.dimOnBattery}
                  onChange={(v) => void mod.options("lighting", { dimOnBattery: v })} />
                {d.dimOnBattery && (
                  <SliderField label="Battery brightness" value={batBrightness} min={0} max={100} step={5} showValue valueSuffix=" %"
                    description="0 % turns the rings off completely on battery."
                    onChange={(v) => { setBatBrightness(v); sendBatBrightness(v); }} />
                )}
              </>
            )}
          </>
        )}
      </DialogControlsSection>
    </DialogBody>
  );
}
