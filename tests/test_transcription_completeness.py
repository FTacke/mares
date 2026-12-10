"""ASR completeness and consolidation (ADR-0036) on synthetic word lists -- no audio, no model."""

from __future__ import annotations

import numpy as np

from mares.transcription import completeness as C
from mares.transcription import consolidate as K
from mares.transcription import structure

VOCAB = ["casa", "perro", "agua", "mesa", "luna", "camino", "verde", "rio", "pan", "sol", "tierra", "viento"]


def make_words(start: float, end: float, step: float = 0.4, offset: int = 0) -> list[dict]:
    out, t, k = [], start, offset
    while t + 0.3 <= end:
        out.append({"word": " " + VOCAB[k % len(VOCAB)] + str(k), "start": round(t, 3), "end": round(t + 0.3, 3), "probability": 0.9})
        t += step
        k += 1
    return out


def asr(words: list[dict], per_segment: int = 8) -> dict:
    segs = []
    for i in range(0, len(words), per_segment):
        chunk = words[i:i + per_segment]
        segs.append({"start": chunk[0]["start"], "end": chunk[-1]["end"], "text": "".join(w["word"] for w in chunk),
                     "avg_logprob": -0.2, "no_speech_prob": 0.0, "compression_ratio": 1.2, "words": chunk})
    return {"segments": segs, "model": {}, "decode": {}, "versions": {}, "audio": {"duration": 120.0}}


def diar(*spans: tuple[float, float]) -> dict:
    return {"regular": [[a, b, "SPEAKER_00"] for a, b in spans], "exclusive": [[a, b, "SPEAKER_00"] for a, b in spans]}


DUR = 120.0


def full_and_gap(gap: tuple[float, float]) -> tuple[list[dict], list[dict]]:
    full = make_words(5.0, 100.0)
    base = [w for w in full if not (gap[0] <= w["start"] < gap[1])]
    return full, base


# -- detection -------------------------------------------------------------------------------------

def test_speech_without_words_is_an_urgent_finding_and_the_pause_is_not() -> None:
    full, base = full_and_gap((40.0, 70.0))
    d = diar((5.0, 100.0))
    r = C.detect(asr(base), d, DUR, alt_asr=asr(full))
    urgent = [f for f in r["findings"] if f["class"] == "urgent"]
    assert len(urgent) == 1 and 39.5 <= urgent[0]["start"] <= 40.5 and 69.5 <= urgent[0]["end"] <= 70.5
    assert urgent[0]["pattern"] == "between_segments"
    # a pause of 30 s without diarized speech and without words is not a finding
    pause_words = [w for w in full if not (40.0 <= w["start"] < 70.0)]
    r2 = C.detect(asr(pause_words), diar((5.0, 40.0), (70.0, 100.0)), DUR)
    assert r2["findings"] == []


def test_ordinary_gaps_between_words_give_no_findings() -> None:
    words = make_words(5.0, 100.0, step=0.9)  # 0.6 s between words: pad + cap still cover
    r = C.detect(asr(words), diar((5.0, 100.0)), DUR)
    assert r["finding_count"] == 0


def test_short_missing_backchannel_is_found() -> None:
    a = make_words(5.0, 30.0)
    b = make_words(32.0, 60.0, offset=100)
    alt_extra = [{"word": " mhm", "start": 30.6, "end": 31.4, "probability": 0.8}]
    r = C.detect(asr(a + b), diar((5.0, 60.0)), DUR, alt_asr=asr(a + alt_extra + b))
    assert len(r["findings"]) == 1
    f = r["findings"][0]
    assert f["class"] in ("ambiguous", "minor") and f["alt_unmatched_words"] == 1


def test_gaps_at_start_and_end_are_marked() -> None:
    words = make_words(20.0, 90.0)
    r = C.detect(asr(words), diar((2.0, 115.0)), DUR)
    patterns = sorted(f["pattern"] for f in r["findings"])
    assert any(p.endswith("@start") for p in patterns) and any(p.endswith("@end") for p in patterns)


