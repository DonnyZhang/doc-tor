# doc-tor

当前版本：`0.5.2`（与 `pyproject.toml`、`frontend/package.json` 保持一致）。

`doc-tor` 是一个文档驱动的动态本体引擎（受 Palantir OSDK v2 启发），集多格式文档转换与规范化、混合检索与溯源 RAG、动态本体与 LinkML 模型同步、受治理的 LLM Wiki（`docs/`）、Google Drive 持久化存储、双源内容采集（微信公众号与 X / Twitter），以及统一 REST API / CLI / MCP 服务于一体。

## 核心架构与能力

### 1. 本地优先存储与混合检索

- **统一 SQLite 持久化（Schema `v13`）**：启用 WAL 模式与外键约束，集中存储文档、切片、多周期属性事实台账、关系型实体/关联物化表、本体演化事件及 Google Drive 同步收件箱。
- **多通道混合检索**：
  - **SQLite FTS5 BM25** 全文检索（支持安全查询转义、中文分词及参数化 `LIKE` 回退）。
  - **嵌入式 SQLite + NumPy** 余弦向量存储（另支持可选 `lancedb` 后端）。
  - **NetworkX 本体图谱** 多跳遍历与关联召回。
  - 通过 **Reciprocal Rank Fusion（RRF）** 融合多通道结果，并支持可选重排阶段（`DOC_TOR_RERANKER_PROVIDER`：`none | auto | http | lexical`）。
- **溯源 RAG**：生成附带 `[1]`、`[2]` 等引用编号及本体实体上下文的回答；在未配置外部 API 密钥时，默认 `auto` 模式自动回退至本地确定性哈希向量与启发式合成，可零密钥离线运行。

### 2. 多格式转换与结构感知切分

- 内置 **Markdown（含 YAML frontmatter）、TXT、HTML、JSON、CSV** 格式转换器。
- 可选扩展支持 **PDF（`pypdf`）**、**Office 文档（`python-docx`、`python-pptx`、`openpyxl`）** 以及 **Microsoft MarkItDown** 统一转换（设置 `DOC_TOR_PREFER_MARKITDOWN=true` 启用）。
- 基于标题层级提取章节结构，计算 SHA-256 正文哈希用于去重，并按段落与句子边界带重叠切分。

### 3. 动态本体与外部 LinkML 模型同步

- 内置 12 个基础本体类型：`Concept`、`Person`、`Organization`、`Technology`、`Document`、`Event`、`Claim`、`Regulation`、`Service`、`DataStore`、`FinancialReport`、`Product`。
- 支持业务域演化与合并、跨文档实体消歧、多周期属性事实台账、业务规则与约束合规评分（`doc-tor evaluate`）、本体差异比对（`doc-tor diff`）以及内存态 What-If 推演（`doc-tor simulate`）。
- **纯外部 LinkML 同步导入策略**：通过 Google Drive 校验并同步导入合法的 LinkML 模型与数据包（`GET /api/v1/drive/linkml/files`、`POST /api/v1/drive/linkml/sync`），不在本地自动生成 LinkML YAML 文件。

### 4. 统一接口与远程 MCP 服务

- **REST API v1（`/api/v1/*`）**：涵盖文档入库与管理、混合检索与 RAG 对话、Google Drive 授权/存储/同步、本体治理及 LLM Wiki 接口。
- **动态本体查询 DSL v2（`/api/v2/ontologies/*`）**：提供受 Palantir OSDK v2 启发的业务域、对象、关联、路径、规则、约束、时间线与 `ObjectSet` 流水线查询接口。
- **MCP 服务（`/mcp` 与 `doc-tor mcp`）**：支持 Streamable HTTP 与本地 stdio 模式，兼容 `2025-11-25`、`2025-06-18`、`2025-03-26`、`2024-11-05` 协议版本（默认 `2025-03-26`），暴露 20 个标准工具（16 个本体工具与 4 个 Google Drive 工具）与 5 类资源（含 `drive://inbox`）。
- **远程 MCP OAuth 2.1 鉴权**：支持 PKCE S256 授权流程、发现元数据端点（`/.well-known/oauth-*`）、无状态签名令牌与 CORS 预检（通过 `DOC_TOR_MCP_OAUTH_*` 环境变量按需启用）。

