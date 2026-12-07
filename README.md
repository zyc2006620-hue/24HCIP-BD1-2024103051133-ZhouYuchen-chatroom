# 用 Redis 开发一个聊天室网站

> 《酒店卡口基于 NoSQL 数据库检索技术项目实践》· 项目一
> 24 级 HCIP 卓越大数据工程师本科 1 班 · 2024103051133 · 周昱晨

一个 50 人以内的内部聊天室：输入昵称即可进入，页面显示最近消息与在线人数，
同一昵称 120 秒内不能重复发送相同内容，内存中的消息量恒定可控，更早的消息仍可翻查，
**服务或缓存重启后历史消息不会丢**。

---

## 一、项目简介

实时与持久两种需求压在同一条功能路径上，这是引入双库的原因：

- **要快**：发送要毫秒级返回，限流、在线状态、最近消息都要即时判定 → 交给 Redis；
- **要准**：昵称不能重、历史不能丢、消息不能重 → 交给 MySQL。

于是架构定成：**Redis 是可从 MySQL 重建的加速层，MySQL 是不可替代的持久层。**

| 维度 | 内容 |
|---|---|
| 数据存储组合 | MySQL 8.0（权威持久层）+ Redis 5.0（实时缓存与状态层） |
| 架构类型 | 分层单体（Layered Monolith）+ 旁路缓存（Cache-Aside）+ 热冷分层存储（Hot-Cold Tiering） |
| 技术栈 | Python 3.8 / Flask 3.0.3 / pymysql 1.1.2 / redis-py 6.1.1 / Jinja2 / 原生 JS |
| 核心机制 | 读穿透、写后异步归档、原子占位、TTL 限流 |

---

## 二、架构类型

```
浏览器 ──► 视图层（views，不碰存储）
              │
              ▼
   ┌──────────┴──────────┐
   ▼                     ▼
实时服务层             持久服务层
(昵称占位/令牌/热窗口/   (账号落库/消息归档/
 限流/在线心跳)          登录审计/历史分页)
   │                     │
   ▼                     ▲
Redis 热区  ──归档器──►  MySQL 冷区
(会话/最近200条/          (历史消息/账号/
 在线/限流标记)            审计日志)
```

六条数据流向（登录、发送、读热消息、读历史、在线与登出、故障分支）的
"触发动作 → 经过组件 → 读写哪个存储 → 失败分支"逐条写在
**[docs/架构说明.md](docs/架构说明.md)** 第四节。

---

## 三、数据架构说明

### 3.1 MySQL 三张表

| 表 | 职责 | 关键约束 |
|---|---|---|
| `account` | 账号表，昵称唯一性的**最终裁决** | `uk_nickname` 唯一索引 |
| `message` | 消息表，冷区历史事实 | `uk_idem` 唯一（幂等）、`idx_nick_seq` 复合、`idx_sent_at`、`idx_gseq` |
| `audit_log` | 审计表，登录/登出留痕 | `idx_nick_time` 复合索引 |

### 3.2 Redis 十一类 key

统一前缀 `chat:`，全部登记在 [`src/keys.py`](src/keys.py) 的 `KEY_CATALOG`。

| key | 类型 | 用途 | 过期 | 能否重建 |
|---|---|---|---|---|
| `chat:nick:used` | SET | 昵称去重镜像 | 不过期 | 能，从 `account` 重建 |
| `chat:token:{t}` | STRING | 登录态校验 | 1800s | 不能 |
| `chat:token:of:{n}` | STRING | 昵称 → 令牌反查 | 1800s | 不能 |
| `chat:hot:msgs` | LIST | 最近 200 条消息 | 靠 LTRIM 控长 | 能，从 `message` 最近 200 条重建 |
| `chat:online` | SET | 在线人数与成员 | 定时清理 | 不能（易失） |
| `chat:active` | HASH | 昵称 → 最近活跃时间 | 定时清理 | 不能（易失） |
| `chat:flood:{n}:{h}` | STRING | 重复内容判定 | 120s | 不需要 |
| `chat:seq:{n}` | STRING | 昵称内消息序号 | 不过期 | 能，从 `MAX(seq)` 重建 |
| `chat:gseq` | STRING | 全局消息序号 | 不过期 | 能，从 `MAX(gseq)` 重建 |
| `chat:archive:pending` | LIST | 待归档队列 | 靠 LTRIM 消费 | 不能（丢了即丢消息） |
| `chat:stat:sent` | STRING | 累计发送数（对账基准） | 不过期 | 不能 |

### 3.3 为什么不能只用 Redis

| 维度 | 只用 Redis 的问题 | 本项目解法 |
|---|---|---|
| 唯一性约束 | 无持久唯一约束，清空即失效 | MySQL `uk_nickname` 最终裁决 |
| 历史翻查 | 深翻页 O(N)，内存随消息线性增长 | 游标分页走 MySQL 索引 |
| 内存成本 | 1 年约 200 MB 内存（单条实测 219 字节） | 热窗口恒定 200 条 ≈ 44 KB |