def test_stretched_timestamp_does_not_cover_a_passage() -> None:
    words = make_words(5.0, 40.0) + [{"word": " larga", "start": 40.0, "end": 55.0, "probability": 0.5}] + make_words(55.0, 80.0, offset=200)
    r = C.detect(asr(words), diar((5.0, 80.0)), DUR)
    f = [f for f in r["findings"] if f["class"] == "urgent"]
    assert f and f[0]["pattern"].startswith("stretched_timestamps")


def test_repetition_loop_covers_nothing_but_repeated_backchannels_do() -> None:
    loop = [{"word": w, "start": 0, "end": 0, "probability": 0.9} for w in (" no", " lo", " se")]
    segs = []
    for k in range(4):
        t0 = 20.0 + k * 2.5
        segs.append({"start": t0, "end": t0 + 2.0, "text": " no lo se", "compression_ratio": 1.0,
                     "words": [{**w, "start": t0 + i * 0.6, "end": t0 + i * 0.6 + 0.4} for i, w in enumerate(loop)]})
    assert C.loop_segments({"segments": segs}) == {0, 1, 2, 3}
    backchannels = [{"start": 20.0 + k, "end": 20.5 + k, "text": " sí.", "words": [{"word": " sí.", "start": 20.0 + k, "end": 20.5 + k}]}
                    for k in range(5)]
    assert C.loop_segments({"segments": backchannels}) == set()


def test_vad_two_of_three_vote_drops_single_source_speech() -> None:
    n = 100
    d = diar((0.0, 5.0))  # diarization alone says 0-5 s
    speech, _ = C.evidence(d, n, level_db=np.full(n, -80.0), vad=[[3.0, 8.0]])
    assert speech[35] and not speech[10] and not speech[70]  # 3-5 s: diarization + VAD


def test_a_word_elsewhere_is_no_evidence_of_coverage() -> None:
    base = make_words(5.0, 30.0) + make_words(60.0, 90.0, offset=500)
    alt = base + [{"word": " casa0", "start": 40.0, "end": 40.3, "probability": 0.9}]  # same form as the first base word
    extra = C.unmatched_alt(C.words_of(asr(base)), C.words_of(asr(alt)))
    assert [round(w["start"], 1) for w in extra] == [40.0]


# -- consolidation ---------------------------------------------------------------------------------

def _run(base, alt, d, repairs=None, plan_override=None):
    a = K.analyse(asr(base), "original", asr(alt) if alt is not None else None, "reuse" if alt is not None else None, d, DUR,
                  level_db=None, vad=None)
    plan = plan_override or K.plan(a["detection"]["findings"], a["tier0"], DUR)
    segs, report = K.run(asr(base), "original", asr(alt) if alt is not None else None, "reuse" if alt is not None else None, d, DUR,
                         plan, repairs or {}, level_db=None, vad=None)
    return plan, segs, report


def test_second_asr_fills_a_gap_without_duplicates_and_keeps_every_base_word() -> None:
    full, base = full_and_gap((40.0, 52.0))
    plan, segs, report = _run(base, full, diar((5.0, 100.0)))
    words = [w for s in segs for w in s["words"]]
    base_ids = {f"w{i:06d}" for i in range(len(base))}
    assert base_ids <= {w["id"] for w in words}
    norms = [(round(w["start"], 2), C.norm(w["word"])) for w in words]
    assert len(norms) == len(set(norms))
    assert [w["start"] for w in words] == sorted(w["start"] for w in words)
    d = report["decisions"][0]
    assert d["decision"] == "inserted" and d["source"] == "reuse" and all(i.startswith("wr") for i in d["inserted_ids"])
    assert report["totals"]["remaining_urgent_minor"] == 0


