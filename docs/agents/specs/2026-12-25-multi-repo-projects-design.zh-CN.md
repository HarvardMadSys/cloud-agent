# Multi-Repo Named Projects（多仓库命名项目）架构与交互设计

- **日期**：2026-12-25
- **状态**：已对齐设计共识，按 5 阶段分层实现
- **行业参考**：Google Antigravity Remote Agents（Projects & Resources / Built-in Environment）、Warp Oz Environments、Cursor Cloud Agents、Devin Multi-PR Workspace

---

## 1. 背景与目标

在此之前，Cloud Agent 中的“项目（Project）”并不是一个持久化实体：后端 `GET /v1/agent/projects` 与前端 `sidebarFolders.ts` 只是按 `agent_threads.repo` 单列对会话做分组聚合（`NULL` 归入临时空工作区 `Start from scratch`）。从任务创建（`AgentJobCreate`）、宿主源码检出（`source_preparation.py`）、GitHub Relay 凭据交换（`github_relay_policy.py`）、可复用环境（`agent_environments`）、持久记忆（`agent_memories`）到工作区 Git Diff 视图（`workspace_git.py`），整条链路都建立在“一个会话最多对应一个平铺在 `/workspace` 下的仓库”这一假设之上。

在微服务、前后端分离以及 `Proto/SDK + 业务服务` 的真实研发场景中，一次需求往往需要跨多个仓库阅读契约、联调编译并分别提交对应的 Pull Request。本设计引入**一等公民、按用户隔离的命名项目（Named Project）**，允许绑定 `1..10` 个 GitHub 仓库进入同一保留沙箱，同时完整保留单仓库即选即跑的快捷路径与无仓库临时工作区。

---

## 2. 核心设计决策

### 2.1 三选一互斥会话目标（Exclusive Conversation Target）
每个会话（`agent_threads`）在创建时严格归属以下三种目标之一，由数据库 `CHECK` 约束保证互斥：
1. **命名项目（Named Project）**：`project_id IS NOT NULL AND repo IS NULL`，一期按 `user_id` 个人私有隔离，支持绑定 `1..10` 个可写 GitHub 仓库；
2. **单仓库快捷模式（Single Repository）**：`repo IS NOT NULL AND project_id IS NULL`，100% 保持现有单仓平铺 `/workspace` 行为与所有现有体验；
3. **临时工作区（Temporary Workspace）**：`repo IS NULL AND project_id IS NULL`，无远端仓库的空白 Git 沙箱。

### 2.2 统一共享沙箱与 `/workspace/<mount_path>` 目录布局（8 种 Harness 零分叉兼容）
Cloud Agent 同时托管 8 种底层运行时（Claude Code、Codex、OpenCode、Kilo、pi、Grok Build、Muse Code、Antigravity）。不同运行时对跨出 `cwd` 访问兄弟目录的限制差异极大（如 Codex `workspace-write` 边界、OpenCode `external_directory` 拦截、ACP `session/new` 单 `cwd` 参数、Claude Code `--add-dir` 默认不自动加载附加仓 `CLAUDE.md`）。

因此：
- **命名 Project 统一采用子目录挂载**：无论该 Project 当前绑定了 1 个还是多个仓库，统一检出到 `/workspace/<mount_path>/`（默认取仓库短名，同名仓库自动消歧为 `owner__repo`，支持用户在创建/编辑 Project 时自定义目录别名）。即使后续向一个最初只有 1 个仓的 Project 增删仓库，脚本和记忆中的相对路径也不会失效。
- **所有 Harness 统一以 `CHAT_WORKDIR = "/workspace"` 作为 `cwd`**：所有子仓库自然落在同一工作区根目录之下，8 种运行时无需任何跨目录权限补丁即可自由读写全部绑定仓库。
- **自动注入 Workspace Manifest**：控制平面在 `prompt_injections.py` 中为命名 Project 会话自动注入轻量的工作区清单说明，列出 `/workspace/<mount_path>/` 对应的 `owner/repo` 与分支，引导 Agent 查阅各子目录内的 `AGENTS.md` / `CLAUDE.md` 并按子仓库独立提交与创建 PR（同时为 Claude Code 开启 `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`）。
- **总检出容量护栏**：单沙箱内所有绑定仓库的总检出大小共享宿主机 `max_source_archive_bytes`（默认 `1 GiB`）与条目数上限，逐仓递减剩余配额，防止多仓撑爆沙箱磁盘限额。

