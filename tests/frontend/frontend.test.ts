import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";
import { modules } from "@decky/ui";

// Minimal browser globals for layoutPatch.ts and controllerArt.ts
const win: any = globalThis as any;
win.window = win;
win.btoa = (s: string) => Buffer.from(s, "binary").toString("base64");

import { applyControllerArt, revertControllerArt } from "../../src/controllerArt";
import { emulationKind, emulationLabel } from "../../src/emulationModes";
import { applyLayoutPatch, revertLayoutPatch } from "../../src/layoutPatch";
import { formatVram } from "../../src/components/LiveValues";
import { isActive, partBlockedBy, stateLine } from "../../src/components/ModuleRow";
import { presetLabel } from "../../src/pages/Audio";
import { hexToHsl, hslToHex } from "../../src/pages/Lighting";
import { clampOrderedPpt } from "../../src/pages/Power";
import { summary as profileSummary } from "../../src/pages/Profiles";
import { startAppWatcher, stopAppWatcher } from "../../src/appWatcher";
import { readLaunchOptions, writeLaunchOptions } from "../../src/steamLaunchOptions";
import { warnings } from "../../src/status";
import { connectEvents, disconnectEvents, mod, store } from "../../src/store";
import type { ModuleStatus, PluginState } from "../../src/types";

const GRIPS = 1n << 10n;
const TRACKPAD = 1n << 12n;
const UPPERGRIPS = 1n << 22n;
const CAPJOYSTICK = 1n << 24n;
const STOCK_CAPS = 0x160bfffn;

function makeButtonTable() {
  return {
    0: { id: "None" },
    55: { id: "LeftGrip", caps_filter: GRIPS, subheader: "#Grips", subheader_caps_filter: UPPERGRIPS },
    56: { id: "RightGrip", caps_filter: GRIPS },
    57: { id: "LeftGrip_Upper", caps_filter: GRIPS | UPPERGRIPS, subheader: "#Grips" },
    58: { id: "RightGrip_Upper", caps_filter: GRIPS | UPPERGRIPS },
  };
}

function makeControllerStore() {
  const ally = { unProductID: 0x12fd, unCapabilities: STOCK_CAPS };
  const other = { unProductID: 0x045e, unCapabilities: STOCK_CAPS };
  class Store {
    m_controllerList = [ally, other];
    m_unboundControllerList: any[] = [];
    GetControllers() {
      return this.m_controllerList;
    }
    GetController(i: number) {
      return this.m_controllerList[i];
    }
    GetControllersSorted() {
      return [...this.m_controllerList];
    }
    GetUnboundControllers() {
      return this.m_unboundControllerList;
    }
  }
  return { store: new Store(), ally, other };
}

beforeEach(() => {
  revertLayoutPatch();
  revertControllerArt();
  modules.clear();
  win.__deckyScopes = new Map();
  delete win.g_PopupManager;
  delete win.__allyCompanionLayout;
  delete win.__allyCompanionArtCss;
  delete win.__allyCompanionArtHooked;
  delete win.__allyCompanionArtUnreg;
});

