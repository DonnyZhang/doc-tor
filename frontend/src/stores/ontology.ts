import { defineStore } from "pinia";
import { ref } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import type {
  BusinessDomainRecord,
  EntityInstance,
  LinkTypeView,
  ObjectTypeView,
  OntologyType,
  RelationLink,
} from "@/types/api";

export const useOntologyStore = defineStore("ontology", () => {
  const entities = ref<EntityInstance[]>([]);
  const links = ref<RelationLink[]>([]);
  const types = ref<OntologyType[]>([]);
  const revision = ref<number>(0);
  const domains = ref<BusinessDomainRecord[]>([]);
  const objectTypesV2 = ref<ObjectTypeView[]>([]);
  const linkTypesV2 = ref<LinkTypeView[]>([]);
  const activeDomain = ref<string>("");

  async function fetchAll() {
    const [e, l, t, summary, otypes, ltypes] = await Promise.all([
      ontologyApi.listEntities().catch(() => []),
      ontologyApi.listLinks().catch(() => []),
      ontologyApi.listTypes().catch(() => []),
      ontologyApi.summaryV2().catch(() => null),
      ontologyApi.listObjectTypesV2().catch(() => ({ ontology_revision: 0, data: [] })),
      ontologyApi.listLinkTypesV2().catch(() => ({ ontology_revision: 0, data: [] })),
    ]);
    entities.value = e;
    links.value = l;
    types.value = t;
    if (summary) {
      revision.value = summary.ontology_revision;
      domains.value = summary.domains;
    }
    objectTypesV2.value = otypes.data;
    linkTypesV2.value = ltypes.data;
  }

  return {
    entities,
    links,
    types,
    revision,
    domains,
    objectTypesV2,
    linkTypesV2,
    activeDomain,
    fetchAll,
  };
});
