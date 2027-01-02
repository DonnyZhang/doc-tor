<script setup lang="ts">
import { computed, ref } from "vue";
import { ApiError, getApiBaseUrl } from "@/api/client";
import { mcpApi, type McpInspectSummary } from "@/api/modules/mcp";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import {
  buildCurlSnippet,
  buildHttpConfig,
  buildJsonRpcPayload,
  buildStdioConfig,
  MCP_AUTH_BOUNDARY_ITEMS,
  MCP_CALL_EXAMPLES,
  MCP_RESOURCES_CATALOG,
  MCP_TOOLS_CATALOG,
  type McpExampleDoc,
} from "@/data/mcpGuide";
import { useAuthStore } from "@/stores/auth";
import { copyToClipboard } from "@/utils/format";

const { pick, t } = useI18n();
const toast = useToast();
const authStore = useAuthStore();

const activeTab = ref<"connect" | "catalog" | "examples">("connect");
const liveInfo = ref<McpInspectSummary | null>(null);
const runningExampleId = ref("");
const exampleOutputs = ref<Record<string, string>>({});

const origin = computed(() => {
  const configured = getApiBaseUrl();
  if (configured) return configured;
  return typeof window !== "undefined" && window.location.origin !== "null"
    ? window.location.origin
    : "http://127.0.0.1:8000";
});
const httpEndpoint = computed(() => `${origin.value}/mcp`);
const stdioSnippet = computed(() => buildStdioConfig());
const httpSnippet = computed(() => buildHttpConfig(origin.value));
const curlSnippet = computed(() => buildCurlSnippet(origin.value));

const tabs = computed<PivotTab[]>(() => [
  { id: "connect", label: pick("接入配置", "Client Config") },
  {
    id: "catalog",
    label: pick("Tools & Resources", "Tools & Resources"),
    count: toolRows.value.length + resourceRows.value.length,
  },
  { id: "examples", label: pick("调用示例", "Call Examples"), count: MCP_CALL_EXAMPLES.length },
]);

const toolColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: "Tool", width: "minmax(180px, 1.1fr)" },
  { key: "params", label: pick("主要参数", "Arguments"), width: "minmax(180px, 1.2fr)" },
  { key: "desc", label: pick("说明", "Description"), width: "minmax(220px, 1.7fr)" },
]);

const resourceColumns = computed<DataListColumn[]>(() => [
  { key: "uri", label: "Resource URI", width: "minmax(160px, 1fr)" },
  { key: "mimeType", label: "MIME", width: "140px", nowrap: true },
  { key: "desc", label: pick("内容", "Content"), width: "minmax(220px, 2fr)" },
]);

const toolRows = computed(() => {
  const byName = new Map(MCP_TOOLS_CATALOG.map((item) => [item.name, item]));
  if (liveInfo.value?.tools.length) {
    return liveInfo.value.tools.map((tool) => {
      const doc = byName.get(tool.name);
      const schemaKeys = Object.keys(tool.inputSchema?.properties || {}).join(", ");
      return {
        name: tool.name,
        params: schemaKeys || doc?.params || "-",
        desc: doc ? pick(doc.descZh, doc.descEn) : tool.description,
      };
    });
  }
  return MCP_TOOLS_CATALOG.map((item) => ({
    name: item.name,
    params: item.params,
    desc: pick(item.descZh, item.descEn),
  }));
});

const resourceRows = computed(() => {
  const byUri = new Map(MCP_RESOURCES_CATALOG.map((item) => [item.uri, item]));
  if (liveInfo.value?.resources.length) {
    return liveInfo.value.resources.map((res) => {
      const doc = byUri.get(res.uri);
      return {
        uri: res.uri,
        mimeType: res.mimeType || doc?.mimeType || "application/json",
        desc: doc ? pick(doc.descZh, doc.descEn) : res.description || res.name || "-",
      };
    });
  }
  return MCP_RESOURCES_CATALOG.map((item) => ({
    uri: item.uri,
    mimeType: item.mimeType,
    desc: pick(item.descZh, item.descEn),
  }));
});

function handleMcpAuthBoundaryError(err: unknown): boolean {
  if (
    err instanceof ApiError &&
    err.status === 401 &&
    authStore.authMode === "firebase_id_token"
  ) {
    toast.warning(
      pick(
        "当前服务端采用独立 MCP 鉴权边界，不接受浏览器 Google 登录凭证；请使用独立的 MCP OAuth 2.1 或静态接口访问令牌接入。",
        "/mcp does not accept browser Firebase ID tokens. Configure standalone MCP OAuth 2.1 or a static API token.",
      ),
    );
    return true;
  }
  return false;
}