### 5. 现代 Web 工作台与跨端前端地基

- `frontend/` 基于 Vue 3、TypeScript、Pinia、Vue Router 与 Vite 构建，默认生产构建输出至 `src/doc_tor/web/`，由 FastAPI 后端统一托管。
- 已预留阶段 1 跨端前端地基：支持可配置云端服务地址、异步鉴权请求头与 401 单飞刷新重试、端侧采集适配器注册钩子、`vite build --mode tauri` 隔离输出至 `frontend/dist-tauri/` 及 Service Worker 运行环境守卫（原生移动端容器封装仍在后续阶段推进，尚未合入当前 `main` 分支）。

### 6. Google Sign-In 与 Google Drive 持久化存储（`v0.5.0`–`v0.5.2`）

- 前端通过 Firebase Auth（`signInWithPopup`）提供 Google Sign-In 与 Google Drive OAuth 授权作用域（`drive.file` / `drive`）。
- 首次登录后引导新建或绑定云端存储目录，对接 `/api/v1/drive/storage/about`、`/api/v1/drive/storage/setup`、`/api/v1/drive/storage/files` 与 `/api/v1/drive/storage/sync`。
- **端侧直连透传**：前端通过请求头 `X-Doctor-Drive-Token`、`X-Doctor-Drive-Folder-Id`、`X-Doctor-Drive-Folder-Name` 透传临时授权上下文（服务端不托管用户长期刷新令牌）；文本入库、网页抓取、文件上传及端侧打包入库均可导出规范化 Markdown 并持久化上传至 Google Drive。
- **自托管与目录监控模式**：支持服务端 OAuth 配置端点（`/api/v1/drive/oauth/*`）与 `DOC_TOR_DRIVE_*` 环境变量，支持 `drive_api`、`gdrive_cli`、`local_mirror` 等数据源提供器及后台轮询；扫描目录时自动忽略图片资源子目录 `assets`。

### 7. Android PWA Share Target 分享入口（`GET /share`）

- 通过 `/manifest.webmanifest`（声明 `share_target.action = "/share"`，`GET` 方法接收 `title`、`text`、`url` 参数）与 `/sw.js` 支持将 Web 工作台安装为 Android PWA，直接接收微信、X 或系统浏览器发起的分享内容。
- `GET /share` 入口自动清理零宽字符与冗余首尾标点；当分享文本包含多条链接时，优先提取微信公众号（`mp.weixin.qq.com`）与 X / Twitter（含 `x.com`、`twitter.com`、`fxtwitter.com`、`fixupx.com`、`vxtwitter.com`、`twittpr.com`、`t.co`）链接，并重定向至 `/#/documents` 触发收录流程。

### 8. 双源内容采集与解析（微信公众号与 X / Twitter）

- **微信公众号专项抓取、规范化与验证码诊断**：
  - 针对 `mp.weixin.qq.com` 链接剥离追踪参数并归一化 `source_url`，直连解析 `#js_content` / `#js_image_desc`、文章标题、公众号名称、作者、发布时间、代码块、表格及懒加载图片，并自动标记 `wechat-article` 标签。
  - 内置 `wappoc_appmsgcaptcha` / `secitptpage` / `appmsgcaptcha` 与「环境异常」等验证码检测及诊断日志；一旦命中验证码立即中止向 Jina Reader 的回退抓取，并引导用户通过手动粘贴全文方式完成收录与 Google Drive 同步；同时识别已删除或违规无法查看的文章。
