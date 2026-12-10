"""Pure parts of the narrative pipeline against synthetic data (no root, no network, no model).

Everything that needs FFmpeg lives in ``test_transcription_audio.py``. Nothing here reads research
data or the machine's real environment: ``Roots`` objects come from explicit mappings and temporary
folders, signals and transcripts are generated.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mares.core.roots import RemoteRoot, RootError, Roots, RootState, load_remote_specs, load_root_specs
from mares.transcription import audio, export, hpc, layout, pipeline, qa, series, structure
from mares.transcription.state import MANIFEST_NAME, Manifest, StageRecord, digest
from mares.transcription.transcript import TranscriptError, label_of, validate

SPECS = load_root_specs()


# -- state ---------------------------------------------------------------------------------------


@pytest.fixture
def manifest(tmp_path: Path) -> Manifest:
    folder = tmp_path / "pilot_001"
    folder.mkdir()
    (folder / "out.txt").write_text("result", encoding="utf-8")
    return Manifest(folder, "pilot_001")


def _recorded(m: Manifest) -> None:
    m.record("stage", "p1", {"in": "h1"}, ["out.txt"], started="2000-01-01T00:00:00Z")


def test_digest_is_stable_and_order_independent():
    assert digest({"b": 1, "a": [1, 2]}) == digest({"a": [1, 2], "b": 1})
    assert len(digest({"a": 1})) == 16
    assert digest({"a": 1}) != digest({"a": 2})


def test_check_never_ran(manifest):
    assert manifest.check("stage", "p1", {}) == (False, "never ran")


def test_check_current_and_every_staleness_reason(manifest):
    _recorded(manifest)
    assert manifest.check("stage", "p1", {"in": "h1"}) == (True, "current")
    assert manifest.check("stage", "p2", {"in": "h1"}) == (False, "parameters changed")
    ok, why = manifest.check("stage", "p1", {"in": "h2"})
    assert not ok and why == "inputs changed: in"
    ok, why = manifest.check("stage", "p1", {"in": "h1", "more": "x"})
    assert not ok and why.startswith("inputs changed") and "more" in why
    (manifest.folder / "out.txt").write_text("different", encoding="utf-8")
    assert manifest.check("stage", "p1", {"in": "h1"}) == (False, "output changed on disk: out.txt")
    (manifest.folder / "out.txt").unlink()
    assert manifest.check("stage", "p1", {"in": "h1"}) == (False, "output missing: out.txt")


def test_record_round_trip_through_disk(manifest):
    _recorded(manifest)
    reloaded = Manifest.load(manifest.folder, "pilot_001")
    assert reloaded.check("stage", "p1", {"in": "h1"}) == (True, "current")
    assert reloaded.stages["stage"].outputs == manifest.stages["stage"].outputs
    assert reloaded.history == manifest.history
    assert isinstance(reloaded.stages["stage"], StageRecord)


def test_load_of_missing_manifest_is_empty_and_wrong_id_or_schema_is_refused(manifest):
    assert Manifest.load(manifest.folder, "pilot_001").stages == {}
    _recorded(manifest)
    with pytest.raises(ValueError):
        Manifest.load(manifest.folder, "pilot_002")
    (manifest.folder / MANIFEST_NAME).write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    with pytest.raises(ValueError):
        Manifest.load(manifest.folder, "pilot_001")


def test_record_failure_is_not_current_and_keeps_reason(manifest):
    manifest.record_failure("stage", "p1", "2000-01-01T00:00:00Z", "boom")
    assert manifest.check("stage", "p1", {}) == (False, "last run failed")
    again = Manifest.load(manifest.folder, "pilot_001")
    assert again.stages["stage"].details["reason"] == "boom"
    assert again.history[-1]["status"] == "failed"
    with pytest.raises(LookupError):
        again.output_hash("stage", "out.txt")


def test_output_hash_of_recorded_output(manifest):
    _recorded(manifest)
    assert manifest.output_hash("stage", "out.txt") == manifest.stages["stage"].outputs["out.txt"]
    with pytest.raises(LookupError):
        manifest.output_hash("stage", "other.txt")


def test_invalidate_removes_the_stage_and_says_why(manifest):
    _recorded(manifest)
    manifest.invalidate("stage", "test")
    assert manifest.check("stage", "p1", {"in": "h1"}) == (False, "never ran")
    assert manifest.history[-1]["status"] == "invalidated"


def test_set_aside_moves_only_named_files(manifest):
    folder = manifest.folder
    (folder / "sub").mkdir()
    (folder / "sub" / "a.txt").write_text("a", encoding="utf-8")
    (folder / "b.txt").write_text("b", encoding="utf-8")
    moved = manifest.set_aside(["sub/a.txt", "missing.txt"])
    assert moved == ["sub/a.txt"]
    assert not (folder / "sub" / "a.txt").exists()
    assert (folder / "b.txt").read_text(encoding="utf-8") == "b" and (folder / "out.txt").exists()
    stamps = list((folder / "superseded").iterdir())
    assert len(stamps) == 1
    assert (stamps[0] / "sub" / "a.txt").read_text(encoding="utf-8") == "a"
    assert manifest.history[-1]["stage"] == "set_aside" and manifest.history[-1]["moved"] == ["sub/a.txt"]
    assert manifest.set_aside(["nothing.txt"]) == []


@pytest.mark.parametrize("bad", ["/abs/file.txt", "../x.txt", "a/../b.txt", "a\\b.txt", "a:b.txt"])
def test_manifest_paths_must_be_relative_posix(manifest, bad):
    with pytest.raises(ValueError):
        manifest.record("stage", "p", {}, [bad], started="")
    with pytest.raises(ValueError):
        manifest.set_aside([bad])


# -- series (pure) -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("pilot_001_some name.mp3", "pilot_001"),
        ("Pilot_002.m4a", "pilot_002"),
        ("pilot_003-x.wav", "pilot_003"),
        ("x.mp3", None),
        ("pilot_0012.mp3", None),
        ("pilot_01.mp3", None),
        ("_001.mp3", None),
    ],
)
def test_interview_id_from_name(name, expected):
    assert series.interview_id_from_name(name) == expected


def test_interviewee_label():
    assert series.interviewee_label("pilot_001") == "PILOT_001"


# -- layout --------------------------------------------------------------------------------------


def _roots(tmp_path: Path, **env: str) -> Roots:
    return Roots(SPECS, env, checkout=tmp_path / "checkout")


def test_locate_uses_transitional_store_while_primary_is_not_configured(tmp_path):
    location = layout.locate("series-a", _roots(tmp_path))
    assert location.transitional is True
    assert (location.intake.root, location.intake.rel) == ("INTAKE", "inbox/series-a")
    assert (location.store.root, location.store.rel) == ("INTAKE", "narratives/series-a")
    assert "transitional" in location.describe()


@pytest.mark.parametrize("primary", ["existing", "relative", "missing"])
def test_locate_refuses_when_primary_is_configured_in_any_state(tmp_path, primary):
    existing = tmp_path / "primary"
    existing.mkdir()
    value = {"existing": str(existing), "relative": "relative/primary", "missing": str(tmp_path / "gone")}[primary]
    with pytest.raises(layout.LayoutError, match="PRIMARY"):
        layout.locate("series-a", _roots(tmp_path, MARES_PRIMARY_ROOT=value))


@pytest.mark.parametrize("name", ["", "../x", "a/b", "a\\b", "-x", ".hidden", "a b", "a:b"])
def test_locate_rejects_invalid_series_names(tmp_path, name):
    with pytest.raises(layout.LayoutError, match="series folder name"):
        layout.locate(name, _roots(tmp_path))


def test_store_dir_requires_existing_store_unless_created(tmp_path):
    intake_root, workspace = tmp_path / "intake", tmp_path / "workspace"
    intake_root.mkdir()
    workspace.mkdir()
    roots = _roots(tmp_path, MARES_INTAKE_ROOT=str(intake_root), MARES_WORKSPACE_ROOT=str(workspace))
    location = layout.locate("s1", roots)
    with pytest.raises(layout.LayoutError):
        layout.store_dir(location, roots)
    with pytest.raises(layout.LayoutError):
        layout.intake_dir(location, roots)
    created = layout.store_dir(location, roots, create=True)
    assert created == intake_root / "narratives" / "s1" and created.is_dir()
    assert layout.store_dir(location, roots) == created
    assert layout.workspace_dir(roots, "runs", "r1") == workspace / "runs" / "r1"


# -- roots: remote -------------------------------------------------------------------------------


def test_real_config_declares_remote_hpc():
    specs = load_remote_specs()
    assert specs["HPC"].variable == "MARES_HPC_ROOT"
    assert specs["HPC"].purpose


def test_remote_parses_full_value(tmp_path):
    roots = _roots(tmp_path, MARES_HPC_ROOT="ssh://user@host.example:2222/srv/work?identity=keys/id_test")
    remote = roots.remote("HPC")
    assert remote == RemoteRoot("HPC", "user", "host.example", 2222, "/srv/work", "keys/id_test")
    assert remote.destination == "user@host.example"
    options = remote.ssh_options()
    assert options[options.index("-i") + 1] == "keys/id_test"
    assert "BatchMode=yes" in options and "StrictHostKeyChecking=yes" in options


def test_remote_defaults_port_and_strips_trailing_slash(tmp_path):
    remote = _roots(tmp_path, MARES_HPC_ROOT="ssh://u@h.example/srv/work/").remote("HPC")
    assert (remote.port, remote.path, remote.identity) == (22, "/srv/work", None)
    assert "-i" not in remote.ssh_options()


def test_remote_expands_user_in_identity(tmp_path):
    remote = _roots(tmp_path, MARES_HPC_ROOT="ssh://u@h.example/srv/work?identity=~/keys/id_test").remote("HPC")
    options = remote.ssh_options()
    assert not options[options.index("-i") + 1].startswith("~")


def test_remote_not_configured_and_not_declared(tmp_path):
    with pytest.raises(RootError) as raised:
        _roots(tmp_path).remote("HPC")
    assert raised.value.state is RootState.NOT_CONFIGURED and "MARES_HPC_ROOT" in str(raised.value)
    with pytest.raises(RootError) as raised:
        _roots(tmp_path, MARES_HPC_ROOT="ssh://u@h.example/srv/work").remote("OTHER")
    assert raised.value.state is RootState.NOT_DECLARED


@pytest.mark.parametrize(
    "bad",
    ["srv/work", "ssh://h.example/srv/work", "ssh://u@h.example", "ssh://u@h.example/", "http://u@h.example/x", "ssh://u@h.example/a b"],
)
def test_remote_unusable_values(tmp_path, bad):
    with pytest.raises(RootError) as raised:
        _roots(tmp_path, MARES_HPC_ROOT=bad).remote("HPC")
    assert raised.value.state is RootState.UNUSABLE


# -- synthetic transcripts -----------------------------------------------------------------------


def _asr(segments: list[list[tuple[str, float, float]]]) -> dict:
    return {
        "audio": {"duration": 100.0},
        "segments": [
            {
                "start": seg[0][1], "end": seg[-1][2], "text": " ".join(w[0] for w in seg), "compression_ratio": 1.2,
                "words": [{"word": w, "start": s, "end": e, "probability": 0.9} for w, s, e in seg],
            }
            for seg in segments
        ],
    }


def test_asr_words_ids_and_untimed_words():
    asr = _asr([[(" Hola", 0.0, 0.5), (" ", 0.5, 0.6), ("mundo.", 1.0, 1.2)], [("fuera", 0.5, 0.7), ("de", 2.0, 2.2)]])
    words = structure.asr_words(asr)
    assert [w["id"] for w in words] == ["w000000", "w000002", "w000003", "w000004"]  # blank skipped, index advances
    assert [w["text"] for w in words] == ["Hola", "mundo.", "fuera", "de"]
    out_of_order = words[2]
    assert out_of_order["timed"] is False and out_of_order["start"] is None and out_of_order["end"] is None
    assert words[3]["timed"] is True and words[3]["start"] == 2.0  # the out-of-order word did not move the clock
    assert all(w["asr_index"] == int(w["id"][1:]) for w in words)
    assert {w["attribution"] for w in words} == {"unassigned"} and {w["speaker"] for w in words} == {None}
    assert words == structure.asr_words(asr)  # stable


def _diarization(exclusive, regular=None, speakers=("A", "B")) -> dict:
    return {"speakers": list(speakers), "exclusive": exclusive, "regular": regular if regular is not None else exclusive}


def test_attribute_words_assigned_overlap_unassigned():
    asr = _asr([[(f"p{i}", float(i), i + 1.0) for i in range(12)]])
    words = structure.asr_words(asr)
    diar = _diarization(
        [(0.0, 8.0, "A"), (9.0, 12.0, "A")],  # no row in 8..9: a gap
        regular=[(0.0, 8.0, "A"), (9.0, 12.0, "A"), (3.0, 4.0, "B")],  # B talks over word 3
    )
    counts = structure.attribute_words(words, diar)
    assert counts == {"ACOUSTIC": 10, "OVERLAP_SECONDARY": 1, "UNASSIGNED": 1}
    assert words[8]["attribution"] == "unassigned" and words[8]["speaker"] is None  # nothing filled in from a neighbour
    assert words[3]["attribution"] == "overlap" and words[3]["overlap"] is True and words[3]["speaker"] == "A"
    assert [w["attribution"] for i, w in enumerate(words) if i not in (3, 8)] == ["assigned"] * 10
    assert all(w["speaker"] == "A" for i, w in enumerate(words) if i != 8)


def test_attribute_words_untimed_word_stays_unassigned():
    asr = _asr([[("a", 0.5, 1.0), ("b", 0.2, 0.4), ("c", 2.0, 3.0)]])
    words = structure.asr_words(asr)
    structure.attribute_words(words, _diarization([(0.0, 10.0, "A")]))
    assert words[1]["timed"] is False and words[1]["speaker"] is None and words[1]["attribution"] == "unassigned"
    assert words[0]["speaker"] == "A" and words[2]["speaker"] == "A"


def _word(i, text, start, end, speaker, overlap=False):
    return {
        "id": f"w{i:06d}", "text": text, "start": start, "end": end, "probability": 0.9, "speaker": speaker,
        "attribution": "assigned" if speaker else "unassigned", "overlap": overlap, "timed": True, "origin": "asr", "asr_index": i,
    }


def test_build_turns_speaker_change_starts_new_turn_and_segments_do_not():
    # one speaker across two Whisper segments, then another speaker
    asr = _asr([[("uno", 0.0, 0.4), ("dos", 0.5, 0.9)], [("tres", 1.0, 1.4), ("cuatro", 1.5, 1.9)], [("cinco", 2.0, 2.4)]])
    words = structure.asr_words(asr)
    structure.attribute_words(words, _diarization([(0.0, 1.95, "A"), (1.95, 3.0, "B")]))
    turns = structure.build_turns(words)
    assert [(t["speaker"], t["text"], t["continues"]) for t in turns] == [("A", "uno dos tres cuatro", False), ("B", "cinco", False)]
    assert [t["id"] for t in turns] == ["t0001", "t0002"]
    assert turns[0]["start"] == 0.0 and turns[0]["end"] == 1.9
    assert turns[1]["uncertain"] is False


def test_build_turns_unassigned_is_uncertain_and_overlap_propagates():
    words = [_word(0, "a", 0.0, 0.5, None), _word(1, "b", 0.6, 1.0, "A", overlap=True), _word(2, "c", 1.1, 1.5, "A")]
    turns = structure.build_turns(words)
    assert turns[0]["speaker"] is None and turns[0]["uncertain"] is True
    assert turns[1]["overlap"] is True and turns[1]["uncertain"] is False


def test_build_turns_splits_long_monologue_at_sentence_end_after_pause():
    words = []
    clock = 0.0
    for i in range(100):
        text = "palabra." if i == 69 else "palabra"
        words.append(_word(i, text, clock, clock + 0.3, "A"))
        clock += 0.3 + (0.6 if i == 69 else 0.05)
    # a sentence end with a pause inside the first 60 words does not split (the contribution is still short)
    words[30]["text"] = "corta."
    for later in words[31:]:
        later["start"] += 0.5
        later["end"] += 0.5
    turns = structure.build_turns(words)
    assert len(turns) == 2
    assert [t["speaker"] for t in turns] == ["A", "A"]
    assert [t["continues"] for t in turns] == [False, True]
    assert len(turns[0]["word_ids"]) == 70 and len(turns[1]["word_ids"]) == 30
    assert turns[0]["text"].endswith("palabra.") and turns[1]["uncertain"] is False


def test_build_turns_never_splits_across_speaker_change():
    words = [_word(i, "x.", i * 0.4, i * 0.4 + 0.3, "A" if i < 80 else "B") for i in range(100)]
    turns = structure.build_turns(words)
    assert {t["speaker"] for t in turns} == {"A", "B"}
    by_id = {w["id"]: w for w in words}
    for turn in turns:
        assert len({by_id[wid]["speaker"] for wid in turn["word_ids"]}) == 1


def test_propose_speakers_ranks_by_speaking_time():
    diar = {
        "speakers": ["S0", "S1", "S2", "S3"], "regular": [],
        "exclusive": [(0.0, 600.0, "S0"), (600.0, 900.0, "S1"), (900.0, 960.0, "S2"), (960.0, 965.0, "S3")],
    }
    proposal = structure.propose_speakers(diar, "PILOT_001")
    assert {sid: e["label"] for sid, e in proposal.items()} == {"S0": "PILOT_001", "S1": "INT", "S2": "SPK_03", "S3": "UNK"}
    assert all(e["status"] == "provisional" for e in proposal.values())
    assert proposal["S0"]["speaking_seconds"] == 600.0


def test_propose_speakers_tiny_second_cluster_is_unknown():
    diar = {"speakers": ["S0", "S1"], "exclusive": [(0.0, 1000.0, "S0"), (1000.0, 1005.0, "S1")], "regular": []}
    assert structure.propose_speakers(diar, "PILOT_001")["S1"]["label"] == "UNK"


def test_merge_speakers_never_overwrites_human_decision():
    existing = {"speakers": {"S0": {"label": "MARIA", "status": "confirmed", "basis": "listened", "speaking_seconds": 1.0, "share": 0.1}}}
    proposal = {
        "S0": {"label": "PILOT_001", "status": "provisional", "basis": "auto", "speaking_seconds": 50.0, "share": 0.9},
        "S1": {"label": "INT", "status": "provisional", "basis": "auto", "speaking_seconds": 5.0, "share": 0.1},
    }
    merged = structure.merge_speakers(existing, proposal)
    assert merged["S0"]["label"] == "MARIA" and merged["S0"]["status"] == "confirmed" and merged["S0"]["basis"] == "listened"
    assert merged["S0"]["speaking_seconds"] == 50.0 and merged["S0"]["share"] == 0.9
    assert merged["S1"] == proposal["S1"]
    assert structure.merge_speakers(None, proposal) == proposal
    assert structure.speakers_status(merged) == "provisional"
    assert structure.speakers_status({"S0": {"status": "confirmed"}}) == "confirmed"
    assert structure.speakers_status({}) == "provisional"


def make_doc() -> dict:
    """Two speakers and an unassigned word between them, assembled the way the pipeline does."""
    texts = ["Buenos", "días.", "¿Cómo", "está?", "eh", "Bien,", "gracias", "y", "usted."]
    asr = _asr([[(t, i * 1.0, i * 1.0 + 0.8) for i, t in enumerate(texts)]])
    words = structure.asr_words(asr)
    diar = {"speakers": ["S0", "S1"], "exclusive": [(0.0, 4.0, "S0"), (5.0, 9.0, "S1")], "regular": [(0.0, 4.0, "S0"), (5.0, 9.0, "S1")]}
    structure.attribute_words(words, diar)
    turns = structure.build_turns(words)
    speakers = structure.merge_speakers(None, structure.propose_speakers(diar, "PILOT_001"))
    return structure.assemble(
        interview_id="pilot_001", case_id=None, asset_sha256="0" * 64, duration=9.5, time_base={"frames": 1},
        words=words, turns=turns, speakers=speakers, provenance={"test": True},
    )


def test_assemble_validates_and_has_expected_shape():
    doc = make_doc()
    validate(doc)
    assert [t["speaker"] for t in doc["turns"]] == ["S0", None, "S1"]
    assert doc["turns"][1]["uncertain"] is True and doc["turns"][1]["text"] == "eh"
    assert doc["status"] == {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"}
    assert doc["audio"]["duration"] == 9.5 and label_of(doc, None) == "UNK" and label_of(doc, "S0") == "PILOT_001"


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["turns"][0].update(speaker="NOBODY"), "unknown speaker"),
        (lambda d: d["words"][0].update(speaker="NOBODY"), "unknown speaker"),
        (lambda d: d["turns"][2]["word_ids"].append(d["turns"][0]["word_ids"][0]), "in two turns"),
        (lambda d: d["turns"][0].update(text="changed"), "text does not equal"),
        (lambda d: d["words"][0].update(start=None), "timed word needs"),
        (lambda d: d["words"][0].update(timed=False), "untimed word carries no times"),
        (lambda d: d["turns"].pop(), "belong to no turn"),
        (lambda d: d["words"].append(dict(d["words"][0])), "duplicate id"),
        (lambda d: d["audio"].update(duration=0), "duration"),
        (lambda d: d["status"].update(review="done"), "status.review"),
        (lambda d: d.update(schema="x"), "schema"),
    ],
)
def test_validate_catches_defects(mutate, message):
    doc = copy.deepcopy(make_doc())
    mutate(doc)
    with pytest.raises(TranscriptError, match=message):
        validate(doc)


# -- export --------------------------------------------------------------------------------------


def test_clock_and_span_formatting():
    assert export.clock(0) == "00:00:00" and export.clock(3725.9) == "01:02:05"
    assert export.span(1.9, 2.1) == "00:00:01–00:00:03"  # start floored, end ceiled
    assert export.span(0.2, 3.2) == "00:00:00–00:00:04"
    assert export.span(5.0, 5.0) == "00:00:05–00:00:06"  # never zero length
    assert export.span(5.0, 6.0) == "00:00:05–00:00:06"
    assert export.span(None, 3.0) == "sin marca temporal" and export.span(3.0, None) == "sin marca temporal"


def test_to_txt_header_and_one_paragraph_per_turn():
    doc = make_doc()
    txt = export.to_txt(doc)
    lines = txt.splitlines()
    assert lines[0] == "MARES – Entrevista PILOT_001"
    assert "Idioma: español" in lines and "Duración: 00:00:10" in lines
    assert "Estado: transcripción automática no revisada" in lines
    assert "Hablantes: asignación automática provisional" in lines
    assert txt.endswith("\n") and not txt.endswith("\n\n")
    for turn in doc["turns"]:
        head = f"[{export.span(turn['start'], turn['end'])}] {export.turn_label(doc, turn)}:"
        assert lines[lines.index(head) + 1] == turn["text"]  # the text is the single next line
        assert "\n" not in turn["text"]
    assert "UNK [atribución incierta]:" in txt


def test_turn_label_markers():
    doc = make_doc()
    turn = dict(doc["turns"][0], continues=True, overlap=True, uncertain=True)
    assert export.turn_label(doc, turn) == "PILOT_001 (cont.) [solapamiento, atribución incierta]"
    assert export.turn_label(doc, dict(turn, continues=False, overlap=False, uncertain=False)) == "PILOT_001"


BS = chr(92)  # a backslash, spelled out so that no path-like literal appears in this file


def _markdown_doc() -> dict:
    doc = make_doc()
    doc["words"][0]["text"] = "*a_b[c]<d>#e|f" + BS + "g`"
    first = doc["turns"][0]
    first["text"] = " ".join(w["text"] for w in doc["words"] if w["id"] in first["word_ids"])
    validate(doc)
    return doc


def test_markdown_escapes_markup_in_transcript_text():
    md = export.to_markdown(_markdown_doc())
    escaped = "".join(BS + c if c in "*_[]<>#|`" else c for c in "*a_b[c]<d>#e|f") + BS + BS + "g" + BS + "`"
    assert escaped in md
    assert md.startswith("# MARES – Entrevista PILOT_001" + chr(10))
    assert f"**PILOT{BS}_001** · 00:00:00–00:00:04" in md  # the label is escaped like any text



def test_txt_and_markdown_carry_the_same_turns_and_are_consistent():
    for doc in (make_doc(), _markdown_doc()):
        txt, md = export.to_txt(doc), export.to_markdown(doc)
        assert export.consistency(doc, txt, md) == []
        for turn in doc["turns"]:
            assert turn["text"] in txt
            assert export._md_escape(turn["text"]) in md


def test_consistency_finds_a_missing_or_altered_turn():
    doc = make_doc()
    txt, md = export.to_txt(doc), export.to_markdown(doc)
    cut = txt.replace(doc["turns"][1]["text"] + "\n", "")
    problems = export.consistency(doc, cut, md)
    assert problems and "t0002" in problems[0] and "TXT" in problems[0]
    problems = export.consistency(doc, txt, md.replace("Bien,", "Mal,"))
    assert problems and "Markdown" in problems[0]


# -- qa: synthetic speech-like signals at 16 kHz -------------------------------------------------

RATE = qa.ANALYSIS_RATE


def speechlike(seconds: float, seed: int = 1) -> np.ndarray:
    """Noise with syllable-like bursts (150-400 ms) and pauses: a lively log-energy envelope."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    parts = []
    total = 0
    while total < n:
        length = int(rng.uniform(0.15, 0.4) * RATE)
        level = 0.002 if rng.random() < 0.3 else rng.uniform(0.05, 0.5)
        parts.append(np.full(length, level))
        total += length
    envelope = np.concatenate(parts)[:n]
    envelope = np.convolve(envelope, np.hanning(321) / np.hanning(321).sum(), mode="same")
    return (envelope * rng.standard_normal(n)).astype(np.float32)


