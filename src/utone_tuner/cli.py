"""Command line: ``utone-tuner check | devices | tune | apply``."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from soundcraft_api.autostart import AutostartError, ensure_server
from soundcraft_api.client import ApiError, Client

from .config import Profile


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="utone-tuner", description="PA の周波数特性を測定し、Ui12 の GEQ で補正する")
    p.add_argument("--profile", type=Path, default=Path("venue.toml"), help="会場プロファイル (TOML)")
    p.add_argument("--api-url", help="soundcraft-api の URL (env SOUNDCRAFT_API_URL)")
    p.add_argument("--log-level", default="INFO")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="API、オーディオデバイス、プロファイルを確認する")
    sub.add_parser("devices", help="オーディオデバイスを一覧する")

    t = sub.add_parser("tune", help="1 つの出力を補正する")
    t.add_argument("--output", required=True, help="プロファイルの出力名")
    t.add_argument("--positions", type=int, default=1, help="マイク位置の数 (平均する)")
    t.add_argument("--results", type=Path, default=Path("results"))

    a = sub.add_parser("apply", help="保存したゲインをもう一度反映する")
    a.add_argument("gains", type=Path, help="results/<run>/gains.json")

    g = sub.add_parser("gui", help="GUI を起動してブラウザで開く")
    g.add_argument("--host", default="127.0.0.1", help="待ち受けアドレス")
    g.add_argument("--port", type=int, default=8765)
    g.add_argument("--no-browser", action="store_true", help="ブラウザを開かない")
    g.add_argument("--results", type=Path, default=Path("results"))
    return p


def _audio(profile: Profile):  # noqa: ANN202
    from .audio import SoundDeviceIO

    return SoundDeviceIO(profile.audio.device, profile.audio.samplerate)


def _prompt(index: int, total: int) -> None:
    input(f"マイクを位置 {index + 1}/{total} に置いて Enter を押してください: ")


def cmd_check(args: argparse.Namespace, api: Client) -> int:
    ok = True
    try:
        health = api.healthz()
        print(f"soundcraft-api: {api.url} (mixer: {health.get('mixer')}, synced: {health.get('synced')})")
        ok &= bool(health.get("ok"))
    except Exception as exc:  # noqa: BLE001
        print(f"soundcraft-api: {api.url} に接続できません: {exc}")
        ok = False
    try:
        profile = Profile.load(args.profile)
        print(f"プロファイル: {args.profile} (出力: {', '.join(o.name for o in profile.outputs)})")
    except Exception as exc:  # noqa: BLE001
        print(f"プロファイル: {args.profile} を読めません: {exc}")
        return 1
    try:
        audio = _audio(profile)
        print(f"オーディオ: {audio.name} ({audio.max_inputs} in)")
    except Exception as exc:  # noqa: BLE001
        print(f"オーディオ: {exc}")
        ok = False
    return 0 if ok else 1


def cmd_tune(args: argparse.Namespace, api: Client) -> int:
    from . import report
    from .session import Tuner

    profile = Profile.load(args.profile)
    tuner = Tuner(api, _audio(profile), profile, prompt=_prompt)
    result = tuner.tune(args.output, positions=args.positions)
    path = report.save(result, args.results)
    best = result.best
    after = f"{best.rms_db:.1f}" if best else "-"
    print(f"目標からのずれ: 補正前 {result.before_rms_db:.1f} dB → 補正後 {after} dB RMS")
    print("新しい GEQ を残しました" if result.kept else "元の GEQ に戻しました")
    print(f"結果: {path}")
    for e in result.restore_errors:
        print(f"元に戻せなかった設定: {e}", file=sys.stderr)
    return 0 if not result.restore_errors else 1


def cmd_apply(args: argparse.Namespace, api: Client) -> int:
    data = json.loads(args.gains.read_text())
    res = api.set_geq(data["geq"], data["gains_db"])
    print(f"{data['output']} ({data['geq']}) に反映しています。ブーストはゆっくり上がります")
    api.wait_fades(timeout=120)
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_gui(args: argparse.Namespace, api: Client) -> int:
    import threading
    import webbrowser

    import uvicorn

    from .gui import build_app

    profile = Profile.load(args.profile)
    server: uvicorn.Server | None = None

    def shutdown() -> None:
        if server is not None:
            server.should_exit = True

    app = build_app(
        profile,
        lambda: _audio(profile),
        api_url=api.url,
        results_dir=args.results,
        shutdown=shutdown,
        shutdown_token=os.environ.get("UTONE_TUNER_SHUTDOWN_TOKEN"),
    )
    host = "localhost" if args.host in ("127.0.0.1", "0.0.0.0", "::") else args.host
    url = f"http://{host}:{args.port}/"
    print(f"GUI: {url} (Ctrl+C で終了)")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    server = uvicorn.Server(
        uvicorn.Config(app, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=5)
    )
    server.run()
    return 0


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.command == "devices":
        from .audio import AudioDeviceError, list_devices

        try:
            print("\n".join(list_devices()))
        except AudioDeviceError as exc:
            sys.exit(str(exc))
        return
    commands = {"check": cmd_check, "tune": cmd_tune, "apply": cmd_apply, "gui": cmd_gui}
    try:
        ensure_server(args.api_url)  # start soundcraft-api on this computer if nothing answers
    except AutostartError as exc:
        sys.exit(str(exc))
    with Client(args.api_url) as api:
        try:
            code = commands[args.command](args, api)
        except ApiError as exc:
            print(f"soundcraft-api がエラーを返しました: {exc.message}", file=sys.stderr)
            code = 1
        except (KeyError, RuntimeError, FileNotFoundError) as exc:
            print(str(exc), file=sys.stderr)
            code = 1
        except KeyboardInterrupt:
            print("中止しました", file=sys.stderr)
            code = 130
    sys.exit(code)


if __name__ == "__main__":
    main()
