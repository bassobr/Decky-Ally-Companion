import module from "node:module";
import { loadSync, resolveSync } from "./loader.mjs";

if (typeof module.registerHooks === "function") {
  module.registerHooks({ resolve: resolveSync, load: loadSync });
} else {
  module.register("./loader.mjs", import.meta.url);
}