def delayed(x: np.ndarray, samples: int) -> np.ndarray:
    return np.concatenate([np.zeros(samples, dtype=x.dtype), x[: len(x) - samples]])


def _shifted_block(ref: np.ndarray, start_s: float, stop_s: float, shift_s: float) -> np.ndarray:
    candidate = ref.copy()
    start, stop, shift = int(start_s * RATE), int(stop_s * RATE), int(shift_s * RATE)
    candidate[start:stop] = ref[start - shift : stop - shift]
    return candidate


def test_timing_identical_signal_passes_with_zero_lag():
    ref = speechlike(60)
    report = qa.timing(ref, ref.copy())
    assert report["passed"] is True and report["failures"] == []
    assert abs(report["global"]["lag_ms"]) < 0.5
    assert report["windows"]["reliable"] > 0 and report["windows"]["max_abs_lag_ms"] < 0.5


def test_timing_constant_small_delay_passes():
    ref = speechlike(60)
    report = qa.timing(ref, delayed(ref, 48))  # 3 ms
    assert report["passed"] is True, report["failures"]
    assert 1.5 < report["windows"]["median_lag_ms"] < 4.5


def test_timing_detects_locally_shifted_block():
    """The October Resemble problem: equal length, but one stretch in the middle is late."""
    ref = speechlike(90)
    candidate = _shifted_block(ref, 30, 60, 0.4)
    report = qa.timing(ref, candidate)
    assert len(candidate) == len(ref)
    assert report["passed"] is False
    assert any(f.startswith("local lag up to") for f in report["failures"])
    assert not any("length differs" in f for f in report["failures"])
    assert 350 <= report["windows"]["max_abs_lag_ms"] <= 450
    worst = max(report["windows"]["outliers"], key=lambda w: abs(w["lag_ms"]))
    assert 30 <= worst["start"] <= 50 and 350 <= worst["lag_ms"] <= 450  # positive: candidate late, inside the block


