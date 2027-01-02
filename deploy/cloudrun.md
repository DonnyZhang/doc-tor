# Cloud Run 部署说明与环境变量清单

本文档说明 `doc-tor` 容器镜像的多阶段构建结构、动态端口兼容策略、脱敏版 Cloud Build 编排模板的使用方式及环境变量清单。所有示例均使用占位符，严禁在仓库中填入真实项目标识、域名或密钥。

## 一、镜像构建架构

仓库根目录的 `Dockerfile` 采用双阶段构建，兼顾构建速度与运行镜像精简：

1. **前端构建阶段（`node:22-slim`）**：仅先复制 `frontend/package.json` 与 `frontend/package-lock.json`，执行 `npm ci --ignore-scripts` 复用依赖层缓存；随后复制编译引用的 `firebase-applet-config.json` 与 `frontend/` 源码，运行 `npm run build` 按 `frontend/vite.config.ts` 的默认路径输出至 `../src/doc_tor/web`。
2. **Python 运行时阶段（`python:3.12-slim`）**：使用 `uv` 锁定依赖同步（`UV_NO_CACHE=1`，不残留构建缓存），清空并写入前端构建产物至 `src/doc_tor/web/` 后再安装项目包，避免静态资源遗漏或被覆盖。最终运行镜像不包含 Node.js、`node_modules` 或前端构建中间文件。

## 二、动态端口与本地默认兼容说明

- 镜像默认环境变量为 `PORT=8000`，同时暴露端口 `8000`；
- 启动命令采用 `sh -c "exec uvicorn doc_tor.api.app:app --host 0.0.0.0 --port \"${PORT:-8000}\""`，通过 `exec` 让 `uvicorn` 直接成为容器 1 号进程，确保 Cloud Run 发送的 `SIGTERM` 优雅停机信号能够准确转发；
- 健康检查采用 `os.environ.get('PORT') or '8000'` 访问 `http://127.0.0.1:<PORT>/health`；
- **本地兼容**：通过 `docker run` 或 `docker compose` 启动且未显式传入 `PORT` 时，自动回退监听 `8000`；
- **云端兼容**：Cloud Run 运行时会注入 `PORT`（默认通常为 `8080`，或按服务配置自定义），容器无需修改镜像即可直接适配。

## 三、安全与无密钥落库原则

- **严禁硬编码敏感信息**：禁止在代码仓库、`cloudbuild.yaml`、`.dockerignore` 或镜像构建参数中写入任何真实 GCP 项目标识、线上域名、调试签名指纹、接口令牌、OAuth 密钥或私钥内容；
- **密钥外部托管**：生产环境请通过 Google Secret Manager 创建密钥，并使用 `gcloud run services update --update-secrets` 将密钥挂载为运行时环境变量；
- **摘要优先**：远程 MCP OAuth 2.1 模式优先配置 `DOC_TOR_MCP_OAUTH_CLIENT_SECRET_SHA256`（客户端密钥的 SHA-256 十六进制摘要），避免在环境变量中明文存放客户端密钥；
- **端侧直连原则**：在 Google Drive 端侧直连模式下，服务端不托管、不持久化用户的长期刷新令牌，相关 `DOC_TOR_DRIVE_*` 凭据变量默认无需配置（不要设置）。

## 四、Cloud Build 与 Cloud Run 部署步骤

以下命令行示例全部使用占位符，执行前请替换为目标环境的真实取值。

### 1. 启用所需 API 与创建镜像仓库

```bash
export PROJECT_ID="YOUR_GCP_PROJECT_ID"
export REGION="YOUR_REGION"
export REPO_NAME="doc-tor"
export SERVICE_NAME="YOUR_SERVICE_NAME"

gcloud config set project "${PROJECT_ID}"
gcloud services enable cloudbuild.googleapis.com run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com

gcloud artifacts repositories create "${REPO_NAME}" \
  --repository-format=docker \
  --location="${REGION}" \
  --description="doc-tor container images"
```

### 2. 通过 `cloudbuild.yaml` 构建并部署

```bash
export IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/doc-tor:$(git rev-parse --short HEAD)"

gcloud builds submit --config cloudbuild.yaml \
  --substitutions="_SERVICE_NAME=${SERVICE_NAME},_REGION=${REGION},_IMAGE=${IMAGE}"
```

