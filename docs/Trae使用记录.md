# Trae 使用记录

> 项目一：用 Redis 开发一个聊天室网站
> 本文件同时作为实训报告第六部分「Trae 使用记录」的底稿，并附 D4 要求的截图清单。

---

## 一、环境搭建（Trae 内置终端）

在 Trae 中打开项目根目录后，用内置终端（`` Ctrl+` ``）依次执行：

```bash
# 1. 确认 MySQL / Redis 已启动（免安装部署，另开终端跑 start-env.bat）
mysql -u root -p -e "select version();"
redis-cli ping

# 2. 创建虚拟环境
py -3.8 -m venv .venv
.venv\Scripts\activate

# 3. 安装依赖
pip install -r requirements.txt

# 4. 配置环境变量
copy .env.example .env
#    然后编辑 .env，把 MYSQL_PASSWORD / SECRET_KEY 改成自己的值

# 5. 建库建表（必须带 --default-character-set=utf8mb4）
mysql --default-character-set=utf8mb4 -u root -p < sql/01_schema.sql
mysql --default-character-set=utf8mb4 -u root -p chatroom < sql/02_seed.sql

# 6. 启动
python run.py
```

**截图点 ①**：Trae 内置终端里 `python run.py` 启动成功、打印出 MySQL/Redis 连接信息的画面。

---

## 二、编码过程

### 2.1 用到的 AI 功能

| 功能 | 用在哪 | 实际效果 |
|---|---|---|
| CUE 补全 | 模板文件、重复度高的 CRUD、样式表 | 写 `templates/` 与 `static/style.css` 时提速明显 |
| AI 对话 | 排查并发问题、解释 Redis 命令语义、生成测试脚本骨架 | 主要用在"为什么会这样"，而不是"帮我写完" |
| Builder | 生成前端页面骨架（登录页、聊天页布局） | 生成的结构可用，但样式和交互都手工重写过 |

### 2.2 AI 生成代码的处理原则

**所有 AI 生成的代码都逐行读过并改过，重点核对三件事**：

1. **并发安全性**：AI 最初给的登录实现是"先 `SADD` 占位，再单独 `SET` 令牌"。
   实测并发 10 次同一昵称登录，**每轮有 2 次成功**。
   根因是两步之间有空隙，另一个线程会把"已占位但未写令牌"的线程误判成僵尸并抢走。
   改成单条 Lua（`SCRIPT_LOGIN`）后才稳定为 1 次成功。
2. **数据一致性**：AI 没意识到"热窗口回填时要一并恢复序号计数器"，
   导致 Redis 清空后新消息 `gseq` 从 1 重新开始、与历史重号，前端增量拉取会漏消息。
   手工补上 `ensure_hot_loaded` 里的 `gseq` / `seq` 恢复逻辑。
3. **索引语义**：AI 把 `(nickname, seq)` 建成了唯一索引。
   `seq` 是 Redis 侧分配的顺序提示，Redis 清空后会重号，
   唯一索引会让 `INSERT IGNORE` **静默丢弃消息**——这种无声丢数据比报错更危险。
   改成普通复合索引，幂等性只由 `uk_idem` 负责。

> 这三个问题都记在 `docs/验收对照表.md` 第四节的"开发过程问题记录"里，
> 答辩被抽查时可以按这个顺序讲。

**截图点 ②**：Trae AI 对话面板里，把报错/现象贴给 AI 分析的那几轮对话。

---

## 三、运行与调试

### 3.1 调试流程

1. 终端启动 `python run.py`，观察 Flask 日志；
2. 浏览器操作，用 F12 Network 面板看接口状态码与响应体；
3. 报错原文贴进 AI 对话，让 AI 分析根因，自己判断方案是否成立；
4. 改完重启服务，用 `scripts/` 下的脚本回归验证。

### 3.2 实际踩到的坑（都已修复）

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | 并发登录每轮 2 次成功 | 占位与写令牌分两步，存在竞态 | 合成一条 Lua |
| 2 | Redis 清空后 `gseq` 从 1 重来，增量拉取漏消息 | 回填热窗口没恢复序号计数器 | `ensure_hot_loaded` 同步恢复 `gseq`/`seq` |
| 3 | `(nickname, seq)` 唯一索引会静默丢消息 | `seq` 会重号，被误当重复消息 | 改普通复合索引 |
| 4 | 落地时延测出恒定 10003ms | **测试脚本** pymysql `autocommit=False`，REPEATABLE READ 快照看不到新行 | 测试连接改 `autocommit=True` |
| 5 | `mysql < 02_seed.sql` 报 1064，中文乱码 | Windows 下客户端默认用控制台代码页读脚本 | 加 `--default-character-set=utf8mb4` |

**截图点 ③**：终端里报错的原始输出 + 修复后脚本跑通的输出对比。

---

## 四、版本管理

### 4.1 提交历史（11 次，前缀齐全）

```
fff5b5d fix: 修复视图层直接访问存储客户端，违反 A1 约束
a68ed7e docs: 补充架构说明、数据架构说明与验收对照表
b70e72a feat: 添加并发压测、性能测试、重建与对账脚本
c256fbe feat: 实现视图层与聊天室前端页面
86122fc feat: 实现历史分页与批量幂等归档
738c675 feat: 实现消息发送限流与热窗口读写
b857ee3 feat: 实现登录鉴权与在线状态服务
b3c5468 feat: 实现 MySQL 连接池与 Redis 客户端及原子 Lua 脚本
3b99928 feat: 实现配置层与 Redis key 登记表
a144585 feat: 添加 MySQL 建库建表与演示数据脚本
1588c40 feat: 初始化工程骨架与依赖清单
```

前缀分布：`feat:` 9 次、`docs:` 1 次、`fix:` 1 次。

### 4.2 用 Trae 源代码管理面板推送

远程仓库：`https://github.com/zyc2006620-hue/24HCIP-BD1-2024103051133-ZhouYuchen-chatroom`

