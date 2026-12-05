"""Web GUI: start and stop a tuning run from the browser, and watch the responses and the GEQ live.

The browser talks only to this server. This server is a client of soundcraft-api: it runs ``Tuner`` in a thread
and follows the GEQ of every output in the profile through the ``state`` stream.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from soundcraft_api.client import AsyncClient, Client
from soundcraft_api.core.converters import GEQ_FREQUENCIES

from .audio import AudioIO
from .config import Profile
from .geq_model import GeqModel
from .optimize import deviation_rms
from .session import Cancelled, Tuner
from .signals import Response, log_grid

log = logging.getLogger(__name__)

# frequencies of the GEQ curves sent to the browser
GRID = log_grid(per_octave=24)
HEALTH_POLL_SEC = 3.0
RECONNECT_SEC = 3.0
DEFAULT_WEB_DIR = Path(__file__).resolve().parents[2] / "web" / "dist"

_AUX_PATH = re.compile(r"^a\.(\d+)\.eq\.")


def geq_target_of(path: str) -> str | None:
    """GEQ target ("master", "aux1", ...) that a mixer state path belongs to, or None."""
    if path.startswith("m.eq."):
        return "master"
    m = _AUX_PATH.match(path)
    return f"aux{int(m.group(1)) + 1}" if m else None


def _round(values: Any, digits: int = 2) -> list[float]:
    return [round(float(v), digits) for v in values]


def response_json(r: Response) -> dict[str, list[float]]:
    return {"freqs": _round(r.freqs, 1), "db": _round(r.db)}


class Hub:
    """Fans messages out to every connected browser. ``publish`` may be called from any thread."""

    def __init__(self) -> None:
        self.queues: set[asyncio.Queue[dict[str, Any]]] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def publish(self, type_: str, data: Any) -> None:
        if self.loop is None or self.loop.is_closed():
            return
        msg = {"type": type_, "data": data}
        with contextlib.suppress(RuntimeError):  # the loop is shutting down
            self.loop.call_soon_threadsafe(self._put, msg)

    def _put(self, msg: dict[str, Any]) -> None:
        for q in self.queues:
            q.put_nowait(msg)


def idle_run() -> dict[str, Any]:
    return {
        "status": "idle",  # idle, running, waiting (for the mic), done, cancelled, error
        "output": None,
        "geq": None,
        "positions": 1,
        "step": None,
        "iteration": None,
        "position": None,
        "prompt": None,  # {"index": 0, "total": 3} while waiting for the mic
        "level_dbfs": None,
        "snr_db": None,
        "before_rms_db": None,
        "after_rms_db": None,
        "applied_gains_db": None,  # gains the run wrote last
        "kept": None,
        "error": None,
        "result_dir": None,
        "started_at": None,
        "finished_at": None,
    }


def empty_responses() -> dict[str, Any]:
    return {"noise": None, "before": None, "target": None, "iterations": []}


class GuiState:
    """Everything the browser shows. Guarded by ``lock``; every change is also published to the hub."""

    def __init__(self, profile: Profile, hub: Hub) -> None:
        self.profile = profile
        self.hub = hub
        self.lock = threading.Lock()
        self.api: dict[str, Any] = {"connected": False, "url": None, "mixer": None, "synced": False, "error": None}
        self.geq: dict[str, dict[str, Any]] = {}
        self.run = idle_run()
        self.responses = empty_responses()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return copy.deepcopy(
                {
                    "outputs": [{"name": o.name, "geq": o.geq, "target": o.target} for o in self.profile.outputs],
                    "bands_hz": list(GEQ_FREQUENCIES),
                    "grid_hz": _round(GRID, 1),
                    "api": self.api,
                    "geq": self.geq,
                    "run": self.run,
                    "responses": self.responses,
                }
            )

    def update_run(self, **changes: Any) -> None:
        with self.lock:
            self.run.update(changes)
            data = copy.deepcopy(self.run)
        self.hub.publish("run", data)

    def set_api(self, **changes: Any) -> None:
        with self.lock:
            if all(self.api.get(k) == v for k, v in changes.items()):
                return
            self.api.update(changes)
            data = dict(self.api)
        self.hub.publish("api", data)

    def set_geq(self, target: str, data: dict[str, Any]) -> None:
        with self.lock:
            self.geq[target] = data
        self.hub.publish("geq", data)

    def set_response(self, kind: str, data: Any) -> None:
        """``kind`` is noise, before or target (``data`` is the response), or iteration (``data`` is a dict)."""
        with self.lock:
            if kind == "iteration":
                its = self.responses["iterations"]
                found = next((it for it in its if it["iteration"] == data["iteration"]), None)
                if found is None:
                    its.append(dict(data))
                else:
                    found.update(data)
                data = copy.deepcopy(found or its[-1])
            else:
                self.responses[kind] = data
        self.hub.publish("response", {"kind": kind, "data": data})


class Busy(RuntimeError):
    pass


class TuneRunner:
    """Runs one ``Tuner.tune`` at a time in a thread and turns its events into ``GuiState`` changes."""

    def __init__(
        self,
        state: GuiState,
        make_api: Callable[[], Client],
        make_audio: Callable[[], AudioIO],
        results_dir: Path,
    ) -> None:
        self.state = state
        self.profile = state.profile
        self.make_api = make_api
        self.make_audio = make_audio
        self.results_dir = results_dir
        self.cancel = threading.Event()
        self.proceed_event = threading.Event()
        self.thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self, output: str, positions: int) -> None:
        out = self.profile.output(output)  # KeyError for an unknown output
        with self._lock:
            if self.running:
                raise Busy("tune が実行中です")
            self.cancel.clear()
            self.proceed_event.clear()
            with self.state.lock:
                self.state.responses = empty_responses()
            self.state.hub.publish("responses", empty_responses())
            run = idle_run()
            run.update(status="running", output=out.name, geq=out.geq, positions=positions, started_at=time.time())
            with self.state.lock:
                self.state.run = run
            self.state.update_run()
            self.thread = threading.Thread(target=self._run, args=(out.name, positions), daemon=True)
            self.thread.start()

    def stop(self) -> None:
        self.cancel.set()
        self.proceed_event.set()

    def proceed(self) -> None:
        self.proceed_event.set()

    def join(self, timeout: float | None = None) -> None:
        if self.thread is not None:
            self.thread.join(timeout)

    def _prompt(self, index: int, total: int) -> None:
        self.state.update_run(status="waiting", prompt={"index": index, "total": total})
        self.proceed_event.wait()
        self.proceed_event.clear()
        self.state.update_run(status="running", prompt=None)

    def _notify(self, event: str, data: dict[str, Any]) -> None:
        st = self.state
        if event == "step":
            st.update_run(
                step=data["step"], iteration=data.get("iteration", st.run["iteration"]), position=data.get("position")
            )
        elif event == "noise":
            st.set_response("noise", response_json(data["response"]))
        elif event == "level":
            st.update_run(level_dbfs=data["level_dbfs"], snr_db=round(data["snr_db"], 1))
        elif event == "before":
            r: Response = data["response"]
            target = self.profile.output(st.run["output"]).target_curve()
            _, offset = deviation_rms(r, target)
            st.set_response("before", response_json(r))
            st.set_response("target", response_json(Response(r.freqs, target.curve(r.freqs) + offset)))
            st.update_run(before_rms_db=round(data["rms_db"], 2))
        elif event == "apply":
            st.update_run(applied_gains_db=list(data["gains_db"]))
            st.set_response(
                "iteration",
                {
                    "iteration": data["iteration"],
                    "gains_db": list(data["gains_db"]),
                    "predicted": response_json(data["predicted"]),
                },
            )
        elif event == "iteration":
            rms = round(data["rms_db"], 2)
            st.set_response(
                "iteration",
                {"iteration": data["iteration"], "measured": response_json(data["measured"]), "rms_db": rms},
            )
            best = st.run["after_rms_db"]
            st.update_run(after_rms_db=rms if best is None else min(best, rms))

    def _run(self, output: str, positions: int) -> None:
        from . import report

        try:
            with self.make_api() as api:
                tuner = Tuner(
                    api, self.make_audio(), self.profile, prompt=self._prompt, notify=self._notify, cancel=self.cancel
                )
                result = tuner.tune(output, positions=positions)
            path = report.save(result, self.results_dir)
            errors = "、".join(result.restore_errors) or None
            self.state.update_run(
                status="done" if not errors else "error",
                kept=result.kept,
                applied_gains_db=None,
                error=f"元に戻せなかった設定: {errors}" if errors else None,
                result_dir=str(path),
            )
        except Cancelled:
            self.state.update_run(status="cancelled", applied_gains_db=None)
        except Exception as exc:  # noqa: BLE001 - shown in the browser
            log.exception("tune に失敗しました")
            message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
            self.state.update_run(status="error", applied_gains_db=None, error=message)
        finally:
            self.state.update_run(step=None, prompt=None, finished_at=time.time())


async def watch_geq(state: GuiState, api_url: str | None) -> None:
    """Keep ``state.geq`` equal to the mixer's GEQs, and ``state.api`` to the soundcraft-api connection."""
    targets = sorted({o.geq for o in state.profile.outputs})
    model = GeqModel.default(GRID)

    async def refresh(api: AsyncClient, target: str) -> None:
        g = await api.get_geq(target)
        gains = [float(b["gain_db"]) for b in g["bands"]]
        curve = model.apply(GRID, np.array(gains))
        state.set_geq(
            target, {"target": target, "gains_db": gains, "bypass": bool(g["bypass"]), "curve_db": _round(curve)}
        )

    while True:
        try:
            async with AsyncClient(api_url) as api:
                state.set_api(url=api.url)
                health = await api.healthz()
                state.set_api(connected=True, mixer=health.get("mixer"), synced=bool(health.get("synced")), error=None)
                for t in targets:
                    await refresh(api, t)
                async with api.stream(["state"], interval=0.1) as messages:
                    async for msg in messages:
                        changed = {geq_target_of(path) for path in msg.get("data", {})}
                        for t in targets:
                            if t in changed:
                                await refresh(api, t)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep retrying
            log.debug("soundcraft-api の GEQ を読めません: %s", exc)
            state.set_api(connected=False, synced=False, error=str(exc) or type(exc).__name__)
        await asyncio.sleep(RECONNECT_SEC)