> 若需同时传递多个 `_INSTALL_EXTRAS`（例如 `pdf` 与 `office`），由于 `gcloud` 默认以逗号拆分 `--substitutions` 键值对，须使用自定义分隔符语法（例如 `--substitutions="^;^_SERVICE_NAME=${SERVICE_NAME};_REGION=${REGION};_IMAGE=${IMAGE};_INSTALL_EXTRAS=pdf,office"`），或直接传递空格分隔值（例如 `--substitutions="_SERVICE_NAME=${SERVICE_NAME},_REGION=${REGION},_IMAGE=${IMAGE},_INSTALL_EXTRAS=pdf office"`；`Dockerfile` 第 38、54 行通过 `tr ',' ' '` 同时兼容逗号与空格分隔）。

### 3. 通过 Secret Manager 注入敏感环境变量（按需）

```bash
gcloud run services update "${SERVICE_NAME}" \
  --region="${REGION}" \
  --update-secrets="DOC_TOR_API_TOKEN=YOUR_API_TOKEN_SECRET:latest,DOC_TOR_LLM_API_KEY=YOUR_LLM_KEY_SECRET:latest"
```

若启用远程 MCP OAuth 2.1，可按需追加以下公开非敏感变量：

```bash
gcloud run services update "${SERVICE_NAME}" \
  --region="${REGION}" \
  --update-env-vars="DOC_TOR_MCP_OAUTH_ENABLED=true,DOC_TOR_MCP_OAUTH_PUBLIC_BASE_URL=https://YOUR_DOMAIN"
```

### 4. `cloudbuild.yaml` 替换变量说明

| 变量名 | 默认值/占位格式 | 用途说明 |
| --- | --- | --- |
| `_SERVICE_NAME` | `doc-tor` | 目标 Cloud Run 服务名称 |
| `_REGION` | `asia-east1` | Artifact Registry 与 Cloud Run 部署区域 |
| `_IMAGE` | `asia-east1-docker.pkg.dev/YOUR_GCP_PROJECT_ID/doc-tor/doc-tor:latest` | 完整镜像推送与部署地址占位符 |
| `_INSTALL_EXTRAS` | （空） | 可选 Python 扩展依赖（兼容逗号或空格分隔，如 `pdf,office` 或 `pdf office`）；通过 `gcloud builds submit --substitutions` 传递多个扩展时须使用自定义分隔符（如 `--substitutions="^;^_SERVICE_NAME=...;_REGION=...;_IMAGE=...;_INSTALL_EXTRAS=pdf,office"`），或直接传递空格分隔值（如 `_INSTALL_EXTRAS=pdf office`） |
| `_MEMORY` | `1Gi` | Cloud Run 实例内存上限 |
| `_CPU` | `1` | Cloud Run 实例 CPU 核数 |
| `_MIN_INSTANCES` | `0` | 最小常驻实例数（设为 `0` 支持按量缩容至零） |
| `_MAX_INSTANCES` | `3` | 最大并发扩容实例数 |
| `_CONCURRENCY` | `80` | 单实例最大并发请求数 |
| `_TIMEOUT` | `300` | 单次请求超时时间（秒） |
| `_AUTH_FLAG` | `--allow-unauthenticated` | 访问权限标志；需关闭匿名访问时覆盖为 `--no-allow-unauthenticated` |

## 五、环境变量清单

除 `PORT` 与 `GOOGLE_APPLICATION_CREDENTIALS` 外，其余变量均使用 `DOC_TOR_` 前缀，与 `src/doc_tor/config.py` 及 `.env.example` 保持一致。以下仅列出键名、默认行为/占位状态与用途说明。

### 1. 运行时与存储配置