describe("layoutPatch", () => {
  it("hides unused rear buttons, clears trackpad/capjoystick bits, and reverts cleanly", () => {
    const table = makeButtonTable();
    const { store, ally, other } = makeControllerStore();
    modules.set("chunk-main", { __placeholder: true });
    win.__deckyScopes.set("chunk-main", { btnTable: table, cstore: store });

    // Xbox Ally X with InputPlumber 0.78: only L5/R5 (LeftGrip/RightGrip) are reached
    const res = applyLayoutPatch(["LeftGrip", "RightGrip"]);
    assert.equal(res.ok, true);
    assert.deepEqual(res.rear, ["LeftGrip", "RightGrip"]);
    // Upper pair hidden; LeftGrip keeps header because subheader_caps_filter was dropped
    assert.equal((table[57] as any).source_filter, -1);
    assert.equal((table[57] as any).dupe, true);
    assert.equal((table[58] as any).source_filter, -1);
    assert.equal((table[55] as any).source_filter, undefined);
    assert.equal("subheader_caps_filter" in table[55], false);
    // Ally has TRACKPAD and CAPJOYSTICK cleared; external controller untouched
    assert.equal(ally.unCapabilities & (TRACKPAD | CAPJOYSTICK), 0n);
    assert.equal(other.unCapabilities, STOCK_CAPS);

    // A newly created controller object returned by a getter is clamped lazily
    const fresh = { unProductID: 0x12f0, unCapabilities: STOCK_CAPS };
    store.m_controllerList.push(fresh);
    store.GetControllers();
    assert.equal(fresh.unCapabilities & (TRACKPAD | CAPJOYSTICK), 0n);

    // Revert puts table entries, getters, and cleared bits back
    assert.equal(revertLayoutPatch(), true);
    assert.equal("source_filter" in table[57], false);
    assert.equal("dupe" in table[57], false);
    assert.equal(table[55].subheader_caps_filter, UPPERGRIPS);
    assert.equal(ally.unCapabilities, STOCK_CAPS);
    assert.equal(fresh.unCapabilities, STOCK_CAPS);
    assert.equal(Object.prototype.hasOwnProperty.call(store, "GetControllers"), false);
  });

  it("leaves Steam stock if the controller store is missing (all-or-nothing)", () => {
    const table = makeButtonTable();
    modules.set("chunk-main", { __placeholder: true });
    win.__deckyScopes.set("chunk-main", { btnTable: table });

    const res = applyLayoutPatch(["LeftGrip_Upper", "RightGrip_Upper"]);
    assert.equal(res.ok, false);
    assert.equal(res.stage, "clamp");
    assert.equal("source_filter" in table[55], false);
    assert.equal("dupe" in table[55], false);
  });
});

describe("controllerArt", () => {
  it("renders Steam's LegionGoS icon to a style rule and unhooks popups on revert", () => {
    modules.set("icons", {
      Icons: {
        LegionGoS: () => ({ type: "svg", props: { viewBox: "0 0 10 10", children: { type: "path", props: { d: "M0 0" } } } }),
        ABXYButton: () => null,
      },
    });
    const styles = new Map<string, any>();
    const fakeDoc: any = {
      styleSheets: [{ cssRules: [{ cssText: ".diagram_abc { background: url(cropped_controller_config_controller.png); }", selectorText: ".diagram_abc" }] }],
      head: { appendChild: (el: any) => styles.set(el.id, el) },
      getElementById: (id: string) => styles.get(id) ?? null,
      createElement: () => {
        const el: any = { id: "", textContent: "", remove: () => styles.delete(el.id) };
        return el;
      },
    };
    let unregistered = false;
    win.g_PopupManager = {
      m_mapPopups: new Map([["main", { m_popup: { document: fakeDoc } }]]),
      AddPopupCreatedCallback: () => ({ Unregister: () => { unregistered = true; } }),
    };

    assert.equal(applyControllerArt(), "ok");
    const st = styles.get("ally-companion-art");
    assert.ok(st);
    assert.match(st.textContent, /\.controller_rog_ally \.diagram_abc/);
    assert.match(st.textContent, /data:image\/svg\+xml;base64,/);

    revertControllerArt();
    assert.equal(styles.has("ally-companion-art"), false);
    assert.equal(unregistered, true);
    assert.equal(win.__allyCompanionArtHooked, false);
  });
});

