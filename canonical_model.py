"""Kanonisches Datenmodell für remarkable-mcp: Seite -> Region -> Block -> Zeile -> Token + freier Bereich.

Verbindliche Architekturentscheidungen:
1. Koordinatensystem: unbegrenzte `paper_px` (Ursprung oben-links, 1 paper_px == 1 .rm-Einheit
   bei Paper-Pro-Nominalformat 1620 x 2160). Overscan (x < 0 / x > width) und Scroll (y > height)
   werden verlustfrei abgebildet.
2. Schicht `Region` mit 5 Inhaltstypen (`text`, `math`, `graph`, `coordinate_system`, `sketch`):
   Regionen verweisen ausschließlich auf `stroke_ids` (Many-to-Many erlaubt: derselbe Strich
   darf in mehreren Regionen liegen). Bei selbst erstellten Blättern kommen Regionen aus Metadaten
   (`RegionMetadataSpec`, `origin="metadata"`).
3. Plugins: Nur das Text-Plugin (`TextRegionPayload` -> 1 `handwriting`-Block pro Region,
   optional `typed_text`-Block; keine geometrischen Tokens bei `rmscene`) ist voll ausgebaut;
   die übrigen 4 Inhaltstypen besitzen typisierte Platzhalter-Payloads.
4. Stil & Schreibregeln:
   - Kein `pattern` (`double`/`dashed`) im `StrokeStyle`.
   - Zweiter `RootTextBlock` bei `pur` wird mit `TextBlockConflictError` abgelehnt.
   - Dateiweg (`delivery="file"`) ist Standard; Live-Injektion (`delivery="live_inject"`) nur explizit
     und lehnt Farbe != `"black"` sowie Scroll/Overscan hart ab.
5. ID-Stabilität: Disk-Snapshot-Persistenz (`save_page_snapshot` / `load_page_snapshot`) +
   CRDT-Anker & 2-Stufen-Re-Match (CRDT-Jaccard -> Geometrie-IoU).
"""

from __future__ import annotations

import hashlib
import math
import os
import statistics
from pathlib import Path
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field, model_validator

ReaderSource = Literal["rmscene", "ocr", "vlm", "hybrid"]
ContentType = Literal["text", "math", "graph", "coordinate_system", "sketch"]
RegionOrigin = Literal["metadata", "detected", "manual"]
TargetLevel = Literal["page", "region", "block", "line", "token", "rect", "point"]
BlockKind = Literal["handwriting", "typed_text", "pdf_text", "highlight", "drawing"]
PenColorName = Literal[
    "black", "gray", "red", "green", "blue", "yellow", "cyan", "magenta", "pink"
]
PenToolName = Literal["fineliner", "ballpoint", "marker", "pencil", "highlighter"]
GestureKind = Literal["underline", "circle", "tick", "append_text", "free_strokes"]
DeliveryMode = Literal["file", "live_inject"]

HINT_ROOM_PX = 220.0
DEFAULT_TEXT_BOX_WIDTH = 936.0
DEFAULT_TEXT_MARGIN_PX = 24.0
DEFAULT_CLEARANCE_PX = 12.0
AGENT_LAYERS = {"Underline Agent", "PenEcho Agent", "InkPartner Agent", "inkpartner"}
SAFE_EXTRA_BLOCKS = ("SceneInfo", "RootTextBlock")
SAFE_BLOCK_TYPES = (0x0D, 0x07)

PEN_COLORS = {
    "BLACK": "black",
    "GRAY": "gray",
    "WHITE": "white",
    "YELLOW": "yellow",
    "GREEN": "green",
    "PINK": "pink",
    "BLUE": "blue",
    "RED": "red",
    "GRAY_OVERLAP": "gray",
    "HIGHLIGHT": "yellow",
    "GREEN_2": "green",
    "CYAN": "cyan",
    "MAGENTA": "magenta",
    "YELLOW_2": "yellow",
}


class TargetNotFoundError(LookupError):
    """Geworfen, wenn eine element_id nicht im Seitenbaum existiert."""


class UnsupportedTargetLevelError(ValueError):
    """Geworfen, wenn ein Schreib-Adapter die gewählte Zielebene nicht unterstützt."""

    def __init__(self, adapter: str, level: TargetLevel, supported: frozenset[TargetLevel]):
        allowed = ", ".join(sorted(supported))
        super().__init__(
            f"Adapter '{adapter}' unterstützt Zielebene '{level}' nicht "
            f"(erlaubt: {allowed})."
        )
        self.adapter = adapter
        self.level = level
        self.supported = supported


class TextBlockConflictError(ValueError):
    """Geworfen, wenn ein zweiter RootTextBlock per `pur` angehängt werden soll."""


class Point2D(BaseModel):
    """Ein Punkt in kanonischen Seitenpixeln (`paper_px`, Ursprung oben-links)."""

    x: float
    y: float