| 变量名 | 示例值 / 默认状态 | 用途说明 |
| --- | --- | --- |
| `PORT` | `8000`（本地默认；Cloud Run 自动注入） | 服务监听端口与健康检查目标端口 |
| `DOC_TOR_DATA_DIR` | `/tmp/doc-tor`（模板默认） | SQLite 数据库与原始文件副本目录；本地默认为 `.doc-tor` |
| `DOC_TOR_WIKI_DIR` | `/app/docs`（模板默认） | Markdown LLM Wiki 目录；本地默认为 `docs` |
| `DOC_TOR_WIKI_STALE_DAYS` | `30` | Wiki 页面过期判定阈值（天） |
| `DOC_TOR_CHUNK_SIZE` | `800` | 文档切片目标长度 |
| `DOC_TOR_CHUNK_OVERLAP` | `120` | 相邻切片重叠长度 |
| `DOC_TOR_VECTOR_BACKEND` | `sqlite` | 向量存储后端，可选 `sqlite` 或 `lancedb` |
| `DOC_TOR_DEPLOYMENT_MODE` | `auto` | 部署模式：`auto`、`local` 或 `cloud_run`；`auto` 时依据 `K_SERVICE` 环境变量判定 |
| `DOC_TOR_WIKI_STORAGE` | `auto` | Wiki 权威存储后端：`auto`、`filesystem` 或 `sqlite`；云端默认 `sqlite`，本地默认 `filesystem` |
| `DOC_TOR_MAX_UPLOAD_BYTES` | `26214400` | 单文件上传大小上限（字节，默认 25 MiB） |
| `DOC_TOR_MAX_PROXY_DOWNLOAD_BYTES` | `26214400` | Google Drive 代理下载单文件大小上限（字节，默认 25 MiB），超限返回 HTTP `413` |

### 2. 接口鉴权配置

> **Cloud Run（`K_SERVICE`）默认拒绝（Fail-Closed）说明**：
> - 检测到 `K_SERVICE` 环境变量时，严禁回退至 `open_local` 无鉴权模式；未配置任何有效鉴权凭据或显式设置 `DOC_TOR_AUTH_MODE=open_local` 时，服务将直接拒绝启动。
> - 当同时配置 `DOC_TOR_FIREBASE_PROJECT_ID`（及邮箱白名单）与 `DOC_TOR_API_TOKEN` 时，REST 网关严格采用 `firebase_id_token` 模式，不接受静态令牌访问 `/api/v1` 与 `/api/v2`；`/mcp` 边界始终独立隔离，绝不接受 Firebase ID 令牌。
> - Cloud Run 环境下默认关闭 `local_mirror` 本地目录提供器与 OpenAPI 文档接口（`/docs`、`/redoc`、`/openapi.json` 返回 `404`）。

| 变量名 | 示例值 / 默认状态 | 用途说明 |
| --- | --- | --- |
| `DOC_TOR_AUTH_MODE` | （留空自动推断） | 网关鉴权模式：`open_local`、`api_token` 或 `firebase_id_token`；Cloud Run（`K_SERVICE`）严禁使用 `open_local` |
| `DOC_TOR_API_TOKEN` | （留空，建议经 Secret Manager 注入） | 通用 Bearer 访问令牌；配置后保护 `/api/v1`、`/api/v2` 与未启用 OAuth 时的 `/mcp` |
| `DOC_TOR_FIREBASE_PROJECT_ID` | `<FIREBASE_PROJECT_ID>`（占位符） | Firebase 项目标识（`firebase_id_token` 模式必填，用于校验 JWT `iss` 与 `aud`） |
| `DOC_TOR_FIREBASE_ALLOWED_EMAILS` | `<OWNER_EMAIL>`（占位符） | 逗号分隔的已验证邮箱白名单（`firebase_id_token` 模式必填，启动时去除首尾空白并转小写） |
| `DOC_TOR_CORS_ALLOW_ORIGINS` | `<WEB_ORIGIN>,https://tauri.localhost,tauri://localhost` | CORS 允许来源白名单（本地默认 `*`；云端建议显式指定精确来源，协议与主机名自动小写归一化，云端使用 `*` 将输出安全告警日志） |
| `DOC_TOR_ALLOW_LOCAL_MIRROR` | （留空自动判定：本地 `true`，Cloud Run `false`） | 是否允许启用 `local_mirror` 本地目录提供器；禁用时全链路底层拦截并返回 HTTP `403` |
| `DOC_TOR_ENABLE_API_DOCS` | （留空自动判定：本地 `true`，Cloud Run `false`） | 是否开放 `/docs`、`/redoc` 与 `/openapi.json`；关闭时相关接口返回 `404`，且 MCP OAuth 元数据省略文档链接 |

### 3. 大语言模型、向量嵌入与重排配置

