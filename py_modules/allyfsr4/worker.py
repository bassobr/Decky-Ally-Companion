"""Worker for everything the FSR 4 module reads/writes in the user's home; runs as the Decky user
with the system Python (`/usr/bin/python3`, which includes `lzma`).

Output is JSON lines: {"type": "progress", ...} while working, then one {"type": "result", "data": ...}
or {"type": "error", "error": ...}.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from typing import Any, Dict

from . import dll, games, gpu, install, paths


def emit(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, default=str) + "\n")
    sys.stdout.flush()


def progress(pct: float, message: str) -> None:
    emit({"type": "progress", "percent": round(pct, 1), "message": message})


def cmd_fetch_dll(_a: Any) -> Any:
    digest = dll.fetch(paths.DLL_PATH, progress=progress)
    return {"sha256": digest, "dllReady": True}


def cmd_scan(_a: Any) -> Any:
    return {"games": games.scan_all(paths.STEAM_ROOT)}


def _require_gpu() -> Dict[str, Any]:
    info = gpu.detect()
    if not info or not info.get("model"):
        raise RuntimeError("No AMD GPU supported by AMD's FSR 4 library was detected")
    return info


def cmd_enable(a: Any) -> Any:
    return install.enable_game(
        a.appid,
        a.target_dir,
        _require_gpu(),
        launch_options=a.launch_options,
        watermark=a.watermark,
        managed=not a.unmanaged,
    )


def cmd_disable(a: Any) -> Any:
    return install.disable_game(a.appid, launch_options=a.launch_options)


def cmd_save_launch_options(a: Any) -> Any:
    opts = a.options_opt if a.options_opt is not None else (a.options or "")
    install.save_launch_options(a.appid, opts)
    return {"ok": True}


def cmd_repair_all(_a: Any) -> Any:
    return install.repair_all(_require_gpu())


def cmd_restore_all(a: Any) -> Any:
    cur_map = None
    if getattr(a, "current_options_json", None):
        try:
            parsed = json.loads(a.current_options_json)
            if isinstance(parsed, dict):
                cur_map = {str(k): str(v) for k, v in parsed.items() if isinstance(v, str)}
        except ValueError:
            cur_map = None
    return install.restore_all(current_options=cur_map)


def cmd_import_legacy(a: Any) -> Any:
    return install.import_legacy(with_manifest=a.with_manifest)


def cmd_state(_a: Any) -> Any:
    manifest = install.load_manifest()
    entries = {}
    for appid, entry in manifest.items():
        st = install.read_status(entry["target_dir"])
        v, reason = install.verdict(st)
        missing = [
            name for name in entry.get("files", {})
            if not os.path.isfile(os.path.join(entry["target_dir"], name))
        ]
        entries[appid] = {
            "targetDir": entry["target_dir"],
            "managed": entry.get("launch_applied") is not None,
            "launchApplied": entry.get("launch_applied"),
            "enabledAt": entry.get("enabled_at"),
            "verdict": v,
            "reason": reason,
            "activeModel": st.get("active") if st else None,
            "provider": st.get("provider") if st else None,
            "missing": missing,
        }
    return {
        "dllReady": dll.is_valid(paths.DLL_PATH),
        "entries": entries,
    }


def cmd_check_session(a: Any) -> Any:
    manifest = install.load_manifest()
    entry = manifest.get(a.appid)
    if not entry:
        return {"enabled": False}
    st = install.read_status(entry["target_dir"])
    v, reason = install.session_verdict(
        st,
        a.session_start,
        launch_options=entry.get("launch_applied") or "",
        managed=entry.get("launch_applied") is not None,
    )
    return {
        "enabled": True,
        "verdict": v,
        "reason": reason,
        "activeModel": st.get("active") if st else None,
        "provider": st.get("provider") if st else None,
    }


def _on_term(_signum: int, _frame: Any) -> None:
    raise dll.Cancelled("cancelled")


def main(argv: Any = None) -> int:
    ap = argparse.ArgumentParser(prog="allyfsr4.worker")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch-dll").set_defaults(fn=cmd_fetch_dll)
    sub.add_parser("scan").set_defaults(fn=cmd_scan)
    s = sub.add_parser("enable")
    s.add_argument("appid")
    s.add_argument("target_dir")
    s.add_argument("--launch-options", default="")
    s.add_argument("--watermark", action="store_true")
    s.add_argument("--unmanaged", action="store_true")
    s.set_defaults(fn=cmd_enable)
    s = sub.add_parser("disable")
    s.add_argument("appid")
    s.add_argument("--launch-options", default="")
    s.set_defaults(fn=cmd_disable)
    s = sub.add_parser("save-launch-options")
    s.add_argument("appid")
    s.add_argument("options", nargs="?", default=None)
    s.add_argument("--options", dest="options_opt", default=None)
    s.set_defaults(fn=cmd_save_launch_options)
    sub.add_parser("repair-all").set_defaults(fn=cmd_repair_all)
    s = sub.add_parser("restore-all")
    s.add_argument("--current-options-json", default="")
    s.set_defaults(fn=cmd_restore_all)
    s = sub.add_parser("import-legacy")
    s.add_argument("--with-manifest", action="store_true")
    s.set_defaults(fn=cmd_import_legacy)
    sub.add_parser("state").set_defaults(fn=cmd_state)
    s = sub.add_parser("check-session")
    s.add_argument("appid")
    s.add_argument("--session-start", type=float, default=0.0)
    s.set_defaults(fn=cmd_check_session)

    a = ap.parse_args(argv)
    signal.signal(signal.SIGTERM, _on_term)
    try:
        paths.ensure_dirs()
        emit({"type": "result", "data": a.fn(a)})
        return 0
    except dll.Cancelled as e:
        emit({"type": "error", "error": str(e), "cancelled": True})
        return 2
    except Exception as e:  # noqa: BLE001
        emit({"type": "error", "error": str(e)})
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