class BBox(BaseModel):
    """Achsenparalleles Rechteck `[x0, y0, x1, y1]` in `paper_px`."""

    x0: float
    y0: float
    x1: float
    y1: float

    @model_validator(mode="after")
    def _check_ordered(self) -> "BBox":
        if self.x0 > self.x1 or self.y0 > self.y1:
            raise ValueError(
                f"Ungültige BBox ({self.x0}, {self.y0}, {self.x1}, {self.y1}): "
                "x0 <= x1 und y0 <= y1 erforderlich."
            )
        return self

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    def as_list(self) -> list[float]:
        return [self.x0, self.y0, self.x1, self.y1]

    def intersects(self, other: "BBox") -> bool:
        return not (
            self.x1 < other.x0
            or other.x1 < self.x0
            or self.y1 < other.y0
            or other.y1 < self.y0
        )

    def contains_point(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    def iou(self, other: "BBox") -> float:
        ix0 = max(self.x0, other.x0)
        iy0 = max(self.y0, other.y0)
        ix1 = min(self.x1, other.x1)
        iy1 = min(self.y1, other.y1)
        if ix1 <= ix0 or iy1 <= iy0:
            return 0.0
        inter = (ix1 - ix0) * (iy1 - iy0)
        area_a = max(0.0, self.width) * max(0.0, self.height)
        area_b = max(0.0, other.width) * max(0.0, other.height)
        union = area_a + area_b - inter
        return inter / union if union > 0 else 0.0

    def vertical_overlap_ratio(self, other: "BBox") -> float:
        overlap = max(0.0, min(self.y1, other.y1) - max(self.y0, other.y0))
        min_h = min(self.height, other.height)
        return overlap / min_h if min_h > 0 else 0.0

    def horizontal_overlap_ratio(self, other: "BBox") -> float:
        overlap = max(0.0, min(self.x1, other.x1) - max(self.x0, other.x0))
        min_w = min(self.width, other.width)
        return overlap / min_w if min_w > 0 else 0.0


class PageGeometry(BaseModel):
    """Gerätegeometrie & Koordinatenumrechnung für `paper_px`."""

    device: Literal["paper_pro", "rm2", "unknown"] = "paper_pro"
    unit: Literal["paper_px"] = "paper_px"
    doc_width: float = 1620.0
    paper_width: int = 1620
    paper_height: int = 2160
    canvas_height: int = 2160
    doc_x_origin: float = 0.5
    doc_y_origin: float = 0.0
    digitizer_width: int = 11180
    digitizer_height: int = 15340
    append_safe: bool = True
    append_block_reason: str | None = None

    def scale(self) -> float:
        return self.doc_width / float(self.paper_width)

    def to_doc(self, x: float, y: float) -> tuple[float, float]:
        """`paper_px` -> `.rm`-Dokumenteinheiten (x zentriert)."""
        k = self.scale()
        return (
            (x - self.doc_x_origin * self.paper_width) * k,
            (y - self.doc_y_origin * self.paper_height) * k,
        )

    def from_doc(self, dx: float, dy: float) -> tuple[float, float]:
        """`.rm`-Dokumenteinheiten -> `paper_px` (Ursprung oben-links)."""
        k = self.scale()
        return (
            dx / k + self.doc_x_origin * self.paper_width,
            dy / k + self.doc_y_origin * self.paper_height,
        )

    def to_normalized(self, x: float, y: float, *, strict: bool = True) -> tuple[float, float]:
        """`paper_px` -> `[0, 1]`-Normierung (für SamMorrowDrums `strokes.py`)."""
        nx = x / float(self.paper_width)
        ny = y / float(self.paper_height)
        if strict and not (0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0):
            raise ValueError(
                f"Koordinate ({x}, {y}) liegt außerhalb des normierbaren Fensters "
                f"[0..{self.paper_width}] x [0..{self.paper_height}] (Overscan/Scroll)."
            )
        return (min(1.0, max(0.0, nx)), min(1.0, max(0.0, ny)))

    def to_digitizer(self, x: float, y: float, *, strict: bool = True) -> tuple[int, int]:
        """`paper_px` -> Linux-`evdev`-Digitizer-Einheiten (`0..11180`, `0..15340`)."""
        if strict and not (0.0 <= x <= self.paper_width and 0.0 <= y <= self.paper_height):
            raise ValueError(
                f"Koordinate ({x}, {y}) liegt außerhalb des Live-Digitizer-Viewports "
                f"[0..{self.paper_width}] x [0..{self.paper_height}]."
            )
        dx = max(0, min(self.digitizer_width, int(round(x * self.digitizer_width / self.paper_width))))
        dy = max(0, min(self.digitizer_height, int(round(y * self.digitizer_height / self.paper_height))))
        return dx, dy


class Provenance(BaseModel):
    """Herkunft und Konfidenz einer gelesenen Struktur."""

    source: ReaderSource
    engine: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    text_source: ReaderSource | None = None
    text_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class CanonicalStroke(BaseModel):
    """Einzelner Stiftstrich in `paper_px`, inkl. CRDT-ID und Autor-Trennung."""

    id: str
    points: list[tuple[float, float, float]]
    color: str = "black"
    width_px: float = 3.0
    layer: str = ""
    author: Literal["user", "agent"] = "user"


class Token(BaseModel):
    """Kleinste lesbare Einheit (nur von OCR/VLM befüllt; bei `rmscene` leer)."""

    id: str
    level: Literal["token"] = "token"
    bbox: BBox
    text: str
    stroke_ids: list[str] = Field(default_factory=list)
    provenance: Provenance


class OcrAttempt(BaseModel):
    """Ein einzelner OCR-/VLM-Leseversuch für eine Zeile (Multi-Engine-Protokoll)."""

    engine: str
    source: ReaderSource
    text: str = ""
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    duration_ms: float | None = Field(default=None, ge=0.0)
    error: str | None = None
    agreed_with: list[str] = Field(default_factory=list)


class Line(BaseModel):
    """Eine Zeile (z. B. Textzeile oder Gleichungsschritt)."""

    id: str
    level: Literal["line"] = "line"
    index: int
    bbox: BBox
    text: str = ""
    tokens: list[Token] = Field(default_factory=list)
    stroke_ids: list[str] = Field(default_factory=list)
    anchor_stroke_id: str | None = None
    color: str = "unknown"
    agreed: bool = False
    unreadable: bool = False
    provenance: Provenance
    ocr_attempts: list[OcrAttempt] = Field(default_factory=list)


class Block(BaseModel):
    """Zusammenhängender Inhaltsblock (bei Handschrift genau 1 Block pro Text-Region)."""

    id: str
    level: Literal["block"] = "block"
    kind: BlockKind = "handwriting"
    bbox: BBox
    lines: list[Line] = Field(default_factory=list)
    text: str = ""
    provenance: Provenance


class TextRegionPayload(BaseModel):
    """Ausgebautes Text-Plugin: 1 Handschrift-Block (+ optional getippter Block)."""

    kind: Literal["text"] = "text"
    blocks: list[Block] = Field(default_factory=list)
    plain_text: str = ""
    language: str | None = None

    @model_validator(mode="after")
    def _ensure_at_most_one_handwriting_block(self) -> "TextRegionPayload":
        hw_count = sum(1 for b in self.blocks if b.kind == "handwriting")
        if hw_count > 1:
            raise ValueError(
                f"TextRegionPayload erlaubt höchstens 1 'handwriting'-Block (gefunden: {hw_count})."
            )
        return self


class MathRegionPayload(BaseModel):
    """Platzhalter für das Mathe-Plugin (Formelketten / SymPy-Schritte)."""

    kind: Literal["math"] = "math"
    blocks: list[Block] = Field(default_factory=list)
    latex: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class GraphRegionPayload(BaseModel):
    """Platzhalter für das Graph-Plugin (Knoten / Kanten / Automaten)."""

    kind: Literal["graph"] = "graph"
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class CoordinateSystemRegionPayload(BaseModel):
    """Platzhalter für das Koordinatensystem-Plugin (Achsen / Kurven / Matrizen)."""

    kind: Literal["coordinate_system"] = "coordinate_system"
    axes: dict[str, Any] = Field(default_factory=dict)
    extra: dict[str, Any] = Field(default_factory=dict)


class SketchRegionPayload(BaseModel):
    """Platzhalter für das Skizzen-Plugin (Freihand / UI / Diagramme)."""

    kind: Literal["sketch"] = "sketch"
    caption: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


RegionPayload = Annotated[
    Union[
        TextRegionPayload,
        MathRegionPayload,
        GraphRegionPayload,
        CoordinateSystemRegionPayload,
        SketchRegionPayload,
    ],
    Field(discriminator="kind"),
]


def default_payload_for(content_type: ContentType) -> RegionPayload:
    if content_type == "text":
        return TextRegionPayload()
    if content_type == "math":
        return MathRegionPayload()
    if content_type == "graph":
        return GraphRegionPayload()
    if content_type == "coordinate_system":
        return CoordinateSystemRegionPayload()
    return SketchRegionPayload()


class RegionMetadataSpec(BaseModel):
    """Metadaten-Vorgabe für Regionen auf selbst erstellten Arbeits-/Lernblättern."""

    metadata_ref: str
    content_type: ContentType
    bbox: BBox
    label: str | None = None


class Region(BaseModel):
    """Inhaltsregion zwischen Seite und Block. Verweist nur auf `stroke_ids` (Many-to-Many)."""

    id: str
    level: Literal["region"] = "region"
    content_type: ContentType
    origin: RegionOrigin = "detected"
    metadata_ref: str | None = None
    label: str | None = None
    bbox: BBox
    stroke_ids: list[str] = Field(default_factory=list)
    payload: RegionPayload | None = None
    provenance: Provenance

    @model_validator(mode="after")
    def _ensure_payload_matches_type(self) -> "Region":
        self.stroke_ids = list(dict.fromkeys(self.stroke_ids))
        if self.payload is None:
            self.payload = default_payload_for(self.content_type)
        elif self.payload.kind != self.content_type:
            raise ValueError(
                f"Region '{self.id}': content_type='{self.content_type}' passt nicht "
                f"zu payload.kind='{self.payload.kind}'."
            )
        return self

    def blocks(self) -> list[Block]:
        if isinstance(self.payload, (TextRegionPayload, MathRegionPayload)):
            return list(self.payload.blocks)
        return []


class ElementRef(BaseModel):
    """Referenz auf eine bestehende ID aus dem `read_page`-Baum."""

    kind: Literal["element_id"] = "element_id"
    element_id: str


class FreeRect(BaseModel):
    """Notausgang: freies Rechteck in `paper_px`."""

    kind: Literal["rect"] = "rect"
    bbox: BBox
    label: str | None = None


class FreePoint(BaseModel):
    """Notausgang: freier Punkt in `paper_px`."""

    kind: Literal["point"] = "point"
    point: Point2D
    label: str | None = None


Target = Annotated[Union[ElementRef, FreeRect, FreePoint], Field(discriminator="kind")]


class ResolvedTarget(BaseModel):
    """Aufgelöstes Ziel mit eindeutiger Ebene und Bounding-Box."""

    level: TargetLevel
    element_id: str | None = None
    bbox: BBox
    point: Point2D | None = None
    line_index: int | None = None
    element: Union[CanonicalPage, Region, Block, Line, Token, None] = None


class StrokeStyle(BaseModel):
    """Stil-Parameter für Schreib-Tools (ohne `pattern`, getrennt vom Ziel)."""

    color: PenColorName = "red"
    width_px: float | None = Field(default=None, ge=1.0, le=40.0)
    tool: PenToolName = "fineliner"


class WriteRequest(BaseModel):
    """Kanonischer Schreibauftrag; `delivery="file"` ist verbindlicher Standard."""

    gesture: GestureKind
    target: Target
    style: StrokeStyle = Field(default_factory=StrokeStyle)
    delivery: DeliveryMode = "file"
    text: str | None = None
    gap_px: float = Field(default=DEFAULT_CLEARANCE_PX, ge=0.0)


class CanonicalPage(BaseModel):
    """Kanonisches Ergebnis von `read_page` und gemeinsame Eingabe aller Schreib-Adapter."""

    id: str
    level: Literal["page"] = "page"
    document_id: str | None = None
    page_uuid: str | None = None
    page_number: int = 1
    source_path: str | None = None
    content_sha256: str | None = None
    geometry: PageGeometry = Field(default_factory=PageGeometry)
    bbox: BBox
    regions: list[Region] = Field(default_factory=list)
    strokes: list[CanonicalStroke] = Field(default_factory=list)
    stroke_count: int | None = Field(default=None, ge=0)
    typed_text: str = ""
    has_text_block: bool = False
    png_path: str | None = None
    provenance: Provenance

    @model_validator(mode="after")
    def _validate_region_stroke_refs(self) -> "CanonicalPage":
        if not self.strokes and self.stroke_count is not None and self.stroke_count > 0:
            return self
        known = {s.id for s in self.strokes}
        for reg in self.regions:
            missing = [sid for sid in reg.stroke_ids if sid not in known]
            if missing:
                raise ValueError(
                    f"Region '{reg.id}' referenziert unbekannte stroke_ids: {missing[:5]}"
                )
        return self

    def compact_dump(self, *, include_strokes: bool = False) -> dict[str, Any]:
        """Kompakte Darstellung für MCP-Antworten ohne Roh-Striche (Standard).

        Setzt ``stroke_count`` und leert ``strokes`` bei ``include_strokes=False``,
        während ``regions -> blocks -> lines -> ocr_attempts`` vollständig erhalten
        bleiben und weiterhin über ``CanonicalPage.model_validate`` validieren.
        """
        data = self.model_dump()
        data["stroke_count"] = (
            len(self.strokes)
            if self.strokes
            else (self.stroke_count if self.stroke_count is not None else 0)
        )
        if not include_strokes:
            data["strokes"] = []
        return data

    def region_strokes(self, region_id: str) -> list[CanonicalStroke]:
        by_id = {s.id: s for s in self.strokes}
        for reg in self.regions:
            if reg.id == region_id:
                return [by_id[sid] for sid in reg.stroke_ids if sid in by_id]
        raise TargetNotFoundError(f"Unbekannte Regions-ID '{region_id}' auf Seite '{self.id}'.")

    def all_blocks(self) -> list[Block]:
        return [blk for reg in self.regions for blk in reg.blocks()]

    def all_lines(self) -> list[Line]:
        lines = [line for blk in self.all_blocks() for line in blk.lines]
        return sorted(lines, key=lambda ln: ln.index)

    def resolve(self, target: Target) -> ResolvedTarget:
        if isinstance(target, FreeRect):
            return ResolvedTarget(level="rect", bbox=target.bbox)
        if isinstance(target, FreePoint):
            p = target.point
            return ResolvedTarget(
                level="point",
                bbox=BBox(x0=p.x, y0=p.y, x1=p.x, y1=p.y),
                point=p,
            )

        eid = target.element_id
        if eid == self.id:
            return ResolvedTarget(
                level="page", element_id=self.id, bbox=self.bbox, element=self
            )
        for region in self.regions:
            if region.id == eid:
                return ResolvedTarget(
                    level="region", element_id=region.id, bbox=region.bbox, element=region
                )
            for block in region.blocks():
                if block.id == eid:
                    return ResolvedTarget(
                        level="block", element_id=block.id, bbox=block.bbox, element=block
                    )
                for line in block.lines:
                    if line.id == eid:
                        return ResolvedTarget(
                            level="line",
                            element_id=line.id,
                            bbox=line.bbox,
                            line_index=line.index,
                            element=line,
                        )
                    for token in line.tokens:
                        if token.id == eid:
                            return ResolvedTarget(
                                level="token",
                                element_id=token.id,
                                bbox=token.bbox,
                                line_index=line.index,
                                element=token,
                            )
        raise TargetNotFoundError(f"Unbekannte Ziel-ID '{eid}' auf Seite '{self.id}'.")


class AdapterCapabilities(BaseModel):
    """Selbsterklärung eines Adapters, welche Zielebenen, Delivery und Geometrie er akzeptiert."""

    adapter: str
    supported_levels: frozenset[TargetLevel]
    supported_deliveries: frozenset[DeliveryMode] = frozenset({"file"})
    supports_color: bool = True
    supports_scrolled_canvas: bool = True

    def validate_target(
        self,
        resolved: ResolvedTarget,
        geometry: PageGeometry | None = None,
        delivery: DeliveryMode | None = None,
    ) -> None:
        if delivery is not None and delivery not in self.supported_deliveries:
            allowed = ", ".join(sorted(self.supported_deliveries))
            raise ValueError(
                f"Adapter '{self.adapter}' unterstützt delivery='{delivery}' nicht "
                f"(erlaubt: {allowed})."
            )
        if resolved.level not in self.supported_levels:
            raise UnsupportedTargetLevelError(
                self.adapter, resolved.level, self.supported_levels
            )
        if not self.supports_scrolled_canvas and geometry is not None:
            b = resolved.bbox
            if (
                b.x0 < 0.0
                or b.x1 > geometry.paper_width
                or b.y0 < 0.0
                or b.y1 > geometry.paper_height
            ):
                raise ValueError(
                    f"Adapter '{self.adapter}' unterstützt keinen Overscan/Scroll "
                    f"(Ziel-BBox {b.as_list()} außerhalb [0..{geometry.paper_width}]x[0..{geometry.paper_height}])."
                )


ADAPTER_CAPABILITIES: dict[str, AdapterCapabilities] = {
    "underline": AdapterCapabilities(
        adapter="underline",
        supported_levels=frozenset({"line", "token", "rect"}),
        supports_color=True,
        supports_scrolled_canvas=True,
    ),
    "tick": AdapterCapabilities(
        adapter="tick",
        supported_levels=frozenset({"region", "block", "line", "rect", "point"}),
        supports_color=True,
        supports_scrolled_canvas=True,
    ),
    "circle": AdapterCapabilities(
        adapter="circle",
        supported_levels=frozenset({"region", "block", "line", "token", "rect"}),
        supports_color=True,
        supports_scrolled_canvas=True,
    ),
    "pur_append_text": AdapterCapabilities(
        adapter="pur_append_text",
        supported_levels=frozenset({"page", "region", "block", "line", "rect", "point"}),
        supports_color=False,
        supports_scrolled_canvas=True,
    ),
    "algebra_inject": AdapterCapabilities(
        adapter="algebra_inject",
        supported_levels=frozenset({"region", "block", "line", "token", "rect", "point"}),
        supported_deliveries=frozenset({"live_inject"}),
        supports_color=False,
        supports_scrolled_canvas=False,
    ),
    "sammorrow_strokes": AdapterCapabilities(
        adapter="sammorrow_strokes",
        supported_levels=frozenset({"region", "block", "line", "token", "rect", "point"}),
        supports_color=True,
        supports_scrolled_canvas=False,
    ),
}


def _short_hash(payload: str, length: int = 10) -> str:
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:length]