| 变量名 | 示例值 / 默认状态 | 用途说明 |
| --- | --- | --- |
| `DOC_TOR_LLM_PROVIDER` | `auto` | LLM 提供方模式：`auto`、`openai` 或 `local` |
| `DOC_TOR_LLM_PRESET` | （留空） | 可选预设名称（如 `gemini`、`openrouter`、`groq`、`cloudflare`、`siliconflow`、`ollama`、`lmstudio`） |
| `DOC_TOR_LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI 兼容接口地址，显式设置会覆盖预设默认值 |
| `DOC_TOR_LLM_API_KEY` | （留空，建议经 Secret Manager 注入） | 大语言模型接口密钥 |
| `DOC_TOR_LLM_MODEL` | `gpt-4o-mini` | 默认推理模型名称 |
| `DOC_TOR_LLM_TIMEOUT` | `120.0` | LLM 请求超时时间（秒） |
| `DOC_TOR_LLM_MAX_RETRIES` | `2` | LLM 请求最大重试次数 |
| `DOC_TOR_EMBEDDING_PROVIDER` | `auto` | 嵌入模型模式：`auto`、`openai` 或 `local` |
| `DOC_TOR_EMBEDDING_BASE_URL` | （留空） | OpenAI 兼容向量嵌入接口地址 |
| `DOC_TOR_EMBEDDING_API_KEY` | （留空，建议经 Secret Manager 注入） | 向量嵌入接口密钥 |
| `DOC_TOR_EMBEDDING_MODEL` | `text-embedding-3-small` | 默认向量嵌入模型名称 |
| `DOC_TOR_EMBEDDING_DIM` | `256` | 本地哈希回退或向量存储维度 |
| `DOC_TOR_EMBEDDING_TIMEOUT` | `60.0` | 向量嵌入请求超时时间（秒） |
| `DOC_TOR_RERANKER_PROVIDER` | `none` | 重排模式：`none`、`auto`、`http` 或 `lexical` |
| `DOC_TOR_RERANKER_BASE_URL` | （留空） | 重排接口地址 |
| `DOC_TOR_RERANKER_API_KEY` | （留空，建议经 Secret Manager 注入） | 重排接口密钥 |
| `DOC_TOR_RERANKER_MODEL` | `jina-reranker-v2-base-multilingual` | 默认重排模型名称 |
| `DOC_TOR_RERANKER_TIMEOUT` | `30.0` | 重排请求超时时间（秒） |

### 4. 文档转换与网页抓取配置

| 变量名 | 示例值 / 默认状态 | 用途说明 |
| --- | --- | --- |
| `DOC_TOR_PREFER_MARKITDOWN` | `false` | 已安装 `markitdown` 扩展时，是否优先用其转换 PDF/Office 文档 |
| `DOC_TOR_JINA_READER_BASE_URL` | `https://r.jina.ai` | Jina Reader 服务地址 |
| `DOC_TOR_JINA_API_KEY` | （留空，建议经 Secret Manager 注入） | Jina Reader 访问密钥 |
| `DOC_TOR_JINA_TIMEOUT` | `30.0` | 网页抓取超时时间（秒） |

### 5. 远程 MCP OAuth 2.1（PKCE S256）配置

