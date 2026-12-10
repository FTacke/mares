"""Curation in the pipeline (ADR-0037): render with corrections, import, conflicts, no loss of work. Synthetic only."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from mares.transcription import curation, pipeline
from mares.transcription.state import Manifest, write_json_atomic

sys.path.insert(0, str(Path(__file__).parent))
import curation_fixtures as F  # noqa: E402

IID = "synth_0000"


def _ctx(tmp_path: Path) -> SimpleNamespace:
    store = tmp_path / "store"
    folder = store / IID
    folder.mkdir(parents=True)
    write_json_atomic(folder / "transcript.json", F.base_transcript())
    m = Manifest.load(folder, IID)
    m.record("transcript", "x", {}, ["transcript.json"], started=pipeline.utc_now())
    return SimpleNamespace(store=store, folder=lambda iid: store / iid, manifest=lambda iid: Manifest.load(store / iid, iid))


def _ops(ctx, ops):
    model = curation.model_from_transcript(json.loads((ctx.folder(IID) / "transcript.json").read_text(encoding="utf-8")))
    return {"schema": curation.SCHEMA, "interview_id": IID, "base": {"digest": curation.digest(model)}, "editor": "XX", "operations": ops}


def test_render_without_corrections_writes_automatic_exports_with_base_digest(tmp_path):
    ctx = _ctx(tmp_path)
    pipeline.render_stage(ctx, IID)
    data = json.loads((ctx.folder(IID) / "transcript.player.json").read_text(encoding="utf-8"))
    assert data["schema"] == "mares-player-transcript/v2" and data["status"]["processing"] == "automatic"
    assert not (ctx.folder(IID) / curation.CURATED).exists()


def test_imported_corrections_produce_curated_transcript_and_survive_rerendering(tmp_path):
    ctx = _ctx(tmp_path)
    src = tmp_path / "download.json"
    src.write_text(json.dumps(_ops(ctx, [{"id": "c1", "op": "text", "by": "XX", "word": "w000012", "prev": "rio.", "text": "río."},
                                         {"id": "c2", "op": "set_speaker", "by": "XX", "words": ["w000006"], "prev": ["SPEAKER_00"],
                                          "speaker": "SPEAKER_01"}])), encoding="utf-8")
    state = pipeline.import_corrections(ctx, IID, src, "XX")
    assert state["applied"] == 2 and state["conflicts"] == [] and state["base_matches"]
    pipeline.render_stage(ctx, IID)
    folder = ctx.folder(IID)
    curated = json.loads((folder / curation.CURATED).read_text(encoding="utf-8"))
    assert curated["status"]["processing"] == "curated" and [c["id"] for c in curated["corrections"]] == ["c1", "c2"]
    txt = (folder / "transcript.txt").read_text(encoding="utf-8")
    data = json.loads((folder / "transcript.player.json").read_text(encoding="utf-8"))
    assert "río." in txt and "Cuéntame de tu barrio." in txt
    assert data["status"]["processing"] == "curated"
    assert data["base"] == curation.digest(curation.model_from_transcript(F.base_transcript()))  # bound to the automatic base
    # the automatic player data lies next to it, so the editor can continue on the base
    auto = json.loads((folder / curation.AUTO_PLAYER).read_text(encoding="utf-8"))
    assert auto["status"]["processing"] == "automatic" and auto["base"] == data["base"]
    assert curation.digest(curation.model_from_player(auto)) == data["base"]
    # re-render (e.g. after a template change) keeps the human work
    pipeline.render_stage(ctx, IID, force=True)
    assert "río." in (folder / "transcript.txt").read_text(encoding="utf-8")
    # the automatic transcript itself is untouched
    assert json.loads((folder / "transcript.json").read_text(encoding="utf-8")) == F.base_transcript()


def test_second_import_sets_the_first_file_aside(tmp_path):
    ctx = _ctx(tmp_path)
    src = tmp_path / "a.json"
    src.write_text(json.dumps(_ops(ctx, [{"id": "c1", "op": "review", "by": "XX", "target": "gap@1.0", "status": "checked"}])), encoding="utf-8")
    pipeline.import_corrections(ctx, IID, src, "XX")
    pipeline.import_corrections(ctx, IID, src, "XX")
    assert list((ctx.folder(IID) / "superseded").rglob(curation.FILE))


def test_conflicts_stop_the_curated_export_and_are_reported(tmp_path):
    ctx = _ctx(tmp_path)
    src = tmp_path / "c.json"
    src.write_text(json.dumps(_ops(ctx, [{"id": "c1", "op": "text", "by": "XX", "word": "w000012", "prev": "otro", "text": "río."}])),
                   encoding="utf-8")
    state = pipeline.import_corrections(ctx, IID, src, "XX")
    assert [c["id"] for c in state["conflicts"]] == ["c1"]
    with pytest.raises(RuntimeError, match="do not fit"):
        pipeline.render_stage(ctx, IID)
    assert (ctx.folder(IID) / curation.FILE).is_file()  # kept as it is


def test_corrections_of_another_interview_are_refused(tmp_path):
    ctx = _ctx(tmp_path)
    doc = _ops(ctx, [])
    doc["interview_id"] = "other_0000"
    src = tmp_path / "x.json"
    src.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(SystemExit, match="belong"):
        pipeline.import_corrections(ctx, IID, src, "XX")


def test_label_decisions_from_the_cli_become_corrections(tmp_path):
    ctx = _ctx(tmp_path)
    state = pipeline.append_operations(ctx, IID, [{"op": "speaker_label", "speaker": "SPEAKER_01", "label": "INT"},
                                                  {"op": "speaker_confirm", "speaker": "SPEAKER_00"}], "XX")
    assert state["applied"] == 2
    pipeline.render_stage(ctx, IID)
    curated = json.loads((ctx.folder(IID) / curation.CURATED).read_text(encoding="utf-8"))
    assert curated["speakers"]["SPEAKER_00"]["status"] == "confirmed"


def test_minimal_export_copies_exactly_the_package_and_never_overwrites(tmp_path):
    ctx = _ctx(tmp_path)
    folder = ctx.folder(IID)
    (folder / "audio_playback.mp3").write_bytes(b"ID3synthetic")
    m = Manifest.load(folder, IID)
    m.record("playback", "x", {}, ["audio_playback.mp3"], started=pipeline.utc_now())
    pipeline.render_stage(ctx, IID)
    target = tmp_path / "out" / "mares_narratives"
    result = pipeline.export_package(ctx, [IID], target)
    files = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
    assert files == ["MARES_Player.html", f"{IID}/audio_playback.mp3", f"{IID}/transcript.player.json"]
    assert len(result["files"]) == 3
    with pytest.raises(SystemExit, match="not empty"):
        pipeline.export_package(ctx, [IID], target)
    (folder / "transcript.player.json").write_text("{}", encoding="utf-8")  # changed after rendering
    with pytest.raises(SystemExit, match="not current"):
        pipeline.export_package(ctx, [IID], tmp_path / "out2")
