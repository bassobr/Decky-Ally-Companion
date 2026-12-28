import { addEventListener, removeEventListener, toaster } from "@decky/api";
import { openPage } from "./navigation";
import { useEffect, useState } from "react";
import { getState, moduleAction, setModuleEnabled, setModuleOptions } from "./backend";
import { t } from "./strings";
import type { AudioDetails, ConvertEvent, Fsr4Details, Fsr4Progress, ModuleDetails, ModuleId, ModuleResult, ModuleStatus, ModuleStatuses,
  PluginState, SetupEvent, UpdateInfo } from "./types";

/** Plugin state shared by the panel, the fullscreen view and the Steam-side patches. */
let cache: PluginState | null = null;
let error: string | null = null;
let unloaded = false; // Decky dropped this bundle (an update): its panel may stay on screen with frozen state
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((l) => l());

export const store = {
  get: () => cache,
  error: () => error,
  async refresh(): Promise<void> {
    if (unloaded) return;
    try {
      const next = await getState();
      if (unloaded) return;
      cache = next;
      error = null;
    } catch (e) {
      if (unloaded) return;
      error = String(e);
    }
    notify();
  },
  patchModule(m: ModuleStatus) {
    if (!cache) return;
    cache = { ...cache, modules: { ...cache.modules, [m.id]: m } as ModuleStatuses };
    notify();
  },
  subscribe(l: () => void): () => void {
    listeners.add(l);
    return () => void listeners.delete(l);
  },
};

const onModule = (m: ModuleStatus) => store.patchModule(m);
const onModules = (all: ModuleStatuses) => {
  if (!cache) return;
  cache = { ...cache, modules: all };
  notify();
};
type AudioProgress = ({ kind: "setup" } & SetupEvent) | ({ kind: "convert" } & ConvertEvent);

/** Setup and reconversion progress of the audio module, merged into its details. */
const onAudioProgress = (ev: AudioProgress) => {
  const m = cache?.modules.audio;
  if (!m) return;
  const setup = { ...(m.details.setup ?? {}) } as AudioDetails["setup"];
  let finished: boolean;
  if (ev.kind === "setup") {
    const { kind: _kind, ...rest } = ev;
    finished = rest.step === "finished" || rest.status === "error" || rest.status === "cancelled";
    setup.last = rest;
    setup.inProgress = !finished;
  } else {
    const { kind: _kind, ...rest } = ev;
    finished = rest.status !== "running";
    setup.convertLast = rest;
    setup.converting = !finished;
  }
  store.patchModule({ ...m, details: { ...m.details, setup } });
  if (finished) void store.refresh();
};

/** New SteamOS releases, BIOS versions and known issues arrive once each as a toast. */
const NEWS_KIND: Record<string, string> = { steamos: "SteamOS", bios: "BIOS", firmware: "Firmware", issue: "Known issue" };
const onNews = (items: { id: string; kind: string; title: string; version?: string }[]) => {
  for (const it of items.slice(0, 3)) {
    toaster.toast({ title: `${t.title}: ${NEWS_KIND[it.kind] ?? "News"}`, body: it.title, onClick: () => openPage("news") });
  }
  void store.refresh();
};

const onFsr4Progress = (ev: Fsr4Progress) => {
  const m = cache?.modules.fsr4;
  if (!m) return;
  const finished = ev.status !== "running";
  const details: Partial<Fsr4Details> = { ...m.details, fetching: !finished, fetchLast: ev };
  store.patchModule({ ...m, details });
  if (finished) void store.refresh();
};

const onFsr4Session = (ev: { appId: string; verdict: string; reason: string }) => {
  toaster.toast({
    title: ev.verdict === "ok" ? `${t.title}: FSR 4 active` : `${t.title}: FSR 4`,
    body: ev.reason,
    onClick: () => openPage("graphics"),
  });
  void store.refresh();
};

const onUpdate = (u: UpdateInfo) => {
  if (!cache) return;
  cache = { ...cache, update: u };
  notify();
};

export function connectEvents(): void {
  unloaded = false;
  addEventListener<[ModuleStatus]>("module_status", onModule);
  addEventListener<[ModuleStatuses]>("modules", onModules);
  addEventListener<[UpdateInfo]>("update_state", onUpdate);
  addEventListener<[AudioProgress]>("audio_progress", onAudioProgress);
  addEventListener<[Fsr4Progress]>("fsr4_progress", onFsr4Progress);
  addEventListener<[{ appId: string; verdict: string; reason: string }]>("fsr4_session", onFsr4Session);
  addEventListener<[{ id: string; kind: string; title: string; version?: string }[]]>("news_new", onNews);
  void store.refresh();
}

export function disconnectEvents(): void {
  removeEventListener("module_status", onModule);
  removeEventListener("modules", onModules);
  removeEventListener("update_state", onUpdate);
  removeEventListener("audio_progress", onAudioProgress);
  removeEventListener("fsr4_progress", onFsr4Progress);
  removeEventListener("fsr4_session", onFsr4Session);
  removeEventListener("news_new", onNews);
  unloaded = true;
  notify();
}

export function usePluginState() {
  const [, setTick] = useState(0);
  useEffect(() => store.subscribe(() => setTick((t) => t + 1)), []);
  return { state: cache, error, refresh: store.refresh, unloaded };
}

export function useModule<K extends ModuleId>(id: K): ModuleStatus<ModuleDetails[K]> | undefined {
  return usePluginState().state?.modules[id] as ModuleStatus<ModuleDetails[K]> | undefined;
}

function handle(r: ModuleResult): ModuleResult {
  store.patchModule(r.status);
  if (!r.ok && r.error) toaster.toast({ title: r.status.title, body: r.error });
  return r;
}

async function safeCall(id: string, fn: () => Promise<ModuleResult>): Promise<ModuleResult> {
  try {
    return handle(await fn());
  } catch (e) {
    const msg = String(e);
    toaster.toast({ title: t.title, body: msg });
    const existing = cache?.modules[id as ModuleId];
    const fallback: ModuleStatus = existing ?? {
      id, title: id, supported: false, toggle: false, enabled: false, state: "error", message: msg, details: {},
    };
    return { ok: false, error: msg, result: null, status: fallback };
  }
}

export const mod = {
  enable: (id: string, on: boolean) => safeCall(id, () => setModuleEnabled(id, on)),
  options: (id: string, options: Record<string, unknown>) => safeCall(id, () => setModuleOptions(id, options)),
  action: (id: string, action: string, args?: Record<string, unknown>) => safeCall(id, () => moduleAction(id, action, args)),
};