describe("status, colors, and helpers", () => {
  it("converts HSLA strings to hex", () => {
    assert.equal(hslToHex("hsla(0, 100%, 50%, 1)"), "#ff0000");
    assert.equal(hslToHex("hsl(120, 100%, 50%)"), "#00ff00");
    assert.equal(hslToHex("hsla(240, 100%, 50%, 0.5)"), "#0000ff");
    assert.equal(hslToHex("not a color"), null);
  });

  it("formats emulation labels and kinds", () => {
    assert.equal(emulationLabel("deck"), "Steam Deck");
    assert.equal(emulationKind("xbox-elite"), "Xbox Elite controller");
    assert.equal(emulationKind("steam-controller"), "Steam Controller");
  });

  it("reports warnings and module states accurately", () => {
    const blocked: ModuleStatus = {
      id: "lighting", title: "Lighting", supported: true, toggle: true, enabled: true, state: "blocked",
      message: "HueSync", details: {}, blockedBy: "HueSync", blockedFeatures: { part: "Other" },
    };
    assert.equal(isActive(blocked), false);
    assert.equal(partBlockedBy(blocked, "part"), "Other");
    assert.match(stateLine(blocked), /HueSync is installed/);

    const state: PluginState = {
      version: "0.7.3",
      device: { board: "RC73XA", model: "ROG Xbox Ally X", supported: true, bios: "317", mcu: null, os: "SteamOS",
        osId: "steamos", osVersion: "3.9.10", osBuild: "1", kernel: "6.18" },
      stack: { inputplumber: { present: false, version: null }, steamosManager: { present: true, deviceModel: null },
        hidAsusAlly: true, led: true, asusArmoury: true },
      conflicts: ["HueSync"],
      modules: {
        gyro: { id: "gyro", title: "Gyro", supported: true, toggle: true, enabled: true, state: "restart_pending", message: "", details: {} },
        news: { id: "news", title: "News", supported: true, toggle: false, enabled: false, state: "info", message: "",
          details: { unseen: ["a", "b"] } },
      },
      update: { currentVersion: "0.7.3", latestVersion: null, updateAvailable: false, releaseUrl: null, checkedAt: null, error: null },
    };
    const w = warnings(state);
    assert.ok(w.some((x) => x.includes("InputPlumber")));
    assert.ok(w.some((x) => x.includes("HueSync")));
    assert.ok(w.some((x) => x === "2 news"));
    assert.ok(w.some((x) => x.includes("Gyro: restart Steam to apply")));
  });
  it("formats VRAM/GTT telemetry and clamps ordered PPT values", () => {
    assert.equal(formatVram(undefined), null);
    assert.equal(formatVram({ vramTotalMiB: 8192, vramUsedMiB: 1024, gttTotalMiB: 8192, gttUsedMiB: 256 }),
      "1024 / 8192 MiB · GTT 256 / 8192 MiB");

    const bounds = {
      spl: { min: 7, max: 35, default: 35, current: 25 },
      sppt: { min: 14, max: 45, default: 45, current: 30 },
      fppt: { min: 19, max: 55, default: 55, current: 35 },
    };
    assert.deepEqual(clampOrderedPpt({ spl: 32, sppt: 20, fppt: 25 }, "spl", bounds), { spl: 32, sppt: 32, fppt: 32 });
    assert.deepEqual(clampOrderedPpt({ spl: 30, sppt: 35, fppt: 22 }, "fppt", bounds), { spl: 22, sppt: 22, fppt: 22 });
  });
});

describe("steamLaunchOptions", () => {
  it("reads, writes, and unregisters SteamClient.Apps callbacks", async () => {
    let stored = "MANGOHUD=1 %command%";
    let unregCalls = 0;
    win.SteamClient = {
      Apps: {
        RegisterForAppDetails: (_id: number, cb: (d: { strLaunchOptions: string }) => void) => {
          setTimeout(() => cb({ strLaunchOptions: stored }), 0);
          return { unregister: () => { unregCalls++; } };
        },
        SetAppLaunchOptions: (_id: number, opts: string) => {
          stored = opts;
        },
      },
    };
    assert.equal(await readLaunchOptions(1091500), "MANGOHUD=1 %command%");
    const written = await writeLaunchOptions(1091500, "WINEDLLOVERRIDES=amdxc64=n,b MANGOHUD=1 %command%");
    assert.equal(written, "WINEDLLOVERRIDES=amdxc64=n,b MANGOHUD=1 %command%");
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(unregCalls, 2);
    delete win.SteamClient;
  });
});

