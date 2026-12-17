"""Shared synthetic curation fixtures (ADR-0037, ADR-0038): one base transcript, correction cases, expected
results (including the reading view), and revision documents with their integrity hashes.

Python is the reference: ``python tests/curation_fixtures.py`` writes
``examples/synthetic/curation/`` (base transcript, its player data, cases with the expected
outcome). ``tests/test_transcription_curation.py`` checks that the files equal what this module
produces now; the browser test runs the same cases through the player's JavaScript port.
Interview ``synth_0000`` -- invented text, year 0000.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mares.transcription import curation, export, player, revisions
from mares.transcription.transcript import validate

ROOT = Path(__file__).resolve().parents[1] / "examples" / "synthetic" / "curation"
AT = "0000-01-01T00:00:00Z"


def _word(i: int, text: str, start: float | None, end: float | None, speaker: str | None, **kw: Any) -> dict[str, Any]:
    attribution = kw.get("attribution", "assigned" if speaker else "unassigned")
    return {"id": kw.get("id", f"w{i:06d}"), "text": text, "start": start, "end": end, "probability": 0.9, "speaker": speaker,
            "attribution": attribution, "overlap": False, "timed": start is not None, "origin": kw.get("origin", "asr"),
            "asr_index": i, "acoustic_speaker": speaker, "wsa1": "acoustic" if speaker else "unassigned", "wsa1_speaker": speaker,
            "rule": "r" if attribution == "reconstructed" else None}


def base_transcript() -> dict[str, Any]:
    A, B = "SPEAKER_00", "SPEAKER_01"
    spec = [
        ("Buenos", 1.0, 1.3, B), ("días.", 1.3, 1.7, B),
        ("Hola,", 2.0, 2.3, A), ("buenos", 2.3, 2.6, A), ("días.", 2.6, 3.0, A),
        ("Cuéntame", 3.5, 3.9, B), ("de", 3.9, 4.0, A), ("tu", 4.0, 4.1, B), ("barrio.", 4.1, 4.6, B),
        ("Vivo", 5.0, 5.3, A), ("cerca", 5.3, 5.6, A), ("del", 5.6, 5.7, A), ("rio.", 5.7, 6.1, A),
        ("Allí", 7.0, 7.3, A), ("hay", 7.3, 7.5, A), ("un", 7.5, 7.6, A), ("mercado.", 7.6, 8.2, A),
        ("mhm", 8.4, 8.7, None),
        ("Los", 9.0, 9.2, A), ("sábados", 9.2, 9.7, A), ("vamos", 9.7, 10.0, A), ("todos.", 10.0, 10.5, A),
    ]
    words = []
    for i, (text, s, e, sp) in enumerate(spec):
        kw: dict[str, Any] = {}
        if i == 6:
            kw["attribution"] = "reconstructed"
        if i in (14, 15):
            kw["origin"] = "asr_repair"
            kw["id"] = f"wt001_{i:03d}"
        words.append(_word(i, text, s, e, sp, **kw))
    groups = [(B, 0, 2, False), (A, 2, 5, False), (B, 5, 6, False), (A, 6, 7, False), (B, 7, 9, False),
              (A, 9, 13, False), (A, 13, 17, True), (None, 17, 18, False), (A, 18, 22, False)]
    turns = []
    for k, (sp, a, b, cont) in enumerate(groups, 1):
        ws = words[a:b]
        turns.append({"id": f"t{k:04d}", "speaker": sp, "start": ws[0]["start"], "end": ws[-1]["end"], "text": " ".join(w["text"] for w in ws),
                      "word_ids": [w["id"] for w in ws], "continues": cont, "overlap": False, "uncertain": sp is None})
    doc = {"schema": "mares-narrative-transcript/v2", "interview_id": "synth_0000", "case_id": None, "language": "es",
           "audio": {"asset_sha256": "0" * 64, "duration": 12.0, "time_base": {"definition": "synthetic"}},
           "status": {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"},
           "speakers": {A: {"label": "SYNTH_0000", "status": "provisional", "role": "main", "basis": "automatic proposal: synthetic"},
                        B: {"label": "INT", "status": "provisional", "role": "main", "basis": "automatic proposal: synthetic"},
                        "SPEAKER_02": {"label": "INT", "status": "provisional", "role": "merged", "merged_into": B, "basis": "automatic proposal: synthetic"}},
           "turns": turns, "words": words, "corrections": [], "provenance": {"pipeline": "synthetic"}}
    validate(doc)
    return doc


def _op(i: int, op_name: str, **fields: Any) -> dict[str, Any]:
    return {"id": f"c{i:04d}", "op": op_name, "by": "XX", "at": AT, **fields}


def cases(digest: str) -> list[dict[str, Any]]:
    A, B = "SPEAKER_00", "SPEAKER_01"
    raw = [
        ("turn_speaker", [_op(1, "set_speaker", words=["w000005"], prev=[B], speaker=A)]),
        ("isolated_word_back", [_op(1, "set_speaker", words=["w000006"], prev=[A], speaker=B)]),
        ("word_group_across_turns", [_op(1, "set_speaker", words=["w000004", "w000005", "w000006"], prev=[A, B, A], speaker=B)]),
        ("unk_word", [_op(1, "set_speaker", words=["w000017"], prev=[None], speaker=A)]),
        ("to_unk", [_op(1, "set_speaker", words=["w000000"], prev=[B], speaker=None)]),
        ("split_paragraph", [_op(1, "break", before="w000011", kind="paragraph")]),
        ("split_then_reassign_keeps_manual_break", [_op(1, "break", before="w000009", kind="turn"),
                                                    _op(2, "set_speaker", words=["w000005", "w000006", "w000007", "w000008"], prev=[B, A, B, B], speaker=A)]),
        ("join_auto_split", [_op(1, "join", before="w000013")]),
        ("join_different_speakers_conflicts", [_op(1, "join", before="w000005")]),
        ("edit_text", [_op(1, "text", word="w000012", prev="rio.", text="río.")]),
        ("delete_words", [_op(1, "delete", words=["w000017"], prev=["mhm"])]),
        ("delete_first_of_split_moves_break", [_op(1, "delete", words=["w000013"], prev=["Allí"])]),
        ("insert_untimed", [_op(1, "insert", after="w000016", new=[{"id": "m0001", "text": "grande"}], speaker=A)]),
        ("insert_with_span", [_op(1, "insert", after="w000021", new=[{"id": "m0001", "text": "juntos"}, {"id": "m0002", "text": "siempre."}],
                                  speaker=A, span=[10.5, 11.6])]),
        ("split_word", [_op(1, "split_word", word="w000019", prev="sábados", texts=["sába", "dos"])]),
        ("merge_words", [_op(1, "merge_words", words=["w000010", "w000011"], prev=["cerca", "del"], text="cercadel")]),
        ("speaker_rename_confirm_add", [_op(1, "speaker_label", speaker=B, label="ENTREVISTADORA"), _op(2, "speaker_confirm", speaker=A),
                                        _op(3, "speaker_add", speaker="M1", label="SPK_03"),
                                        _op(4, "set_speaker", words=["w000017"], prev=[None], speaker="M1")]),
        ("review_marks", [_op(1, "review", target="gap@7.0", status="checked"), _op(2, "interview_review", status="in_review")]),
        ("stale_prev_conflicts", [_op(1, "text", word="w000012", prev="otro", text="río."),
                                  _op(2, "set_speaker", words=["w999999"], prev=[A], speaker=B),
                                  _op(3, "text", word="w000003", prev="buenos", text="Buenos")]),
        ("undo_redo_sequence", [_op(1, "set_speaker", words=["w000006"], prev=[A], speaker=B),
                                _op(2, "text", word="w000006", prev="de", text="del"),
                                _op(3, "join", before="w000007")]),
        # v1.3 (ADR-0038): Corregir, annotations, marks, reading view
        ("replace_one_by_one", [_op(1, "replace", words=["w000012"], prev=["rio."], new=[{"id": "w000012", "text": "río."}])]),
        ("replace_two_by_one", [_op(1, "replace", words=["w000010", "w000011"], prev=["cerca", "del"],
                                    new=[{"id": "w000010", "text": "Ausländerbehörde"}])]),
        ("replace_word_for_word", [_op(1, "replace", words=["w000010", "w000011"], prev=["cerca", "del"],
                                       new=[{"id": "w000010", "text": "cerca"}, {"id": "w000011", "text": "de"}])]),
        ("replace_one_by_two", [_op(1, "replace", words=["w000019"], prev=["sábados"],
                                    new=[{"id": "m0001", "text": "sábados"}, {"id": "m0002", "text": "domingos"}])]),
        ("replace_three_by_two_keeps_break", [_op(1, "replace", words=["w000013", "wt001_014", "wt001_015"], prev=["Allí", "hay", "un"],
                                                  new=[{"id": "m0001", "text": "Allá"}, {"id": "m0002", "text": "había"}])]),
        ("replace_across_speakers_conflicts", [_op(1, "replace", words=["w000004", "w000005"], prev=["días.", "Cuéntame"],
                                                   new=[{"id": "w000004", "text": "x"}])]),
        ("replace_by_inaudible", [_op(1, "replace", words=["wt001_014", "wt001_015"], prev=["hay", "un"],
                                      new=[{"id": "m0001", "text": "[inaudible]", "kind": "annotation"}])]),
        ("insert_annotation", [_op(1, "insert", after="w000016", new=[{"id": "m0001", "text": "[risas]", "kind": "annotation"}], speaker=A)]),
        ("mark_uncertain", [_op(1, "mark", words=["w000019"], prev=[False], mark="uncertain", value=True)]),
        ("mark_uncertain_twice_conflicts", [_op(1, "mark", words=["w000019"], prev=[False], mark="uncertain", value=True),
                                            _op(2, "mark", words=["w000019"], prev=[False], mark="uncertain", value=False)]),
        ("reception_auto", [_op(1, "set_speaker", words=["w000017"], prev=[None], speaker=B)]),
        ("reception_marked_content", [_op(1, "set_speaker", words=["w000017"], prev=[None], speaker=B),
                                      _op(2, "mark", words=["w000017"], prev=[False], mark="content", value=True)]),
        ("reception_marked_by_person", [_op(1, "mark", words=["w000005"], prev=[False], mark="reception", value=True)]),
        ("reception_mark_replaces_content", [_op(1, "mark", words=["w000005"], prev=[False], mark="content", value=True),
                                             _op(2, "mark", words=["w000005"], prev=[False], mark="reception", value=True)]),
    ]
    out = []
    for name, ops in raw:
        out.append({"name": name, "corrections": {"schema": curation.SCHEMA, "interview_id": "synth_0000", "base": {"digest": digest},
                                                  "editor": "XX", "operations": ops}})
    return out


def expected(model: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    return {"lines": [list(x) for x in curation.labels_of_lines(model)],
            "words": [[w["id"], w["text"], w["start"], w["end"], w["timed"], w["speaker"], w["flags"], w.get("span")] for w in model["words"]],
            "turns": [[t["speaker"], t["word_ids"], t["continues"]] for t in curation.turns(model)],
            "speakers": model["speakers"], "review": model["review"], "interview_review": model["interview_review"],
            "applied": result["applied"], "conflicts": [c["id"] for c in result["conflicts"]], "base_matches": result["base_matches"],
            "hidden": curation.reading_hidden(model),
            "replaces": {w["id"]: w["replaces"] for w in model["words"] if w.get("replaces")}}


def revision_cases(digest: str) -> list[dict[str, Any]]:
    """Revision documents and their identity: the player must compute the same hashes and ids."""
    ops = [_op(1, "text", word="w000012", prev="rio.", text="río."),
           _op(2, "insert", after="w000021", new=[{"id": "m0001", "text": "juntos"}], speaker="SPEAKER_00", span=[10.5, 11.0]),
           _op(3, "speaker_label", speaker="SPEAKER_01", label="ENTREVISTADORA Ñ")]
    first = revisions.make_revision("synth_0000", seq=1, parent=None, base_digest=digest, by="XX", kind="edit",
                                    operations=ops[:1], saved_at="0000-01-01T10:00:00Z")
    second = revisions.make_revision("synth_0000", seq=2, parent=first, base_digest=digest, by="X.Y", kind="edit",
                                     operations=ops, saved_at="0000-01-01T10:05:00Z", note="«nota» — 2.0 s")
    migrated = revisions.make_revision("synth_0000", seq=1, parent=None, base_digest=digest, by="XX", kind="migration",
                                       operations=ops[:2], saved_at="0000-01-01T09:00:00Z",
                                       source={"file": "transcript.corrections.json", "sha256": "0" * 64, "imported": None})
    tampered = json.loads(json.dumps(second))
    tampered["operations"][0]["text"] = "rio"
    draft = {"schema": revisions.DRAFT_SCHEMA, "interview_id": "synth_0000", "parent": {"revision": second["revision"],
             "sha256": second["integrity"]["payload_sha256"]}, "base": {"digest": digest}, "by": "XX",
             "saved_at": "0000-01-01T10:06:00Z", "operations": ops}
    draft["integrity"] = {"payload_sha256": revisions.payload_sha256(draft)}
    return [{"name": "first", "doc": first, "valid": True}, {"name": "second", "doc": second, "valid": True},
            {"name": "migration", "doc": migrated, "valid": True}, {"name": "tampered", "doc": tampered, "valid": False},
            {"name": "draft", "doc": draft, "valid": True, "draft": True}]


def build_all() -> dict[str, str]:
    doc = base_transcript()
    txt = export.to_txt(doc)
    data = player.build_player_data(doc, txt=txt, review=[{"id": "gap@7.0", "kind": "asr_repaired", "s": 7.3, "e": 7.6}])
    model = curation.model_from_transcript(doc)
    items = []
    for case in cases(curation.digest(model)):
        m, result = curation.apply(model, case["corrections"])
        items.append({**case, "expected": expected(m, result)})
    dump = lambda obj: json.dumps(obj, ensure_ascii=False, indent=1) + "\n"
    return {"transcript.json": dump(doc), "transcript.player.json": player.player_json(data), "cases.json": dump(items),
            "revisions.json": dump(revision_cases(curation.digest(model)))}


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, text in build_all().items():
        (ROOT / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {ROOT}")