def test_urgent_gap_is_redecoded_and_local_times_go_back_on_the_time_axis() -> None:
    full, base = full_and_gap((40.0, 70.0))
    a = K.analyse(asr(base), "original", None, None, diar((5.0, 100.0)), DUR, level_db=None, vad=None)
    plan = K.plan(a["detection"]["findings"], a["tier0"], DUR)
    assert len(plan["clips"]) == 2  # 30 s > core_max: two cores
    c1, c2 = plan["clips"]
    assert c1["core_end"] == c2["core_start"] and c1["end"] > c2["start"]  # cores touch, contexts overlap
    assert all(c["end"] - c["start"] <= 30.0 for c in plan["clips"])
    clips = []
    for c in plan["clips"]:
        inside = [w for w in full if c["start"] <= w["start"] and w["end"] <= c["end"]]  # the decode sees the context too
        clips.append({"id": c["id"], "start": c["start"], "segments": [{
            "text": "".join(w["word"] for w in inside), "avg_logprob": -0.3, "no_speech_prob": 0.01, "compression_ratio": 1.3,
            "words": [{**w, "local_start": round(w["start"] - c["start"], 3), "local_end": round(w["end"] - c["start"], 3)} for w in inside]}]})
    segs, report = K.run(asr(base), "original", None, None, diar((5.0, 100.0)), DUR, plan, {"repair_turbo": {"clips": clips}},
                         level_db=None, vad=None)
    words = [w for s in segs for w in s["words"]]
    inserted = [w for w in words if w["source"] == "repair_turbo"]
    expected = [w for w in full if 40.0 <= w["start"] < 70.0]
    assert [C.norm(w["word"]) for w in inserted] == [C.norm(w["word"]) for w in expected]  # no duplicate from overlapping contexts
    for w in inserted:
        clip = next(c for c in plan["clips"] if c["id"] == w["clip"])
        assert abs(w["start"] - (clip["start"] + w["local_start"])) < 1e-6
    assert report["decisions"][0]["source"] == "repair_turbo" and report["decisions"][0]["uncertainty"] == "re-decode only"


def test_repair_is_preferred_over_the_second_asr_and_disagreement_is_recorded() -> None:
    full, base = full_and_gap((40.0, 46.0))
    alt = base + [{"word": " otra" + str(k), "start": 40.0 + k * 0.5, "end": 40.3 + k * 0.5, "probability": 0.99} for k in range(12)]
    alt.sort(key=lambda w: w["start"])
    finding = None
    a = K.analyse(asr(base), "original", asr(alt), "reuse", diar((5.0, 100.0)), DUR, level_db=None, vad=None)
    finding = a["detection"]["findings"][0]
    plan = {"clips": [{"id": "c001", "finding": finding["id"], "core_start": finding["start"], "core_end": finding["end"],
                       "start": finding["start"] - 3, "end": finding["end"] + 3}], "findings": {finding["id"]: "test"}}
    inside = [w for w in full if 40.0 <= w["start"] < 46.0]
    repairs = {"repair_turbo": {"clips": [{"id": "c001", "segments": [{"text": "x", "avg_logprob": -0.9, "no_speech_prob": 0.1,
                                                                        "compression_ratio": 1.2, "words": inside}]}]}}
    _plan, segs, report = _run(base, alt, diar((5.0, 100.0)), repairs, plan)
    d = report["decisions"][0]
    assert d["source"] == "repair_turbo" and d["uncertainty"] == "re-decode and second ASR disagree"


