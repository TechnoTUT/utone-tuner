"""Save a run: gains, responses, a before/after graph, and files REW can import."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
from soundcraft_api.core.converters import GEQ_FREQUENCIES

from .session import TuneResult
from .signals import Response


def run_dir(root: Path, output_name: str, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in output_name)
    path = root / f"{stamp}-{safe}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_rew(path: Path, response: Response, title: str) -> None:
    """Text format REW imports as a frequency response: frequency, dB, phase."""
    lines = [f"* {title}", "* Freq(Hz) SPL(dB) Phase(degrees)"]
    lines += [f"{f:.3f} {db:.3f} 0" for f, db in zip(response.freqs, response.db, strict=True)]
    path.write_text("\n".join(lines) + "\n")


def save(result: TuneResult, root: Path) -> Path:
    out = result.output
    d = run_dir(root, out.name)
    target = out.target_curve()
    best = result.best
    after = best.measured if best else None
    final = best.gains_db if (best and result.kept) else result.old_geq_db

    summary = {
        "output": out.name,
        "geq": out.geq,
        "gains_db": final,
        "kept": result.kept,
        "old_gains_db": result.old_geq_db,
        "band_hz": list(GEQ_FREQUENCIES),
        "level_dbfs": result.level_dbfs,
        "snr_db": round(result.snr_db, 1),
        "rms_before_db": round(result.before_rms_db, 2),
        "rms_after_db": round(best.rms_db, 2) if best else None,
        "iterations": [{"gains_db": it.gains_db, "rms_db": round(it.rms_db, 2)} for it in result.iterations],
        "geq_model": result.model_source,
        "target": target.__dict__,
        "restore_errors": result.restore_errors,
    }
    (d / "gains.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))

    f = result.before.freqs
    cols = {"freq_hz": f, "before_db": result.before.db, "target_db": target.curve(f), "noise_db": result.noise.db}
    if after is not None and best is not None:
        cols["after_db"] = after.db
        cols["predicted_db"] = best.predicted.db
    header = ",".join(cols)
    np.savetxt(d / "responses.csv", np.column_stack(list(cols.values())), delimiter=",", header=header, comments="")

    write_rew(d / "before.txt", result.before, f"{out.name} before")
    if after is not None:
        write_rew(d / "after.txt", after, f"{out.name} after")
    plot(result, d / "plot.png")
    return d


def plot(result: TuneResult, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    target = result.output.target_curve()
    f = result.before.freqs
    w = target.weight(f) > 0
    offset = float(np.mean((result.before.db - target.curve(f))[w]))
    fig, (ax, bx) = plt.subplots(2, 1, figsize=(10, 7), height_ratios=[3, 1.4])
    ax.semilogx(f, target.curve(f) + offset, "k--", lw=1, label="target")
    ax.semilogx(f, result.before.db, color="0.6", label=f"before ({result.before_rms_db:.1f} dB RMS)")
    best = result.best
    if best is not None:
        ax.semilogx(f, best.measured.db, color="C0", label=f"after ({best.rms_db:.1f} dB RMS)")
    ax.semilogx(f, result.noise.db, color="C3", lw=0.8, alpha=0.6, label="noise")
    ax.set_xlim(20, 20000)
    ax.set_ylim(offset - 30, offset + 15)
    ax.set_ylabel("dB")
    ax.set_title(result.output.name)
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(loc="lower center", ncol=4, fontsize=8)
    if best is not None:
        bx.bar(range(len(GEQ_FREQUENCIES)), best.gains_db, color="C0")
        bx.set_xticks(range(len(GEQ_FREQUENCIES)), [str(h) for h in GEQ_FREQUENCIES], rotation=90, fontsize=7)
        bx.set_ylabel("GEQ dB")
        bx.axhline(0, color="k", lw=0.5)
        bx.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