完整论证与实测数据见 **[docs/数据架构说明.md](docs/数据架构说明.md)** 第六节。

---

## 四、运行步骤

### 4.1 前置环境

| 组件 | 版本要求 | 本机实际 |
|---|---|---|
| Python | 3.8+ | 3.8.10 |
| MySQL | 8.0+ | 8.0.43 |
| Redis | 5.0+ | 5.0.14.1 |

> 本机 MySQL / Redis 为免安装绿色部署，位于 `C:\Users\14423\nosql-env\`，
> 启动方式：双击该目录下的 `start-env.bat`（停止用 `stop-env.bat`）。

### 4.2 步骤

```bash
# 1. 进入项目根目录
cd "F:\nosql实训\24级HCIP卓越大数据工程师本科1班-2024103051133-周昱晨-Redis聊天室"

# 2. 确认 MySQL 与 Redis 已启动（另开一个终端跑 start-env.bat）
mysql -u root -p -e "select version();"
redis-cli ping

# 3. 创建虚拟环境并安装依赖
py -3.8 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# 4. 复制环境变量模板并填入真实口令（.env 已在 .gitignore 中）
copy .env.example .env
#    然后用编辑器把 MYSQL_PASSWORD / SECRET_KEY 改成自己的值

# 5. 建库建表（必须带 --default-character-set=utf8mb4，否则中文会乱码）
mysql --default-character-set=utf8mb4 -u root -p < sql/01_schema.sql

# 6. 灌演示数据（可选，造 5 个账号 + 30 条历史消息）
mysql --default-character-set=utf8mb4 -u root -p chatroom < sql/02_seed.sql

# 7. 启动服务
python run.py
```

浏览器打开 **http://127.0.0.1:5000/**，输入昵称即可进入。

### 4.3 验证脚本

| 脚本 | 用途 | 命令 |
|---|---|---|
| `scripts/load_test.py` | N1 并发正确性（10 线程 × 10 轮） | `python scripts/load_test.py` |
| `scripts/perf_test.py` | N2 响应时间（P95 与增长对比） | `python scripts/perf_test.py --samples 200 --bulk 1000` |
| `scripts/rebuild_cache.py` | N4 清空 Redis 后重建 + 对账 | `python scripts/rebuild_cache.py --verify` |
| `scripts/reconcile.py` | 两库对账（发送数 vs 落库数 vs 待归档数） | `python scripts/reconcile.py --flush` |

### 4.4 故障演练（答辩演示用）

```bash
# 演练 1：停掉 MySQL，聊天不中断
mysqladmin -u root -p shutdown
#   → 发送仍成功；历史接口 503；新用户登录降级放行
#   → 重启 MySQL 后，待归档队列自动补写

# 演练 2：清空 Redis，从 MySQL 重建
redis-cli FLUSHDB
python scripts/rebuild_cache.py --verify
#   → 对账差异 0 条
```

---

## 五、Trae 使用说明

本项目全程在 Trae 中完成，各环节的实际用法如下。

### 5.1 环境与终端

1. Trae 打开项目根目录 `24级HCIP卓越大数据工程师本科1班-2024103051133-周昱晨-Redis聊天室`；
2. 用内置终端（`` Ctrl+` ``）执行 4.2 的全部命令：建虚拟环境、装依赖、建库建表、启动服务；
3. 调试时把终端里的报错原文贴进 AI 对话，让 AI 分析根因，修复后再跑一遍。

### 5.2 编码

- 所有源文件在 Trae 编辑器中编写，使用 CUE 补全写重复度高的 CRUD 与模板代码；
- 用 Builder 生成过 `templates/` 与 `static/style.css` 的初版骨架，再手工调整；
- **AI 生成的代码都逐行读过并改过**：例如并发登录的 Lua 脚本，
  AI 最初给的是"先 SADD 再写令牌"的两步写法，实测并发下会 2 次成功，
  改成单条 Lua 后才达标（详见 `docs/验收对照表.md` 第四节问题 1）。

### 5.3 版本管理

用 Trae 左侧的源代码管理（Source Control）面板完成暂存、填写提交信息、提交与推送。
提交信息统一带 `feat:` / `fix:` / `docs:` / `refactor:` 前缀。

### 5.4 推送认证

GitHub 已不支持账号口令认证，HTTPS 推送使用**个人访问令牌（PAT）**：

```bash
git remote add origin https://github.com/<用户名>/<仓库名>.git
git push -u origin main
# 提示输入用户名时填 GitHub 用户名，密码位置粘贴 PAT
```

令牌只在本机凭据管理器中使用，**不得写入仓库任何文件**。

---

## 六、验收对照表（摘要）

完整版见 **[docs/验收对照表.md](docs/验收对照表.md)**，含实现位置、验证命令与实测数据。

### 功能需求

