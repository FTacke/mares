"""Speaker continuity ``mares-sc1``: from technical clusters and WSA1 words to the persons who speak.

WSA1 (:mod:`.attribution`) deliberately answers only one question per word -- which diarization
cluster is active at its midpoint -- and leaves a word unassigned when there is none. In narrative
interviews that rule alone fragments the conversation (ADR-0034): Whisper stretches the first word
of a segment back into the preceding pause, so its midpoint falls into the gap between two
diarization segments of the *same* speaker; tiny DiariZen clusters cut short pieces out of long
contributions; and every change of technical id, or to "no id", started a new turn.

This stage reconstructs the speaking persons without touching the evidence: the diarization, the
WSA1 result and every ASR word and timestamp stay as they are and are kept on each word
(``acoustic_speaker``, ``wsa1``, ``wsa1_speaker``). On top of them it sets ``speaker`` (the person,
named by the id of its main cluster), ``attribution`` (``assigned``, ``overlap``, ``reconstructed``
or ``unassigned``) and ``rule`` (which rule decided, ``None`` = acoustic as WSA1 had it).

Order of the rules -- each one only acts on what the previous ones left open:

1. **Persons** (:func:`consolidate`). Main clusters are persons: the ``expected`` largest when the
   number of speakers is known, otherwise every cluster with at least ``main_share`` of speaking
   time. A smaller cluster is *merged* into a main cluster only on acoustic evidence: the mean
   cosine similarity of its DiariZen embeddings to that person's profile is high enough and clearly
   above the other persons'. The speaking time alone never merges a cluster. A person may merge or
   separate clusters by hand in ``speakers.json``; that decision wins.
2. **Partial coverage** -- an unassigned word that exactly one person's exclusive diarization
   segments overlap (the midpoint just missed it) goes to that person.
3. **Minor-cluster runs** -- words of a cluster that stayed unmerged: inside one person's
   contribution and not a self-contained short reply they continue that person; a self-contained
   backchannel between two stretches of one person goes to the other person only when exactly two
   speakers are confirmed; anything else stays unresolved.
4. **Gap closure** -- a short run of still unassigned words between two stretches of the same
   person, with short pauses, continues that person -- unless it consists only of listener tokens
   (``sí``, ``claro``, ``ajá`` ...) set off by a pause, which may be the other person's reply.
5. **Boundary gaps** -- unassigned words between two different persons are split at the clearly
   longest pause; without a clear pause they stay unresolved.
6. **Islands** -- one or two words of person B inside a contribution of person A are A's when
   they cannot be a reply: they open with a function word, or follow and precede A without any
   pause where A's voice is also active; listener tokens are never absorbed.

Words that stay unresolved keep ``speaker = None`` and form an ``UNK`` contribution; nothing is
assigned only to make that label disappear. A known number of speakers is used for two things only:
how many main clusters there are, and the reply rule in step 3.
"""

from __future__ import annotations

import bisect
import unicodedata
from collections import Counter
from typing import Any, Iterable, Sequence

import numpy as np

from . import attribution

METHOD = "mares-sc1"
PARAMS: dict[str, Any] = {
    "version": "mares-sc1/v1",
    "main_share": 0.05,               # unknown number of speakers: a cluster with this share of speaking time is a person
    "merge_min_embeddings": 3,
    "merge_min_similarity": 0.5,       # cosine of the cluster's mean embedding to the person's profile
    "merge_min_margin": 0.15,          # ... and above every other person by at least this much
    "embedding_min_frames": 25,        # a (chunk, local speaker) embedding counts with this many active frames
    "embedding_min_purity": 0.8,       # ... of which this share lies in one cluster's exclusive segments
    "coverage_min": 0.1,               # partial coverage: share of the word's span
    "gap_max_words": 4,
    "gap_max_seconds": 3.0,
    "gap_max_pause": 1.0,
    "reply_pause": 0.3,                # a listener token set off by this pause on either side may be a reply
    "boundary_clear_seconds": 0.15,    # the longest pause must exceed the next by this much
    "island_max_words": 2,
    "island_max_seconds": 1.2,
    "island_tight_pause": 0.15,
    "island_fw_pause": 0.3,
    "island_min_flank_cover": 0.2,
}