def _crdt_sort_key(stroke_id: str) -> tuple[int, int, str]:
    if ":" in stroke_id:
        p1, p2 = stroke_id.split(":", 1)
        if p1.isdigit() and p2.isdigit():
            return (0, int(p1) * 10**9 + int(p2), stroke_id)
    return (1, 0, stroke_id)


def _match_previous_element(
    stroke_ids: list[str],
    bbox: BBox,
    candidates: list[Any],
    claimed_ids: set[str],
) -> Any | None:
    new_set = set(stroke_ids)
    best_item = None
    best_score = 0.0

    if new_set:
        for cand in candidates:
            if cand.id in claimed_ids:
                continue
            old_set = set(getattr(cand, "stroke_ids", ()))
            if not old_set:
                continue
            union = len(new_set | old_set)
            jaccard = len(new_set & old_set) / union if union else 0.0
            if jaccard >= 0.5 and jaccard > best_score:
                best_score = jaccard
                best_item = cand
        if best_item is not None:
            return best_item

    for cand in candidates:
        if cand.id in claimed_ids:
            continue
        iou = bbox.iou(cand.bbox)
        v_ov = bbox.vertical_overlap_ratio(cand.bbox)
        h_ov = bbox.horizontal_overlap_ratio(cand.bbox)
        if iou >= 0.5 or (v_ov >= 0.6 and h_ov >= 0.3):
            score = max(iou, v_ov * 0.8)
            if score > best_score:
                best_score = score
                best_item = cand
    return best_item


