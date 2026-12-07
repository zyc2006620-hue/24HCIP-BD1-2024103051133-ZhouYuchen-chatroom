-- =============================================================
-- 项目一：用 Redis 开发一个聊天室网站
-- 建库建表脚本（MySQL 8.0 / InnoDB / utf8mb4）
--
-- 执行方式（项目根目录下）：
--   mysql -u root -p < sql/01_schema.sql
-- 或进入 mysql 客户端后：
--   source sql/01_schema.sql;
--
-- 说明：本脚本可重复执行（IF NOT EXISTS），不会清空已有数据。
-- =============================================================

CREATE DATABASE IF NOT EXISTS `chatroom`
    DEFAULT CHARACTER SET utf8mb4
    COLLATE utf8mb4_0900_ai_ci;

USE `chatroom`;

-- -------------------------------------------------------------
-- 1. 账号表 account
--    职责：昵称唯一性的最终裁决。
--    Redis 的 chat:nick:used 只是它的加速镜像，可从中全量重建。
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `account` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    `nickname`      VARCHAR(32)     NOT NULL                COMMENT '昵称，1~32 字符',
    `status`        TINYINT         NOT NULL DEFAULT 1      COMMENT '1=正常 0=禁用',
    `created_at`    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '创建时间',
    `last_login_at` DATETIME(3)     NULL                    COMMENT '最近登录时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_nickname` (`nickname`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COMMENT = '账号表：昵称唯一约束的唯一裁决者';

-- -------------------------------------------------------------
-- 2. 消息表 message
--    职责：冷区历史事实。归档器从 Redis 批量幂等写入。
--
--    idem_key  幂等键，与 Redis 消息体中的 idem_key 共用同一值；
--              唯一索引 uk_idem 保证"重复归档必须被丢弃"。
--    seq       该昵称内的消息序号，由 Redis INCR chat:seq:{nick} 分配，
--              (nickname, seq) 复合索引用于按人翻查。
--              注意：这里刻意用**普通索引**而非唯一索引。seq 是 Redis 侧分配的
--              顺序提示，Redis 被清空后可能重号；若做成唯一索引，重号会让
--              INSERT IGNORE 静默丢弃消息。幂等性只由 uk_idem 负责。
--    gseq      全局消息序号，由 Redis INCR chat:gseq 分配，仅用于
--              热窗口增量拉取；Redis 被清空后可从 MAX(gseq) 重建。
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `message` (
    `id`          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键，历史翻页游标',
    `idem_key`    CHAR(32)        NOT NULL                COMMENT '幂等键（32 位十六进制）',
    `nickname`    VARCHAR(32)     NOT NULL                COMMENT '发送者昵称（冗余，读历史不关联账号表）',
    `seq`         BIGINT UNSIGNED NOT NULL                COMMENT '该昵称内的消息序号',
    `gseq`        BIGINT UNSIGNED NOT NULL                COMMENT '全局消息序号',
    `content`     VARCHAR(500)    NOT NULL                COMMENT '消息内容，单条不超过 500 字',
    `sent_at`     DATETIME(3)     NOT NULL                COMMENT '发送时间（Redis 侧记录的时刻）',
    `archived_at` DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '归档落库时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_idem` (`idem_key`),
    KEY `idx_nick_seq` (`nickname`, `seq`),
    KEY `idx_sent_at` (`sent_at`),
    KEY `idx_gseq` (`gseq`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COMMENT = '消息表：冷区历史，幂等键唯一约束保证归档不重';

-- -------------------------------------------------------------
-- 3. 审计表 audit_log
--    职责：登录/登出留痕，昵称 + 时间复合索引便于按人排查。
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `audit_log` (
    `id`         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    `nickname`   VARCHAR(32)     NOT NULL                COMMENT '昵称',
    `action`     ENUM('login','logout') NOT NULL         COMMENT '动作',
    `ip`         VARCHAR(45)     NOT NULL DEFAULT ''     COMMENT '来源 IP（兼容 IPv6）',
    `created_at` DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '时间',
    PRIMARY KEY (`id`),
    KEY `idx_nick_time` (`nickname`, `created_at`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COMMENT = '审计表：登录与登出留痕';

-- -------------------------------------------------------------
-- 自检：打印三张表的索引情况，便于答辩时展示约束已建立
-- -------------------------------------------------------------
SELECT '--- account ---' AS `section`;
SHOW INDEX FROM `account`;

SELECT '--- message ---' AS `section`;
SHOW INDEX FROM `message`;

SELECT '--- audit_log ---' AS `section`;
SHOW INDEX FROM `audit_log`;
