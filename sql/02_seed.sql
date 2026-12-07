-- =============================================================
-- 项目一：用 Redis 开发一个聊天室网站
-- 演示数据脚本（可选，用于验收时快速造数据）
--
-- 执行方式：
--   mysql -u root -p chatroom < sql/02_seed.sql
--
-- 注意：本脚本只造"冷区"演示数据（账号 + 历史消息），
--       不写 Redis。Redis 侧由 scripts/rebuild_cache.py 从 MySQL 重建。
--       这样正好可以演示 N4「清空 Redis 后能脚本重建，且差异为 0」。
-- =============================================================

USE `chatroom`;

-- 1. 演示账号（幂等：重复执行不会报错，也不会产生第二行）
INSERT IGNORE INTO `account` (`nickname`, `status`, `last_login_at`) VALUES
    ('张老师',   1, NOW(3)),
    ('李同学',   1, NOW(3)),
    ('王同学',   1, NOW(3)),
    ('赵同学',   1, NOW(3)),
    ('答疑机器人', 1, NOW(3));

-- 2. 演示历史消息：造 30 条，正好覆盖 F3「进入聊天室显示最近 20 条」
--    与 F6「每页 20 条、连续翻 3 页」的验收场景。
--    idem_key 用固定值保证脚本可重复执行（uk_idem 唯一索引会丢弃重复行）。
INSERT IGNORE INTO `message`
    (`idem_key`, `nickname`, `seq`, `gseq`, `content`, `sent_at`)
SELECT
    MD5(CONCAT('seed-', n.i))              AS `idem_key`,
    ELT(1 + (n.i % 5),
        '张老师', '李同学', '王同学', '赵同学', '答疑机器人') AS `nickname`,
    n.i                                    AS `seq`,
    n.i                                    AS `gseq`,
    CONCAT('这是第 ', n.i, ' 条演示历史消息，用于验收历史翻页与冷区查询。') AS `content`,
    DATE_SUB(NOW(3), INTERVAL (31 - n.i) MINUTE) AS `sent_at`
FROM (
    SELECT 1 AS i UNION ALL SELECT 2  UNION ALL SELECT 3  UNION ALL SELECT 4  UNION ALL SELECT 5
    UNION ALL SELECT 6  UNION ALL SELECT 7  UNION ALL SELECT 8  UNION ALL SELECT 9  UNION ALL SELECT 10
    UNION ALL SELECT 11 UNION ALL SELECT 12 UNION ALL SELECT 13 UNION ALL SELECT 14 UNION ALL SELECT 15
    UNION ALL SELECT 16 UNION ALL SELECT 17 UNION ALL SELECT 18 UNION ALL SELECT 19 UNION ALL SELECT 20
    UNION ALL SELECT 21 UNION ALL SELECT 22 UNION ALL SELECT 23 UNION ALL SELECT 24 UNION ALL SELECT 25
    UNION ALL SELECT 26 UNION ALL SELECT 27 UNION ALL SELECT 28 UNION ALL SELECT 29 UNION ALL SELECT 30
) AS n;

-- 3. 自检输出
SELECT '账号数' AS `项`, COUNT(*) AS `值` FROM `account`
UNION ALL
SELECT '消息数', COUNT(*) FROM `message`
UNION ALL
SELECT '审计数', COUNT(*) FROM `audit_log`;