def test_timing_boundary_window_reports_the_shift():
    ref = speechlike(90)
    report = qa.timing(ref, _shifted_block(ref, 30, 60, 0.4), boundaries=[45.0])
    assert report["boundaries"]["count"] == 1 and report["boundaries"]["max_abs_lag_ms"] > 300
    assert any(f.startswith("chunk boundary lag") for f in report["failures"])


def test_timing_different_length_is_a_failure():
    ref = speechlike(30)
    report = qa.timing(ref, ref[:-RATE])
    assert report["passed"] is False
    assert any("length differs by -16000 samples" in f for f in report["failures"])


def test_signal_loss_finds_dropout_inside_word_covered_speech():
    rng = np.random.default_rng(3)
    n = 20 * RATE
    ref = (0.1 * (1 + 0.3 * np.sin(np.linspace(0, 80, n))) * rng.standard_normal(n)).astype(np.float32)
    candidate = ref.copy()
    candidate[8 * RATE : 10 * RATE] = 0.0
    words = [(1.0, 19.0)]
    report = qa.signal_loss(ref, candidate, words)
    assert report["span_count"] == 1
    assert report["spans"][0]["start"] == pytest.approx(8.0, abs=0.1)
    assert report["spans"][0]["seconds"] == pytest.approx(2.0, abs=0.1)
    assert report["lost_seconds"] == pytest.approx(2.0, abs=0.1)
    clean = qa.signal_loss(ref, ref.copy(), words)
    assert clean["lost_seconds"] == 0 and clean["spans"] == []