- **X / Twitter（含 X Articles）免登录抓取与富媒体解析**：
  - 服务端优先通过 FxTwitter（`/2/thread/{id}` 与状态接口）、vxTwitter 及官方 Twitter oEmbed 链路免登录抓取单推（`x_post`）、串推（`x_thread`）与 X Articles 长文（`x_article`）。
  - 纯解析内核完整支持 Draft.js 富文本格式与链接、`cover_media`、`media_entities`、`content_state`、`atomic` 富媒体块（图片、嵌入 Markdown 代码块、分割线、嵌入推文）、各级标题、嵌套无序/有序列表、引用及引用配图，并严格保持 `x-article` / `x-post` 标签一致。
  - 支持 X 页面 HTML DOM 解析与登录墙拦截，并设置 600 字符实质正文阈值以避免提及登录字样的正常长文被误判。
- **统一端侧打包入库接口 `POST /api/v1/documents/ingest-captured`**：
  - 接收端侧采集打包的四类互斥载荷：`wechat_html`、`x_fxtwitter_json`、`x_html`、`markdown`，统一强制 16 MiB UTF-8 字节上限校验。
  - **零外网二次抓取**：仅使用纯解析内核完成清洗与规范化，并在上传 Google Drive 前先按正文哈希查重，命中且已同步云端时直接幂等短路跳过重复上传。
  - 遇到不可自动解析或受限场景时返回结构化 HTTP `422` 错误码（例如 `wechat_captcha_required`、`wechat_article_deleted`、`wechat_content_unparsed`、`x_login_wall_required`、`x_payload_unparsed`、`x_content_unparsed`）。

### 9. 私有 Google Drive 图片引用与安全鉴权代理

- 端侧将正文图片转存至 Google Drive 后，可通过 `image_assets` 字段提交原始链接与 `drive_file_id`（仅允许 `image/png`、`image/jpeg`、`image/webp`、`image/gif`、`image/avif` 五种图片类型）。
- 后端校验 Google Drive 文件标识格式后，将正文内对应的图片链接统一改写为私有引用 `gdrive://file/<file_id>`。
- 前端渲染层经由 `GET /api/v1/drive/storage/files/{file_id}/download?inline=true` 鉴权代理拉取二进制 Blob 并生成受管 ObjectURL，在重渲染或组件卸载时统一释放内存，加载失败时提供重试按钮。
- 下载代理强制附带 `X-Content-Type-Options: nosniff` 与 `Cache-Control: private, max-age=3600` 响应头；若上游或文件名命中高危 MIME（`image/svg+xml`、`text/html`、`application/xhtml+xml`、`application/javascript`、`text/javascript`、`application/xml`、`text/xml`）或高危扩展名（`.svg`、`.svgz`、`.html`、`.htm`、`.xhtml`、`.js`、`.mjs`、`.xml`），则强制降级为 `Content-Disposition: attachment` 附件下载，杜绝脚本内联执行风险。

## 受治理的 LLM Wiki（`docs/`）

仓库的 `docs/` 目录作为默认 LLM Wiki（`DOC_TOR_WIKI_DIR=docs`）：

- [docs/index.md](docs/index.md) — 自动编译的来源、实体、概念与操作索引
- [docs/schema.md](docs/schema.md) — 治理契约、frontmatter 规范与全部 21 条 Lint 规则
- [docs/log.md](docs/log.md) — 只追加活动日志
- [docs/concepts/architecture.md](docs/concepts/architecture.md) — 绑定源文件 SHA-256 哈希的架构概念页
- [docs/concepts/agent-engineering-linkml-models.md](docs/concepts/agent-engineering-linkml-models.md) — 通过 Google Drive 同步导入的 LinkML 本体模型源页汇总

21 条治理 Lint 规则覆盖 `structure`（`STRUCT001`–`STRUCT003`）、`provenance`（`PROV001`–`PROV006`）、`freshness`（`SYNC001`–`SYNC007`）与 `change_tracking`（`CHG001`–`CHG005`）：

```bash
# 严格检查结构、出处、时效性与变更跟踪
uv run doc-tor wiki lint --strict

# 按类别过滤检查：structure | provenance | freshness | change_tracking
uv run doc-tor wiki lint --category provenance

# 编译 Wiki 索引与页面
uv run doc-tor wiki build

# 手工修改页面后盖章更新版本、body_hash、changelog 与 log.md
uv run doc-tor wiki stamp concepts/architecture --note "更新架构说明" --actor "your-name"
```