| 变量名 | 示例值 / 默认状态 | 用途说明 |
| --- | --- | --- |
| `DOC_TOR_MCP_OAUTH_ENABLED` | `false` | 是否启用远程 `/mcp` OAuth 2.1 鉴权 |
| `DOC_TOR_MCP_OAUTH_PUBLIC_BASE_URL` | `https://YOUR_DOMAIN`（占位符） | 外部可访问的公开服务根地址，用于生成元数据与回调链接 |
| `DOC_TOR_MCP_OAUTH_CLIENT_ID` | （留空） | 预注册 OAuth 客户端标识 |
| `DOC_TOR_MCP_OAUTH_CLIENT_SECRET` | （留空，优先使用下方摘要变量） | 预注册客户端密钥（如需配置请经 Secret Manager 注入） |
| `DOC_TOR_MCP_OAUTH_CLIENT_SECRET_SHA256` | （留空，建议经 Secret Manager 注入） | 客户端密钥的 SHA-256 十六进制摘要 |
| `DOC_TOR_MCP_OAUTH_SIGNING_KEY` | （留空，建议经 Secret Manager 注入；云端开启时必须提供任意稳定密钥） | 访问令牌 HMAC 签名密钥；Cloud Run 开启 MCP OAuth 时若缺少任何稳定密钥来源将拒绝启动 |
| `DOC_TOR_MCP_OAUTH_ADMIN_TOKEN` | （留空，建议经 Secret Manager 注入；云端开启时必填 `<MCP_OAUTH_ADMIN_TOKEN>`） | 授权确认页管理员口令（本地未设置时回退使用 `DOC_TOR_API_TOKEN`；Cloud Run 启用 MCP OAuth 时必须显式独立配置） |
| `DOC_TOR_MCP_OAUTH_ALLOWED_REDIRECT_URIS` | （留空） | 逗号分隔的允许回调地址列表（支持精确匹配或末尾 `*` 前缀） |
| `DOC_TOR_MCP_OAUTH_ALLOW_DCR` | `true` | 旧版 DCR 兼容开关（未设置 `DOC_TOR_MCP_OAUTH_DCR_ENABLED` 且显式指定本项时生效） |
| `DOC_TOR_MCP_OAUTH_DCR_ENABLED` | （留空自动判定：本地 `true`，Cloud Run `false`） | 是否允许 RFC 7591 动态客户端注册；禁用时 `POST /oauth/register` 返回 `403` 且元数据省略 `registration_endpoint` |
| `DOC_TOR_MCP_OAUTH_TOKEN_TTL_SECONDS` | `3600` | 访问令牌有效期（秒） |
| `DOC_TOR_MCP_OAUTH_REFRESH_TTL_SECONDS` | `2592000` | 刷新令牌有效期（秒） |
| `DOC_TOR_MCP_SESSIONS_MAX_ENTRIES` | `10000` | MCP Streamable HTTP 会话注册表容量上限（超出后按最近最少使用/最早活跃时间淘汰） |
| `DOC_TOR_MCP_SESSIONS_TTL_SECONDS` | `3600` | MCP Streamable HTTP 会话存活过期时间（秒） |

### 6. Google Drive 同步配置（可选）

端侧直连架构下服务端不托管用户长期刷新令牌，默认**无需配置（不要设置）**以下环境变量，仅在企业自托管场景下按需添加；**切勿**将 `DOC_TOR_DRIVE_PROVIDER`、`DOC_TOR_DRIVE_AUTO_POLL_ENABLED`、`DOC_TOR_DRIVE_DEFAULT_POLL_SECONDS` 显式设为空字符串，否则会触发 `pydantic_core.ValidationError` 导致容器启动失败。

| 变量名 | 示例值 / 默认状态 | 用途说明 |
| --- | --- | --- |
| `DOC_TOR_DRIVE_PROVIDER` | `auto`（不设置时生效，切勿设为空字符串） | 数据源提供器：`auto`、`drive_api`、`gdrive_cli` 或 `local_mirror` |
| `DOC_TOR_DRIVE_FOLDER_REF` | （默认不设置） | 默认监控的 Google Drive 目录引用 |
| `DOC_TOR_DRIVE_ACCESS_TOKEN` | （默认不设置） | 临时访问令牌，严禁提交真实值 |
| `DOC_TOR_DRIVE_REFRESH_TOKEN` | （默认不设置） | 刷新令牌，端侧直连与 Cloud Run 模式无需配置（不要设置） |
| `DOC_TOR_DRIVE_CLIENT_ID` | （默认不设置） | Google OAuth 客户端标识 |
| `DOC_TOR_DRIVE_CLIENT_SECRET` | （默认不设置，建议经 Secret Manager 注入） | Google OAuth 客户端密钥 |
| `DOC_TOR_DRIVE_SERVICE_ACCOUNT_FILE` | （默认不设置） | 服务账号 JSON 文件路径（仅企业自托管按需挂载，切勿设为空字符串） |
| `DOC_TOR_DRIVE_API_KEY` | （默认不设置，建议经 Secret Manager 注入） | 公开只读目录访问密钥 |
| `DOC_TOR_DRIVE_AUTO_POLL_ENABLED` | （留空视同未设置：本地默认 `true`、Cloud Run 默认 `false`） | 是否启用进程内后台自动轮询守护线程 |
| `DOC_TOR_DRIVE_DEFAULT_POLL_SECONDS` | `300`（留空视同未设置，使用默认值） | 后台自动轮询间隔（秒） |
| `DOC_TOR_DRIVE_SERVER_OAUTH_ENABLED` | （留空自动判定：本地 `true`，Cloud Run `false`） | 是否允许服务端明文落盘 Drive OAuth 刷新令牌；禁用时相关路由返回 `403` |
| `DOC_TOR_DRIVE_SNAPSHOT_ENABLED` | （留空自动判定：本地 `false`，Cloud Run `true`） | 是否启用 Google Drive 隐藏目录 `.doc-tor-system/` 压缩快照备份与恢复 |
| `DOC_TOR_DRIVE_SNAPSHOT_FILENAME` | `.doc-tor-snapshot.db.gz` | 隐藏目录中的 SQLite gzip 快照文件名（禁止路径分隔符、`.`、`..`、冒号与控制字符） |
| `DOC_TOR_DRIVE_SNAPSHOT_MAX_COMPRESSED_BYTES` | `134217728`（128 MiB，留空使用默认） | 远端快照压缩包有界流式下载字节上限 |
| `DOC_TOR_DRIVE_SNAPSHOT_MAX_DECOMPRESSED_BYTES` | `536870912`（512 MiB，留空使用默认） | 快照解压后最大字节上限（防 Gzip 炸弹） |
| `GOOGLE_APPLICATION_CREDENTIALS` | （默认不设置） | 标准 GCP 凭据文件路径；未设置 `DOC_TOR_DRIVE_SERVICE_ACCOUNT_FILE` 时用作兜底引用 |