def test_signal_loss_ignores_dropout_outside_words_and_without_words():
    rng = np.random.default_rng(4)
    ref = (0.1 * rng.standard_normal(20 * RATE)).astype(np.float32)
    candidate = ref.copy()
    candidate[15 * RATE : 17 * RATE] = 0.0
    assert qa.signal_loss(ref, candidate, [(1.0, 10.0)])["lost_seconds"] == 0
    assert qa.signal_loss(ref, candidate, [])["speech_seconds"] == 0.0


def _asr_words(words: list[str], start: float = 0.0, step: float = 0.5, probability: float = 0.9) -> dict:
    items = [{"start": start + i * step, "end": start + i * step + 0.4, "word": w, "probability": probability} for i, w in enumerate(words)]
    segment = {"start": items[0]["start"], "end": items[-1]["end"], "text": " ".join(words), "compression_ratio": 1.0, "words": items}
    return {"audio": {"duration": 120.0}, "segments": [segment]}


def test_compare_asr_counts_deletes_inserts_and_runs():
    base = [f"palabra{i}" for i in range(30)]
    other = base[:10] + base[14:20] + ["nuevo1", "nuevo2", "nuevo3", "nuevo4"] + base[20:]
    result = qa.compare_asr(_asr_words(base), _asr_words(other))
    assert result["counts"]["delete"] == 4 and result["counts"]["insert"] == 4
    assert result["counts"]["equal"] == 26 and result["reference_words"] == 30 and result["other_words"] == 30
    assert result["missing_run_count"] == 1 and result["missing_runs"][0]["words"] == 4
    assert result["missing_runs"][0]["start"] == pytest.approx(5.0)
    assert result["added_run_count"] == 1 and result["added_runs"][0]["words"] == 4
    assert qa.compare_asr(_asr_words(base), _asr_words(base))["difference_share_of_reference"] == 0.0