const pingAction = useAsyncAction(async () => {
  try {
    const info = await mcpApi.inspect();
    liveInfo.value = info;
    toast.success(
      pick(
        `MCP 已连通 · ${info.serverName} v${info.serverVersion}（${info.tools.length} Tools / ${info.resources.length} Resources）`,
        `MCP online: ${info.serverName} v${info.serverVersion} (${info.tools.length} tools / ${info.resources.length} resources)`,
      ),
    );
  } catch (err) {
    if (handleMcpAuthBoundaryError(err)) {
      return;
    }
    throw err;
  }
});

async function copyText(text: string) {
  await copyToClipboard(text);
  toast.success(t("copied"));
}

async function runExample(ex: McpExampleDoc) {
  runningExampleId.value = ex.id;
  try {
    const res = await mcpApi.callTool(ex.toolName, ex.args);
    const body = res.structuredContent ?? res;
    exampleOutputs.value = {
      ...exampleOutputs.value,
      [ex.id]: JSON.stringify(body, null, 2),
    };
    toast.success(pick(`${ex.toolName} 执行成功`, `${ex.toolName} succeeded`));
  } catch (err) {
    if (handleMcpAuthBoundaryError(err)) {
      return;
    }
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    runningExampleId.value = "";
  }
}
</script>

<template>
  <div class="f-mcp-view">
    <div class="f-page-head">
      <div class="f-title-row">
        <h1 class="f-page-title">{{ pick("MCP 接入", "MCP Integration") }}</h1>
        <FluentBadge :tone="liveInfo ? 'success' : 'brand'">
          {{
            liveInfo
              ? pick(
                  `已连通 · ${liveInfo.tools.length} Tools / ${liveInfo.resources.length} Resources`,
                  `Online · ${liveInfo.tools.length} tools / ${liveInfo.resources.length} resources`,
                )
              : pick(
                  `JSON-RPC 2.0 · ${toolRows.length} Tools / ${resourceRows.length} Resources`,
                  `JSON-RPC 2.0 · ${toolRows.length} tools / ${resourceRows.length} resources`,
                )
          }}
        </FluentBadge>
      </div>
      <div class="f-page-actions">
        <FluentButton
          type="button"
          appearance="primary"
          :loading="pingAction.loading.value"
          @click="pingAction.run()"
        >
          {{ pick("连通测试", "Ping MCP") }}
        </FluentButton>
      </div>
    </div>

    <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('MCP 章节', 'MCP sections')" />

    <section v-if="activeTab === 'connect'" class="f-mcp-stack">
      <div class="f-endpoint-strip">
        <div class="f-endpoint-item">
          <span class="f-label">HTTP Endpoint</span>
          <code>POST {{ httpEndpoint }}</code>
        </div>
        <div class="f-endpoint-item">
          <span class="f-label">Stdio CLI</span>
          <code>doc-tor mcp --data-dir &lt;DOC_TOR_DATA_DIR&gt;</code>
        </div>
        <FluentButton type="button" size="sm" appearance="subtle" @click="copyText(httpEndpoint)">
          {{ pick("复制地址", "Copy URL") }}
        </FluentButton>
      </div>

      <section class="f-auth-note" role="note" data-testid="mcp-auth-boundary-note">
        <div class="f-auth-note-head">
          <h2 class="f-section-h2">{{ pick("独立鉴权边界说明", "Independent Authentication Boundary") }}</h2>
          <FluentBadge tone="info">{{ pick("不接受 Firebase 令牌", "No Firebase ID Token") }}</FluentBadge>
        </div>
        <ul class="f-auth-note-list">
          <li v-for="item in MCP_AUTH_BOUNDARY_ITEMS" :key="item.id" class="f-auth-note-item">
            <strong>{{ pick(item.labelZh, item.labelEn) }}：</strong>
            <span>{{ pick(item.detailZh, item.detailEn) }}</span>
          </li>
        </ul>
      </section>

      <div class="f-code-section">
        <div class="f-code-head">
          <h2 class="f-section-h2">Stdio · Claude Desktop / Cursor / Windsurf / Antigravity</h2>
          <FluentButton type="button" size="sm" appearance="subtle" @click="copyText(stdioSnippet)">
            {{ pick("复制配置", "Copy JSON") }}
          </FluentButton>
        </div>
        <pre class="f-code-pre"><code>{{ stdioSnippet }}</code></pre>
      </div>

      <div class="f-code-section">
        <div class="f-code-head">
          <h2 class="f-section-h2">{{ pick("HTTP JSON-RPC · 远程 Agent / Cloud Run", "HTTP JSON-RPC · Remote Agents") }}</h2>
          <FluentButton type="button" size="sm" appearance="subtle" @click="copyText(httpSnippet)">
            {{ pick("复制配置", "Copy JSON") }}
          </FluentButton>
        </div>
        <pre class="f-code-pre"><code>{{ httpSnippet }}</code></pre>
      </div>

      <div class="f-code-section">
        <div class="f-code-head">
          <h2 class="f-section-h2">cURL</h2>
          <FluentButton type="button" size="sm" appearance="subtle" @click="copyText(curlSnippet)">
            {{ pick("复制命令", "Copy cURL") }}
          </FluentButton>
        </div>
        <pre class="f-code-pre"><code>{{ curlSnippet }}</code></pre>
      </div>
    </section>

    <section v-else-if="activeTab === 'catalog'" class="f-mcp-stack">
      <div class="f-catalog-group">
        <h2 class="f-section-h2">{{ pick(`标准本体查询 Tools (${toolRows.length})`, `Ontology Query Tools (${toolRows.length})`) }}</h2>
        <FluentDataList :items="toolRows" :columns="toolColumns" row-key="name" dense>
          <template #cell-name="{ item }"><code>{{ item.name }}</code></template>
          <template #cell-params="{ item }"><span class="f-params-text">{{ item.params }}</span></template>
        </FluentDataList>
      </div>

      <div class="f-catalog-group">
        <h2 class="f-section-h2">{{ pick(`只读 Resources (${resourceRows.length})`, `Read-only Resources (${resourceRows.length})`) }}</h2>
        <FluentDataList :items="resourceRows" :columns="resourceColumns" row-key="uri" dense>
          <template #cell-uri="{ item }"><code>{{ item.uri }}</code></template>
          <template #cell-mimeType="{ item }"><FluentBadge tone="neutral">{{ item.mimeType }}</FluentBadge></template>
        </FluentDataList>
      </div>
    </section>

    <section v-else class="f-mcp-stack">
      <div v-for="ex in MCP_CALL_EXAMPLES" :key="ex.id" class="f-code-section">
        <div class="f-code-head">
          <h2 class="f-section-h2">{{ pick(ex.titleZh, ex.titleEn) }}</h2>
          <div class="f-code-actions">
            <FluentButton type="button" size="sm" appearance="subtle" @click="copyText(buildJsonRpcPayload(ex.toolName, ex.args))">
              {{ pick("复制 JSON", "Copy JSON") }}
            </FluentButton>
            <FluentButton type="button" size="sm" appearance="primary" :loading="runningExampleId === ex.id" @click="runExample(ex)">
              {{ pick("实时运行", "Run Live") }}
            </FluentButton>
          </div>
        </div>
        <pre class="f-code-pre"><code>{{ buildJsonRpcPayload(ex.toolName, ex.args) }}</code></pre>
        <pre v-if="exampleOutputs[ex.id]" class="f-code-pre f-code-out"><code>{{ exampleOutputs[ex.id] }}</code></pre>
      </div>
    </section>
  </div>