# Listener tokens and function words (Spanish), only used as guards and as signs of a clause start.
LISTENER_TOKENS = frozenset({
    "si", "no", "aja", "ajam", "claro", "mhm", "mm", "mmm", "hm", "hmm", "um", "uh", "eh", "ah", "oh", "ujum", "mjm",
    "vale", "ok", "okay", "exacto", "exactamente", "ya", "bueno", "vaya", "cierto", "perfecto", "bien", "dale", "sale",
    "entiendo", "correcto", "seguro", "verdad", "aha", "ajah", "anda", "orale", "pues", "oye", "mira",
})
FUNCTION_WORDS = frozenset({
    "y", "e", "o", "u", "que", "pero", "porque", "pues", "entonces", "cuando", "donde", "como", "si", "ni", "sino",
    "aunque", "de", "del", "a", "al", "en", "con", "por", "para", "sin", "la", "el", "los", "las", "lo", "un", "una",
    "unos", "unas", "se", "me", "te", "le", "les", "nos", "mi", "su", "sus", "mis", "tu", "tus", "es", "muy", "mas",
    "tambien", "este", "esta", "eso", "esa", "ese", "esto", "estos", "esas", "esos", "hasta", "desde", "sobre", "entre",
})

ASSIGNED, OVERLAP, RECONSTRUCTED, UNASSIGNED = "assigned", "overlap", "reconstructed", "unassigned"


