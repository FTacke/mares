"""``python -m mares.transcription`` -- narrative interviews from intake to player.

    run SERIES [--interview ID ...] [--redo STAGE ...] [--no-wait]
                                    process everything that is not current (resumes interrupted runs)
    status SERIES                   stage table per interview, selection, pending GPU jobs
    collect SERIES [--no-wait]      fetch finished GPU jobs without submitting new ones
    speakers SERIES ID [--set SPEAKER_00=INT ...] [--confirm]
                                    show or change the speaker labels (no GPU, no ASR)
    select SERIES ID [--studio resemble|reuse|original] [--asr original|resemble] --by NAME
                                    choose the released listening version / ASR basis
    render SERIES [--interview ID ...]
                                    regenerate transcript, TXT, Markdown, player, review and
                                    comparison pages from existing results (no GPU)

``--redo`` takes stage groups: prepare, gpu, master, qa, transcript, playback, render.
SERIES is the name of a folder in ``INTAKE:inbox``.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from mares.core.roots import Roots

from . import pipeline, reports
from .state import write_json_atomic

REDO = {"prepare", "gpu", "master", "qa", "transcript", "playback", "render"}


def _speakers(ctx: pipeline.Context, iid: str, assignments: list[str], confirm: bool) -> int:
    path = ctx.folder(iid) / "speakers.json"
    if not path.is_file():
        print(f"{iid}: no speakers.json yet (the transcript stage creates it)")
        return 1
    doc = json.loads(path.read_text(encoding="utf-8"))
    allowed = {"INT", ctx.manifest(iid).meta["interviewee_label"], "UNK"}
    for item in assignments:
        sid, _, label = item.partition("=")
        if sid not in doc["speakers"]:
            print(f"unknown speaker id {sid!r}; known: {', '.join(sorted(doc['speakers']))}")
            return 1
        if label not in allowed and not (label.startswith("SPK_") and label[4:].isdigit()):
            print(f"label {label!r} not allowed; use INT, {ctx.manifest(iid).meta['interviewee_label']}, SPK_03.., or UNK")
            return 1
        doc["speakers"][sid].update({"label": label, "status": "provisional", "basis": "set by hand"})
    if confirm:
        for entry in doc["speakers"].values():
            entry["status"] = "confirmed"
    if assignments or confirm:
        write_json_atomic(path, doc)
    for sid, entry in sorted(doc["speakers"].items()):
        print(f"{sid}: {entry['label']:<10} {entry['status']:<11} {entry.get('share', 0):.1%}  {entry.get('basis', '')}")
    if assignments or confirm:
        print("changed; run 'render' to regenerate transcript and player")
    return 0


def main(argv: Sequence[str] | None = None, *, roots: Roots | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mares.transcription", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("series")
    p_run.add_argument("--interview", action="append")
    p_run.add_argument("--redo", action="append", default=[], choices=sorted(REDO))
    p_run.add_argument("--no-wait", action="store_true")
    p_status = sub.add_parser("status")
    p_status.add_argument("series")
    p_collect = sub.add_parser("collect")
    p_collect.add_argument("series")
    p_collect.add_argument("--no-wait", action="store_true")
    p_spk = sub.add_parser("speakers")
    p_spk.add_argument("series")
    p_spk.add_argument("interview")
    p_spk.add_argument("--set", action="append", default=[], metavar="SPEAKER_NN=LABEL")
    p_spk.add_argument("--confirm", action="store_true")
    p_sel = sub.add_parser("select")
    p_sel.add_argument("series")
    p_sel.add_argument("interview")
    p_sel.add_argument("--studio", choices=pipeline.STUDIO_CHOICES)
    p_sel.add_argument("--asr", choices=pipeline.ASR_CHOICES)
    p_sel.add_argument("--by", required=True, help="who decides (initials or role), recorded in selection.json")
    p_render = sub.add_parser("render")
    p_render.add_argument("series")
    p_render.add_argument("--interview", action="append")
    ns = parser.parse_args(argv)

    roots = roots or Roots.load()
    if ns.command == "run":
        code = pipeline.run(ns.series, only=ns.interview, roots=roots, force=set(ns.redo), wait=not ns.no_wait)
        reports.series_pages(pipeline.Context.open(ns.series, roots))
        return code
    if ns.command == "status":
        pipeline.status(ns.series, roots)
        return 0
    ctx = pipeline.Context.open(ns.series, roots)
    if ns.command == "collect":
        problems = pipeline.collect_gpu(ctx, wait=not ns.no_wait)
        return 1 if problems else 0
    if ns.command == "speakers":
        return _speakers(ctx, ns.interview, ns.set, ns.confirm)
    if ns.command == "select":
        chosen = pipeline.set_selection(ctx, ns.interview, studio=ns.studio, asr=ns.asr, by=ns.by)
        print(json.dumps({k: chosen[k] for k in ("studio", "asr", "decided_by")}))
        print("run 'run' (if the ASR basis changed and its result is missing) or 'render' to regenerate")
        return 0
    if ns.command == "render":
        for interview in ctx.interviews(ns.interview):
            pipeline.transcript_stage(ctx, interview.id)
            pipeline.playback_stage(ctx, interview.id)
            pipeline.render_stage(ctx, interview.id)
        reports.series_pages(ctx)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
