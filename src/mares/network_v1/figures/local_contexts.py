"""G6 -- local encounter spaces (module D of instrument v1.2) and the personal network.

What the figure shows, and what it does not:

* **An encounter space** is a schematic area with soft, rounded, dashed borders -- visibly different from the contact
  nodes (circles) and from the group outlines of G3. Its size is a rough class of the approximate number of participants
  (:data:`SIZE_CLASSES`, a design convention, no analytical category); without a number it has the neutral middle size.
  Area, form and position carry no metric meaning, and no dots, figures or shares stand for the participants.
* **Text per space**: activity, ``ca. N Teilnehmende``, the reported origins, languages and exchange as recorded --
  lists, never shares or compositions.
* **Contacts** are the individually recorded A-IDs named for the space (colour = relation type, as in every figure):
  inside the space (embedding = reported participation). A contact named for several spaces is drawn once, below the
  spaces, with a dotted assignment line to each. Group IDs of table C stand small under a node; an explicit group
  reference of a space is a text line with its extent and is never expanded to the group's members.
* **No ties**: participation is not acquaintance; no contact-contact lines are drawn or derived, no ego lines.
* A space without contacts is a full entry ("keine Kontakte aus Tabelle A genannt").

The figure exists only when the case has at least one recorded encounter space; otherwise the register says why
(``not_applicable``).
"""

from __future__ import annotations

import math
from dataclasses import replace

from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch

from .. import codes
from ..case import LocalContext
from .base import (
    FOOT_PT, INK, LABEL_PT, MUTED, NODE_PT, NOTE_PT, Context, draw_nodes, page, relation_entries, text_width,
)

G6_W = 12.0
COL_GAP = 0.35  # between two spaces of a row
ROW_GAP = 0.45
PAD = 0.24  # inside a space
PER_ROW = 3
# Rough size classes by the approximate number of participants (upper bound inclusive; None = open). Design
# convention only: width factor of the column and extra height -- never proportional to the number.
SIZE_CLASSES = ((10, "klein", 0.74, 0.0), (30, "mittel", 0.87, 0.3), (None, "groß", 1.0, 0.6))
DEFAULT_CLASS = 1  # without a number: the neutral middle size
SIZE_TEXT = "Größe grob nach ca.-Zahl: bis 10 · 11–30 · über 30 Teilnehmende"
SPACE_FILL = "#F5F2EC"
SPACE_HALO = "#FAF8F4"
SPACE_EDGE = "#8F8778"
SPACE_STYLE = {"facecolor": SPACE_FILL, "edgecolor": SPACE_EDGE, "linewidth": 1.1, "linestyle": (0, (4, 2.5))}
ASSIGN = "#8F8778"
NODE_STEP = 0.44  # inches between nodes in a space
NODE_D = NODE_PT / 72
LINE_H = 0.17  # one wrapped text line (NOTE_PT)
TITLE_LINE_H = 0.21
NO_CONTACTS = "keine Kontakte aus Tabelle A genannt"
NOTE = "Genannte Kontakte = berichtete Teilnahme; keine Aussage über weitere Teilnehmende oder Bekanntschaften."


def size_class(d: LocalContext) -> int:
    if not d.participants.recorded:
        return DEFAULT_CLASS
    n = int(d.participants.value)
    return next(i for i, (upper, *_rest) in enumerate(SIZE_CLASSES) if upper is None or n <= upper)


