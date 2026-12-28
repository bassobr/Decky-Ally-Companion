import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
import path from "node:path";
import ts from "typescript";

const MOCKS = {
  "@decky/api": `
    export const callable = (name) => (...args) => globalThis.__deckyCalls?.(name, args) ?? Promise.resolve(null);
    export const addEventListener = (ev, cb) => {
      const map = (globalThis.__deckyEvents ??= new Map());
      if (!map.has(ev)) map.set(ev, new Set());
      map.get(ev).add(cb);
    };
    export const removeEventListener = (ev, cb) => {
      globalThis.__deckyEvents?.get(ev)?.delete(cb);
    };
    export const toaster = { toast: (t) => globalThis.__deckyToasts?.push(t) };
    export const routerHook = { addRoute: () => {}, removeRoute: () => {}, addPatch: () => {}, removePatch: () => {} };
    export const definePlugin = (fn) => fn;
  `,
  "@decky/ui": `
    export const modules = new Map();
    export const findModuleDetailsByExport = (filter) => {
      for (const [id, mod] of modules.entries()) {
        if (!mod || typeof mod !== "object") continue;
        for (const [k, v] of Object.entries(mod)) {
          if (filter(v, k)) return [mod, v, k, id];
        }
      }
      return [undefined, undefined, undefined, undefined];
    };
    export const findScopeDetailsByVar = (filter) => {
      const scopes = globalThis.__deckyScopes ?? new Map();
      for (const [id, scope] of scopes.entries()) {
        for (const [k, v] of Object.entries(scope)) {
          if (filter(v, k)) return [scope, v, k, id];
        }
      }
      return [undefined, undefined, undefined, undefined];
    };
    export const Navigation = { Navigate: () => {}, CloseSideMenus: () => {}, NavigateToExternalWeb: () => {} };
    export const showModal = () => {};
    export const ButtonItem = () => null;
    export const ColorPickerModal = () => null;
    export const ConfirmModal = () => null;
    export const DialogBody = () => null;
    export const DialogControlsSection = () => null;
    export const DialogControlsSectionHeader = () => null;
    export const DropdownItem = () => null;
    export const Field = () => null;
    export const Focusable = () => null;
    export const PanelSection = () => null;
    export const PanelSectionRow = () => null;
    export const ProgressBarWithInfo = () => null;
    export const SliderField = () => null;
    export const TextField = () => null;
    export const ToggleField = () => null;
  `,
  "react": `
    export const useEffect = () => {};
    export const useState = (v) => [typeof v === "function" ? v() : v, () => {}];
    export const useRef = (v) => ({ current: v });
    export default { useEffect, useState, useRef };
  `,
  "react/jsx-runtime": `
    export const jsx = (type, props) => ({ type, props });
    export const jsxs = (type, props) => ({ type, props });
    export const Fragment = Symbol.for("react.fragment");
  `,
};

export function resolveSync(specifier, context, nextResolve) {
  if (specifier in MOCKS) {
    return { url: `mock://local/${encodeURIComponent(specifier)}`, shortCircuit: true };
  }
  if ((specifier.startsWith(".") || specifier.startsWith("/")) && context.parentURL?.startsWith("file://")) {
    const baseDir = path.dirname(fileURLToPath(context.parentURL));
    const raw = path.resolve(baseDir, specifier);
    for (const ext of ["", ".ts", ".tsx", ".mjs", ".js"]) {
      const candidate = raw + ext;
      if (existsSync(candidate) && !candidate.endsWith("/")) {
        return { url: pathToFileURL(candidate).href, shortCircuit: true };
      }
    }
  }
  return nextResolve(specifier, context);
}

export function loadSync(url, context, nextLoad) {
  if (url.startsWith("mock://local/")) {
    const name = decodeURIComponent(url.slice("mock://local/".length));
    return { format: "module", source: MOCKS[name], shortCircuit: true };
  }
  if (url.endsWith(".ts") || url.endsWith(".tsx")) {
    const filename = fileURLToPath(url);
    const source = readFileSync(filename, "utf8");
    const out = ts.transpileModule(source, {
      fileName: filename,
      compilerOptions: {
        module: ts.ModuleKind.ESNext,
        target: ts.ScriptTarget.ES2022,
        jsx: ts.JsxEmit.ReactJSX,
        esModuleInterop: true,
      },
    });
    return { format: "module", source: out.outputText, shortCircuit: true };
  }
  return nextLoad(url, context);
}

export async function resolve(specifier, context, nextResolve) {
  return resolveSync(specifier, context, nextResolve);
}

export async function load(url, context, nextLoad) {
  return loadSync(url, context, nextLoad);
}