### 2.3 免分支选择器与多仓 GitHub Relay 零信任边界
- **默认拉取 `HEAD` + 按需自助切分支**：命名 Project 界面不设繁琐的多仓分支选择器；首轮检出自动浅拉取各仓 GitHub 默认分支 `HEAD`、检出 `agent/<thread_id>` 工作分支并记录各仓起始 `base_sha`。用户若需切换特定分支，直接在对话中告知 Agent，由 Agent 通过沙箱内的 GitHub Relay 执行 `git fetch / checkout`。
- **按仓库签发最小权限安装 Clone Token**：由于一个 Project 绑定的私有仓库可能横跨不同的个人账号与 GitHub Organization（对应不同 GitHub App Installation），控制平面在 `WorkerClaimResponse.repositories` 中按仓库分别签发 `contents: read` 的只读安装 Clone Token（仅宿主机可信 Runner 检出使用，绝不进入沙箱）。
- **GitHub Relay 冻结仓库集授权**：`github_relay_policy.decide()` 从校验单个 `session_repo` 扩展为校验会话冻结的 `session_repos: frozenset[str]`。集合内的所有仓库统一享有现有的可写权限（允许带用户 Token `git fetch/push` 分支与创建/更新/评审/合并 PR，继续物理拦截删除分支、打 Tag、修改 `.github/workflows/`、读取仓库 Secrets/管理接口以及 GraphQL）；集合外仓库一律降级为 `ANONYMOUS`。

### 2.4 内聚环境配置（1 Project = 1 Built-in Environment）
参考 Google Antigravity Remote Agents 的内聚模型，避免“先选 Project、再在输入框挑哪套 Environment”的双重概念负担：
- 在 **Project 设置弹窗** 内直接提供 **「环境（Environment）」Tab**（包含跨仓 `setup_script` / `start_script`、Project 环境变量与加密 Secrets、Saved Actions，并自动继承用户的 Global Variables）。
- 底层直接在 `agent_environments` 表扩展可选 `project_id`（`1:1` 唯一活跃环境），完整复用现有的 Fernet 凭据加密、`SecretRedactor` 输出脱敏和 `agent_environment_bindings` 版本冻结执行管线，脚本在所有仓库解包进 `/workspace/<mount_path>` 后于 `/workspace` 执行。
- **一期安全与复杂度边界**：一期不做多仓预构建容器快照（Snapshots），也不自动执行代码仓内提交的 `.agents/environment.json`（恪守 `AGENTS.md §7`：仅所有者显式配置的脚本可在携带 setup Secrets 阶段运行）。

### 2.5 独立自动记忆池（Independent Project Memory Pool）
单仓库历史记忆常隐含“代码位于工作区根目录”的路径假设，混入多仓会话容易误导 Agent。因此：
- 每个命名 Project 拥有**完全独立的 30 条记忆池**（`agent_memories`、`agent_memory_settings`、`agent_native_memory_imports` 新增 `project_id` 作用域）。
- 运行时仅注入 `该 Project 的活跃记忆 + 用户全局个人记忆`，不合并底层单仓库积累的记忆。
- `memory_save` 工具与 Claude Code 沙箱笔记导入（路径仍为 `/agent-state/claude/projects/-workspace/memory`）在命名 Project 会话下自动归入该 `project_id` 作用域（导入笔记遵循 `0161` 的 `pending` 待审批机制）。

### 2.6 实时多仓 Git Diff 与多 PR 协同合并
- **无需等待 Push 的实时多仓 Diff**：宿主机 `workspace_git.py` 遍历会话冻结的各个 `/workspace/<mount_path>`，对照各自记录的 `base_sha` 实时采集未提交与已提交改动（规避部分云端 Agent 副仓未 Push 前看不到本地改动的盲区）。右侧 Git 变更面板顶部提供 **Repo 胶囊筛选条**（如 `全部 (5) | web (3) | api (2)`）。
- **多 PR 胶囊列表与协同合并**：复用主键已为 `(thread_id, repo, number)` 的 `agent_thread_pull_requests` 表，在会话结果栏完整展示该会话在各仓库打开的所有 PR 外链胶囊（如 `web #12`、`api #45`）；点击 **「关注 PR 并合并（Watch PR and merge）」** 时，将所有关联 PR 一并写入跟进指令交由 Agent 统一盯紧 CI 与评审并协调合并。