def stable_region_id(
    page_key: str,
    content_type: ContentType,
    stroke_ids: list[str],
    bbox: BBox,
    *,
    metadata_ref: str | None = None,
    prev_regions: list[Region] | None = None,
    claimed_ids: set[str] | None = None,
) -> str:
    """Berechnet eine stabile Regions-ID (bei Metadaten-Regionen aus `metadata_ref`)."""
    claimed = claimed_ids if claimed_ids is not None else set()
    if metadata_ref:
        rid = f"reg_m_{_short_hash(f'{page_key}:meta:{metadata_ref}')}"
        claimed.add(rid)
        return rid

    ordered = sorted(stroke_ids, key=_crdt_sort_key)
    if prev_regions:
        same_type = [r for r in prev_regions if r.content_type == content_type]
        matched = _match_previous_element(ordered, bbox, same_type, claimed)
        if matched is not None:
            claimed.add(matched.id)
            return matched.id

    anchor = ordered[0] if ordered else f"{round(bbox.y0 / 32.0)}:{round(bbox.x0 / 32.0)}"
    rid = f"reg_{_short_hash(f'{page_key}:{content_type}:{anchor}')}"
    claimed.add(rid)
    return rid


def stable_line_id(
    page_key: str,
    stroke_ids: list[str],
    bbox: BBox,
    prev_lines: list[Line] | None = None,
    claimed_ids: set[str] | None = None,
) -> tuple[str, str | None]:
    """Berechnet eine stabile Zeilen-ID beim Weiterschreiben."""
    claimed = claimed_ids if claimed_ids is not None else set()
    ordered = sorted(stroke_ids, key=_crdt_sort_key)

    if prev_lines:
        matched = _match_previous_element(ordered, bbox, prev_lines, claimed)
        if matched is not None:
            claimed.add(matched.id)
            return matched.id, matched.anchor_stroke_id or (ordered[0] if ordered else None)

    if ordered:
        anchor = ordered[0]
        lid = f"line_{_short_hash(f'{page_key}:crdt:{anchor}')}"
        claimed.add(lid)
        return lid, anchor

    qy0, qy1, qx0 = round(bbox.y0 / 16.0), round(bbox.y1 / 16.0), round(bbox.x0 / 32.0)
    lid = f"line_g_{_short_hash(f'{page_key}:{qy0}:{qy1}:{qx0}')}"
    claimed.add(lid)
    return lid, None


def stable_block_id(
    page_key: str,
    kind: BlockKind,
    line_ids: list[str],
    bbox: BBox,
    prev_blocks: list[Block] | None = None,
    claimed_ids: set[str] | None = None,
) -> str:
    """Berechnet eine stabile Block-ID."""
    claimed = claimed_ids if claimed_ids is not None else set()
    if prev_blocks:
        line_set = set(line_ids)
        best = None
        best_score = 0.0
        for cand in prev_blocks:
            if cand.id in claimed or cand.kind != kind:
                continue
            cand_lines = {ln.id for ln in cand.lines}
            if line_set and cand_lines:
                jaccard = len(line_set & cand_lines) / len(line_set | cand_lines)
                if jaccard >= 0.5 and jaccard > best_score:
                    best_score = jaccard
                    best = cand
            elif bbox.iou(cand.bbox) >= 0.5 and bbox.iou(cand.bbox) > best_score:
                best_score = bbox.iou(cand.bbox)
                best = cand
        if best is not None:
            claimed.add(best.id)
            return best.id

    anchor = sorted(line_ids)[0] if line_ids else f"{round(bbox.y0 / 32.0)}:{round(bbox.x0 / 32.0)}"
    bid = f"blk_{_short_hash(f'{page_key}:{kind}:{anchor}')}"
    claimed.add(bid)
    return bid


