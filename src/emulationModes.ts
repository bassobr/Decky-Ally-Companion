import type { EmulationMode } from "./types";

/** InputPlumber's targets as Handheld Daemon offers them. Quick Access: the Xbox and DualSense targets send Xbox/PS + A. */
export const EMULATION_MODES: { data: EmulationMode; label: string; description: string }[] = [
  { data: "deck", label: "Steam Deck (default)", description: "What SteamOS sets up: Steam Deck button prompts, gyro and the Ally's own Steam Input layouts." },
  { data: "xbox-elite", label: "Xbox Elite", description: "Xbox button prompts in games that do not know the Steam Deck. The rear buttons become Elite paddles. No gyro." },
  { data: "xbox", label: "Xbox", description: "A plain Xbox controller for the widest game support. No rear buttons, no gyro." },
  { data: "dualsense-edge", label: "DualSense Edge", description: "PlayStation button prompts and gyro. The rear buttons become Edge back buttons." },
  { data: "steam-controller", label: "Steam Controller", description: "InputPlumber's HORIPAD Steam controller: gyro, rear buttons and its own Quick Access button." },
];

export const emulationLabel = (mode: string | null | undefined): string =>
  EMULATION_MODES.find((x) => x.data === mode)?.label.replace(" (default)", "") ?? String(mode ?? "");

/** "Xbox Elite controller", "Steam Controller" */
export const emulationKind = (mode: string | null | undefined): string => {
  const label = emulationLabel(mode);
  return label.endsWith("Controller") ? label : `${label} controller`;
};
