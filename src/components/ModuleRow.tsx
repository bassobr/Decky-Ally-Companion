import { Field, ToggleField } from "@decky/ui";
import { t } from "../strings";
import type { ModuleStatus } from "../types";

const STATE_TEXT: Record<string, string> = {
  applied: "Active",
  not_applied: "Not applied",
  error: "Error",
  stale: "Needs update",
  restart_pending: "Restart Steam to apply",
  not_supported: t.notSupported,
  blocked: "Blocked",
  info: "",
};

/** One-line summary of a module's state for descriptions. */
export function stateLine(m: ModuleStatus): string {
  if (!m.supported) return `${t.notSupported}: ${m.message}`;
  if (m.state === "blocked") return `${m.blockedBy} is installed and drives the same hardware. Uninstall it in Decky.`;
  if (m.toggle && !m.enabled && m.state !== "restart_pending") return m.message || "Off";
  const base = STATE_TEXT[m.state] ?? m.state;
  return m.message ? (base ? `${base}: ${m.message}` : m.message) : base;
}

export function isActive(m?: ModuleStatus): boolean {
  return !!m && m.supported && m.state !== "blocked";
}

/** The plugin that drives one part of a module (the battery's charge limit, the vibration strength, ...). */
export function partBlockedBy(m: ModuleStatus | undefined, part: string): string | undefined {
  return m?.blockedFeatures?.[part];
}

/** In place of a control whose part another plugin drives. */
export function TakenField({ label, by }: { label: string; by: string }) {
  return <Field label={label} focusable description={`${by} is installed and drives this. Uninstall it in Decky to set it here.`} />;
}

/** The switch of a toggle module with its state underneath. */
export function ModuleToggle({ m, label, description, onChange }: {
  m: ModuleStatus;
  label: string;
  description?: string;
  onChange: (on: boolean) => void;
}) {
  const usable = isActive(m);
  const state = stateLine(m);
  return (
    <ToggleField label={label} checked={m.enabled} disabled={!usable} onChange={onChange}
      description={[description, state].filter(Boolean).join(" · ")} />
  );
}

export function InfoField({ label, value }: { label: string; value: string | number | null | undefined }) {
  return <Field label={label} focusable>{value === null || value === undefined || value === "" ? "–" : String(value)}</Field>;
}