def test_hallucinated_or_looping_candidates_are_rejected_and_the_finding_stays_open() -> None:
    full, base = full_and_gap((40.0, 50.0))
    loop = []
    for k in range(4):
        t0 = 40.0 + k * 2.4
        loop.append({"start": t0, "end": t0 + 2.0, "text": " gracias por ver", "avg_logprob": -0.2, "no_speech_prob": 0.0,
                     "compression_ratio": 1.0, "words": [{"word": w, "start": t0 + i * 0.6, "end": t0 + i * 0.6 + 0.4, "probability": 0.9}
                                                       for i, w in enumerate((" gracias", " por", " ver"))]})
    alt_asr = asr(base)
    alt_asr["segments"] = sorted(alt_asr["segments"] + loop, key=lambda s: s["start"])
    a = K.analyse(asr(base), "original", alt_asr, "reuse", diar((5.0, 100.0)), DUR, level_db=None, vad=None)
    f = [x for x in a["detection"]["findings"] if x["class"] != "ambiguous"][0]
    assert "repetition loop" in a["tier0"][f["id"]]["problems"]
    silent = {"repair_turbo": {"clips": [{"id": "c001", "segments": [{"text": " hola", "avg_logprob": -1.5, "no_speech_prob": 0.9,
                                                                       "compression_ratio": 1.0,
                                                                       "words": [{"word": " hola", "start": 44.0, "end": 44.3}]}]}]}}
    plan = {"clips": [{"id": "c001", "finding": f["id"], "core_start": f["start"], "core_end": f["end"], "start": 37.0, "end": 53.0}],
            "findings": {f["id"]: "test"}}
    segs, report = K.run(asr(base), "original", alt_asr, "reuse", diar((5.0, 100.0)), DUR, plan, silent, level_db=None, vad=None)
    d = next(x for x in report["decisions"] if x["finding"] == f["id"])
    assert d["decision"] == "open"
    assert any(r["class"] != "ambiguous" for r in report["remaining"])


def test_stretched_base_word_is_superseded_when_the_candidate_contains_it() -> None:
    before = make_words(5.0, 40.0)
    after = make_words(55.0, 80.0, offset=300)
    long_word = {"word": " camino99", "start": 40.0, "end": 54.5, "probability": 0.4}
    passage = [{"word": " camino99", "start": 40.0, "end": 40.4, "probability": 0.9}] + make_words(40.6, 54.5, offset=600)
    base = before + [long_word] + after
    alt = before + passage + after
    _plan, segs, report = _run(base, alt, diar((5.0, 80.0)))
    d = next(x for x in report["decisions"] if x["class"] == "urgent")
    assert d["superseded_ids"] == [f"w{len(before):06d}"]
    words = [w for s in segs for w in s["words"]]
    assert all(w["end"] - w["start"] < 2.5 for w in words)


def test_overlapping_inserted_word_does_not_replace_a_kept_base_word() -> None:
    base = make_words(5.0, 40.0) + [{"word": " solo", "start": 45.0, "end": 45.6, "probability": 0.9}] + make_words(52.0, 80.0, offset=300)
    alt = base[:-0] + [{"word": " otro", "start": 45.1, "end": 45.5, "probability": 0.9},
                      {"word": " dos", "start": 47.0, "end": 47.3, "probability": 0.9}]
    alt.sort(key=lambda w: w["start"])
    _plan, segs, report = _run(base, alt, diar((5.0, 80.0)))
    words = [C.norm(w["word"]) for s in segs for w in s["words"]]
    assert "solo" in words and "otro" not in words and "dos" in words


def test_consolidated_words_keep_ids_and_origins_in_the_transcript() -> None:
    full, base = full_and_gap((40.0, 52.0))
    _plan, segs, _report = _run(base, full, diar((5.0, 100.0)))
    words = structure.asr_words({"segments": segs})
    assert all(w["timed"] for w in words)
    assert {w["origin"] for w in words} == {"asr", "asr_reuse"}
    assert words[0]["id"] == "w000000" and words[0]["asr_index"] == 0
    assert len({w["id"] for w in words}) == len(words)


def test_result_is_deterministic() -> None:
    full, base = full_and_gap((40.0, 52.0))
    one = _run(base, full, diar((5.0, 100.0)))
    two = _run(base, full, diar((5.0, 100.0)))
    assert one[1] == two[1] and one[2]["decisions"] == two[2]["decisions"]
