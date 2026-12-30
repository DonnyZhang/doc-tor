import type { EntityInstance, RelationLink } from "@/types/api";

export const MAX_GRAPH_NODES = 64;
export const GRAPH_NODE_RADIUS = 14;

export interface GraphNodePosition {
  entity: EntityInstance;
  x: number;
  y: number;
  color: string;
}

export interface GraphEdgeGeometry {
  link: RelationLink;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  mx: number;
  my: number;
  pathD: string;
  labelX: number;
  labelY: number;
  stroke: string;
  statusKey: string;
  dashed: boolean;
  isSelfLoop: boolean;
}

export interface GraphLayoutResult {
  width: number;
  height: number;
  nodes: GraphNodePosition[];
  edges: GraphEdgeGeometry[];
  totalEntities: number;
  truncatedCount: number;
  totalLinks: number;
  omittedLinksCount: number;
}

const FLUENT_TYPE_PALETTE: Record<string, string> = {
  Organization: "#0f6cbd",
  Person: "#038387",
  Concept: "#4f6bed",
  Technology: "#0078d4",
  Document: "#616161",
  Regulation: "#8764b8",
  Metric: "#107c10",
  Product: "#ca5010",
};

const LINK_STATUS_COLORS: Record<string, string> = {
  active: "#107c10",
  required: "#0f6cbd",
  conditional: "#c19c00",
  prohibited: "#c50f1f",
  planned: "#4f6bed",
  deprecated: "#8a8886",
  inactive: "#8a8886",
  unknown: "#8a8886",
};

export function entityTypeColor(entityType: string): string {
  return FLUENT_TYPE_PALETTE[entityType] ?? "#0f6cbd";
}

export function normalizeLinkStatus(status?: string): string {
  const s = (status || "active").toLowerCase();
  return s in LINK_STATUS_COLORS ? s : "unknown";
}

export function linkStatusColor(status?: string): string {
  return LINK_STATUS_COLORS[normalizeLinkStatus(status)] ?? "#8a8886";
}