| 编号 | 需求 | 实测结果 |
|---|---|---|
| F1 | 昵称登录，1~32 位，重复拒绝 | ✅ 并发 10 次×10 轮，每轮成功数 `[1,1,1,1,1,1,1,1,1,1]`，账号表无重复行 |
| F2 | 30 分钟无操作重新登录 | ✅ 无效令牌 → API 401 / 页面 302 跳登录 |
| F3 | 首屏最近 20 条 | ✅ 造 30 条后首屏返回 20 条，热窗口回填 30 条 |
| F4 | ≤500 字；120 秒内重复内容被拒并提示秒数 | ✅ 第二次发送 429 `retry_after=120`；501 字 → 400 |
| F5 | 在线人数与列表，登出消失，10 分钟超时 | ✅ 两人在线 count=2；同名重复登录被拒；登出后 count=1 |
| F6 | 每页 20 条，翻到最早有提示，不重不漏 | ✅ 20 → 10 → 0 条，两页交集 0 条 |
| F7 | 热窗口 ≤200 条，更早消息从 MySQL 查 | ✅ 发 300 条后窗口长度 = 200，历史可查 |

### 非功能需求

| 编号 | 需求 | 实测结果 |
|---|---|---|
| N1 | 并发下昵称唯一、限流准确 | ✅ 6/6 通过（并发登录、并发限流、无误杀、容量、历史可查） |
| N2 | 发送 P95 ≤100ms 且不随历史量增长 | ✅ 基线 P95 4.00ms → 灌 1000 条后 4.61ms（+0.61ms） |
| N3 | 落地时延 ≤3 秒 | ✅ 10 条样本 679~932ms，中位 689ms |
| N4 | 清空 Redis 可脚本重建，差异 0 | ✅ 重建 200 条热窗口，对账差异 **0 条** |

### 交付需求

| 编号 | 要求 | 状态 |
|---|---|---|
| D1 | 仓库含 README、源码、sql、docs、.gitignore 五部分，提交信息带前缀 | ✅ |
| D2 | 建库建表脚本放 sql 目录且可直接执行 | ✅ `sql/01_schema.sql`、`sql/02_seed.sql` |
| D3 | docs 目录含架构图、六条数据流向、表与 key 清单、一致性策略 | ✅ `docs/架构说明.md`、`docs/数据架构说明.md` |
| D4 | Trae 过程证据（编辑、终端、源代码管理、仓库页、AI 对话截图） | ✅ 6 张截图存于 `docs/screenshots/` |

---

## 七、目录结构

```
24级HCIP卓越大数据工程师本科1班-2024103051133-周昱晨-Redis聊天室/
├── README.md                     本文件
├── .gitignore                    忽略 venv/__pycache__/.env/*.log/*.rdb/导出数据
├── .env.example                  环境变量模板（真实口令只写 .env，不入库）
├── requirements.txt              依赖清单
├── run.py                        启动入口
├── src/
│   ├── app.py                    应用工厂：装配分层 + 启动后台线程
│   ├── config.py                 配置层（自带极简 .env 解析，不引入 dotenv）
│   ├── keys.py                   Redis key 登记表
│   ├── store/
│   │   ├── mysql_pool.py         连接池
│   │   └── redis_client.py       Redis 客户端 + 3 个 Lua 脚本
│   ├── services/
│   │   ├── auth_service.py       登录、令牌、审计
│   │   ├── message_service.py    发送、限流、热窗口
│   │   ├── history_service.py    历史游标分页
│   │   ├── presence_service.py   在线、心跳、超时清理
│   │   └── archiver.py           批量幂等归档
│   ├── views/                    视图层（不含任何存储调用）
│   ├── templates/                login.html / chat.html
│   └── static/                   style.css / chat.js
├── sql/
│   ├── 01_schema.sql             建库建表（三表 + 全部约束）
│   └── 02_seed.sql               演示数据（5 账号 + 30 条消息）
├── docs/
│   ├── 架构说明.md               架构图、分层职责、六条数据流向
│   ├── 数据架构说明.md            表结构、key 清单、一致性策略、成本论证
│   └── 验收对照表.md              F1~F7 / N1~N4 逐条对照与实测结果
└── scripts/
    ├── load_test.py              N1 并发正确性测试
    ├── perf_test.py              N2 响应时间测试
    ├── rebuild_cache.py          N4 重建与对账
    ├── reconcile.py              两库对账
    ├── _bootstrap.py             脚本公共引导
    └── _http.py                  极简 HTTP 客户端（标准库）
```

---

## 八、安全与合规

- 真实口令与密钥只写在 `.env`（已 `.gitignore`），仓库只提供 `.env.example` 占位；
- Cookie 中的令牌 `HttpOnly` + `SameSite=Lax`，JS 读不到，降低 XSS 窃取风险；
- 前端渲染消息统一用 `textContent` 而非 `innerHTML`，天然防 XSS；
- 所有 SQL 走参数化查询，不存在字符串拼接注入；
- Redis 持久化文件（`*.rdb` / `*.aof`）与导出的数据文件（`*.csv`）均不提交。