def save_page_snapshot(page: CanonicalPage, cache_dir: str | Path) -> Path:
    """Speichert den Seiten-Snapshot atomar auf Disk für ID-Stabilität beim nächsten Lesen."""
    root = Path(cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{page.id}.json"
    tmp = root / f".{page.id}.json.tmp"
    tmp.write_text(page.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def load_page_snapshot(page_id: str, cache_dir: str | Path) -> CanonicalPage | None:
    """Lädt einen gespeicherten Seiten-Snapshot von Disk (oder None)."""
    target = Path(cache_dir) / f"{page_id}.json"
    if not target.exists():
        return None
    return CanonicalPage.model_validate_json(target.read_text(encoding="utf-8"))


def _stroke_bbox(stroke: CanonicalStroke) -> BBox | None:
    if not stroke.points:
        return None
    xs = [p[0] for p in stroke.points]
    ys = [p[1] for p in stroke.points]
    return BBox(x0=min(xs), y0=min(ys), x1=max(xs), y1=max(ys))


def cluster_lines(strokes: list[CanonicalStroke], pad: float = 18.0) -> list[list[float]]:
    """Geometrisches Zeilen-Clustering (exakt analog zu `underline_agent.geometry.cluster_lines`)."""
    boxes = []
    for stroke in strokes:
        pts = stroke.points
        if not pts:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        boxes.append(([min(xs), min(ys), max(xs), max(ys)], pts))
    if not boxes:
        return []
    heights = [b[3] - b[1] for b, _ in boxes if b[3] - b[1] > 8]
    typical = statistics.median(heights) if heights else 30
    seeds: list = []
    diagonals: list = []
    for b, pts in boxes:
        width, height = b[2] - b[0], b[3] - b[1]
        length = sum(math.dist(a[:2], c[:2]) for a, c in zip(pts, pts[1:]))
        straight = length > 0 and math.dist(pts[0][:2], pts[-1][:2]) / length > 0.85
        if (
            height > typical * 1.3
            and max(width, height) > typical * 2
            and height > 0
            and 0.35 < width / height < 3
            and straight
        ):
            diagonals.append(b)
        else:
            seeds.append(b)
    if not seeds:
        seeds, diagonals = [b for b, _ in boxes], []
    rows: list[list[float]] = []
    for b in sorted(seeds, key=lambda b: b[1]):
        if rows and b[1] <= rows[-1][3] + pad:
            r = rows[-1]
            rows[-1] = [min(r[0], b[0]), r[1], max(r[2], b[2]), max(r[3], b[3])]
        else:
            rows.append(list(b))
    cores = [list(r) for r in rows]
    for b in diagonals:
        cy = (b[1] + b[3]) / 2
        i = min(
            range(len(cores)),
            key=lambda i: (
                max(cores[i][1] - cy, cy - cores[i][3], 0),
                abs(cy - (cores[i][1] + cores[i][3]) / 2),
            ),
        )
        r = rows[i]
        rows[i] = [min(r[0], b[0]), min(r[1], b[1]), max(r[2], b[2]), max(r[3], b[3])]
    rows.sort(key=lambda r: r[1])
    return [[round(v, 1) for v in r] for r in rows]


def _assign_strokes_to_rows(
    user_strokes: list[CanonicalStroke],
    raw_boxes: list[list[float]],
) -> dict[int, list[str]]:
    line_strokes: dict[int, list[str]] = {i: [] for i in range(len(raw_boxes))}
    line_boxes = [BBox(x0=r[0], y0=r[1], x1=r[2], y1=r[3]) for r in raw_boxes]
    for cs in user_strokes:
        sb = _stroke_bbox(cs)
        if sb is None or not line_boxes:
            continue
        matching = [
            i
            for i, lb in enumerate(line_boxes)
            if sb.x0 >= lb.x0 - 0.2
            and sb.y0 >= lb.y0 - 0.2
            and sb.x1 <= lb.x1 + 0.2
            and sb.y1 <= lb.y1 + 0.2
        ]
        if not matching:
            matching = [
                min(
                    range(len(line_boxes)),
                    key=lambda i: abs(sb.cy - line_boxes[i].cy) + abs(sb.cx - line_boxes[i].cx) * 0.1,
                )
            ]
        best_idx = min(matching, key=lambda i: abs(sb.cy - line_boxes[i].cy))
        line_strokes[best_idx].append(cs.id)
    return line_strokes


def build_text_region(
    page_key: str,
    region_id: str,
    bbox: BBox,
    stroke_ids: list[str],
    strokes_by_id: dict[str, CanonicalStroke],
    *,
    origin: RegionOrigin = "detected",
    metadata_ref: str | None = None,
    label: str | None = None,
    typed_text: str = "",
    typed_box: BBox | None = None,
    line_index_offset: int = 0,
    precomputed_lines: list[dict[str, Any]] | None = None,
    prev_page: CanonicalPage | None = None,
    engine: str = "rmscene:0.8.0",
) -> Region:
    """Ausgebautes Text-Plugin: 1 Handschrift-Block (+ optional typed_text-Block), tokens=[]."""
    user_strokes = [
        strokes_by_id[sid]
        for sid in stroke_ids
        if sid in strokes_by_id and strokes_by_id[sid].author == "user"
    ]

    if precomputed_lines is not None:
        raw_boxes = [list(r["bbox"]) for r in precomputed_lines]
    else:
        raw_boxes = cluster_lines(user_strokes) if user_strokes else []

    row_strokes = _assign_strokes_to_rows(user_strokes, raw_boxes)
    prev_lines = prev_page.all_lines() if prev_page else None
    prev_blocks = prev_page.all_blocks() if prev_page else None
    claimed_line_ids: set[str] = set()
    claimed_block_ids: set[str] = set()

    lines: list[Line] = []
    for i, raw_b in enumerate(raw_boxes):
        lb = BBox(x0=raw_b[0], y0=raw_b[1], x1=raw_b[2], y1=raw_b[3])
        sids = sorted(row_strokes[i], key=_crdt_sort_key)
        lid, anchor = stable_line_id(
            page_key, sids, lb, prev_lines=prev_lines, claimed_ids=claimed_line_ids
        )
        raw_meta = precomputed_lines[i] if precomputed_lines is not None else {}
        lines.append(
            Line(
                id=lid,
                index=int(raw_meta.get("index", line_index_offset + i)),
                bbox=lb,
                text=str(raw_meta.get("text", "")),
                tokens=[],
                stroke_ids=sids,
                anchor_stroke_id=anchor,
                color=str(raw_meta.get("color", "unknown")),
                agreed=bool(raw_meta.get("agreed", False)),
                unreadable=bool(raw_meta.get("unreadable", False)),
                provenance=Provenance(source="rmscene", engine=engine, confidence=1.0),
            )
        )

    blocks: list[Block] = []
    if lines:
        blk_box = BBox(
            x0=min(ln.bbox.x0 for ln in lines),
            y0=min(ln.bbox.y0 for ln in lines),
            x1=max(ln.bbox.x1 for ln in lines),
            y1=max(ln.bbox.y1 for ln in lines),
        )
        bid = stable_block_id(
            page_key,
            "handwriting",
            [ln.id for ln in lines],
            blk_box,
            prev_blocks=prev_blocks,
            claimed_ids=claimed_block_ids,
        )
        blocks.append(
            Block(
                id=bid,
                kind="handwriting",
                bbox=blk_box,
                lines=lines,
                provenance=Provenance(source="rmscene", engine=engine, confidence=1.0),
            )
        )

    if typed_text.strip() and typed_box is not None:
        t_bid = stable_block_id(
            page_key,
            "typed_text",
            [],
            typed_box,
            prev_blocks=prev_blocks,
            claimed_ids=claimed_block_ids,
        )
        blocks.append(
            Block(
                id=t_bid,
                kind="typed_text",
                bbox=typed_box,
                lines=[],
                text=typed_text,
                provenance=Provenance(source="rmscene", engine=engine, confidence=1.0),
            )
        )

    payload = TextRegionPayload(blocks=blocks, plain_text=typed_text)
    return Region(
        id=region_id,
        content_type="text",
        origin=origin,
        metadata_ref=metadata_ref,
        label=label,
        bbox=bbox,
        stroke_ids=list(dict.fromkeys(stroke_ids)),
        payload=payload,
        provenance=Provenance(source="rmscene", engine=engine, confidence=1.0),
    )


def _extract_typed_text_and_box(blocks: list[Any], geometry: PageGeometry) -> tuple[str, bool, BBox | None]:
    from rmscene.scene_stream import RootTextBlock

    for block in reversed(blocks):
        if isinstance(block, RootTextBlock):
            items = block.value.items.sequence_items()
            txt = "".join(str(i.value) for i in items if isinstance(i.value, str))
            px, py = geometry.from_doc(float(block.value.pos_x), float(block.value.pos_y))
            w = max(100.0, float(block.value.width or DEFAULT_TEXT_BOX_WIDTH))
            h = max(40.0, (txt.count("\n") + 1) * 48.0)
            return txt, True, BBox(x0=px, y0=py, x1=px + w, y1=py + h)
    return "", False, None


def _stroke_width_px(line: Any, doc_width: float, paper_width: int) -> float:
    k = doc_width / float(paper_width)
    values = []
    for p in getattr(line, "points", ()) or ():
        w = getattr(p, "width", 0)
        if w:
            values.append(float(w))
    if not values:
        return max(1.0, min(40.0, 3.0 * float(getattr(line, "thickness_scale", 1.0))))
    mean = (sum(values) / len(values)) / (k * 4.0)
    return max(1.0, min(40.0, mean))


def from_rm_file(
    path: str | Path,
    *,
    region_specs: list[RegionMetadataSpec] | None = None,
    default_content_type: ContentType = "text",
    document_id: str | None = None,
    page_uuid: str | None = None,
    page_number: int = 1,
    prev_page: CanonicalPage | None = None,
    cache_dir: str | Path | None = None,
) -> CanonicalPage:
    """Liest jede reale v6-`.rm`-Datei ohne Sonderfall ins kanonische Modell ein."""
    import io

    from rmscene import read_blocks, read_tree, scene_items as si
    from rmscene.scene_stream import SceneInfo, UnreadableBlock
    from rmscene.tagged_block_reader import TaggedBlockReader

    p = Path(path)
    raw_bytes = p.read_bytes()
    sha = hashlib.sha256(raw_bytes).hexdigest()
    page_key = page_uuid or str(p.resolve())
    page_id = f"page_{_short_hash(page_key)}"
    if cache_dir is not None and prev_page is None:
        prev_page = load_page_snapshot(page_id, cache_dir)

    scopes: list[dict[str, Any]] = []

    class InspectReader(TaggedBlockReader):
        def _check_position(self, info):
            rem = info.offset + info.size - self.data.tell()
            if rem > 0:
                scopes.append({"block_type": getattr(info, "block_type", None)})
            return super()._check_position(info)

    reader = InspectReader(io.BytesIO(raw_bytes))
    reader.read_header()
    blocks = list(read_blocks(io.BytesIO(raw_bytes)))
    tree = read_tree(io.BytesIO(raw_bytes))

    sizes = [b.paper_size for b in blocks if isinstance(b, SceneInfo) and b.paper_size is not None]
    if sizes:
        pw, ph = int(sizes[0][0]), int(sizes[0][1])
    else:
        pw, ph = 1620, 2160
    device: Literal["paper_pro", "rm2", "unknown"] = (
        "paper_pro" if (pw, ph) == (1620, 2160) else ("rm2" if (pw, ph) == (1404, 1872) else "unknown")
    )

    unknown_ext = False
    for b in blocks:
        data = getattr(b, "extra_data", b"") or b""
        if isinstance(b, UnreadableBlock):
            unknown_ext = True
        elif data and type(b).__name__ not in SAFE_EXTRA_BLOCKS:
            unknown_ext = True
    try:
        from rmscene.scene_stream import _read_blocks
        insp_reader = InspectReader(io.BytesIO(raw_bytes))
        insp_reader.read_header()
        list(_read_blocks(insp_reader))
        if any(s.get("block_type") not in SAFE_BLOCK_TYPES for s in scopes):
            unknown_ext = True
    except Exception:
        pass

    geometry = PageGeometry(
        device=device,
        doc_width=float(pw),
        paper_width=pw,
        paper_height=ph,
        canvas_height=ph,
        append_safe=not unknown_ext and (pw, ph) == (1620, 2160),
        append_block_reason=None if not unknown_ext else "unknown_ink_or_geometry",
    )

    strokes: list[CanonicalStroke] = []
    strokes_by_id: dict[str, CanonicalStroke] = {}
    stroke_boxes: dict[str, BBox] = {}
    seen_ids: dict[str, int] = {}

    def walk(group: Any, label: str | None) -> None:
        for key, child in group.children.items():
            if isinstance(child, si.Group):
                walk(child, label if label is not None else (child.label.value if child.label else ""))
            elif isinstance(child, si.Line) and child.points:
                pts = []
                for pt in child.points:
                    x, y = geometry.from_doc(float(pt.x), float(pt.y))
                    pts.append((round(x, 2), round(y, 2), round(float(pt.pressure) / 255.0, 3)))
                base_id = f"{key.part1}:{key.part2}"
                cnt = seen_ids.get(base_id, 0)
                seen_ids[base_id] = cnt + 1
                sid = base_id if cnt == 0 else f"{base_id}#{cnt}"
                layer_name = label or ""
                cs = CanonicalStroke(
                    id=sid,
                    points=pts,
                    color=PEN_COLORS.get(str(child.color.name).upper(), "unknown"),
                    width_px=_stroke_width_px(child, geometry.doc_width, geometry.paper_width),
                    layer=layer_name,
                    author="agent" if layer_name in AGENT_LAYERS else "user",
                )
                strokes.append(cs)
                strokes_by_id[sid] = cs
                sb = _stroke_bbox(cs)
                if sb is not None:
                    stroke_boxes[sid] = sb

    walk(tree.root, None)

    typed_text, has_text_block, typed_box = _extract_typed_text_and_box(blocks, geometry)
    ys = [pt[1] for s in strokes for pt in s.points]
    if typed_box is not None:
        ys.append(typed_box.y1)
    low = max(ys) if ys else 0.0
    canvas_h = int(ph) if low <= ph else int(low + HINT_ROOM_PX)
    geometry.canvas_height = canvas_h

    user_ids = [s.id for s in strokes if s.author == "user"]
    prev_regions = prev_page.regions if prev_page else None
    claimed_region_ids: set[str] = set()
    regions: list[Region] = []

    if region_specs:
        line_offset = 0
        for spec in region_specs:
            matched_ids = [
                sid
                for sid in user_ids
                if sid in stroke_boxes
                and (
                    stroke_boxes[sid].intersects(spec.bbox)
                    or spec.bbox.contains_point(stroke_boxes[sid].cx, stroke_boxes[sid].cy)
                )
            ]
            rid = stable_region_id(
                page_key,
                spec.content_type,
                matched_ids,
                spec.bbox,
                metadata_ref=spec.metadata_ref,
                prev_regions=prev_regions,
                claimed_ids=claimed_region_ids,
            )
            if spec.content_type == "text":
                reg = build_text_region(
                    page_key,
                    rid,
                    spec.bbox,
                    matched_ids,
                    strokes_by_id,
                    origin="metadata",
                    metadata_ref=spec.metadata_ref,
                    label=spec.label,
                    typed_text="",
                    typed_box=None,
                    line_index_offset=line_offset,
                    prev_page=prev_page,
                )
                line_offset += sum(len(b.lines) for b in reg.blocks())
            else:
                reg = Region(
                    id=rid,
                    content_type=spec.content_type,
                    origin="metadata",
                    metadata_ref=spec.metadata_ref,
                    label=spec.label,
                    bbox=spec.bbox,
                    stroke_ids=matched_ids,
                    payload=default_payload_for(spec.content_type),
                    provenance=Provenance(source="rmscene", engine="rmscene:0.8.0", confidence=1.0),
                )
            regions.append(reg)
    else:
        boxes = [stroke_boxes[sid] for sid in user_ids if sid in stroke_boxes]
        if typed_box is not None and not boxes:
            boxes.append(typed_box)
        if boxes:
            reg_box = BBox(
                x0=min(b.x0 for b in boxes),
                y0=min(b.y0 for b in boxes),
                x1=max(b.x1 for b in boxes),
                y1=max(b.y1 for b in boxes),
            )
        else:
            reg_box = BBox(x0=0.0, y0=0.0, x1=float(pw), y1=float(canvas_h))

        rid = stable_region_id(
            page_key,
            default_content_type,
            user_ids,
            reg_box,
            prev_regions=prev_regions,
            claimed_ids=claimed_region_ids,
        )
        if default_content_type == "text":
            reg = build_text_region(
                page_key,
                rid,
                reg_box,
                user_ids,
                strokes_by_id,
                origin="detected",
                typed_text=typed_text,
                typed_box=typed_box,
                prev_page=prev_page,
            )
        else:
            reg = Region(
                id=rid,
                content_type=default_content_type,
                origin="detected",
                bbox=reg_box,
                stroke_ids=user_ids,
                payload=default_payload_for(default_content_type),
                provenance=Provenance(source="rmscene", engine="rmscene:0.8.0", confidence=1.0),
            )
        regions.append(reg)

    page_box = BBox(x0=0.0, y0=0.0, x1=float(pw), y1=float(canvas_h))
    page = CanonicalPage(
        id=page_id,
        document_id=document_id,
        page_uuid=page_uuid,
        page_number=page_number,
        source_path=str(p),
        content_sha256=sha,
        geometry=geometry,
        bbox=page_box,
        regions=regions,
        strokes=strokes,
        typed_text=typed_text,
        has_text_block=has_text_block,
        provenance=Provenance(source="rmscene", engine="rmscene:0.8.0", confidence=1.0),
    )
    if cache_dir is not None:
        save_page_snapshot(page, cache_dir)
    return page


def from_underline_page(
    raw_page: dict[str, Any],
    *,
    document_id: str | None = None,
    page_uuid: str | None = None,
    page_number: int = 1,
    content_sha256: str | None = None,
    prev_page: CanonicalPage | None = None,
    cache_dir: str | Path | None = None,
) -> CanonicalPage:
    """Überführt `underline_agent.page.read_page` verlustfrei in `CanonicalPage` + 1 Text-Region."""
    page_key = page_uuid or str(raw_page.get("source") or "page")
    page_id = f"page_{_short_hash(page_key)}"
    if cache_dir is not None and prev_page is None:
        prev_page = load_page_snapshot(page_id, cache_dir)
    width = int(raw_page["width"])
    height = int(raw_page["height"])
    canvas = raw_page.get("canvas") or {}
    nominal_h = int(canvas.get("nominal") or 2160)
    reader = raw_page.get("reader") or {}

    geometry = PageGeometry(
        device="paper_pro" if raw_page.get("device") == "paper_pro" else "unknown",
        doc_width=float(width),
        paper_width=width,
        paper_height=nominal_h,
        canvas_height=height,
        append_safe=bool(reader.get("append_safe", True)),
        append_block_reason=reader.get("reason"),
    )

    strokes: list[CanonicalStroke] = []
    strokes_by_id: dict[str, CanonicalStroke] = {}
    user_ids: list[str] = []
    for raw_s in raw_page.get("strokes") or []:
        pts = [
            (float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.7)
            for p in (raw_s.get("points") or [])
        ]
        cs = CanonicalStroke(
            id=str(raw_s["id"]),
            points=pts,
            color=str(raw_s.get("color", "black")),
            width_px=float(raw_s.get("width", 3.0)),
            layer=str(raw_s.get("layer", "")),
            author="agent" if raw_s.get("author") == "agent" else "user",
        )
        strokes.append(cs)
        strokes_by_id[cs.id] = cs
        if cs.author == "user":
            user_ids.append(cs.id)

    raw_lines = raw_page.get("lines") or []
    regions: list[Region] = []
    if raw_lines or user_ids:
        boxes = [
            BBox(x0=r["bbox"][0], y0=r["bbox"][1], x1=r["bbox"][2], y1=r["bbox"][3])
            for r in raw_lines
        ]
        if boxes:
            reg_box = BBox(
                x0=min(b.x0 for b in boxes),
                y0=min(b.y0 for b in boxes),
                x1=max(b.x1 for b in boxes),
                y1=max(b.y1 for b in boxes),
            )
        else:
            reg_box = BBox(x0=0.0, y0=0.0, x1=float(width), y1=float(height))
        rid = stable_region_id(
            page_key,
            "text",
            user_ids,
            reg_box,
            prev_regions=prev_page.regions if prev_page else None,
        )
        regions.append(
            build_text_region(
                page_key,
                rid,
                reg_box,
                user_ids,
                strokes_by_id,
                origin="detected",
                precomputed_lines=raw_lines,
                prev_page=prev_page,
                engine="underline_agent.page",
            )
        )

    page_box = BBox(x0=0.0, y0=0.0, x1=float(width), y1=float(height))
    page = CanonicalPage(
        id=page_id,
        document_id=document_id,
        page_uuid=page_uuid,
        page_number=page_number,
        source_path=raw_page.get("source"),
        content_sha256=content_sha256,
        geometry=geometry,
        bbox=page_box,
        regions=regions,
        strokes=strokes,
        provenance=Provenance(source="rmscene", engine="underline_agent.page", confidence=1.0),
    )
    if cache_dir is not None:
        save_page_snapshot(page, cache_dir)
    return page


def to_underline_page_dict(page: CanonicalPage) -> dict[str, Any]:
    """Erzeugt das exakte Eingabe-Dict für `underline_agent.plan.plan` & `tick.tick_stroke`."""
    return {
        "width": page.geometry.paper_width,
        "height": page.geometry.canvas_height,
        "strokes": [
            {
                "id": s.id,
                "points": [list(p) for p in s.points],
                "color": s.color,
                "width": s.width_px,
                "layer": s.layer,
                "author": s.author,
            }
            for s in page.strokes
        ],
        "lines": [
            {
                "index": ln.index,
                "text": ln.text,
                "bbox": ln.bbox.as_list(),
                "color": ln.color,
                "agreed": ln.agreed,
                "unreadable": ln.unreadable,
            }
            for ln in page.all_lines()
        ],
    }


def map_to_underline_params(page: CanonicalPage, request: WriteRequest) -> dict[str, Any]:
    """Berechnet die Parameter für `underline_agent.plan` aus `WriteRequest`."""
    resolved = page.resolve(request.target)
    ADAPTER_CAPABILITIES["underline"].validate_target(
        resolved, page.geometry, delivery=request.delivery
    )
    page_dict = to_underline_page_dict(page)

    if resolved.level == "line":
        assert resolved.line_index is not None
        return {
            "mode": "plan",
            "page": page_dict,
            "selection": [resolved.line_index],
            "width": request.style.width_px,
            "gap": request.gap_px,
            "color": request.style.color,
        }

    box = resolved.bbox.as_list()
    tops = [ln.bbox.y0 for ln in page.all_lines() if ln.bbox.y0 >= box[3] - 1.0]
    return {
        "mode": "place_box",
        "page": page_dict,
        "box": box,
        "line_index": resolved.line_index if resolved.line_index is not None else -1,
        "limit_y": min(tops) if tops else None,
        "width": request.style.width_px,
        "gap": request.gap_px,
        "color": request.style.color,
    }


def map_to_tick_params(page: CanonicalPage, request: WriteRequest) -> dict[str, Any]:
    """Berechnet die Parameter für `underline_agent.tick` (`plan_ticks` / `tick_stroke`)."""
    resolved = page.resolve(request.target)
    ADAPTER_CAPABILITIES["tick"].validate_target(
        resolved, page.geometry, delivery=request.delivery
    )
    page_dict = to_underline_page_dict(page)
    return {
        "page": page_dict,
        "lines": page_dict["lines"],
        "selection": [resolved.line_index] if resolved.line_index is not None else None,
        "box": resolved.bbox.as_list(),
        "color": request.style.color,
    }


def map_to_pur_params(page: CanonicalPage, request: WriteRequest) -> dict[str, Any]:
    """Berechnet `pos_x`, `pos_y`, `width` für `pur.rmpage.append_text`. Lehnt zweiten Textblock ab."""
    if page.has_text_block or page.typed_text.strip():
        raise TextBlockConflictError(
            "Auf der Seite existiert bereits ein RootTextBlock; ein zweiter Textblock "
            "per `pur` würde die Position des ersten überschreiben."
        )
    resolved = page.resolve(request.target)
    ADAPTER_CAPABILITIES["pur_append_text"].validate_target(
        resolved, page.geometry, delivery=request.delivery
    )
    if not request.text or not request.text.strip():
        raise ValueError("pur_append_text benötigt nicht-leeren `text`.")

    if resolved.level == "page":
        return {
            "text": request.text,
            "pos_x": None,
            "pos_y": None,
            "width": DEFAULT_TEXT_BOX_WIDTH,
        }

    if resolved.level == "point":
        assert resolved.point is not None
        dx, dy = page.geometry.to_doc(resolved.point.x, resolved.point.y)
        return {
            "text": request.text,
            "pos_x": round(dx, 2),
            "pos_y": round(max(dy, DEFAULT_TEXT_MARGIN_PX), 2),
            "width": DEFAULT_TEXT_BOX_WIDTH,
        }

    if resolved.level == "rect":
        dx, dy = page.geometry.to_doc(resolved.bbox.x0, resolved.bbox.y0)
        return {
            "text": request.text,
            "pos_x": round(dx, 2),
            "pos_y": round(max(dy, DEFAULT_TEXT_MARGIN_PX), 2),
            "width": round(max(120.0, resolved.bbox.width), 2),
        }

    dx, dy = page.geometry.to_doc(resolved.bbox.x0, resolved.bbox.y1 + request.gap_px)
    return {
        "text": request.text,
        "pos_x": round(dx, 2),
        "pos_y": round(max(dy, DEFAULT_TEXT_MARGIN_PX), 2),
        "width": round(max(resolved.bbox.width, DEFAULT_TEXT_BOX_WIDTH), 2),
    }


def map_to_algebra_inject_params(
    page: CanonicalPage,
    request: WriteRequest,
    placed_strokes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Berechnet `evdev`-Digitizer-Parameter. Nur bei `delivery='live_inject'` + Farbe `'black'`."""
    if request.delivery != "live_inject":
        raise ValueError(
            "Dateiweg ist Standard (`delivery='file'`); `algebra_inject` nur bei explizitem `delivery='live_inject'`."
        )
    if request.style.color != "black":
        raise ValueError(
            f"algebra_inject unterstützt keine Farbe '{request.style.color}' "
            "(evdev kennt keine Farbe; auf Dateiweg `delivery='file'` ausweichen)."
        )

    resolved = page.resolve(request.target)
    ADAPTER_CAPABILITIES["algebra_inject"].validate_target(
        resolved, page.geometry, delivery=request.delivery
    )

    digitizer_strokes: list[list[tuple[int, int]]] = []
    for s in placed_strokes:
        pts = [
            page.geometry.to_digitizer(float(p[0]), float(p[1]), strict=True)
            for p in (s.get("points") or [])
        ]
        if pts:
            digitizer_strokes.append(pts)

    width_px = request.style.width_px if request.style.width_px is not None else 3.0
    pressure = max(1, min(2630, int(round(width_px * 450))))
    return {
        "page_size": (page.geometry.paper_width, page.geometry.paper_height),
        "digitizer": (page.geometry.digitizer_width, page.geometry.digitizer_height),
        "strokes": placed_strokes,
        "digitizer_strokes": digitizer_strokes,
        "pressure": pressure,
    }


def map_to_sammorrow_strokes(
    page: CanonicalPage,
    request: WriteRequest,
    placed_strokes: list[dict[str, Any]],
    *,
    strict_bounds: bool = True,
) -> list[dict[str, Any]]:
    """Rechnet platzierte `paper_px`-Striche in normierte `[0, 1]`-Striche für `remarkable_mcp.strokes` um."""
    resolved = page.resolve(request.target)
    ADAPTER_CAPABILITIES["sammorrow_strokes"].validate_target(
        resolved, page.geometry, delivery=request.delivery
    )

    out: list[dict[str, Any]] = []
    for s in placed_strokes:
        norm_pts = []
        for p in s.get("points") or []:
            nx, ny = page.geometry.to_normalized(float(p[0]), float(p[1]), strict=strict_bounds)
            pressure = int(round((float(p[2]) if len(p) > 2 else 0.35) * 255))
            norm_pts.append([round(nx, 6), round(ny, 6), max(0, min(255, pressure))])
        if norm_pts:
            width_px = float(s.get("width", request.style.width_px or 4.0))
            out.append(
                {
                    "points": norm_pts,
                    "tool": request.style.tool,
                    "color": request.style.color,
                    "width": max(1, int(round(width_px * 4))),
                }
            )
    return out


ResolvedTarget.model_rebuild()
