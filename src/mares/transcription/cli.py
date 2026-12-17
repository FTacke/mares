"""``python -m mares.transcription`` -- narrative interviews from intake to player.

    run SERIES [--interview ID ...] [--redo STAGE ...] [--no-wait] [--with-resemble]
                                    process everything that is not current (resumes interrupted runs)
    status SERIES                   stage table per interview, selection, pending GPU jobs
    collect SERIES [--no-wait]      fetch finished GPU jobs without submitting new ones
    speakers SERIES ID [--set SPEAKER_00=INT ...] [--expected 2|3|unknown] [--merge SPEAKER_03=SPEAKER_00 ...]
             [--separate SPEAKER_03 ...] [--confirm] [--by NAME]
                                    show or change speaker labels, the expected number of speakers
                                    and cluster merges (no GPU, no ASR)
    select SERIES ID [--studio reuse|original|resemble] [--asr original|reuse|resemble] --by NAME
                                    choose the released listening version / ASR basis
    render SERIES [--interview ID ...] [--legacy-player]
                                    regenerate transcript, TXT, Markdown, player data
                                    (transcript.player.json), MARES_Player.html and the review
                                    pages from existing results (no GPU)
    loss SERIES ID [--set FINDING=JUDGEMENT ...] [--all-open JUDGEMENT] [--basis TEXT] --by NAME
    export SERIES --interview ID [--interview ID ...] --to FOLDER [--update] [--without-curation]
                                    package for working or passing on: MARES_Player.html and per interview
                                    audio_playback.mp3 + transcript.player.json, with the curation
                                    revisions (unless --without-curation); new or empty folder, or
                                    --update an existing package (changed derived files set aside,
                                    revisions only added; nothing is shared)
    curate SERIES ID ACTION         human curation (revisions in <ID>/curation/, ADR-0038):
        status                      head revision, history, competing states, damaged files, draft
        history                     revisions of the current chain
        validate FILE               check a revision or a v1.2 corrections file
        import FILE --by NAME       take in a revision (e.g. downloaded in Firefox) or a v1.2 file
        migrate --by NAME           migrate transcript.corrections.json of the interview folder
        restore REV --by NAME       make an earlier revision current again (as a new revision)
        resolve REV --by NAME       end competing states, continuing with REV
        rebase --by NAME [--drop-conflicts]
                                    carry the curation over to a changed automatic transcript
        sync --with FOLDER          exchange revisions with a working copy of the interview
        apply                       regenerate the curated transcript and all exports (no GPU)
                                    list the speech-attenuation findings of the RE-USE version or
                                    record a listener's judgement

``--redo`` takes stage groups: prepare, gpu, master, qa, transcript, playback, render.
SERIES is the name of a folder in ``INTAKE:inbox``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from mares.core.roots import Roots

from . import pipeline, reports
from .state import write_json_atomic

REDO = {"prepare", "gpu", "master", "qa", "transcript", "playback", "render"}


def _speakers(ctx: pipeline.Context, iid: str, assignments: list[str], confirm: bool, *, expected: str | None = None,
              merges: list[str] = (), separate: list[str] = (), by: str | None = None) -> int:
    path = ctx.folder(iid) / "speakers.json"
    if not path.is_file():
        print(f"{iid}: no speakers.json yet (the transcript stage creates it)")
        return 1
    doc = json.loads(path.read_text(encoding="utf-8"))
    interviewee = ctx.manifest(iid).meta["interviewee_label"]
    allowed = {"INT", interviewee, "UNK"}
    changed = bool(assignments or confirm or expected or merges or separate)
    if expected:
        if expected not in ("2", "3", "unknown"):
            print("--expected takes 2, 3 or unknown")
            return 1
        doc["expected_speakers"] = None if expected == "unknown" else int(expected)
        doc["expected_speakers_basis"] = f"set by {by or 'hand'} on {pipeline.utc_now()[:10]}"
    mains = {sid for sid, e in doc["speakers"].items() if e.get("role", "main") == "main"}
    for item in merges:
        sid, _, target = item.partition("=")
        if sid not in doc["speakers"] or target not in mains or sid == target:
            print(f"--merge needs CLUSTER=MAIN with a known cluster and a main cluster ({', '.join(sorted(mains))})")
            return 1
        doc["speakers"][sid].update({"merge": "hand", "merged_into": target, "status": "provisional", "basis": "merged by hand"})
    for sid in separate:
        if sid not in doc["speakers"]:
            print(f"unknown speaker id {sid!r}")
            return 1
        entry = doc["speakers"][sid]
        entry.pop("merged_into", None)
        entry.update({"merge": "hand_separate", "status": "provisional", "basis": "kept separate by hand"})
    # Labels and confirmations of persons are curation decisions (ADR-0037): they go into
    # transcript.corrections.json, like the editor's, so that one record holds every human label.
    # Merges, separations and the expected number of speakers shape the automatic reconstruction
    # and stay in speakers.json; so does the label of a minor cluster (not a person of its own).
    ops = []
    for item in assignments:
        sid, _, label = item.partition("=")
        if sid not in doc["speakers"]:
            print(f"unknown speaker id {sid!r}; known: {', '.join(sorted(doc['speakers']))}")
            return 1
        if label not in allowed and not (label.startswith("SPK_") and label[4:].isdigit()):
            print(f"label {label!r} not allowed; use INT, {interviewee}, SPK_03.., or UNK")
            return 1
        if doc["speakers"][sid].get("role", "main") == "main":
            ops.append({"op": "speaker_label", "speaker": sid, "label": label})
        else:
            doc["speakers"][sid].update({"label": label, "status": "provisional", "basis": "set by hand"})
    if confirm:
        ops += [{"op": "speaker_confirm", "speaker": sid} for sid, e in sorted(doc["speakers"].items()) if e.get("role", "main") == "main"]
    if ops and not by:
        print("--set/--confirm of a person's label need --by (they are recorded as curation decisions)")
        return 1
    if changed:
        write_json_atomic(path, doc)
    if ops:
        state = pipeline.append_operations(ctx, iid, ops, by)
        print(f"{len(ops)} label decision(s) recorded in transcript.corrections.json ({state['applied']} applied, "
              f"{len(state['conflicts'])} conflict(s))")
    shown = doc.get("expected_speakers")
    print(f"expected speakers: {shown if shown else 'unknown'}" + (f" ({doc.get('expected_speakers_basis')})" if doc.get("expected_speakers_basis") else ""))
    for sid, entry in sorted(doc["speakers"].items()):
        role = entry.get("role", "main") + (f"->{entry['merged_into']}" if entry.get("merged_into") else "")
        print(f"{sid}: {entry['label']:<10} {entry['status']:<11} {role:<20} {entry.get('share', 0):.1%}  {entry.get('basis', '')}")
    if changed:
        print("changed; run 'render' to regenerate transcript and player data (no GPU)")
    return 0


def main(argv: Sequence[str] | None = None, *, roots: Roots | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mares.transcription", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("series")
    p_run.add_argument("--interview", action="append")
    p_run.add_argument("--redo", action="append", default=[], choices=sorted(REDO))
    p_run.add_argument("--no-wait", action="store_true")
    p_run.add_argument("--with-resemble", action="store_true", help="also run the historical Resemble Enhance reference")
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
    p_spk.add_argument("--expected", choices=["2", "3", "unknown"], help="number of people who speak in the recording")
    p_spk.add_argument("--merge", action="append", default=[], metavar="SPEAKER_NN=SPEAKER_MM",
                       help="treat a (minor) cluster as the same person as a main cluster")
    p_spk.add_argument("--separate", action="append", default=[], metavar="SPEAKER_NN", help="undo a merge; keep the cluster apart")
    p_spk.add_argument("--by", help="who decides (initials or role)")
    p_exp = sub.add_parser("export")
    p_exp.add_argument("series")
    p_exp.add_argument("--interview", action="append", required=True)
    p_exp.add_argument("--to", required=True, help="new or empty folder (or an existing package with --update)")
    p_exp.add_argument("--update", action="store_true", help="refresh an existing package")
    p_exp.add_argument("--without-curation", action="store_true", help="leave out the curation revisions (package only for reading)")
    p_cur = sub.add_parser("curate")
    p_cur.add_argument("series")
    p_cur.add_argument("interview")
    p_cur.add_argument("action", choices=["status", "history", "validate", "import", "migrate", "restore", "resolve", "rebase", "sync", "apply"])
    p_cur.add_argument("file", nargs="?", help="file (validate, import) or revision id (restore, resolve)")
    p_cur.add_argument("--by")
    p_cur.add_argument("--with", dest="other", help="working copy of the interview folder (sync)")
    p_cur.add_argument("--drop-conflicts", action="store_true", help="rebase: leave out operations that do not fit")
    p_sel = sub.add_parser("select")
    p_sel.add_argument("series")
    p_sel.add_argument("interview")
    p_sel.add_argument("--studio", choices=pipeline.STUDIO_CHOICES)
    p_sel.add_argument("--asr", choices=pipeline.ASR_CHOICES)
    p_sel.add_argument("--by", required=True, help="who decides (initials or role), recorded in selection.json")
    p_loss = sub.add_parser("loss")
    p_loss.add_argument("series")
    p_loss.add_argument("interview")
    p_loss.add_argument("--set", action="append", default=[], metavar="FINDING=JUDGEMENT", help=", ".join(pipeline.JUDGEMENTS))
    p_loss.add_argument("--all-open", metavar="JUDGEMENT", help="give every finding without a judgement this one (not content_lost)")
    p_loss.add_argument("--basis", help="short reason recorded with the judgements")
    p_loss.add_argument("--by")
    p_render = sub.add_parser("render")
    p_render.add_argument("series")
    p_render.add_argument("--interview", action="append")
    p_render.add_argument("--legacy-player", action="store_true", help="also write the old per-interview player.html")
    ns = parser.parse_args(argv)

    roots = roots or Roots.load()
    if ns.command == "run":
        code = pipeline.run(ns.series, only=ns.interview, roots=roots, force=set(ns.redo), wait=not ns.no_wait,
                            with_resemble=ns.with_resemble)
        ctx = pipeline.Context.open(ns.series, roots)
        pipeline.write_universal_player(ctx)
        reports.series_pages(ctx)
        return code
    if ns.command == "status":
        pipeline.status(ns.series, roots)
        return 0
    ctx = pipeline.Context.open(ns.series, roots)
    if ns.command == "collect":
        problems = pipeline.collect_gpu(ctx, wait=not ns.no_wait)
        return 1 if problems else 0
    if ns.command == "speakers":
        return _speakers(ctx, ns.interview, ns.set, ns.confirm, expected=ns.expected, merges=ns.merge, separate=ns.separate, by=ns.by)
    if ns.command == "select":
        chosen = pipeline.set_selection(ctx, ns.interview, studio=ns.studio, asr=ns.asr, by=ns.by)
        print(json.dumps({k: chosen[k] for k in ("studio", "asr", "decided_by")}))
        print("run 'run' (if the ASR basis changed and its result is missing) or 'render' to regenerate")
        return 0
    if ns.command == "loss":
        if (ns.set or ns.all_open) and not ns.by:
            print("--set/--all-open need --by")
            return 1
        review = pipeline.set_loss_judgements(ctx, ns.interview, ns.set, ns.by, all_open=ns.all_open, basis=ns.basis) \
            if (ns.set or ns.all_open) else json.loads(
            pipeline.loss_review_path(ctx, ns.interview).read_text(encoding="utf-8"))
        for f in review["findings"]:
            print(f"{f['id']:<16} {f['start']:>9.2f}-{f['end']:<9.2f} {f['cluster']:<11} {f['attenuation_db']:>5.1f} dB  "
                  f"words {f['words']}, missing {f['missing_in_candidate_asr']}  {f.get('judgement') or 'open'}")
        return 0
    if ns.command == "export":
        result = pipeline.export_package(ctx, ns.interview, Path(ns.to), curation_files=not ns.without_curation, update=ns.update)
        print(json.dumps(result, indent=1))
        return 0
    if ns.command == "curate":
        from . import curation, revisions

        needs_by = {"import", "migrate", "restore", "resolve", "rebase"}
        if ns.action in needs_by and not ns.by:
            print(f"{ns.action} needs --by")
            return 1
        if ns.action in {"validate", "import", "restore", "resolve"} and not ns.file:
            print(f"{ns.action} needs {'a file' if ns.action in ('validate', 'import') else 'a revision id'}")
            return 1
        if ns.action == "validate":
            doc = json.loads(open(ns.file, encoding="utf-8").read())
            if isinstance(doc, dict) and doc.get("schema") == revisions.SCHEMA:
                problems = revisions.check(doc, interview_id=ns.interview)
                print("valid revision " + doc["revision"] if not problems else "invalid: " + "; ".join(problems))
                return 1 if problems else 0
            curation.validate(doc)
            print(f"valid v1.2 corrections file: {len(doc['operations'])} operation(s) for {doc['interview_id']}")
            return 0
        if ns.action == "import":
            state = pipeline.import_corrections(ctx, ns.interview, Path(ns.file), ns.by)
        elif ns.action == "migrate":
            print(json.dumps(pipeline.migrate_legacy_corrections(ctx, ns.interview, ns.by) or {"status": "no transcript.corrections.json"}))
            state = pipeline.curation_status(ctx, ns.interview)
        elif ns.action == "restore":
            state = pipeline.restore_revision(ctx, ns.interview, ns.file, ns.by)
        elif ns.action == "resolve":
            state = pipeline.resolve_states(ctx, ns.interview, ns.file, ns.by)
        elif ns.action == "rebase":
            state = pipeline.rebase_by_hand(ctx, ns.interview, ns.by, ns.drop_conflicts)
        elif ns.action == "sync":
            if not ns.other:
                print("sync needs --with FOLDER")
                return 1
            print(json.dumps(pipeline.sync_curation(ctx, ns.interview, Path(ns.other)), ensure_ascii=False, indent=1))
            state = pipeline.curation_status(ctx, ns.interview)
        elif ns.action == "history":
            st = pipeline.curation_store(ctx, ns.interview).scan()
            for head in st.heads:
                print(f"chain ending in {head}:")
                for rid in st.chain(head):
                    r = st.revisions[rid]
                    print(f"  {rid}  {r['kind']:<9} {r['by']:<6} {r['saved_at']}  {len(r['operations'])} op(s)  base {r['base']['digest'][:12]}")
            for d in st.damaged:
                print(f"damaged: {d['file']}: {d['reason']}")
            return 0
        elif ns.action == "apply":
            pipeline.transcript_stage(ctx, ns.interview)
            pipeline.render_stage(ctx, ns.interview)
            reports.series_pages(ctx)
            state = pipeline.curation_status(ctx, ns.interview)
        else:
            state = pipeline.curation_status(ctx, ns.interview)
        print(json.dumps(state, ensure_ascii=False, indent=1))
        return 1 if state.get("conflicts") or state.get("divergent") or state.get("problems") or state.get("legacy") else 0
    if ns.command == "render":
        for interview in ctx.interviews(ns.interview):
            pipeline.transcript_stage(ctx, interview.id)
            pipeline.playback_stage(ctx, interview.id)
            pipeline.render_stage(ctx, interview.id, legacy_player=ns.legacy_player)
        pipeline.write_universal_player(ctx)
        reports.series_pages(ctx)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