def test_compare_asr_short_difference_is_counted_but_not_a_run():
    base = [f"palabra{i}" for i in range(20)]
    result = qa.compare_asr(_asr_words(base), _asr_words(base[:5] + base[7:]))
    assert result["counts"]["delete"] == 2 and result["missing_run_count"] == 0
    assert result["difference_share_of_reference"] == pytest.approx(0.1)


def test_compare_asr_ignores_case_accents_and_punctuation():
    a, b = _asr_words(["Canción,", "ÁRBOL."]), _asr_words(["cancion", "arbol"])
    assert qa.compare_asr(a, b)["counts"]["equal"] == 2


def test_asr_sanity_finds_repetition_run():
    segments = []
    for i in range(8):
        text = "gracias por ver" if i >= 2 else f"texto{i}"
        segments.append({
            "start": i * 5.0, "end": i * 5.0 + 4.0, "text": text, "compression_ratio": 3.0 if i == 7 else 1.0,
            "words": [{"start": i * 5.0, "end": i * 5.0 + 1.0, "word": text.split()[0], "probability": 0.3 if i == 0 else 0.9}],
        })
    result = qa.asr_sanity({"audio": {"duration": 40.0}, "segments": segments})
    assert result["longest_identical_segment_run"] == 6
    assert result["identical_run_seconds"] == 29.0
    assert result["high_compression_segments"] == 1 and result["words_below_p05"] == 1
    assert result["out_of_order_segments"] == 0 and result["segments"] == 8 and result["words"] == 8
    assert result["covers_until_end_s"] == pytest.approx(40.0 - 36.0)


def test_asr_sanity_counts_out_of_order_segments():
    asr = _asr_words(["a", "b"])
    asr["segments"] += [{"start": 0.1, "end": 0.5, "text": "late", "compression_ratio": 1.0, "words": []}]
    asr["segments"][0]["start"] = 10.0
    assert qa.asr_sanity(asr)["out_of_order_segments"] == 1


# -- audio: pure parts ---------------------------------------------------------------------------