async def watch_health(state: GuiState, api_url: str | None) -> None:
    """Follow whether soundcraft-api is connected to the mixer."""
    async with AsyncClient(api_url, timeout=HEALTH_POLL_SEC) as api:
        while True:
            try:
                health = await api.healthz()
                state.set_api(connected=True, mixer=health.get("mixer"), synced=bool(health.get("synced")), error=None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                state.set_api(connected=False, synced=False, error=str(exc) or type(exc).__name__)
            await asyncio.sleep(HEALTH_POLL_SEC)


class TuneRequest(BaseModel):
    output: str
    positions: int = Field(1, ge=1, le=16)


def web_dir() -> Path:
    return Path(os.environ.get("UTONE_TUNER_WEB_DIR") or DEFAULT_WEB_DIR)


def build_app(
    profile: Profile,
    make_audio: Callable[[], AudioIO],
    api_url: str | None = None,
    results_dir: Path = Path("results"),
    static_dir: Path | None = None,
    shutdown: Callable[[], None] | None = None,
    shutdown_token: str | None = None,
) -> FastAPI:
    """``shutdown`` stops the web server. With a ``shutdown_token``, ``POST /api/shutdown`` calls it when the request
    carries the token in ``X-Shutdown-Token``. The desktop app uses it to close the server it started."""
    hub = Hub()
    state = GuiState(profile, hub)
    runner = TuneRunner(state, lambda: Client(api_url), make_audio, results_dir)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        hub.loop = asyncio.get_running_loop()
        tasks = [asyncio.create_task(watch_geq(state, api_url)), asyncio.create_task(watch_health(state, api_url))]
        try:
            yield
        finally:
            runner.stop()
            for t in tasks:
                t.cancel()
            for t in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await t
            await asyncio.to_thread(runner.join, 30)

    app = FastAPI(title="utone-tuner", lifespan=lifespan)
    app.state.gui = state
    app.state.runner = runner

    def error(status: int, message: str) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status)

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        return state.snapshot()

    @app.post("/api/tune")
    async def start_tune(body: TuneRequest) -> Any:
        try:
            runner.start(body.output, body.positions)
        except KeyError as exc:
            return error(404, str(exc.args[0]))
        except Busy as exc:
            return error(409, str(exc))
        return {"ok": True}

    @app.post("/api/tune/stop")
    async def stop_tune() -> dict[str, bool]:
        runner.stop()
        return {"ok": True}

    @app.post("/api/tune/continue")
    async def continue_tune() -> dict[str, bool]:
        runner.proceed()
        return {"ok": True}

    @app.post("/api/shutdown")
    async def shutdown_server(request: Request) -> Any:
        if shutdown is None or not shutdown_token:
            return error(404, "Not Found")
        if not secrets.compare_digest(request.headers.get("x-shutdown-token", ""), shutdown_token):
            return error(403, "合言葉が違います")
        runner.stop()
        shutdown()
        return {"ok": True}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        hub.queues.add(queue)

        async def send() -> None:
            await websocket.send_json({"type": "state", "data": state.snapshot()})
            while True:
                await websocket.send_json(await queue.get())

        async def receive() -> None:
            # the browser sends nothing; this notices when it goes away, even while nothing changes
            while True:
                await websocket.receive_text()

        tasks = [asyncio.create_task(send()), asyncio.create_task(receive())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            for t in tasks:
                with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                    await t
            hub.queues.discard(queue)

    static = static_dir or web_dir()
    if (static / "index.html").exists():
        app.mount("/", StaticFiles(directory=static, html=True), name="web")
    else:

        @app.get("/")
        async def no_web() -> PlainTextResponse:
            return PlainTextResponse(
                f"画面がビルドされていません ({static})。"
                "`npm --prefix web ci && npm --prefix web run build` を実行してください",
                status_code=503,
            )

    return app
