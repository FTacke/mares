"""Curation in the pipeline (ADR-0037, ADR-0038): revisions, migration, carrying over, competing states,
packages. Synthetic only."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from mares.transcription import curation, normalize, pipeline, revisions
from mares.transcription.state import Manifest, write_json_atomic

sys.path.insert(0, str(Path(__file__).parent))
import curation_fixtures as F  # noqa: E402

IID = "synth_0000"


def _ctx(tmp_path: Path, doc: dict | None = None) -> SimpleNamespace:
    store = tmp_path / "store"
    folder = store / IID
    folder.mkdir(parents=True)
    write_json_atomic(folder / "transcript.json", doc or F.base_transcript())
    m = Manifest.load(folder, IID)
    m.record("transcript", "x", {}, ["transcript.json"], started=pipeline.utc_now())
    return SimpleNamespace(store=store, folder=lambda iid: store / iid, manifest=lambda iid: Manifest.load(store / iid, iid))


def _auto(ctx) -> dict:
    return json.loads((ctx.folder(IID) / "transcript.json").read_text(encoding="utf-8"))


def _legacy(ctx, ops, *, editor="XX", saved_at="0000-01-01T10:00:00Z") -> dict:
    model = curation.model_from_transcript(_auto(ctx))
    return {"schema": curation.SCHEMA, "interview_id": IID, "base": {"digest": curation.digest(model)}, "editor": editor,
            "saved_at": saved_at, "operations": ops}


def _op(i, **kw):
    return {"id": f"c{i:04d}", "by": "XX", "at": f"0000-01-01T09:{i:02d}:00Z", **kw}


def _replace_transcript(ctx, doc):
    """A new automatic transcript, as the transcript stage writes it (keeps the old base first)."""
    pipeline.keep_base_if_curated(ctx, IID, _auto(ctx))
    write_json_atomic(ctx.folder(IID) / "transcript.json", doc)
    Manifest.load(ctx.folder(IID), IID).record("transcript", "y", {}, ["transcript.json"], started=pipeline.utc_now())


def _with_uh_huh(doc: dict) -> dict:
    """The synthetic transcript with one listener signal written as the ASR does: ``Uh`` + ``-huh,``."""
    d = copy.deepcopy(doc)
    w = d["words"]
    w[13]["text"], w[14]["text"] = "Uh", "-huh,"
    for t in d["turns"]:
        t["text"] = " ".join(next(x["text"] for x in w if x["id"] == j) for j in t["word_ids"])
    return d


def test_render_without_curation_writes_automatic_exports(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.render_stage(ctx, IID)
    data = json.loads((ctx.folder(IID) / "transcript.player.json").read_text(encoding="utf-8"))
    assert data["schema"] == "mares-player-transcript/v2" and data["status"]["processing"] == "automatic" and "revision" not in data
    assert not (ctx.folder(IID) / curation.CURATED).exists() and not (ctx.folder(IID) / "curation").exists()


def test_legacy_file_is_kept_unchanged_and_migrated_with_persons_and_times(tmp_path):
    ctx = _ctx(tmp_path)
    folder = ctx.folder(IID)
    doc = _legacy(ctx, [_op(1, op="text", word="w000012", prev="rio.", text="río."),
                        _op(2, op="set_speaker", words=["w000006"], prev=["SPEAKER_00"], speaker="SPEAKER_01")])
    (folder / curation.FILE).write_text(json.dumps(doc), encoding="utf-8")
    raw = (folder / curation.FILE).read_bytes()
    pipeline.render_stage(ctx, IID)  # finds the v1.2 file and migrates it
    state = pipeline.curation_status(ctx, IID)
    assert state["revisions"] == 1 and state["kind"] == "migration" and state["by"] == "XX" and state["saved_at"] == "0000-01-01T10:00:00Z"
    rev = pipeline.curation_store(ctx, IID).scan().head
    assert rev["operations"] == doc["operations"] and rev["source"]["sha256"] == hashlib.sha256(raw).hexdigest()
    received = [p for p in (folder / "curation" / "received").iterdir() if not p.name.endswith(".sha256")]
    assert [p.read_bytes() for p in received] == [raw] and (folder / curation.FILE).read_bytes() == raw
    data = json.loads((folder / "transcript.player.json").read_text(encoding="utf-8"))
    assert data["status"]["processing"] == "curated" and data["revision"] == rev["revision"]
    assert "río." in (folder / "transcript.txt").read_text(encoding="utf-8")
    pipeline.render_stage(ctx, IID, force=True)  # neither migrates twice nor changes anything
    assert pipeline.curation_status(ctx, IID)["revisions"] == 1
    base = rev["base"]["digest"]
    assert (folder / "curation" / "bases" / f"{base}.transcript.json").is_file()
    player_base = json.loads((folder / "curation" / "bases" / f"{base}.player.json").read_text(encoding="utf-8"))
    assert curation.digest(curation.model_from_player(player_base)) == base


def test_revisions_chain_and_are_never_overwritten(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.append_operations(ctx, IID, [{"op": "speaker_label", "speaker": "SPEAKER_01", "label": "INT"}], "XX")
    state = pipeline.append_operations(ctx, IID, [{"op": "speaker_confirm", "speaker": "SPEAKER_00"}], "YY")
    assert state["revisions"] == 2 and len(state["history"]) == 2 and state["by"] == "YY" and state["operations"] == 2
    st = pipeline.curation_store(ctx, IID).scan()
    second, first = st.chain(st.heads[0])
    assert st.revisions[second]["parent"]["revision"] == first
    pipeline.render_stage(ctx, IID)
    curated = json.loads((ctx.folder(IID) / curation.CURATED).read_text(encoding="utf-8"))
    assert curated["speakers"]["SPEAKER_00"]["status"] == "confirmed"
    changed = dict(st.revisions[first], by="ZZ")
    with pytest.raises(revisions.RevisionError):  # same id, other content: never written
        pipeline.curation_store(ctx, IID).write_revision(changed)


def test_a_stale_state_is_not_written_over_newer_work(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.append_operations(ctx, IID, [{"op": "speaker_label", "speaker": "SPEAKER_01", "label": "INT"}], "XX")
    store = pipeline.curation_store(ctx, IID)
    opened = store.scan().heads[0]
    pipeline.append_operations(ctx, IID, [{"op": "speaker_confirm", "speaker": "SPEAKER_00"}], "YY")  # someone else saved
    head = store.scan().head
    with pytest.raises(revisions.RevisionError, match="changed since it was opened"):
        store.commit(by="XX", kind="edit", operations=head["operations"][:1], base_digest=head["base"]["digest"],
                     saved_at="0000-01-02T00:00:00Z", expected_head=opened)
    assert pipeline.curation_status(ctx, IID)["revisions"] == 2


def test_competing_states_are_both_kept_stop_the_export_and_are_resolved_by_a_person(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.append_operations(ctx, IID, [{"op": "speaker_label", "speaker": "SPEAKER_01", "label": "INT"}], "XX")
    store = pipeline.curation_store(ctx, IID)
    root = store.scan().head
    a = store.commit(by="AA", kind="edit", operations=root["operations"] + [_op(9, op="speaker_confirm", speaker="SPEAKER_00")],
                     base_digest=root["base"]["digest"], saved_at="0000-01-02T00:00:00Z", parent=root["revision"])
    b = store.commit(by="BB", kind="edit", operations=root["operations"] + [_op(9, op="text", word="w000012", prev="rio.", text="río.")],
                     base_digest=root["base"]["digest"], saved_at="0000-01-02T00:00:01Z", parent=root["revision"])
    state = pipeline.curation_status(ctx, IID)
    assert state["divergent"] and sorted(state["heads"]) == sorted([a["revision"], b["revision"]])
    with pytest.raises(RuntimeError, match="competing states"):
        pipeline.render_stage(ctx, IID)
    with pytest.raises(SystemExit, match="resolve first"):
        pipeline.append_operations(ctx, IID, [{"op": "speaker_confirm", "speaker": "SPEAKER_01"}], "XX")
    pipeline.resolve_states(ctx, IID, b["revision"], "XX")
    state = pipeline.curation_status(ctx, IID)
    assert not state["divergent"] and state["kind"] == "resolve" and state["revisions"] == 4  # nothing removed
    pipeline.render_stage(ctx, IID)
    assert "río." in (ctx.folder(IID) / "transcript.txt").read_text(encoding="utf-8")


def test_an_earlier_revision_is_restored_without_losing_the_later_history(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.append_operations(ctx, IID, [{"op": "text", "word": "w000012", "prev": "rio.", "text": "río."}], "XX")
    first = pipeline.curation_status(ctx, IID)["head"]
    pipeline.append_operations(ctx, IID, [{"op": "text", "word": "w000012", "prev": "río.", "text": "Río."}], "XX")
    state = pipeline.restore_revision(ctx, IID, first, "XX")
    assert state["kind"] == "restore" and state["revisions"] == 3 and state["operations"] == 1
    pipeline.render_stage(ctx, IID)
    txt = (ctx.folder(IID) / "transcript.txt").read_text(encoding="utf-8")
    assert "río." in txt and "Río." not in txt


def test_damaged_or_truncated_revisions_are_reported_kept_and_never_used(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.append_operations(ctx, IID, [{"op": "text", "word": "w000012", "prev": "rio.", "text": "río."}], "XX")
    rdir = ctx.folder(IID) / "curation" / "revisions"
    good = next(rdir.glob("*.json"))
    (rdir / "0002_XX_deadbeef.json").write_text(good.read_text(encoding="utf-8")[:200], encoding="utf-8")  # interrupted write
    tampered = json.loads(good.read_text(encoding="utf-8"))
    tampered["operations"][0]["text"] = "otro"
    (rdir / "0001_XX_00000000.json").write_text(json.dumps(tampered), encoding="utf-8")
    state = pipeline.curation_status(ctx, IID)
    assert state["revisions"] == 1 and len(state["damaged"]) == 2 and state["head"] == good.stem
    pipeline.render_stage(ctx, IID)
    assert "río." in (ctx.folder(IID) / "transcript.txt").read_text(encoding="utf-8")
    assert len(list(rdir.glob("*.json"))) == 3  # nothing deleted


def test_a_changed_automatic_transcript_is_not_taken_over_by_equal_word_ids(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.append_operations(ctx, IID, [{"op": "text", "word": "w000012", "prev": "rio.", "text": "río."}], "XX")
    other = copy.deepcopy(_auto(ctx))
    other["words"][0]["text"] = "Otro"  # e.g. a new ASR: same ids, other words
    other["turns"][0]["text"] = " ".join(next(w["text"] for w in other["words"] if w["id"] == i) for i in other["turns"][0]["word_ids"])
    _replace_transcript(ctx, other)
    with pytest.raises(RuntimeError, match="cannot be carried over by itself"):
        pipeline.render_stage(ctx, IID)
    state = pipeline.rebase_by_hand(ctx, IID, "XX")  # explicit; every operation checked on the new base
    assert state["kind"] == "rebase" and state["base_is_current"]
    pipeline.render_stage(ctx, IID)


def test_normalisation_carries_human_deletions_of_both_halves_over_with_proof(tmp_path):
    raw = _with_uh_huh(F.base_transcript())
    ctx = _ctx(tmp_path, raw)
    first, second = raw["words"][13], raw["words"][14]
    doc = _legacy(ctx, [_op(1, op="delete", words=[second["id"]], prev=["-huh,"]),
                        _op(2, op="delete", words=[first["id"]], prev=["Uh"]),
                        _op(3, op="text", word="w000012", prev="rio.", text="río.")])
    (ctx.folder(IID) / curation.FILE).write_text(json.dumps(doc), encoding="utf-8")
    pipeline.render_stage(ctx, IID)
    migrated = pipeline.curation_status(ctx, IID)["head"]
    normalised = copy.deepcopy(raw)
    entry = normalize.apply_to_transcript(normalised)
    assert entry["counts"] == {"applied": 1, "absorbed": 1, "skipped": 0}
    word = next(w for w in normalised["words"] if w["id"] == first["id"])
    assert word["text"] == "Mhm," and word["asr_text"] == "Uh -huh," and word["absorbed"] == [second["id"]]
    assert (word["start"], word["end"]) == (first["start"], second["end"])  # real times, nothing invented
    _replace_transcript(ctx, normalised)
    pipeline.render_stage(ctx, IID)
    state = pipeline.curation_status(ctx, IID)
    head = pipeline.curation_store(ctx, IID).scan().head
    assert state["kind"] == "rebase" and state["by"] == revisions.SYSTEM and head["parent"]["revision"] == migrated
    assert head["source"]["proof"] and len(head["operations"]) == 2
    assert head["operations"][0]["words"] == [first["id"]] and head["operations"][0]["prev"] == ["Mhm,"]
    txt = (ctx.folder(IID) / "transcript.txt").read_text(encoding="utf-8")
    assert "Mhm" not in txt and "Uh" not in txt and "río." in txt  # the person's deletion still holds


def test_a_partial_deletion_of_a_normalised_word_is_not_guessed(tmp_path):
    raw = _with_uh_huh(F.base_transcript())
    ctx = _ctx(tmp_path, raw)
    second = raw["words"][14]
    pipeline.append_operations(ctx, IID, [{"op": "delete", "words": [second["id"]], "prev": ["-huh,"]}], "XX")
    normalised = copy.deepcopy(raw)
    normalize.apply_to_transcript(normalised)
    _replace_transcript(ctx, normalised)
    with pytest.raises(RuntimeError, match="cannot be carried over"):
        pipeline.render_stage(ctx, IID)
    assert pipeline.curation_status(ctx, IID)["revisions"] == 1


def test_a_revision_downloaded_elsewhere_is_imported_unchanged_and_a_v12_file_beside_revisions_competes(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.append_operations(ctx, IID, [{"op": "speaker_label", "speaker": "SPEAKER_01", "label": "INT"}], "XX")
    store = pipeline.curation_store(ctx, IID)
    head = store.scan().head
    rev = revisions.make_revision(IID, seq=2, parent=head, base_digest=head["base"]["digest"], by="FF", kind="edit",
                                  operations=head["operations"] + [_op(5, op="speaker_confirm", speaker="SPEAKER_00")],
                                  saved_at="0000-01-03T00:00:00Z")
    src = tmp_path / "download.json"
    src.write_text(json.dumps(rev), encoding="utf-8")
    state = pipeline.import_corrections(ctx, IID, src, "FF")
    assert state["head"] == rev["revision"] and not state["divergent"]
    (ctx.folder(IID) / curation.FILE).write_text(json.dumps(_legacy(ctx, [_op(1, op="text", word="w000012", prev="rio.", text="río.")])),
                                                 encoding="utf-8")
    with pytest.raises(RuntimeError, match="not migrated"):
        pipeline.render_stage(ctx, IID)
    state = pipeline.import_corrections(ctx, IID, ctx.folder(IID) / curation.FILE, "XX")
    assert state["divergent"]  # kept as a competing state, not laid over newer work


def test_packages_carry_the_curation_and_are_updated_without_losing_work(tmp_path):
    ctx = _ctx(tmp_path)
    folder = ctx.folder(IID)
    (folder / "audio_playback.mp3").write_bytes(b"ID3synthetic")
    Manifest.load(folder, IID).record("playback", "x", {}, ["audio_playback.mp3"], started=pipeline.utc_now())
    pipeline.append_operations(ctx, IID, [{"op": "text", "word": "w000012", "prev": "rio.", "text": "río."}], "XX")
    pipeline.render_stage(ctx, IID)
    target = tmp_path / "out" / "pkg"
    pipeline.export_package(ctx, [IID], target)
    files = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
    head = pipeline.curation_status(ctx, IID)
    assert files == sorted(["MARES_Player.html", f"{IID}/audio_playback.mp3", f"{IID}/transcript.player.json",
                            f"{IID}/curation/revisions/{head['head']}.json", f"{IID}/curation/bases/{head['base']}.player.json"])
    with pytest.raises(SystemExit, match="not empty"):
        pipeline.export_package(ctx, [IID], target)
    reading = tmp_path / "out" / "reading"
    pipeline.export_package(ctx, [IID], reading, curation_files=False)
    assert not (reading / IID / "curation").exists()
    # edited in the package: a new revision there; update refuses until the store has it
    pstore = revisions.Store(target / IID, IID)
    ph = pstore.scan().head
    pstore.commit(by="FT", kind="edit", operations=ph["operations"] + [_op(7, op="speaker_confirm", speaker="SPEAKER_00")],
                  base_digest=ph["base"]["digest"], saved_at="0000-01-04T00:00:00Z")
    with pytest.raises(SystemExit, match="sync"):
        pipeline.export_package(ctx, [IID], target, update=True)
    result = pipeline.sync_curation(ctx, IID, target / IID)
    assert result["same"] and any("revisions/" in c for c in result["copied"])
    pipeline.render_stage(ctx, IID)
    result = pipeline.export_package(ctx, [IID], target, update=True)
    assert f"{IID}/transcript.player.json" in result["replaced"] and list((target / "superseded").rglob("transcript.player.json"))
    data = json.loads((target / IID / "transcript.player.json").read_text(encoding="utf-8"))
    assert data["revision"] == pipeline.curation_status(ctx, IID)["head"]