### 2.7 会话冻结快照与软删除生命周期
- **创建时冻结仓库快照（`agent_thread_repositories`）**：会话在首轮创建时将当时的仓库列表、`mount_path` 与随后解析的 `base_sha` 冻结写入 `agent_thread_repositories`（Fork 会话完整复制该快照）。后续编辑 Project 的仓库列表或目录别名仅对**新建会话**生效，绝不破坏已有运行中或历史沙箱。
- **软删除与会话处置选择**：删除 Project 时设置 `agent_projects.deleted_at = now()`（同时归档其内置 Environment，禁止继续在该 Project 下新建任务），前端弹窗支持用户选择“仅移除 Project（保留历史对话）”或“一并归档 / 删除其下所有对话”。所有新增表均包含 `user_id` 列并为外键建立索引，确保账号擦除（`local_erasure.py`）高效无残留。

---

## 3. 数据库 Schema 变更（基于 `0181_sign_in_wait` 头节点）

- **`0182_multi_repo_projects`**：
  - `agent_projects`：`(id, user_id, name, normalized_name, revision, created_at, updated_at, deleted_at)`，含 `(id, user_id)` 唯一键与 `(user_id, normalized_name) WHERE deleted_at IS NULL` 唯一索引。
  - `agent_project_repositories`：`(project_id, user_id, repo, mount_path, ordinal, created_at)`，复合外键引用 `agent_projects (id, user_id) ON DELETE CASCADE`；`mount_path` 强制匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,139}$`（杜绝前导 `-` 参数注入、隐藏点目录 `.git` 与 `..` 路径穿越）。
  - `agent_threads`：新增 `project_id TEXT`，复合外键 `(project_id, user_id) -> agent_projects (id, user_id)`，约束 `NOT (repo IS NOT NULL AND project_id IS NOT NULL)`，并建立外键索引 `idx_agent_threads_project`。
  - `agent_thread_repositories`：`(thread_id, user_id, repo, mount_path, base_sha, ordinal)`，复合外键 `(thread_id, user_id) -> agent_threads (id, user_id) ON DELETE CASCADE`。
- **`0183_project_env_and_memory`**：
  - `agent_environments`：新增 `project_id TEXT` 及复合外键、互斥 `CHECK` 与外键索引；将 `agent_environment_globals` 局部唯一索引修正为 `WHERE repo IS NULL AND project_id IS NULL`，并新增 `uq_agent_environment_project ON agent_environments (project_id) WHERE project_id IS NOT NULL AND archived_at IS NULL`。
  - `agent_memories` / `agent_memory_settings` / `agent_native_memory_imports`：新增 `project_id` 作用域列、互斥 `CHECK` 与外键索引；确保用户全局记忆查询严格限定 `repo IS NULL AND project_id IS NULL`。

---

## 4. 分阶段实施路线

1. **阶段 1（Schema + Project CRUD + 会话快照与 Fork）**：`0182` 迁移、Project 领域规则与目录消歧、`/v1/agent/named-projects` CRUD、`AgentJobCreate.project_id` 准入与 `agent_thread_repositories` 快照、侧边栏 `/v1/agent/projects` 聚合及会话列表 `project_id` 过滤、Fork 复制快照。
2. **阶段 2（多仓检出 + Workspace Manifest + GitHub Relay 多仓策略）**：按仓签发 `contents: read` 安装 Clone Token、`GitSourcePrefetch` 多子目录检出与总容量控制、`/workspace/*/.git` 共享组权限脚本、Workspace Manifest 提示词注入、`github_relay_policy` 多仓授权与 `workspace_pull_requests` 多 PR 响应字段。
3. **阶段 3（实时多仓 Git 状态与 Diff 引擎）**：`workspace_git.py` 与 `/v1/agent/jobs/{job_id}/git` 支持多 `mount_path` 状态、汇总摘要与分仓 Patch 输出，工作区文件/终端访问全仓授权复核。
4. **阶段 4（内置 1:1 Project Environment 与独立 Project Memory）**：`0183` 迁移、`/v1/agent/named-projects/{project_id}/environment` 读写与任务创建自动冻结绑定、Project 独立记忆池读写、工具路由与 Claude 笔记导入。
5. **阶段 5（前端全链路交互与双语字典）**：侧边栏命名 Project 文件夹与新建/编辑/删除弹窗（含仓库多选别名配置与内置环境 Tab）、`RepositoryPicker` 与 `TaskComposer` 适配、右侧 Diff 面板 Repo 胶囊筛选条、多 PR 外链胶囊与一键多 PR `Watch PR and merge`、设置页 Project 记忆管理及完整中英文字典测试。