def _stereo(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    return np.stack([left, right], axis=1).astype(np.float32)


def test_analyse_channels_decisions():
    rate = 8000
    rng = np.random.default_rng(5)
    left = 0.1 * rng.standard_normal(rate * 5)
    other = 0.1 * rng.standard_normal(rate * 5)

    dual = audio.analyse_channels(_stereo(left, left), rate)
    assert dual.method == "mean" and "dual mono" in dual.reason

    assert audio.analyse_channels(_stereo(left, left * 1e-3), rate).method == "left"
    assert audio.analyse_channels(_stereo(left * 1e-3, left), rate).method == "right"

    anti = audio.analyse_channels(_stereo(left, -left + 0.001 * other), rate)
    assert anti.method in ("left", "right") and "opposite phase" in anti.reason

    normal = audio.analyse_channels(_stereo(left, other), rate)
    assert normal.method == "mean" and normal.measurements["correlation"] == pytest.approx(0, abs=0.1)

    assert audio.analyse_channels(left[:, None].astype(np.float32), rate).method == "mono_source"
    assert audio.analyse_channels(np.zeros((rate, 3), dtype=np.float32) + 0.1, rate).method == "mean"


def test_to_mono_follows_decision():
    stereo = _stereo(np.array([0.2, 0.4]), np.array([0.0, 0.2]))
    mean = audio.to_mono(stereo, audio.ChannelDecision("mean", "", {}))
    assert mean.tolist() == pytest.approx([0.1, 0.3])
    assert audio.to_mono(stereo, audio.ChannelDecision("left", "", {})).tolist() == pytest.approx([0.2, 0.4])
    assert audio.to_mono(stereo, audio.ChannelDecision("right", "", {})).tolist() == pytest.approx([0.0, 0.2])
    assert audio.to_mono(stereo[:, :1], audio.ChannelDecision("mono_source", "", {})).tolist() == pytest.approx([0.2, 0.4])


def _fake_ffmpeg(monkeypatch, stderr: str) -> None:
    monkeypatch.setattr(audio, "tool", lambda name: name)
    monkeypatch.setattr(audio, "run", lambda args: SimpleNamespace(stderr=stderr.encode("utf-8"), stdout=b""))


SUMMARY = """[Parsed_ebur128_0] Summary:

  Integrated loudness:
    I:         {i} LUFS
    Threshold: -33.0 LUFS

  Loudness range:
    LRA:         5.5 LU
    LRA low:   -30.0 LUFS

  True peak:
    Peak:       {peak} dBFS
"""


def test_loudness_parses_summary(monkeypatch):
    noise = "[Parsed_ebur128_0] t: 0.1  M: -20.0 S: -20.0     I: -99.0 LUFS     LRA: 0.0 LU  FTPK: -3 -3 dBFS  TPK: -3 -3 dBFS\n"
    _fake_ffmpeg(monkeypatch, noise + SUMMARY.format(i="-19.2", peak="-1.3"))
    assert audio.loudness(Path("x.flac")) == {"integrated_lufs": -19.2, "lra_lu": 5.5, "true_peak_dbtp": -1.3}
    _fake_ffmpeg(monkeypatch, SUMMARY.format(i="-inf", peak="-inf"))
    assert audio.loudness(Path("x.flac"))["integrated_lufs"] is None
    _fake_ffmpeg(monkeypatch, "nothing useful")
    with pytest.raises(audio.AudioError):
        audio.loudness(Path("x.flac"))


# -- hpc -----------------------------------------------------------------------------------------

REMOTE = RemoteRoot("HPC", "user", "node.example", 22, "/srv/mares", None)


def test_remote_stage_scripts_are_package_resources():
    for spec in hpc.STAGES.values():
        assert hpc.remote_script(spec["script"]).strip()
    assert hpc.remote_script("setup_marc3a.sh").strip()


@pytest.mark.parametrize("stage", sorted(hpc.STAGES))
def test_hpc_build_bundle_is_pseudonymous_and_offline(tmp_path, stage):
    personal = tmp_path / "pilot_001_maria lopez.flac"
    personal.write_bytes(b"synthetic audio bytes")
    items = [{"key": "pilot_001", "input": personal, "input_name": "pilot_001.flac", "output_name": "pilot_001.out.json"}]
    bundle = hpc.build(stage, "RUN-0000", tmp_path / "work", items, REMOTE)
    upload = bundle.local / "upload"
    script = hpc.STAGES[stage]["script"]
    assert sorted(p.name for p in upload.iterdir()) == sorted(["pilot_001.flac", "jobs.json", "job.sbatch", script])
    assert (upload / "pilot_001.flac").read_bytes() == b"synthetic audio bytes"
    rundir = f"/srv/mares/runs/RUN-0000/{stage}"
    jobs = json.loads((upload / "jobs.json").read_text(encoding="utf-8"))
    assert jobs == [{"key": "pilot_001", "input": f"{rundir}/pilot_001.flac", "output": f"{rundir}/pilot_001.out.json"}]
    sbatch = (upload / "job.sbatch").read_text(encoding="utf-8")
    assert "HF_HUB_OFFLINE=1" in sbatch and f"--gres=gpu:{hpc.GPU}:1" in sbatch
    assert script in sbatch and rundir in sbatch and "BASE=/srv/mares" in sbatch
    assert "\r" not in sbatch
    for path in upload.iterdir():
        assert "maria" not in path.name.lower() and "lopez" not in path.name.lower()
        if path.suffix != ".flac":
            text = path.read_text(encoding="utf-8").lower()
            assert "maria" not in text and "lopez" not in text
    state = json.loads(bundle.state_file().read_text(encoding="utf-8"))
    assert state["remote_dir"] == rundir and bundle.remote_rel == f"runs/RUN-0000/{stage}"
    assert "maria" not in json.dumps(state).lower()


def test_hpc_build_evidence_and_unknown_stage(tmp_path):
    source = tmp_path / "in.flac"
    source.write_bytes(b"x")
    item = {"key": "pilot_001", "input": source, "input_name": "pilot_001.flac", "output_name": "o.json", "evidence_name": "e.npz"}
    bundle = hpc.build("diarize", "RUN-0000", tmp_path / "work", [item], REMOTE)
    jobs = json.loads((bundle.local / "upload" / "jobs.json").read_text(encoding="utf-8"))
    assert jobs[0]["evidence"] == "/srv/mares/runs/RUN-0000/diarize/e.npz"
    with pytest.raises(hpc.HpcError):
        hpc.build("nope", "RUN-0000", tmp_path / "work", [item], REMOTE)


# -- pipeline: pure helpers ----------------------------------------------------------------------


def test_gpu_params_digest_changes_with_the_script(monkeypatch):
    monkeypatch.setattr(hpc, "remote_script", lambda name: "version one")
    first = digest(pipeline.gpu_params("asr_original"))
    assert digest(pipeline.gpu_params("asr_original")) == first
    monkeypatch.setattr(hpc, "remote_script", lambda name: "version two")
    assert digest(pipeline.gpu_params("asr_original")) != first
    params = pipeline.gpu_params("diarize")
    assert params["script"] == hpc.STAGES["diarize"]["script"] and params["gpu"] == hpc.GPU
    assert digest(pipeline.gpu_params("asr_original")) == digest(pipeline.gpu_params("asr_resemble"))  # same script and container
    assert digest(pipeline.gpu_params("asr_original")) != digest(pipeline.gpu_params("diarize"))


def _qa(passed: bool | None, lost: float = 0.0, failures=()):
    return SimpleNamespace(details={"passed": passed, "lost_seconds_studio": lost, "failures": list(failures)})


def _loss(severe: bool = False, share: float = 0.005, with_words: int = 3):
    return SimpleNamespace(status="done", details={"severe": severe, "missing_word_share": share, "findings_with_words": with_words,
                                                   "words_in_findings": 5, "words_missing_in_findings": 2})


def _ctx(tmp_path: Path, loss=None, **stages) -> SimpleNamespace:
    records = {f"qa_{k}": v for k, v in stages.items()}
    if loss is not None:
        records["loss_reuse"] = loss
    fake_manifest = SimpleNamespace(stages=records)
    return SimpleNamespace(manifest=lambda iid: fake_manifest, folder=lambda iid: tmp_path / iid)


@pytest.mark.parametrize(
    ("stages", "loss", "expected"),
    [
        ({"reuse": _qa(True)}, _loss(), "reuse"),                      # RE-USE is the regular listening version
        ({"reuse": _qa(True, 64.8)}, _loss(), "reuse"),                # the v1 level drop alone no longer decides
        ({"resemble": _qa(True), "reuse": _qa(True)}, _loss(), "reuse"),  # Resemble is no regular candidate any more
        ({"resemble": _qa(True)}, None, "original"),
        ({"reuse": _qa(False, failures=["median lag 9 ms"])}, _loss(), "original"),
        ({"reuse": _qa(True)}, None, "original"),                       # attenuation check not done yet
        ({"reuse": _qa(True)}, _loss(severe=True, share=0.04), "reuse"),   # v1.2: the aggregate share is a hint, not a switch
        ({}, None, "original"),
    ],
)
def test_automatic_selection(tmp_path, stages, loss, expected):
    chosen = pipeline.automatic_selection(_ctx(tmp_path, loss=loss, **stages), "pilot_001")
    assert chosen["studio"] == expected
    assert chosen["asr"] == "original" and chosen["decided_by"].startswith("automatic")
    assert chosen["reasons"]


def test_automatic_selection_reasons_name_the_failure(tmp_path):
    chosen = pipeline.automatic_selection(_ctx(tmp_path, reuse=_qa(False, failures=["median lag 9 ms"])), "pilot_001")
    assert any("reuse: not released (median lag 9 ms)" in r for r in chosen["reasons"])
    assert any("ASR basis: original" in r for r in chosen["reasons"])
    severe = pipeline.automatic_selection(_ctx(tmp_path, loss=_loss(severe=True, share=0.04), reuse=_qa(True)), "pilot_001")
    assert any("4.0% of the words" in r for r in severe["reasons"])


def test_listener_judgement_of_content_loss_switches_to_the_original(tmp_path):
    ctx = _ctx(tmp_path, loss=_loss(), reuse=_qa(True))
    review = tmp_path / "pilot_001" / "qa" / "loss_review.json"
    review.parent.mkdir(parents=True)
    findings = [{"id": "reuse@1.00", "judgement": None}, {"id": "reuse@9.00", "judgement": None}]
    review.write_text(json.dumps({"findings": findings}), encoding="utf-8")
    chosen = pipeline.automatic_selection(ctx, "pilot_001")
    assert chosen["studio"] == "reuse" and any("2 finding(s) not yet judged" in r for r in chosen["reasons"])
    pipeline.set_loss_judgements(ctx, "pilot_001", ["reuse@1.00=background"], by="FT")
    assert pipeline.automatic_selection(ctx, "pilot_001")["studio"] == "reuse"
    with pytest.raises(SystemExit):
        pipeline.set_loss_judgements(ctx, "pilot_001", ["reuse@9.00=maybe"], by="FT")
    pipeline.set_loss_judgements(ctx, "pilot_001", ["reuse@9.00=content_lost"], by="FT")
    assert pipeline.automatic_selection(ctx, "pilot_001")["studio"] == "original"
    saved = json.loads(review.read_text(encoding="utf-8"))
    assert {f["id"]: f["by"] for f in saved["findings"]} == {"reuse@1.00": "FT", "reuse@9.00": "FT"}


def test_set_selection_requires_passed_qa_and_keeps_human_decision(tmp_path):
    ctx = _ctx(tmp_path, loss=_loss(), resemble=_qa(False), reuse=_qa(True))
    with pytest.raises(SystemExit):
        pipeline.set_selection(ctx, "pilot_001", studio="resemble", asr=None, by="person")
    with pytest.raises(SystemExit):
        pipeline.set_selection(ctx, "pilot_001", studio="original", asr=None, by="person")  # no qa_original record
    with pytest.raises(SystemExit):
        pipeline.set_selection(ctx, "pilot_001", studio="studio-x", asr=None, by="person")
    chosen = pipeline.set_selection(ctx, "pilot_001", studio="reuse", asr="resemble", by="person")
    assert (chosen["studio"], chosen["asr"], chosen["decided_by"]) == ("reuse", "resemble", "person")
    assert pipeline.selection(ctx, "pilot_001")["studio"] == "reuse"  # a person's decision is not replaced
    saved = json.loads((tmp_path / "pilot_001" / "selection.json").read_text(encoding="utf-8"))
    assert saved["decided_by"] == "person"
    with pytest.raises(SystemExit):
        pipeline.set_selection(ctx, "pilot_001", studio=None, asr="nonsense", by="person")


def test_selection_automatic_choice_follows_the_evidence(tmp_path):
    assert pipeline.selection(_ctx(tmp_path, loss=_loss(), reuse=_qa(True)), "pilot_001")["studio"] == "reuse"
    assert pipeline.selection(_ctx(tmp_path, loss=_loss(), reuse=_qa(False)), "pilot_001")["studio"] == "original"


def test_relabelling_speakers_changes_only_labels_and_status_without_gpu_inputs():
    """A person's edit of speakers.json regenerates transcript and exports from the stored ASR and diarization."""
    doc = make_doc()
    edited = {"speakers": copy.deepcopy(doc["speakers"])}
    s0_old = doc["speakers"]["S0"]["label"]
    for sid, label in (("S0", "INT"), ("S1", "PILOT_001")):
        edited["speakers"][sid].update(label=label, status="confirmed", basis="listened")
    merged = structure.merge_speakers(edited, structure.propose_speakers(
        {"speakers": ["S0", "S1"], "exclusive": [(0.0, 4.0, "S0"), (5.0, 9.0, "S1")], "regular": [(0.0, 4.0, "S0"), (5.0, 9.0, "S1")]},
        "PILOT_001"))
    again = structure.assemble(
        interview_id="pilot_001", case_id=None, asset_sha256="0" * 64, duration=9.5, time_base={"frames": 1},
        words=doc["words"], turns=doc["turns"], speakers=merged, provenance={"test": True},
    )
    validate(again)
    assert again["words"] == doc["words"] and again["turns"] == doc["turns"]
    assert again["status"]["speakers"] == "confirmed"
    assert label_of(again, "S0") == "INT" != s0_old and label_of(again, "S1") == "PILOT_001"
    txt, md = export.to_txt(again), export.to_markdown(again)
    assert export.consistency(again, txt, md) == []
    assert "INT:" in txt and export.to_txt(doc) != txt


# -- speech attenuation (qa v2), v1 reference, speakers CLI -------------------------------------

def _tone(seconds: float, level: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * qa.ANALYSIS_RATE)) / qa.ANALYSIS_RATE
    return (level * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _timed_asr(items):
    return {"audio": {"duration": 10.0}, "segments": [{"start": 0, "end": 10, "text": "", "compression_ratio": 1.0,
            "words": [{"word": w, "start": s, "end": e, "probability": 0.9} for w, s, e in items]}]}


def test_speech_attenuation_finds_the_attenuated_segment_and_the_words_the_candidate_asr_lost():
    reference = _tone(10.0)
    candidate = reference.copy()
    candidate[int(6.0 * qa.ANALYSIS_RATE):int(7.0 * qa.ANALYSIS_RATE)] *= 0.01  # -40 dB in B's short reply
    diarization = {"exclusive": [(0.0, 5.0, "A"), (6.0, 7.0, "B"), (7.5, 10.0, "A")],
                   "regular": [(0.0, 5.0, "A"), (6.0, 7.0, "B"), (7.5, 10.0, "A")]}
    ref_asr = _timed_asr([("uno", 1.0, 1.4), ("dos", 2.0, 2.4), ("sí", 6.2, 6.5), ("claro", 6.5, 6.9), ("tres", 8.0, 8.4)])
    cand_asr = _timed_asr([("uno", 1.0, 1.4), ("dos", 2.0, 2.4), ("tres", 8.0, 8.4)])
    result = qa.speech_attenuation(reference, candidate, diarization, ref_asr, cand_asr)
    assert [(f["cluster"], f["words"], f["missing_in_candidate_asr"]) for f in result["findings"]] == [("B", 2, 2)]
    assert result["findings"][0]["attenuation_db"] > 30
    assert result["per_cluster"]["A"]["attenuated_segments"] == 0
    assert result["words_missing_in_findings"] == 2 and result["missing_word_share"] == 0.4 and result["severe"] is True
    without = qa.speech_attenuation(reference, candidate, diarization, ref_asr, None)
    assert without["asr_corroboration"] is False and without["findings"][0]["missing_in_candidate_asr"] is None


def test_speech_attenuation_ignores_mastering_alike_and_quiet_passages_without_change():
    reference = _tone(10.0) * np.linspace(0.2, 1.0, 10 * qa.ANALYSIS_RATE).astype(np.float32)
    diarization = {"exclusive": [(0.0, 10.0, "A")], "regular": [(0.0, 10.0, "A")]}
    asr = _timed_asr([("uno", 1.0, 1.4)])
    assert qa.speech_attenuation(reference, reference * 0.9, diarization, asr, asr)["findings"] == []


def test_v1_transcript_is_kept_once_as_reference(tmp_path):
    folder = tmp_path / "pilot_001"
    folder.mkdir()
    (folder / "transcript.json").write_text(json.dumps({"schema": "mares-narrative-transcript/v1"}), encoding="utf-8")
    (folder / "transcript.txt").write_text("v1 text\n", encoding="utf-8")
    pipeline.keep_v1_reference(folder)
    ref = folder / pipeline.REFERENCE_V1
    assert json.loads((ref / "transcript.json").read_text(encoding="utf-8"))["schema"].endswith("/v1")
    assert (ref / "transcript.txt").read_text(encoding="utf-8") == "v1 text\n" and not (ref / "player.html").exists()
    (folder / "transcript.json").write_text(json.dumps({"schema": "mares-narrative-transcript/v2"}), encoding="utf-8")
    (folder / "transcript.txt").write_text("v2 text\n", encoding="utf-8")
    pipeline.keep_v1_reference(folder)  # never overwritten
    assert (ref / "transcript.txt").read_text(encoding="utf-8") == "v1 text\n"


def test_speakers_cli_sets_expected_count_merges_and_separates(tmp_path, capsys):
    from mares.transcription import cli

    folder = tmp_path / "pilot_001"
    folder.mkdir()
    doc = {"schema": "mares-narrative-speakers/v2", "expected_speakers": None, "speakers": {
        "SPEAKER_00": {"label": "INT", "status": "provisional", "basis": "automatic proposal: x", "role": "main"},
        "SPEAKER_01": {"label": "PILOT_001", "status": "provisional", "basis": "automatic proposal: x", "role": "main"},
        "SPEAKER_02": {"label": "UNK", "status": "provisional", "basis": "automatic proposal: x", "role": "minor"}}}
    (folder / "speakers.json").write_text(json.dumps(doc), encoding="utf-8")
    ctx = SimpleNamespace(folder=lambda iid: tmp_path / iid,
                          manifest=lambda iid: SimpleNamespace(meta={"interviewee_label": "PILOT_001"}))
    assert cli._speakers(ctx, "pilot_001", [], False, expected="2", merges=["SPEAKER_02=SPEAKER_00"], by="FT") == 0
    saved = json.loads((folder / "speakers.json").read_text(encoding="utf-8"))
    assert saved["expected_speakers"] == 2 and "FT" in saved["expected_speakers_basis"]
    assert saved["speakers"]["SPEAKER_02"]["merged_into"] == "SPEAKER_00" and saved["speakers"]["SPEAKER_02"]["merge"] == "hand"
    assert pipeline.manual_cluster_decisions(saved) == {"SPEAKER_02": {"merged_into": "SPEAKER_00"}}
    assert pipeline.expected_speakers(saved) == 2
    assert cli._speakers(ctx, "pilot_001", [], False, merges=["SPEAKER_02=SPEAKER_02"]) == 1  # not a main cluster target
    assert cli._speakers(ctx, "pilot_001", [], False, separate=["SPEAKER_02"], expected="unknown") == 0
    saved = json.loads((folder / "speakers.json").read_text(encoding="utf-8"))
    assert pipeline.manual_cluster_decisions(saved) == {"SPEAKER_02": {"separate": True}} and pipeline.expected_speakers(saved) is None
    assert "changed; run 'render'" in capsys.readouterr().out