def norm_token(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return "".join(ch for ch in text if ch.isalnum())


def is_listener_run(words: Sequence[dict[str, Any]]) -> bool:
    tokens = [norm_token(w["text"]) for w in words]
    return bool(tokens) and all(t in LISTENER_TOKENS for t in tokens if t) and any(tokens)


def opens_with_function_word(words: Sequence[dict[str, Any]]) -> bool:
    first = norm_token(words[0]["text"]) if words else ""
    return first in FUNCTION_WORDS and first not in LISTENER_TOKENS


# -- 1. persons ------------------------------------------------------------------------------------

def speaking_seconds(exclusive: Iterable[Sequence[Any]], clusters: Iterable[str]) -> dict[str, float]:
    total = {c: 0.0 for c in clusters}
    for start, end, cid in exclusive:
        total[cid] = total.get(cid, 0.0) + max(0.0, float(end) - float(start))
    return total


def cluster_embeddings(diarization: dict[str, Any], evidence: dict[str, np.ndarray] | None,
                       p: dict[str, Any] = PARAMS) -> dict[str, np.ndarray]:
    """Unit-length DiariZen embeddings per cluster: every (chunk, local speaker) whose active frames
    lie mostly (``embedding_min_purity``) in one cluster's exclusive segments."""
    if not evidence or "embeddings" not in evidence or "segmentations" not in evidence:
        return {}
    seg, emb = evidence["segmentations"], evidence["embeddings"]
    window = evidence.get("window_chunk")
    if window is None or seg.ndim != 3 or emb.ndim != 3:
        return {}
    start, duration, step = (float(x) for x in window)
    n_chunks, n_frames, n_local = seg.shape
    clusters = list(diarization["speakers"])
    res = 0.02
    length = int(float(diarization["audio"]["duration"]) / res) + 2
    label = np.full(length, -1, dtype=np.int32)
    for s, e, cid in diarization["exclusive"]:
        label[int(float(s) / res):int(float(e) / res)] = clusters.index(cid)
    frame = duration / n_frames
    out: dict[int, list[np.ndarray]] = {}
    for c in range(n_chunks):
        t0 = start + c * step
        for k in range(n_local):
            active = np.flatnonzero(seg[c, :, k] > 0.5)
            vec = emb[c, k]
            if len(active) < p["embedding_min_frames"] or not np.all(np.isfinite(vec)):
                continue
            idx = np.clip(((t0 + active * frame) / res).astype(np.int64), 0, length - 1)
            hits = label[idx]
            hits = hits[hits >= 0]
            if len(hits) < p["embedding_min_frames"] // 2:
                continue
            counts = np.bincount(hits, minlength=len(clusters))
            top = int(counts.argmax())
            if counts[top] / counts.sum() < p["embedding_min_purity"]:
                continue
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                out.setdefault(top, []).append(vec / norm)
    return {clusters[k]: np.array(v) for k, v in out.items()}


def consolidate(diarization: dict[str, Any], evidence: dict[str, np.ndarray] | None, expected: int | None,
                manual: dict[str, dict[str, Any]] | None = None, p: dict[str, Any] = PARAMS) -> dict[str, dict[str, Any]]:
    """Per technical cluster: ``role`` (main / merged / minor), ``person`` (main cluster id or None), basis, evidence."""
    clusters = list(diarization["speakers"])
    seconds = speaking_seconds(diarization["exclusive"], clusters)
    total = sum(seconds.values()) or 1.0
    ranked = sorted(clusters, key=lambda c: (-seconds[c], c))
    if expected:
        mains = [c for c in ranked[:expected] if seconds[c] > 0]
    else:
        mains = [c for c in ranked if seconds[c] / total >= p["main_share"]] or ranked[:1]
    vectors = cluster_embeddings(diarization, evidence, p)
    profiles = {}
    for c in mains:
        if c in vectors and len(vectors[c]):
            mean = vectors[c].mean(axis=0)
            profiles[c] = mean / (np.linalg.norm(mean) or 1.0)
    result: dict[str, dict[str, Any]] = {}
    for c in clusters:
        share = round(seconds[c] / total, 4)
        if c in mains:
            result[c] = {"role": "main", "person": c, "share": share, "basis": "main cluster"
                         + (f" (one of the {expected} confirmed speakers)" if expected else f" (>= {p['main_share']:.0%} of speaking time)")}
            continue
        entry: dict[str, Any] = {"role": "minor", "person": None, "share": share}
        sims = {}
        if c in vectors and profiles:
            mean = vectors[c].mean(axis=0)
            mean = mean / (np.linalg.norm(mean) or 1.0)
            sims = {m: round(float(mean @ prof), 3) for m, prof in profiles.items()}
            entry["embedding"] = {"n": int(len(vectors[c])), "similarity": sims}
        if sims:
            best = max(sims, key=sims.get)
            others = [v for m, v in sims.items() if m != best]
            margin = sims[best] - max(others) if others else sims[best]
            entry["nearest_person"] = best
            if (len(vectors[c]) >= p["merge_min_embeddings"] and sims[best] >= p["merge_min_similarity"]
                    and margin >= p["merge_min_margin"]):
                entry.update(role="merged", person=best,
                             basis=f"embedding similarity {sims[best]:.2f} to {best}, margin {margin:.2f}")
        if entry["role"] == "minor":
            entry["basis"] = ("no embedding evidence" if not sims else
                              f"embedding evidence too weak to merge (best {max(sims.values()):.2f})")
        result[c] = entry
    for c, decision in (manual or {}).items():  # a person's decision in speakers.json wins
        if c not in result or c in mains:
            continue
        target = decision.get("merged_into")
        if target in mains:
            result[c].update(role="merged", person=target, basis="merged by hand (speakers.json)")
        elif decision.get("separate"):
            result[c].update(role="minor", person=None, basis="kept separate by hand (speakers.json)")
    return result


# -- 2.-6. words -----------------------------------------------------------------------------------

def _person_rows(exclusive: Iterable[Sequence[Any]], persons: dict[str, dict[str, Any]]) -> list[tuple[float, float, str]]:
    rows = []
    for s, e, cid in exclusive:
        key = persons[cid]["person"] or f"minor:{cid}"
        rows.append((float(s), float(e), key))
    return sorted(rows)


class _Cover:
    def __init__(self, rows: list[tuple[float, float, str]]):
        self.rows = rows
        self.starts = [r[0] for r in rows]

    def by_key(self, s: float, e: float) -> dict[str, float]:
        span = max(e - s, 1e-3)
        i = max(0, bisect.bisect_right(self.starts, s) - 1)
        out: dict[str, float] = {}
        # rows are sorted by start and do not overlap much; walk back a little for long rows
        j = max(0, i - 3)
        while j < len(self.rows) and self.rows[j][0] < e:
            a, b, k = self.rows[j]
            o = min(b, e) - max(a, s)
            if o > 0:
                out[k] = out.get(k, 0.0) + o / span
            j += 1
        return out


def _pause(a: dict[str, Any] | None, b: dict[str, Any] | None) -> float:
    if a is None or b is None or not a["timed"] or not b["timed"]:
        return float("inf")
    return max(0.0, b["start"] - a["end"])


def _runs(labels: list[Any]) -> list[tuple[Any, int, int]]:
    runs: list[tuple[Any, int, int]] = []
    for i, lab in enumerate(labels):
        if runs and runs[-1][0] == lab:
            runs[-1] = (lab, runs[-1][1], i)
        else:
            runs.append((lab, i, i))
    return runs


def _is_person(lab: Any) -> bool:
    return isinstance(lab, str) and not lab.startswith("minor:")


def reconstruct(words: list[dict[str, Any]], diarization: dict[str, Any], persons: dict[str, dict[str, Any]],
                expected: int | None, segments: Sequence[int] | None = None, p: dict[str, Any] = PARAMS) -> dict[str, int]:
    """Set ``speaker``, ``attribution``, ``rule`` and the evidence fields on every word (in place).

    ``words`` come from :func:`.structure.asr_words`; ``segments`` gives each word's Whisper segment
    (:func:`.structure.asr_segment_index`), used only to place words at a change of speaker.
    Returns counts per rule.
    """
    spans = [(w["start"], w["end"]) if w["timed"] else None for w in words]
    wsa = attribution.attribute(spans, diarization["regular"], diarization["exclusive"])
    regular_person = _Cover(_person_rows(diarization["regular"], persons))
    exclusive_person = _Cover(_person_rows(diarization["exclusive"], persons))
    main_persons = sorted({v["person"] for v in persons.values() if v["person"]})

    def key_of(cid: str | None) -> str | None:
        if cid is None:
            return None
        return persons[cid]["person"] or f"minor:{cid}"

    labels: list[Any] = []
    rules: list[str | None] = []
    for w, row in zip(words, wsa):
        w["acoustic_speaker"] = row["acoustic_speaker"]
        w["wsa1"] = row["decision"]
        w["wsa1_speaker"] = row["continuity_speaker"] if row["decision"] != attribution.UNASSIGNED else None
        # overlap is between persons: two clusters of one person talking "together" is no overlap
        w["overlap"] = len({key_of(c) for c in row.get("active_speakers") or []}) > 1
        lab = key_of(w["wsa1_speaker"])
        rule = None
        if lab is not None and w["wsa1_speaker"] and persons[w["wsa1_speaker"]]["role"] == "merged":
            rule = "cluster_merge"
        if lab is None and w["timed"]:  # 2. partial coverage
            cover = {k: v for k, v in exclusive_person.by_key(w["start"], w["end"]).items() if v >= p["coverage_min"]}
            if len(cover) == 1:
                lab = next(iter(cover))
                rule = "partial_coverage"
        labels.append(lab)
        rules.append(rule)

    timed = [i for i, w in enumerate(words) if w["timed"]]
    tw = [words[i] for i in timed]
    tseg = [segments[i] for i in timed] if segments is not None else None
    tl = [labels[i] for i in timed]
    tr = [rules[i] for i in timed]

    def flank(runs: list, r: int) -> tuple[Any, Any, float, float]:
        _, a, b = runs[r]
        left = runs[r - 1][0] if r > 0 else None
        right = runs[r + 1][0] if r + 1 < len(runs) else None
        before = _pause(tw[a - 1], tw[a]) if a > 0 else float("inf")
        after = _pause(tw[b], tw[b + 1]) if b + 1 < len(tw) else float("inf")
        return left, right, before, after

    def setrun(a: int, b: int, lab: Any, rule: str) -> None:
        for k in range(a, b + 1):
            tl[k] = lab
            tr[k] = rule

    # 3. minor-cluster runs
    runs = _runs(tl)
    for r, (lab, a, b) in enumerate(runs):
        if not (isinstance(lab, str) and lab.startswith("minor:")):
            continue
        left, right, before, after = flank(runs, r)
        seg = tw[a:b + 1]
        reply = is_listener_run(seg) and (before >= p["reply_pause"] or after >= p["reply_pause"])
        if seg[-1]["end"] - seg[0]["start"] > p["gap_max_seconds"]:
            setrun(a, b, None, "unresolved_minor_cluster")  # a longer stretch of its own voice is not a fragment
        elif _is_person(left) and left == right:
            if not reply:
                setrun(a, b, left, "minor_cluster_continuation")
            elif expected == 2 and len(main_persons) == 2:
                other = next(m for m in main_persons if m != left)
                setrun(a, b, other, "minor_cluster_reply_two_speakers")
            else:
                setrun(a, b, None, "unresolved_minor_cluster")
        elif not reply and _is_person(left) and _is_person(right) and abs(before - after) >= p["boundary_clear_seconds"]:
            setrun(a, b, left if before < after else right, "minor_cluster_boundary")
        elif not reply and _is_person(left) and right is None and before <= p["gap_max_pause"]:
            setrun(a, b, left, "minor_cluster_continuation")
        elif not reply and _is_person(right) and left is None and after <= p["gap_max_pause"]:
            setrun(a, b, right, "minor_cluster_continuation")
        else:
            setrun(a, b, None, "unresolved_minor_cluster")

    # 4./5. runs without a person
    runs = _runs(tl)
    for r, (lab, a, b) in enumerate(runs):
        if lab is not None:
            continue
        left, right, before, after = flank(runs, r)
        seg = tw[a:b + 1]
        duration = seg[-1]["end"] - seg[0]["start"]
        reply = is_listener_run(seg) and (before >= p["reply_pause"] or after >= p["reply_pause"])
        short = len(seg) <= p["gap_max_words"] and duration <= p["gap_max_seconds"]
        if _is_person(left) and left == right:
            if short and not reply and before <= p["gap_max_pause"] and after <= p["gap_max_pause"]:
                setrun(a, b, left, "gap_closure")
        elif _is_person(left) and _is_person(right) and short:
            # a change of speaker: where does the run belong? (a listener token may be either one's)
            pauses = [before] + [_pause(seg[k], seg[k + 1]) for k in range(len(seg) - 1)] + [after]
            order = sorted(range(len(pauses)), key=lambda k: -pauses[k])
            cut, rule = order[0], "boundary_pause"
            clear = len(pauses) == 1 or pauses[cut] - pauses[order[1]] >= p["boundary_clear_seconds"]
            if not clear and tseg is not None:  # Whisper decoded the run together with one side
                run_segments = set(tseg[a:b + 1])
                seg_left, seg_right = tseg[a - 1], tseg[b + 1]
                if seg_left != seg_right and run_segments == {seg_right}:
                    cut, clear, rule = 0, True, "boundary_asr_segment"
                elif seg_left != seg_right and run_segments == {seg_left}:
                    cut, clear, rule = len(seg), True, "boundary_asr_segment"
            if not clear:  # both voices overlap the words: a clear majority of coverage decides
                sides = []
                for w in seg:
                    cov = exclusive_person.by_key(w["start"], w["end"])
                    cl, cr = cov.get(left, 0.0), cov.get(right, 0.0)
                    sides.append(0 if cl >= p["coverage_min"] and cl >= 2 * cr else 1 if cr >= p["coverage_min"] and cr >= 2 * cl else None)
                if None not in sides and sides == sorted(sides):
                    cut, clear, rule = sides.count(0), True, "boundary_coverage"
            if clear:
                for k in range(len(seg)):
                    tl[a + k] = left if k < cut else right
                    tr[a + k] = rule
        elif _is_person(left) and right is None and short and not reply and before <= p["gap_max_pause"]:
            setrun(a, b, left, "edge_continuation")
        elif _is_person(right) and left is None and short and not reply and after <= p["gap_max_pause"]:
            setrun(a, b, right, "edge_continuation")

    # 6. islands of another person inside one person's contribution
    runs = _runs(tl)
    for r, (lab, a, b) in enumerate(runs):
        if not _is_person(lab) or r == 0 or r + 1 >= len(runs):
            continue
        left, right, before, after = flank(runs, r)
        if not _is_person(left) or left != right or left == lab:
            continue
        seg = tw[a:b + 1]
        if len(seg) > p["island_max_words"] or seg[-1]["end"] - seg[0]["start"] > p["island_max_seconds"]:
            continue
        if is_listener_run(seg) or any(norm_token(w["text"]) in LISTENER_TOKENS for w in seg):
            continue  # a short reply is a contribution, not noise
        flank_cover = regular_person.by_key(seg[0]["start"], seg[-1]["end"]).get(left, 0.0)
        function_start = opens_with_function_word(seg) and before <= p["island_fw_pause"] and after <= p["island_fw_pause"]
        tight = before <= p["island_tight_pause"] and after <= p["island_tight_pause"] and flank_cover >= p["island_min_flank_cover"]
        if function_start or tight:
            setrun(a, b, left, "island_continuation")

    for k, i in enumerate(timed):
        labels[i] = tl[k]
        rules[i] = tr[k]
    # untimed words: between two words of one person they belong to that person, otherwise unresolved
    for i, w in enumerate(words):
        if w["timed"]:
            continue
        prev = next((labels[j] for j in range(i - 1, -1, -1) if words[j]["timed"]), None)
        nxt = next((labels[j] for j in range(i + 1, len(words)) if words[j]["timed"]), None)
        labels[i] = prev if prev is not None and prev == nxt and _is_person(prev) else None
        rules[i] = "untimed_between_one_person" if labels[i] is not None else None

    counts: Counter[str] = Counter()
    for w, lab, rule in zip(words, labels, rules):
        person = lab if _is_person(lab) else None
        if person is None and rule not in (None, "unresolved_minor_cluster"):
            rule = None
        w["speaker"] = person
        w["rule"] = rule
        original = key_of(w["wsa1_speaker"])
        if person is None:
            w["attribution"] = UNASSIGNED
        elif rule is None or rule == "cluster_merge":
            w["attribution"] = OVERLAP if w["overlap"] else ASSIGNED
        elif original == person and rule not in ("partial_coverage",):
            w["attribution"] = ASSIGNED
        else:
            w["attribution"] = RECONSTRUCTED
        counts[rule or ("acoustic" if person else "unresolved")] += 1
    return dict(counts)


# -- diagnostics -----------------------------------------------------------------------------------

def structure_metrics(doc: dict[str, Any], *, long_words: int = 60) -> dict[str, Any]:
    """Counts that describe a conversation structure (v1 or v2 transcript). Diagnostic only."""
    words = {w["id"]: w for w in doc["words"]}
    turns = doc["turns"]
    n_words = len(words) or 1
    changes = [t for t in turns if not t["continues"]]
    contributions: list[list[dict[str, Any]]] = []
    for t in turns:
        if t["continues"] and contributions:
            contributions[-1].append(t)
        else:
            contributions.append([t])
    sizes = np.array([sum(len(t["word_ids"]) for t in c) for c in contributions] or [0])

    def isolated(c: list[dict[str, Any]], n: int) -> bool:
        return sum(len(t["word_ids"]) for t in c) == n

    v2 = doc["schema"].endswith("/v2")
    originally_unassigned = sum(1 for w in words.values() if (w.get("wsa1") == attribution.UNASSIGNED) if v2) if v2 else \
        sum(1 for w in words.values() if w["attribution"] == "unassigned")
    reconstructed = sum(1 for w in words.values() if w["attribution"] == RECONSTRUCTED)
    unresolved = sum(1 for w in words.values() if w["speaker"] is None)
    changed = 0
    if v2:
        for w in words.values():
            before = w["wsa1_speaker"]
            if before is not None:
                entry = doc["speakers"].get(before, {})
                before = entry.get("merged_into") or before
            changed += before != w["speaker"]
    persons = sorted({w["speaker"] for w in words.values() if w["speaker"]})
    return {
        "clusters": len(doc["speakers"]),
        "persons_with_words": len(persons),
        "words": len(words),
        "originally_unassigned_share": round(originally_unassigned / n_words, 4),
        "reconstructed_share": round(reconstructed / n_words, 4),
        "unresolved_share": round(unresolved / n_words, 4),
        "changed_speaker_share": round(changed / n_words, 4) if v2 else None,
        "turns": len(turns),
        "contributions": len(contributions),
        "reading_splits": len(turns) - len(changes),
        "one_word_contributions": sum(1 for c in contributions if isolated(c, 1)),
        "two_word_contributions": sum(1 for c in contributions if isolated(c, 2)),
        "unk_contributions": sum(1 for c in contributions if c[0]["speaker"] is None),
        "isolated_unk_contributions": sum(1 for c in contributions if c[0]["speaker"] is None and sum(len(t["word_ids"]) for t in c) <= 2),
        "mean_contribution_words": round(float(sizes.mean()), 1),
        "median_contribution_words": float(np.median(sizes)),
        "long_contributions": int((sizes >= long_words).sum()),
    }


def rule_counts(words: Iterable[dict[str, Any]]) -> dict[str, int]:
    return dict(Counter(w.get("rule") or ("acoustic" if w["speaker"] else "unresolved") for w in words))