def wrap(text: str, width: float, size: float, *, bold: bool = False) -> list[str]:
    """Greedy word wrap to ``width`` inches in the bundled font."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}".strip()
            if line and text_width(candidate, size, bold=bold) > width:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
    return [ln for ln in lines if ln] or [""]


def participants_text(d: LocalContext) -> str:
    if d.participants.recorded:
        return f"ca. {d.participants.value} Teilnehmende"
    return "Teilnehmendenzahl: keine Angabe"


def _listed(cell: codes.Cell) -> str:
    return ", ".join(cell.values) if cell.recorded else "keine Angabe"


def text_blocks(d: LocalContext) -> list[tuple[str, str]]:
    """The lines of a space below its title: (label, text)."""
    blocks = [("Herkunft (berichtet)", _listed(d.origins)), ("Sprachen", _listed(d.languages)),
              ("Austausch", d.interaction.strip() or "keine Angabe")]
    if d.group_refs.recorded:
        refs = [f"{v.split(':')[0]} ({codes.GROUP_EXTENT[v.split(':')[1]]})" for v in d.group_refs.values]
        blocks.append(("Gruppenbezug", ", ".join(refs)))
    return blocks


def participants_of(d: LocalContext) -> list[str]:
    return list(d.contact_ids.values) if d.contact_ids.recorded else []


def shared_contacts(ctx: Context) -> list[str]:
    """Contacts named for more than one space: drawn once, below the spaces."""
    count: dict[str, int] = {}
    for d in ctx.case.local_contexts:
        for cid in participants_of(d):
            count[cid] = count.get(cid, 0) + 1
    return [cid for cid in ctx.case.contact_ids if count.get(cid, 0) > 1]


class _Space:
    def __init__(self, d: LocalContext, width: float, inner: list[str]):
        self.d, self.width, self.inner = d, width, inner
        text_w = width - 2 * PAD
        self.title = wrap(d.activity.strip() or "ohne Bezeichnung", text_w, LABEL_PT + 0.5, bold=True)
        self.blocks = [wrap(f"{label}: {text}", text_w, NOTE_PT) for label, text in text_blocks(d)]
        self.per_line = max(1, int((text_w + NODE_STEP - NODE_D) // NODE_STEP))
        node_lines = math.ceil(len(inner) / self.per_line) if inner else 0
        self.content_h = (len(self.title) * TITLE_LINE_H + LINE_H + 0.1 + sum(len(b) for b in self.blocks) * LINE_H
                          + 0.12 + LINE_H + node_lines * NODE_STEP + (0.1 if inner else 0.0))
        self.extra = SIZE_CLASSES[size_class(d)][3]


def _rows(ctx: Context) -> tuple[list[list[_Space]], float]:
    shared = set(shared_contacts(ctx))
    spaces = ctx.case.local_contexts
    if not spaces:
        raise ValueError("G6 needs at least one recorded encounter space (see g6_missing)")
    rows: list[list[_Space]] = []
    col_w = (G6_W - COL_GAP * (PER_ROW - 1)) / PER_ROW if len(spaces) > PER_ROW else (G6_W - COL_GAP * (len(spaces) - 1)) / len(spaces)
    col_w = min(col_w, 4.6)
    for start in range(0, len(spaces), PER_ROW):
        rows.append([_Space(d, col_w * SIZE_CLASSES[size_class(d)][2], [c for c in participants_of(d) if c not in shared])
                     for d in spaces[start:start + PER_ROW]])
    return rows, col_w


def _height(rows: list[list[_Space]], shared: list[str]) -> float:
    total = sum(max(s.content_h for s in row) + 2 * PAD + max(s.extra for s in row) for row in rows)
    return total + ROW_GAP * (len(rows) - 1) + (0.95 if shared else 0.0) + 0.1


def legend_sections(ctx: Context, shown: list[str]) -> list[tuple]:
    sections: list[tuple] = []
    if shown:
        sub = replace(ctx.case, contacts=[c for c in ctx.case.contacts if c.id in set(shown)])
        sections.append(("Erhobener Kontakt (A-ID) · Beziehungstyp", relation_entries(sub)))
    marks: list[tuple] = [("area", "Begegnungsraum (schematisch; Form und Größe nicht maßstäblich)", SPACE_STYLE),
                          ("text", SIZE_TEXT, None)]
    if shared_contacts(ctx):
        marks.append(("line", "berichtete Teilnahme (Kontakt in mehreren Räumen)",
                      {"color": ASSIGN, "linewidth": 0.9, "linestyle": (0, (1.2, 1.8))}))
    if any(ctx.case.groups_of(cid) for cid in shown):
        marks.append(("text", "C01 … = persönliche Gruppe des Kontakts (Tabelle C)", None))
    sections.append(("Darstellung", marks))
    return sections


def _space_patch(ax, x: float, y: float, w: float, h: float, gid: str) -> None:
    halo = FancyBboxPatch((x - 0.06, y - 0.06), w + 0.12, h + 0.12, boxstyle="round,pad=0,rounding_size=0.55",
                          facecolor=SPACE_HALO, edgecolor="none", zorder=0)
    ax.add_patch(halo)
    patch = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.5", zorder=1, **SPACE_STYLE)
    patch.set_gid(gid)
    ax.add_patch(patch)


def _group_ids(ctx: Context, cid: str) -> str:
    return "·".join(ctx.case.groups_of(cid))


def g6(ctx: Context):
    rows, col_w = _rows(ctx)
    shared = shared_contacts(ctx)
    shown = [cid for cid in ctx.case.contact_ids if any(cid in participants_of(d) for d in ctx.case.local_contexts)]
    height = _height(rows, shared)
    p = page(ctx, "G6", main_w=G6_W, main_h=height, legend="bottom", sections=legend_sections(ctx, shown),
             notes=[NOTE if shown else ""])
    ax = p.main
    positions: dict[str, tuple[float, float]] = {}
    anchors: dict[str, tuple[float, float]] = {}  # bottom centre of every space (assignment lines)
    top = height - 0.05
    for row in rows:
        row_h = max(s.content_h for s in row) + 2 * PAD
        used = sum(s.width for s in row) + COL_GAP * (len(row) - 1)
        x = (G6_W - used) / 2
        full_h = row_h + max(s.extra for s in row)
        for s in row:
            h = row_h + s.extra
            y0 = top - (full_h - h) / 2 - h  # vertically centred in the row
            _space_patch(ax, x, y0, s.width, h, f"space-{s.d.id}")
            anchors[s.d.id] = (x + s.width / 2, y0)
            tx, ty = x + PAD, y0 + h - PAD - (s.extra / 2)
            for line in s.title:
                ax.text(tx, ty, line, fontsize=LABEL_PT + 0.5, fontweight="bold", color=INK, ha="left", va="top", zorder=3)
                ty -= TITLE_LINE_H
            ax.text(tx, ty, participants_text(s.d), fontsize=NOTE_PT, color=MUTED, ha="left", va="top", zorder=3)
            ty -= LINE_H + 0.1
            for block in s.blocks:
                for line in block:
                    ax.text(tx, ty, line, fontsize=NOTE_PT, color=INK, ha="left", va="top", zorder=3)
                    ty -= LINE_H
            ty -= 0.12
            if s.inner:
                ax.text(tx, ty, "berichtete Teilnahme:", fontsize=FOOT_PT, color=MUTED, ha="left", va="top", style="italic", zorder=3)
            elif not any(c in shared for c in participants_of(s.d)):
                ax.text(tx, ty, NO_CONTACTS, fontsize=NOTE_PT, color=MUTED, ha="left", va="top", style="italic", zorder=3)
            ty -= LINE_H + NODE_STEP / 2
            for k, cid in enumerate(s.inner):
                line, slot = divmod(k, s.per_line)
                positions[cid] = (tx + NODE_D / 2 + slot * NODE_STEP, ty - line * NODE_STEP)
            x += s.width + COL_GAP
        top -= full_h + ROW_GAP
    if shared:
        y = 0.45
        ax.text(0.0, y + 0.36, "in mehreren Begegnungsräumen genannt:", fontsize=FOOT_PT, color=MUTED, ha="left", va="center",
                style="italic")
        xs = {}
        for cid in shared:
            spaces = [d.id for d in ctx.case.local_contexts if cid in participants_of(d)]
            xs[cid] = sum(anchors[s][0] for s in spaces) / len(spaces)
        ordered = sorted(shared, key=lambda c: (xs[c], c))
        for i, cid in enumerate(ordered):  # keep a minimum distance, in the order of their spaces
            x = xs[cid] if i == 0 else max(xs[cid], positions[ordered[i - 1]][0] + NODE_STEP)
            positions[cid] = (x, y)
            for d in ctx.case.local_contexts:
                if cid in participants_of(d):
                    ax.add_line(Line2D([x, anchors[d.id][0]], [y, anchors[d.id][1]], color=ASSIGN, linewidth=0.9,
                                       linestyle=(0, (1.2, 1.8)), zorder=2, gid=f"assign-{cid}-{d.id}"))
    draw_nodes(ax, positions, {cid: ctx.scheme.fill(ctx.case, cid) for cid in positions}, zorder=4)
    for cid, (x, y) in positions.items():
        groups = _group_ids(ctx, cid)
        if groups:
            ax.text(x, y - NODE_D / 2 - 0.03, groups, fontsize=FOOT_PT - 1.2, color=MUTED, ha="center", va="top", zorder=5)
    return p.figure


def g6_missing(ctx: Context) -> str | None:
    """Why G6 is not drawn, or None. Without a recorded encounter space there is no figure and no placeholder."""
    if not ctx.case.instrument.module_d:
        return "Modul D ist nicht Teil des Instruments dieses Falls (v1)"
    status = ctx.case.metadata.get("module_d_status")
    if ctx.case.local_contexts:
        return None
    if status == "no_contexts_could_be_named":
        return "keine Begegnungsräume genannt (Modul D: no_contexts_could_be_named)"
    return "Modul D nicht erhoben"


def g6_details(ctx: Context) -> dict:
    return {"module_d_status": ctx.case.metadata.get("module_d_status"), "local_contexts": len(ctx.case.local_contexts),
            "size_classes": {d.id: SIZE_CLASSES[size_class(d)][1] for d in ctx.case.local_contexts}}