</template>

<style scoped>
.f-mcp-view, .f-mcp-stack, .f-catalog-group { display: flex; flex-direction: column; gap: var(--space-l); min-width: 0; }
.f-catalog-group { gap: var(--space-s); }
.f-title-row, .f-code-actions { display: inline-flex; align-items: center; gap: 10px; flex-wrap: wrap; min-width: 0; max-width: 100%; }
.f-title-row :deep(.f-badge) { max-width: 100%; }
.f-endpoint-strip {
  display: flex; align-items: center; justify-content: space-between; gap: var(--space-m);
  flex-wrap: wrap; padding: var(--space-m) var(--space-l); border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2); min-width: 0;
}
.f-endpoint-item { display: flex; flex-direction: column; gap: 2px; min-width: 0; max-width: 100%; }
.f-endpoint-item code { overflow-wrap: anywhere; }
.f-code-section { display: flex; flex-direction: column; gap: var(--space-xs); min-width: 0; }
.f-code-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-s); flex-wrap: wrap; min-width: 0; }
.f-section-h2 { margin: 0; font-size: var(--font-size-400); font-weight: var(--font-weight-semibold); min-width: 0; }
.f-params-text { font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); font-family: var(--font-family-mono); overflow-wrap: anywhere; }
.f-code-pre {
  margin: 0; padding: var(--space-m) var(--space-l); border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2); font-size: var(--font-size-200);
  line-height: 1.55; overflow-x: auto; max-width: 100%;
}
.f-code-out { max-height: 300px; overflow-y: auto; border-inline-start: 3px solid var(--color-brand-background); }
.f-auth-note {
  display: flex; flex-direction: column; gap: var(--space-s);
  padding: var(--space-m) var(--space-l); border-radius: var(--radius-xlarge);
  border: 1px solid var(--color-status-info-bg); background: var(--color-neutral-background-2);
}
.f-auth-note-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-s); flex-wrap: wrap; }
.f-auth-note-list { margin: 0; padding-inline-start: 18px; display: flex; flex-direction: column; gap: 6px; font-size: var(--font-size-200); line-height: 1.55; color: var(--color-neutral-foreground-2); }
.f-auth-note-item { overflow-wrap: anywhere; }
@media (max-width: 480px) {
  .f-title-row :deep(.f-badge) { white-space: normal; line-height: 1.35; text-align: left; }
}
</style>