## 快速开始

```bash
# 安装依赖（含开发工具）
uv sync --dev

# 初始化本地数据库（.doc-tor/）与 LLM Wiki（docs/）
uv run doc-tor init

# 导入本地文件或目录（自动跳过 docs/ 与 .doc-tor/）
uv run doc-tor ingest README.md

# 抓取网页链接并入库（同步对应 POST /api/v1/documents/ingest-url）
uv run doc-tor ingest-url https://example.com

# 多通道混合检索
uv run doc-tor search "ontology" --mode hybrid

# 溯源 RAG 问答（可选保存至 docs/concepts/）
uv run doc-tor ask "What is doc-tor?" --save-to-wiki

# 动态本体、查询与合规检查
uv run doc-tor ontology types
uv run doc-tor ontology entities
uv run doc-tor query domains
uv run doc-tor drive status

# Wiki 构建与严格检查
uv run doc-tor wiki build
uv run doc-tor wiki lint --strict

# 查看内置模型预设与系统健康诊断
uv run doc-tor presets
uv run doc-tor doctor

# 启动本地 stdio MCP 服务
uv run doc-tor mcp

# 启动 FastAPI 后端与托管 Web 工作台
uv run doc-tor serve --host 127.0.0.1 --port 8000
```

## 可选依赖扩展

```bash
uv sync --extra pdf         # PDF 支持（pypdf）
uv sync --extra office      # DOCX、PPTX、XLSX 支持
uv sync --extra markitdown  # Microsoft MarkItDown 通用格式转换
uv sync --extra lancedb     # 可选 LanceDB 向量存储后端
uv sync --extra all         # 安装全部可选扩展
```

## 配置说明

将 `.env.example` 复制为 `.env` 后按需调整；所有配置项均使用 `DOC_TOR_` 前缀，请勿提交任何真实密钥或令牌。

- **存储与 Wiki**：
  - `DOC_TOR_DATA_DIR=.doc-tor`：本地 SQLite 数据库与原始数据目录。
  - `DOC_TOR_WIKI_DIR=docs`：版本化 LLM Wiki 目录；若仅指定自定义 `--data-dir <dir>` 而未指定 `--wiki-dir`，将自动隔离至 `<dir>/docs`。
  - `DOC_TOR_WIKI_STALE_DAYS=30`：`SYNC006` 过期复核阈值（天）。
  - `DOC_TOR_VECTOR_BACKEND=sqlite`：向量后端（`sqlite | lancedb`）。
- **模型、向量与重排器**：
  - `DOC_TOR_LLM_PROVIDER`（`auto | openai | local`）、`DOC_TOR_LLM_PRESET`（`gemini | openrouter | groq | cloudflare | siliconflow | ollama | lmstudio`）、`DOC_TOR_LLM_BASE_URL`、`DOC_TOR_LLM_API_KEY`、`DOC_TOR_LLM_MODEL`；显式配置的 `base_url` 与 `model` 优先于预设值。
  - `DOC_TOR_EMBEDDING_PROVIDER`（`auto | openai | local`）、`DOC_TOR_EMBEDDING_BASE_URL`、`DOC_TOR_EMBEDDING_API_KEY`、`DOC_TOR_EMBEDDING_MODEL`、`DOC_TOR_EMBEDDING_DIM`。
  - `DOC_TOR_RERANKER_PROVIDER`（`none | auto | http | lexical`）、`DOC_TOR_RERANKER_BASE_URL`、`DOC_TOR_RERANKER_API_KEY`、`DOC_TOR_RERANKER_MODEL`、`DOC_TOR_RERANKER_TIMEOUT`。