**步骤**：

1. Trae 左侧活动栏点 **源代码管理**（分支图标，或 `` Ctrl+Shift+G ``）；
2. 确认没有未提交的更改（工作区应该是干净的）；
3. 点面板右上角的 **···** → **推送**（Push）；
4. 首次推送会弹出凭据输入：
   - 用户名：`zyc2006620-hue`
   - 密码：粘贴 **PAT**（`github_pat_...` 那一串，不是账号密码）
5. 推送完成后，面板会显示 `main` 与 `origin/main` 同步。

**如果面板推送失败**，可在 Trae 内置终端执行等价命令：

```bash
git push -u origin main
# Username: zyc2006620-hue
# Password: 粘贴 PAT
```

> 令牌不得写入仓库任何文件。若曾在命令里明文带过令牌，
> 用 `git remote set-url origin https://github.com/zyc2006620-hue/24HCIP-BD1-2024103051133-ZhouYuchen-chatroom.git` 清掉。

**截图点 ④**：Trae 源代码管理面板显示提交记录 + 推送成功的画面。

**截图点 ⑤**：GitHub 仓库页（能看到仓库名、分支 `main`、五部分目录结构与每个文件的最近提交）。

---

## 五、D4 截图清单（提交前逐项打勾）

| # | 截图内容 | 实际文件名 | 状态 |
|---|---|---|---|
| ① | Trae 内置终端：`python run.py` 启动成功 | `01_终端启动服务.bmp` | ✅ |
| ② | Trae AI 对话：登录并发原子性审查 | `02_AI对话_登录并发审查.bmp` | ✅ |
| ③ | Trae 终端：`load_test.py` 6/6 通过 | `03_并发测试_6项全通过.bmp` | ✅ |
| ④ | Trae 源代码管理面板：提交历史与推送成功 | `04_源代码管理_推送成功.bmp` | ✅ |
| ⑤ | GitHub 仓库页：提交列表与目录结构 | `05_GitHub仓库页.bmp` | ✅ |
| ⑥ | 浏览器：聊天室页面双窗口（在线人数 2 人） | `06_双窗口演示_在线2人.bmp` | ✅ |
| ⑦ | GitHub 提交 `b3c5468`：原子 Lua 脚本（3 文件 +255 行） | `07_GitHub提交_原子Lua脚本.bmp` | ✅ |
| ⑧ | GitHub 提交 `738c675`：限流与热窗口（1 文件 +224 行） | `08_GitHub提交_限流与热窗口.bmp` | ✅ |
| ⑨ | GitHub 提交 `fff5b5d`：修复 A1 约束（3 文件 +45 −13） | `09_GitHub提交_架构约束修复.bmp` | ✅ |

> 指导书扣分项写明："过程证据（截图、AI 对话记录）每缺 1 项扣 5 分"，
> 所以这 9 张一张都不能少，统一存放在 `docs/screenshots/` 下并随仓库提交。
> ⑦⑧⑨ 是从 15 次提交里挑出的三次关键提交，分别对应存储层（原子 Lua 脚本）、
> 业务层（限流与热窗口）、架构纪律（A1 约束修复）三类能力，直接截自 GitHub 提交详情页，
> 一屏即可看到提交信息、改动文件数、增删行数与代码 diff。
> 截图中不含任何口令、令牌或 `.env` 内容，可安全入库。

---

## 六、答辩演示动线（5 分钟）

| 时长 | 内容 | 操作 |
|---|---|---|
| 0:00-0:40 | 讲清为什么双库 | 打开 `docs/架构说明.md` 第一节 |
| 0:40-1:30 | 演示登录 + 昵称重复被拒 | 双窗口同一昵称登录，第二个被拒 |
| 1:30-2:20 | 演示发送 + 限流 | 同一内容连发两次，第二次提示剩余秒数 |
| 2:20-3:00 | 演示在线用户与历史翻页 | 双窗口在线人数、翻到最早一页提示 |
| 3:00-3:50 | 演示故障降级 | 停 MySQL → 仍能发消息、历史 503；重启后自动补写 |
| 3:50-4:30 | 演示可恢复性 | `FLUSHDB` → `rebuild_cache.py --verify` 差异 0 条 |
| 4:30-5:00 | 讲并发正确性 | 展示 `load_test.py` 输出 6/6 |
