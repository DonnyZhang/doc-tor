import type { EntityInstance, RelationLink } from "@/types/api";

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
}

export interface GraphLayoutResult {
  width: number;
  height: number;
  nodes: GraphNodePosition[];
  edges: GraphEdgeGeometry[];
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

export function entityTypeColor(entityType: string): string {
  return FLUENT_TYPE_PALETTE[entityType] ?? "#0f6cbd";
}

export function computeGraphLayout(
  entities: EntityInstance[],
  links: RelationLink[],
  width = 880,
  height = 460,
): GraphLayoutResult {
  const capped = entities.slice(0, 64);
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
      const rx = ring === 0 ? Math.min(cx - 88, 220) : Math.min(cx - 56, 355);
      const ry = ring === 0 ? Math.min(cy - 64, 145) : Math.min(cy - 44, 195);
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

  const edges: GraphEdgeGeometry[] = [];
  for (const link of links) {
    const src = posMap.get(link.source_entity_id);
    const tgt = posMap.get(link.target_entity_id);
    if (!src || !tgt) continue;
    edges.push({
      link,
      x1: src.x,
      y1: src.y,
      x2: tgt.x,
      y2: tgt.y,
      mx: Math.round((src.x + tgt.x) / 2),
      my: Math.round((src.y + tgt.y) / 2),
    });
  }

  return {
    width,
    height,
    nodes: Array.from(posMap.values()),
    edges,
  };
}