- **格式转换与网页抓取**：
  - `DOC_TOR_PREFER_MARKITDOWN=false`：安装 `markitdown` 扩展并设为 `true` 时，优先通过 MarkItDown 转换二进制文档。
  - `DOC_TOR_JINA_READER_BASE_URL=https://r.jina.ai`、`DOC_TOR_JINA_API_KEY`、`DOC_TOR_JINA_TIMEOUT=30.0`：配置 Jina Reader 网页抓取参数。
- **接口鉴权与远程 MCP OAuth 2.1**：
  - `DOC_TOR_API_TOKEN`：可选通用访问令牌；配置后 `/api/v1`、`/api/v2` 与 `/mcp` 需携带 Bearer 令牌（启用 MCP OAuth 时 `/mcp` 使用 OAuth 令牌校验）。
  - `DOC_TOR_MCP_OAUTH_ENABLED`、`DOC_TOR_MCP_OAUTH_PUBLIC_BASE_URL`、`DOC_TOR_MCP_OAUTH_CLIENT_ID`、`DOC_TOR_MCP_OAUTH_CLIENT_SECRET` / `DOC_TOR_MCP_OAUTH_CLIENT_SECRET_SHA256`、`DOC_TOR_MCP_OAUTH_ADMIN_TOKEN`、`DOC_TOR_MCP_OAUTH_ALLOWED_REDIRECT_URIS`、`DOC_TOR_MCP_OAUTH_ALLOW_DCR`、`DOC_TOR_MCP_OAUTH_TOKEN_TTL_SECONDS`、`DOC_TOR_MCP_OAUTH_REFRESH_TTL_SECONDS`。
- **Google Drive 同步（可选）**：
  - 在端侧直连架构下，服务端不托管用户长期刷新令牌，以下变量默认留空。自托管长期运行模式可按需配置 `DOC_TOR_DRIVE_PROVIDER`（`auto | drive_api | gdrive_cli | local_mirror`）、`DOC_TOR_DRIVE_FOLDER_REF`、`DOC_TOR_DRIVE_ACCESS_TOKEN`、`DOC_TOR_DRIVE_REFRESH_TOKEN`、`DOC_TOR_DRIVE_CLIENT_ID`、`DOC_TOR_DRIVE_CLIENT_SECRET`、`DOC_TOR_DRIVE_SERVICE_ACCOUNT_FILE`、`DOC_TOR_DRIVE_API_KEY`、`DOC_TOR_DRIVE_AUTO_POLL_ENABLED`、`DOC_TOR_DRIVE_DEFAULT_POLL_SECONDS`。

## 本地开发、测试与本地 CI

本项目已停用 GitHub Actions 的 `push` / `pull_request` 自动触发（[`.github/workflows/ci.yml`](.github/workflows/ci.yml) 仅保留 `workflow_dispatch` 手动触发），默认使用本地资源完成持续集成校验。

### 后端检查与测试

```powershell
uv run ruff check src tests
uv run pytest -q
uv run doc-tor wiki lint --strict
```

### 前端开发与构建（`frontend/`）

```powershell
cd frontend
npm ci --ignore-scripts
npm run dev        # 默认端口 5173，代理 /api、/health、/mcp 至 http://127.0.0.1:8000
npm run typecheck
npm run build      # 默认输出至 src/doc_tor/web/
```

### 本地 CI 脚本与推送前钩子

```powershell
# 启用仓库内 Git pre-push 钩子（执行 git push 前自动运行本地 CI）
git config core.hooksPath .githooks

# 运行完整本地 CI（后端依赖同步、Ruff、pytest、Wiki 严格检查、前端类型检查与构建）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/ci.ps1

# 跳过依赖安装步骤快速运行（frontend/node_modules 不存在时仍会自动安装前端依赖）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/ci.ps1 -SkipInstall

# 仅执行后端校验或跳过前端生产构建
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/ci.ps1 -SkipFrontend
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/ci.ps1 -SkipBuild
```

如遇紧急情况需跳过推送前校验，可在单次推送时设置环境变量 `SKIP_LOCAL_CI=1`。

## 开源协议

MIT — 参见 [LICENSE](LICENSE)。