## 六、本地构建与双端口自检命令

```bash
# 1. 构建镜像
docker build -t doc-tor-local:test .

# 2. 默认端口（8000）启动与探活
docker run -d --name doc-tor-check-8000 -p 18080:8000 doc-tor-local:test
curl -fsS http://127.0.0.1:18080/health
curl -fsS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18080/
docker rm -f doc-tor-check-8000

# 3. 自定义端口（模拟 Cloud Run 注入 PORT=9090）启动与探活
docker run -d --name doc-tor-check-9090 -e PORT=9090 -p 19090:9090 doc-tor-local:test
curl -fsS http://127.0.0.1:19090/health
curl -fsS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:19090/
docker rm -f doc-tor-check-9090
```

## 七、零新增云存储可靠性加固与快照接口

在保持零新增付费云存储、不引入额外托管数据库或任务队列的前提下，Cloud Run 运行模式默认启用以下加固策略：

- **SQLite 权威持久化（Schema v14）**：MCP OAuth 吊销/轮换黑名单（`mcp_oauth_revoked_tokens`）与 Wiki 手工/RAG 页面及 `log.md`（`wiki_pages`）均统一存入 SQLite，可随 `.doc-tor-snapshot.db.gz` 完整恢复；
- **安全默认收敛**：云端默认关闭 RFC 7591 动态客户端注册（`DOC_TOR_MCP_OAUTH_DCR_ENABLED=false`）、关闭服务端明文 Drive OAuth 写盘路由（`DOC_TOR_DRIVE_SERVER_OAUTH_ENABLED=false`）、关闭进程内轮询守护线程（`DOC_TOR_DRIVE_AUTO_POLL_ENABLED=false`），并强制校验稳定 MCP 签名密钥；
- **有界会话与僵尸作业自愈**：`/mcp` 会话集合采用带容量上限与 TTL 的 `BoundedSessionRegistry`；启动时自动扫描并收敛遗留 `running` 作业与 `queued`/`processing` 条目；
- **Google Drive 隐藏目录快照**：依托用户自有目录 `.doc-tor-system/` 读写 `.doc-tor-snapshot.db.gz`（带 SHA-256 校验与元数据）。受网关鉴权保护的管理路由如下：
  - `GET /api/v1/system/snapshot/status`：查询快照开关、目标配置与远端快照状态；
  - `POST /api/v1/system/snapshot/backup`：触发 SQLite 在线备份、gzip 压缩并上传至隐藏目录（支持透传 `X-DocTor-Drive-Token` 与 `X-DocTor-Drive-Folder-Id`，严禁落盘短期令牌）；
  - `POST /api/v1/system/snapshot/restore`：下载并校验 SHA-256、SQLite 文件魔数与 `PRAGMA quick_check` 后原子替换恢复当前库；
  - 当同时配置服务端 Drive 凭据、目标目录且 `DOC_TOR_DRIVE_SNAPSHOT_ENABLED` 生效时，空库启动会自动尝试拉取恢复，停机前会限时执行一次优雅备份（失败仅记告警日志，不阻断启动或退出）；
- **运维诊断**：`GET /api/v1/doctor` 返回 `cloud_reliability` 诊断块，集中呈现部署模式、各开关有效值、稳定签名密钥状态、启动修复僵尸作业计数及快照状态。
