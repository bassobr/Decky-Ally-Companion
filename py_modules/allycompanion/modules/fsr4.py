"""AMD FSR 4 upgrade for compatible DX12 games (FSR 3.1+) on RDNA 3.5 handhelds.

Everything that touches the user's home, Steam libraries or AMD's servers runs in `allyfsr4.worker`
with the system Python (`/usr/bin/python3`, which includes `lzma`) as the Decky user, mirroring the
speaker DSP worker architecture.

While FSR4 Injector is installed, this module stays passive (conflicts.py) and imports the already
downloaded `amdxcffx64.dll` on takeover so the user does not have to download it again.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from allyfsr4 import gpu as fsr4_gpu
from allyfsr4 import install as fsr4_install
from allyfsr4 import paths as fsr4_paths
from allyfsr4.constants import EULA_URL, RECIPE

from .. import paths, safefs, userfs
from ..log import logger
from ..module import Module, cancel_task, spawn
from ..util import _drop_kwargs, user_env

APP_ID = re.compile(r"^\d{1,20}$")
LEGACY_PLUGIN = "FSR4 Injector"


class WorkerError(RuntimeError):
    def __init__(self, message: str, cancelled: bool = False):
        super().__init__(message)
        self.cancelled = cancelled


def worker_env() -> Dict[str, str]:
    return user_env({
        "PYTHONPATH": os.path.join(paths.PLUGIN_DIR, "py_modules"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "DECKY_USER_HOME": paths.HOME,
        "DECKY_USER": paths.USER,
        "ALLYCOMPANION_PLUGIN_DIR": paths.PLUGIN_DIR,
        "DECKY_PLUGIN_RUNTIME_DIR": paths.RUNTIME_DIR,
        "DECKY_PLUGIN_LOG_DIR": paths.LOG_DIR,
    })


class Worker:
    """`allyfsr4.worker` calls: JSON lines in, progress callback, result or WorkerError."""

    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self._procs: Set[subprocess.Popen] = set()
        self._tagged: Dict[str, subprocess.Popen] = {}
        self._lock = threading.Lock()

    def run(self, args: List[str], progress: Optional[Callable[[Dict[str, Any]], None]] = None,
            timeout: float = 2400) -> Any:
        cmd = [fsr4_paths.SYSTEM_PYTHON, "-m", "allyfsr4.worker", *args]
        tag = args[0] if args else None
        with self._lock:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    env=worker_env(), cwd=paths.PLUGIN_DIR, **_drop_kwargs())  # type: ignore[arg-type]
            self.proc = proc
            self._procs.add(proc)
            if tag:
                self._tagged[tag] = proc
        result: Any = None
        error: Optional[WorkerError] = None
        tail: List[str] = []

        def drain() -> None:
            assert proc.stderr is not None
            for err_line in proc.stderr:
                tail.append(err_line.rstrip())
                del tail[:-20]

        reader = threading.Thread(target=drain, name="allyfsr4-worker-stderr", daemon=True)
        reader.start()
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                kind = msg.pop("type", None)
                if kind == "progress" and progress:
                    progress(msg)
                elif kind == "result":
                    result = msg.get("data")
                elif kind == "error":
                    error = WorkerError(str(msg.get("error")), bool(msg.get("cancelled")))
            proc.wait()
            reader.join(timeout=5)
        finally:
            timer.cancel()
            with self._lock:
                self._procs.discard(proc)
                if self.proc is proc:
                    self.proc = None
                if tag and self._tagged.get(tag) is proc:
                    self._tagged.pop(tag, None)
        if error:
            raise error
        if proc.returncode != 0:
            raise WorkerError(f"worker {args[0]} failed (rc={proc.returncode}): {' | '.join(tail[-3:])}")
        return result

    def terminate(self, tag: Optional[str] = None) -> None:
        with self._lock:
            p = self._tagged.get(tag) if tag else self.proc
        if p and p.poll() is None:
            p.terminate()

    def terminate_all(self) -> List[subprocess.Popen]:
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            if p.poll() is None:
                p.terminate()
        return procs

    def stop_all(self, grace: float = 5.0) -> None:
        procs = self.terminate_all()
        for p in procs:
            try:
                p.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


class Fsr4(Module):
    id = "fsr4"
    title = "AMD FSR 4"
    toggle = False
    defaults: Dict[str, Any] = {"watermark": False, "autoLaunchOptions": True, "sessionToast": True}

    def __init__(self) -> None:
        super().__init__()
        self.worker = Worker()
        self._gpu: Optional[Dict[str, Any]] = None
        self._gpu_checked = False
        self._dll_ready = False
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._games: List[Dict[str, Any]] = []
        self._scanned = False
        self._fetch_task: Optional[asyncio.Task] = None
        self._scan_task: Optional[asyncio.Task] = None
        self._session_tasks: Set[asyncio.Task] = set()
        self._fetch_running = False
        self._fetch_last: Optional[Dict[str, Any]] = None
        self._fetch_run_id = 0
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running_session: Optional[Tuple[str, float]] = None

    def normalize(self, cfg: Dict[str, Any]) -> None:
        for k in ("watermark", "autoLaunchOptions", "sessionToast"):
            cfg[k] = bool(cfg.get(k, self.defaults[k]))

    def set_options(self, opts: Dict[str, Any]) -> bool:
        updates = {k: bool(opts[k]) for k in ("watermark", "autoLaunchOptions", "sessionToast") if k in opts}
        if updates:
            self.update_cfg(updates)
        return False

    def gpu(self) -> Optional[Dict[str, Any]]:
        if not self._gpu_checked:
            self._gpu = fsr4_gpu.detect()
            self._gpu_checked = True
        return self._gpu

    def supported(self) -> Tuple[bool, str]:
        g = self.gpu()
        if not g:
            return False, "no AMD GPU detected"
        if not g.get("model"):
            return False, f"AMD's FSR 4 library has no model for {g.get('arch', 'this GPU')}"
        if not os.path.isfile(fsr4_paths.SHIM_PATH):
            return False, "amdxc64.dll shim missing from the plugin (bin/amdxc64.dll)"
        return True, ""

    def actions(self):
        return {
            "fetch_dll": self.fetch_dll,
            "cancel_fetch": self.cancel_fetch,
            "scan": self.scan,
            "enable_game": self.enable_game,
            "disable_game": self.disable_game,
            "save_launch_options": self.save_launch_options,
            "repair_all": self.repair_all,
            "restore_all": self.restore_all,
        }

    # ------------------------------------------------------------- state
    def _merged_games(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        for g in self._games:
            appid = str(g["appId"])
            seen.add(appid)
            entry = self._entries.get(appid)
            out.append({
                **g,
                "enabled": entry is not None,
                "verdict": entry["verdict"] if entry else "unknown",
                "reason": entry["reason"] if entry else "",
                "activeModel": entry.get("activeModel") if entry else None,
                "provider": entry.get("provider") if entry else None,
                "managed": entry.get("managed", True) if entry else True,
                "missing": entry.get("missing", []) if entry else [],
            })
        # Also list enabled manifest entries whose folder was not caught by the current scan (e.g. SD card unmounted)
        for appid, entry in sorted(self._entries.items()):
            if appid in seen:
                continue
            out.append({
                "appId": appid,
                "name": appid,
                "targetDir": entry["targetDir"],
                "ffxDll": None,
                "anticheat": False,
                "ffxByAmd": True,
                "nonSteam": False,
                "enabled": True,
                "verdict": entry["verdict"],
                "reason": entry["reason"],
                "activeModel": entry.get("activeModel"),
                "provider": entry.get("provider"),
                "managed": entry.get("managed", True),
                "missing": entry.get("missing", []),
            })
        return out

    def details(self) -> Dict[str, Any]:
        return {
            "gpu": self.gpu(),
            "dllReady": self._dll_ready,
            "shimReady": os.path.isfile(fsr4_paths.SHIM_PATH),
            "fetching": self._fetch_running,
            "fetchLast": self._fetch_last,
            "recipe": {
                "driver": RECIPE["driver"],
                "fsr": RECIPE["fsr"],
                "fileVersion": RECIPE["file_version"],
                "downloadMb": round(RECIPE["packed_size"] / 1e6, 1),
            },
            "eulaUrl": EULA_URL,
            "watermark": bool(self.cfg.get("watermark", False)),
            "autoLaunchOptions": bool(self.cfg.get("autoLaunchOptions", True)),
            "sessionToast": bool(self.cfg.get("sessionToast", True)),
            "copyOptions": {
                "plain": fsr4_install.launch_prefix(False) + " %command%",
                "watermark": fsr4_install.launch_prefix(True) + " %command%",
            },
            "scanned": self._scanned,
            "games": self._merged_games(),
            "enabledCount": len(self._entries),
        }

    def refine(self, state: str, message: str, details: Dict[str, Any]) -> Tuple[str, str]:
        if state == "error":
            return state, message
        if self._fetch_running:
            return "info", (self._fetch_last or {}).get("message", "Downloading AMD FSR 4 library…")
        if not self._dll_ready:
            return "info", "AMD FSR 4 library not downloaded yet"
        n = len(self._entries)
        g = details.get("gpu") or {}
        model = g.get("modelName") or g.get("model") or "FSR 4"
        return "info", f"{model} · {n} {'game' if n == 1 else 'games'} enabled"

    # ------------------------------------------------------------- lifecycle
    async def prepare(self, blocked_by: Optional[str]) -> None:
        """Import a verified amdxcffx64.dll (and manifest once FSR4 Injector is gone)."""
        args = ["import-legacy"] + ([] if blocked_by == LEGACY_PLUGIN else ["--with-manifest"])
        try:
            res = await asyncio.to_thread(self.worker.run, args, None, 120)
            if res and res.get("imported"):
                logger.info("[fsr4] imported from %s: %s", LEGACY_PLUGIN, ", ".join(res["imported"]))
        except WorkerError as e:
            logger.warning("[fsr4] legacy import failed: %s", e)

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        await self._refresh_state()
        self._scan_task = asyncio.get_running_loop().create_task(self._initial_scan())

    async def _initial_scan(self) -> None:
        if self.blocked_by():
            return
        try:
            await self.scan()
            if not self.blocked_by():
                await self.notify()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning("[fsr4] initial scan failed: %s", e)

    async def stop(self) -> None:
        await cancel_task(self._scan_task)
        self._scan_task = None
        for t in list(self._session_tasks):
            await cancel_task(t)
        self._session_tasks.clear()
        await asyncio.to_thread(self.worker.stop_all)
        await cancel_task(self._fetch_task)
        self._fetch_task = None

    def unload(self) -> None:
        self.worker.terminate_all()

    async def uninstall(self) -> None:
        """Remove unmodified FSR 4 files placed in game directories before cleanup deletes manifest.json."""
        if self.blocked_by():
            return
        await asyncio.to_thread(self._cleanup_placed_files)

    @staticmethod
    def _cleanup_placed_files() -> None:
        manifest = safefs.read_json(fsr4_paths.MANIFEST_PATH, {})
        if not isinstance(manifest, dict):
            return
        removed = 0
        for appid, entry in manifest.items():
            if not isinstance(entry, dict):
                continue
            target_dir = entry.get("target_dir")
            files = entry.get("files")
            if not isinstance(target_dir, str) or not target_dir or not isinstance(files, dict):
                continue
            for name, expected_hash in files.items():
                if not isinstance(name, str) or os.sep in name or "/" in name or name in ("", ".", ".."):
                    continue
                fpath = os.path.join(target_dir, name)
                try:
                    if expected_hash and safefs.sha256(fpath, 128 << 20) != str(expected_hash).lower():
                        logger.info("[fsr4] uninstall: keeping modified %s for app %s", name, appid)
                        continue
                    userfs.remove(fpath)
                    removed += 1
                except FileNotFoundError:
                    continue
                except OSError as e:
                    logger.warning("[fsr4] uninstall: could not remove %s: %s", fpath, e)
            # Also remove our status file if present
            try:
                userfs.remove(os.path.join(target_dir, "fsr4injector.status.json"))
            except OSError:
                pass
        if removed:
            logger.info("[fsr4] uninstall: removed %d placed FSR 4 file(s)", removed)

    async def _refresh_state(self) -> None:
        res = await asyncio.to_thread(self.worker.run, ["state"], None, 60)
        if isinstance(res, dict):
            self._dll_ready = bool(res.get("dllReady"))
            self._entries = res.get("entries") or {}

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        prev = self._running_session
        if prev and prev[0] != app_id:
            prev_id, started = prev
            self._running_session = None
            task = asyncio.get_running_loop().create_task(self._after_session(prev_id, started))
            self._session_tasks.add(task)
            task.add_done_callback(self._session_tasks.discard)
        if app_id and app_id in self._entries:
            self._running_session = (app_id, time.time())

    async def _after_session(self, app_id: str, started: float) -> None:
        await asyncio.sleep(0.6)
        if self.blocked_by():
            return
        try:
            res = await asyncio.to_thread(
                self.worker.run, ["check-session", app_id, "--session-start", str(started)], None, 30
            )
            if self.blocked_by():
                return
            await self._refresh_state()
            await self.notify()
            if (
                self.ctx
                and self.cfg.get("sessionToast", True)
                and isinstance(res, dict)
                and res.get("enabled")
                and res.get("verdict") in ("ok", "failed")
            ):
                await self.ctx.emit("fsr4_session", {
                    "appId": app_id,
                    "verdict": res["verdict"],
                    "reason": res.get("reason", ""),
                    "activeModel": res.get("activeModel"),
                    "provider": res.get("provider"),
                })
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning("[fsr4] session check failed for %s: %s", app_id, e)

    # ------------------------------------------------------------- actions
    def _emit_progress(self, payload: Dict[str, Any]) -> None:
        if self._loop and self.ctx:
            self._loop.call_soon_threadsafe(lambda: spawn(self.ctx.emit("fsr4_progress", payload)))  # type: ignore[union-attr]

    async def fetch_dll(self) -> Dict[str, Any]:
        if self._fetch_running:
            return {"started": False, "reason": "already running"}
        self._loop = asyncio.get_running_loop()
        self._fetch_run_id += 1
        run_id = self._fetch_run_id
        self._fetch_last = {"status": "running", "percent": 0.0, "message": "Starting download…"}

        def on_progress(ev: Dict[str, Any]) -> None:
            if run_id != self._fetch_run_id or not self._fetch_running:
                return
            self._fetch_last = {"status": "running", "percent": ev.get("percent", 0.0), "message": ev.get("message", "")}
            self._emit_progress(self._fetch_last)

        async def runner() -> None:
            ev: Dict[str, Any] = {"status": "cancelled", "percent": 0.0, "message": "Download cancelled"}
            try:
                await asyncio.to_thread(self.worker.run, ["fetch-dll"], on_progress, 2400)
                await self._refresh_state()
                ev = {"status": "done", "percent": 100.0, "message": f"AMD FSR {RECIPE['fsr']} ready"}
            except WorkerError as e:
                ev = {
                    "status": "cancelled" if e.cancelled else "error",
                    "percent": (self._fetch_last or {}).get("percent", 0.0),
                    "message": str(e),
                }
                if not e.cancelled:
                    logger.error("[fsr4] DLL download failed: %s", e)
            finally:
                self._fetch_running = False
                self._fetch_last = ev
                self._emit_progress(ev)
            await self.notify()

        self._fetch_running = True
        self._fetch_task = self._loop.create_task(runner())
        return {"started": True}

    async def cancel_fetch(self) -> None:
        self.worker.terminate("fetch-dll")

    async def scan(self) -> Dict[str, Any]:
        async with self._lock:
            res = await asyncio.to_thread(self.worker.run, ["scan"], None, 180)
            self._games = (res or {}).get("games") or []
            self._scanned = True
            await self._refresh_state()
        return {"count": len(self._games)}

    def _allowed_target_dir(self, app_id: str, target_dir: str) -> str:
        """Accept only a target directory discovered by `scan()` or already in the manifest."""
        for g in self._games:
            if str(g.get("appId")) == app_id and g.get("targetDir") == target_dir:
                return target_dir
        entry = self._entries.get(app_id)
        if entry and entry.get("targetDir") == target_dir:
            return target_dir
        raise ValueError(f"target directory for app {app_id} is not in the scanned library; scan games first")

    async def enable_game(self, appId: str, targetDir: str, launchOptions: str = "") -> Dict[str, Any]:  # noqa: N803
        app_id = str(appId)
        if not APP_ID.match(app_id):
            raise ValueError(f"unexpected app id {appId!r}")
        if not isinstance(targetDir, str) or not targetDir:
            raise ValueError("targetDir is required")
        async with self._lock:
            if not self._scanned:
                res = await asyncio.to_thread(self.worker.run, ["scan"], None, 180)
                self._games = (res or {}).get("games") or []
                self._scanned = True
            safe_dir = self._allowed_target_dir(app_id, targetDir)
            args = ["enable", f"--launch-options={launchOptions or ''}"]
            if self.cfg.get("watermark", False):
                args.append("--watermark")
            if not self.cfg.get("autoLaunchOptions", True):
                args.append("--unmanaged")
            args.extend(["--", app_id, safe_dir])
            out = await asyncio.to_thread(self.worker.run, args, None, 120)
            await self._refresh_state()
        return {"launchOptions": (out or {}).get("launchOptions", "")}

    async def disable_game(self, appId: str, launchOptions: str = "") -> Dict[str, Any]:  # noqa: N803
        app_id = str(appId)
        if not APP_ID.match(app_id):
            raise ValueError(f"unexpected app id {appId!r}")
        async with self._lock:
            out = await asyncio.to_thread(
                self.worker.run, ["disable", f"--launch-options={launchOptions or ''}", "--", app_id], None, 60
            )
            await self._refresh_state()
        return {"launchOptions": (out or {}).get("launchOptions", ""), "kept": (out or {}).get("kept", [])}

    async def save_launch_options(self, appId: str, options: str = "") -> Dict[str, Any]:  # noqa: N803
        app_id = str(appId)
        if not APP_ID.match(app_id):
            raise ValueError(f"unexpected app id {appId!r}")
        async with self._lock:
            await asyncio.to_thread(
                self.worker.run, ["save-launch-options", f"--options={options or ''}", "--", app_id], None, 30
            )
            await self._refresh_state()
        return {"ok": True}

    async def repair_all(self) -> Dict[str, Any]:
        async with self._lock:
            out = await asyncio.to_thread(self.worker.run, ["repair-all"], None, 180)
            await self._refresh_state()
        return out or {"repaired": [], "failed": {}}

    async def restore_all(self, currentOptions: Optional[Dict[str, str]] = None) -> Dict[str, Any]:  # noqa: N803
        args = ["restore-all"]
        if isinstance(currentOptions, dict) and currentOptions:
            clean_map = {str(k): str(v) for k, v in currentOptions.items()
                         if APP_ID.match(str(k)) and isinstance(v, str)}
            if clean_map:
                args.append(f"--current-options-json={json.dumps(clean_map)}")
        async with self._lock:
            out = await asyncio.to_thread(self.worker.run, args, None, 180)
            await self._refresh_state()
        return out or {"restored": {}, "kept": {}}