export function computeGraphLayout(
  entities: EntityInstance[],
  links: RelationLink[],
  width = 880,
  height = 480,
): GraphLayoutResult {
  const totalEntities = entities.length;
  const capped = entities.slice(0, MAX_GRAPH_NODES);
  const truncatedCount = Math.max(0, totalEntities - capped.length);

  const cx = width / 2;
  const cy = height / 2;
  const posMap = new Map<string, GraphNodePosition>();

  const count = capped.length;
  capped.forEach((entity, idx) => {
    let x = cx;
    let y = cy;
    if (count > 1) {
      const ring = idx < 18 ? 0 : 1;
      const ringCount = ring === 0 ? Math.min(count, 18) : count - 18;
      const ringIdx = ring === 0 ? idx : idx - 18;
      const rx = ring === 0 ? Math.min(cx - 92, 220) : Math.min(cx - 58, 355);
      const ry = ring === 0 ? Math.min(cy - 68, 150) : Math.min(cy - 48, 200);
      const angle = (2 * Math.PI * ringIdx) / Math.max(ringCount, 1) - Math.PI / 2;
      x = Math.round(cx + rx * Math.cos(angle));
      y = Math.round(cy + ry * Math.sin(angle));
    }
    posMap.set(entity.id, {
      entity,
      x,
      y,
      color: entityTypeColor(entity.entity_type),
    });
  });

  // Group visible links by unordered endpoint pair so parallel edges curve cleanly apart
  const visibleLinks: RelationLink[] = [];
  const pairGroups = new Map<string, RelationLink[]>();
  for (const link of links) {
    if (!posMap.has(link.source_entity_id) || !posMap.has(link.target_entity_id)) continue;
    visibleLinks.push(link);
    const key =
      link.source_entity_id <= link.target_entity_id
        ? `${link.source_entity_id}|${link.target_entity_id}`
        : `${link.target_entity_id}|${link.source_entity_id}`;
    const arr = pairGroups.get(key) ?? [];
    arr.push(link);
    pairGroups.set(key, arr);
  }

  const pairCursor = new Map<string, number>();
  const edges: GraphEdgeGeometry[] = [];
  const endPad = GRAPH_NODE_RADIUS + 5;
  const startPad = GRAPH_NODE_RADIUS + 1;

  for (const link of visibleLinks) {
    const src = posMap.get(link.source_entity_id)!;
    const tgt = posMap.get(link.target_entity_id)!;
    const statusKey = normalizeLinkStatus(link.status);
    const stroke = linkStatusColor(statusKey);
    const dashed =
      statusKey === "conditional" ||
      statusKey === "planned" ||
      statusKey === "deprecated" ||
      statusKey === "inactive";

    if (src.entity.id === tgt.entity.id) {
      const dxOut = src.x - cx;
      const dyOut = src.y - cy;
      const outLen = Math.hypot(dxOut, dyOut) || 1;
      const ux = dxOut / outLen;
      const uy = dyOut / outLen;
      const px = -uy;
      const py = ux;
      const sx = src.x + ux * GRAPH_NODE_RADIUS * 0.7 + px * GRAPH_NODE_RADIUS * 0.7;
      const sy = src.y + uy * GRAPH_NODE_RADIUS * 0.7 + py * GRAPH_NODE_RADIUS * 0.7;
      const ex = src.x + ux * endPad * 0.75 - px * endPad * 0.65;
      const ey = src.y + uy * endPad * 0.75 - py * endPad * 0.65;
      const c1x = src.x + ux * 46 + px * 26;
      const c1y = src.y + uy * 46 + py * 26;
      const c2x = src.x + ux * 46 - px * 26;
      const c2y = src.y + uy * 46 - py * 26;
      const labelX = Math.round(src.x + ux * 40);
      const labelY = Math.round(src.y + uy * 40);
      edges.push({
        link,
        x1: src.x,
        y1: src.y,
        x2: tgt.x,
        y2: tgt.y,
        mx: labelX,
        my: labelY,
        pathD: `M ${sx.toFixed(1)} ${sy.toFixed(1)} C ${c1x.toFixed(1)} ${c1y.toFixed(1)} ${c2x.toFixed(1)} ${c2y.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`,
        labelX,
        labelY,
        stroke,
        statusKey,
        dashed,
        isSelfLoop: true,
      });
      continue;
    }

    const key =
      link.source_entity_id <= link.target_entity_id
        ? `${link.source_entity_id}|${link.target_entity_id}`
        : `${link.target_entity_id}|${link.source_entity_id}`;
    const group = pairGroups.get(key) ?? [link];
    const slot = pairCursor.get(key) ?? 0;
    pairCursor.set(key, slot + 1);

    const dx = tgt.x - src.x;
    const dy = tgt.y - src.y;
    const dist = Math.hypot(dx, dy) || 1;
    const ux = dx / dist;
    const uy = dy / dist;

    // Canonical perpendicular vector based on sorted pair so opposing edges separate cleanly
    const flipped = link.source_entity_id > link.target_entity_id;
    const nx = flipped ? uy : -uy;
    const ny = flipped ? -ux : ux;

    const curveOffset =
      group.length > 1 ? (slot - (group.length - 1) / 2) * 30 : 0;

    const midX = (src.x + tgt.x) / 2;
    const midY = (src.y + tgt.y) / 2;
    const ctrlX = midX + nx * curveOffset;
    const ctrlY = midY + ny * curveOffset;

    // Shorten endpoints toward control point so arrowheads sit right outside node circles
    const dsx = ctrlX - src.x;
    const dsy = ctrlY - src.y;
    const dsLen = Math.hypot(dsx, dsy) || 1;
    const sx = src.x + (dsx / dsLen) * Math.min(startPad, dist * 0.35);
    const sy = src.y + (dsy / dsLen) * Math.min(startPad, dist * 0.35);

    const dex = tgt.x - ctrlX;
    const dey = tgt.y - ctrlY;
    const deLen = Math.hypot(dex, dey) || 1;
    const ex = tgt.x - (dex / deLen) * Math.min(endPad, dist * 0.45);
    const ey = tgt.y - (dey / deLen) * Math.min(endPad, dist * 0.45);

    // Quadratic Bezier point at t = 0.5: 0.25*S + 0.5*C + 0.25*E
    const labelX = Math.round(0.25 * sx + 0.5 * ctrlX + 0.25 * ex);
    const labelY = Math.round(0.25 * sy + 0.5 * ctrlY + 0.25 * ey);

    const pathD =
      curveOffset === 0
        ? `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${ex.toFixed(1)} ${ey.toFixed(1)}`
        : `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${ctrlX.toFixed(1)} ${ctrlY.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`;

    edges.push({
      link,
      x1: src.x,
      y1: src.y,
      x2: tgt.x,
      y2: tgt.y,
      mx: labelX,
      my: labelY,
      pathD,
      labelX,
      labelY,
      stroke,
      statusKey,
      dashed,
      isSelfLoop: false,
    });
  }

  return {
    width,
    height,
    nodes: Array.from(posMap.values()),
    edges,
    totalEntities,
    truncatedCount,
    totalLinks: links.length,
    omittedLinksCount: Math.max(0, links.length - edges.length),
  };
}
