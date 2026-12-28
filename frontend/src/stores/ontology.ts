import { defineStore } from "pinia";
import { ref } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import type { EntityInstance, OntologyType, RelationLink } from "@/types/api";

export const useOntologyStore = defineStore("ontology", () => {
  const entities = ref<EntityInstance[]>([]);
  const links = ref<RelationLink[]>([]);
  const types = ref<OntologyType[]>([]);

  async function fetchAll() {
    const [e, l, t] = await Promise.all([
      ontologyApi.listEntities().catch(() => []),
      ontologyApi.listLinks().catch(() => []),
      ontologyApi.listTypes().catch(() => []),
    ]);
    entities.value = e;
    links.value = l;
    types.value = t;
  }

  return {
    entities,
    links,
    types,
    fetchAll,
  };
});
