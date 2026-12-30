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
  const loadError = ref<string | null>(null);
  const loading = ref<boolean>(false);
  const mutationSeq = ref<number>(0);

  let fetchSeq = 0;
  let activeFetches = 0;

  function bumpMutation() {
    mutationSeq.value += 1;
  }

  async function fetchAll() {
    const seq = ++fetchSeq;
    activeFetches += 1;
    loading.value = true;
    try {
      const results = await Promise.allSettled([
        ontologyApi.listEntities(),
        ontologyApi.listLinks(),
        ontologyApi.listTypes(),
        ontologyApi.summaryV2(),
        ontologyApi.listObjectTypesV2(),
        ontologyApi.listLinkTypesV2(),
      ]);

      if (seq !== fetchSeq) return;

      const errors: string[] = [];
      let anySucceeded = false;

      const [eRes, lRes, tRes, summaryRes, otypesRes, ltypesRes] = results;

      if (eRes.status === "fulfilled") {
        entities.value = eRes.value;
        anySucceeded = true;
      } else {
        errors.push(eRes.reason instanceof Error ? eRes.reason.message : String(eRes.reason));
      }

      if (lRes.status === "fulfilled") {
        links.value = lRes.value;
        anySucceeded = true;
      } else {
        errors.push(lRes.reason instanceof Error ? lRes.reason.message : String(lRes.reason));
      }

      if (tRes.status === "fulfilled") {
        types.value = tRes.value;
        anySucceeded = true;
      } else {
        errors.push(tRes.reason instanceof Error ? tRes.reason.message : String(tRes.reason));
      }

      if (summaryRes.status === "fulfilled") {
        revision.value = summaryRes.value.ontology_revision;
        domains.value = summaryRes.value.domains;
        if (
          activeDomain.value &&
          !summaryRes.value.domains.some((d) => d.api_name === activeDomain.value)
        ) {
          activeDomain.value = "";
        }
        anySucceeded = true;
      } else {
        errors.push(
          summaryRes.reason instanceof Error
            ? summaryRes.reason.message
            : String(summaryRes.reason),
        );
      }

      if (otypesRes.status === "fulfilled") {
        objectTypesV2.value = otypesRes.value.data;
        anySucceeded = true;
      } else {
        errors.push(
          otypesRes.reason instanceof Error
            ? otypesRes.reason.message
            : String(otypesRes.reason),
        );
      }

      if (ltypesRes.status === "fulfilled") {
        linkTypesV2.value = ltypesRes.value.data;
        anySucceeded = true;
      } else {
        errors.push(
          ltypesRes.reason instanceof Error
            ? ltypesRes.reason.message
            : String(ltypesRes.reason),
        );
      }

      loadError.value = errors.length ? errors[0] : null;
      if (anySucceeded) {
        mutationSeq.value += 1;
      }
    } finally {
      activeFetches = Math.max(0, activeFetches - 1);
      loading.value = activeFetches > 0;
    }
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
    loadError,
    loading,
    mutationSeq,
    bumpMutation,
    fetchAll,
  };
});