describe("pre-1.0.0 frontend fixes", () => {
  it("formats profile summaries (asymmetric vibration, 4-zone lighting, PPT/GPU, audio)", () => {
    const audioDetails = {
      profiles: [{ id: "game", label: "Game" }, { id: "movie", label: "Movie" }],
      voicings: [{ id: "balanced", label: "Balanced" }, { id: "detailed", label: "Detailed" }],
    };
    assert.equal(
      profileSummary(
        {
          controller: { mode: "xbox-elite" },
          lighting: { mode: "static", perZone: true, brightness: 80 },
          vibration: { left: 70, right: 40 },
          performance: { profile: "performance" },
          ppt: { spl: 25, sppt: 30, fppt: 35 },
          gpu: { level: "manual", clockMHz: 1800 },
          cpuBoost: { boost: false },
        },
        { profile: "game", voicing: "balanced", enabled: true },
        audioDetails,
      ),
      "Xbox Elite · sound Game · Balanced · light 4-zone · vibration 70/40 % · performance · PPT 25/30/35 W · GPU 1800 MHz · boost off",
    );
    assert.equal(profileSummary({ lighting: { mode: "off" } }, undefined, audioDetails), "light off");
    assert.equal(presetLabel(audioDetails, { profile: "movie", voicing: "detailed" }), "Movie · Detailed");
    assert.deepEqual(hexToHsl("not-a-hex"), [0, 0, 100]);
  });

  it("clears audio_progress on error/cancelled and catches RPC rejections in mod.*", async () => {
    win.__deckyEvents = new Map();
    win.__deckyToasts = [];
    const fakeState: any = {
      version: "0.9.0",
      device: {},
      stack: {},
      conflicts: [],
      modules: {
        audio: { id: "audio", title: "Speakers", supported: true, toggle: true, enabled: true, state: "applied", message: "",
          details: { setup: { done: false, inProgress: true } } },
        fan: { id: "fan", title: "Fans", supported: true, toggle: true, enabled: false, state: "not_applied", message: "", details: {} },
      },
      update: {},
    };
    win.__deckyCalls = async (name: string) => {
      if (name === "get_state") return fakeState;
      if (name === "set_module_enabled") throw new Error("backend busy");
      return null;
    };
    connectEvents();
    await store.refresh();

    const listeners = [...(win.__deckyEvents.get("audio_progress") ?? [])];
    assert.ok(listeners.length > 0);
    listeners[0]({ kind: "setup", step: "download", status: "running", message: "Downloading", percent: 50, index: 3, total: 7 });
    assert.equal((store.get()?.modules.audio.details as any).setup.inProgress, true);

    listeners[0]({ kind: "setup", step: "download", status: "error", message: "Failed", percent: 50, index: 3, total: 7 });
    assert.equal((store.get()?.modules.audio.details as any).setup.inProgress, false);

    const res = await mod.enable("fan", true);
    assert.equal(res.ok, false);
    assert.match(String(res.error), /backend busy/);
    assert.ok(win.__deckyToasts.some((t: any) => String(t.body).includes("backend busy")));

    disconnectEvents();
    delete win.__deckyCalls;
    delete win.__deckyToasts;
  });

  it("ignores invalid app IDs (unAppID <= 0) in appWatcher", async () => {
    const reported: any[] = [];
    win.__deckyCalls = async (name: string, args: any[]) => {
      if (name === "on_running_app_changed") reported.push(args[0]);
      return null;
    };
    let cb: any = null;
    win.SteamClient = {
      GameSessions: {
        RegisterForAppLifetimeNotifications: (fn: any) => {
          cb = fn;
          return { unregister: () => {} };
        },
      },
    };
    win.Router = { MainRunningApp: null };
    startAppWatcher();
    cb({ unAppID: 0, bRunning: true });
    cb({ unAppID: -5, bRunning: true });
    cb({ unAppID: 1091500, bRunning: true });
    await new Promise((r) => setTimeout(r, 10));
    assert.deepEqual(reported, [null, "1091500"]);
    stopAppWatcher();
    delete win.SteamClient;
    delete win.Router;
    delete win.__deckyCalls;
  });
});
