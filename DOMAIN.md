# 公开民事模拟庭期索引

录入端检查公开庭期公告的版本、时间和状态，再以版次发布。公告仅含案由类别、庭室和公开调度说明。检索端以有签名的游标继续浏览已发布庭期，排序键是 UTC 开庭时间和公告编号。数据使用本地模拟庭期。

## 受理和发布

- `record_hearing` 接受 `hearing_id`、`court`、`room`、`track`、`start_at`、`state`、`expected_revision`、可选的 `reason`。初录庭期占用 revision 1，写入的原始公告始终可通过 `hearing_history` 查阅。
- `check_room_conflicts` 在指定法院和半开时间范围内检查同庭室同一时刻有多条排期待开公告的冲突。
- `publish_edition` 通过 `edition_id` 和 `parent_id` 发布到当前版次之后。首版可省略父版。版本记录保存发布时的最大变更序号。
- `list_editions` 分页列版次。`public_notice` 在指定版次查看公告。`edition_changes` 比较先后版次，并按公告编号翻页。

## 稳定分页和日程查询

- `agenda_page` 接受版次、过滤条件和页大小。后续传入返回的 `next_cursor`，并重复相同的语义过滤。省略页大小会沿用游标里的数值。令牌自身指定其版次。
- `walk_agenda` 有页数预算并汇总公告编号，预算用尽仍返回可继续的令牌。`cursor_details` 查看当前游标的锚点、签发版次及是否仍是最新发布。
- `agenda_facets` 统计法院、庭室、案由及状态可用选项，计算某维度时保留其他维度过滤。`agenda_by_day` 按 UTC 日期汇总。`court_agenda` 列出达到指定数量的法院工作日安排。
- `agenda_bounds` 返回结果总数及首尾记录。`notice_position` 返回一条公告在过滤集合中的位置。`nearby_notices` 查指定公告前后的日程。

## 咨询台一问指路

- `recommend_helpdesk_question` 在指定版次的候选公告（默认整版）上比较法院与庭室两个维度。每个维度给出各答案的候选公告、可直接认出的答案数 `direct_count`（候选唯一）和最坏还要核对的场数 `worst_remaining`（最大答案组减一）。排序先看直接认出数，再看最坏核对数，最后按维度名；`recommended_dimension` 即推荐的一问。
- `resolve_helpdesk_answer` 固定在提问版次按 `dimension`（`court` 或 `room`）和 `answer` 找候选，公告以提问时的版本为准。唯一命中时按答复时的最新版次指路：换庭的在 `guidance.room` 报新庭室并置 `room_changed`，已取消的 `canceled` 为真且不给庭室；多场命中只回 `candidate_ids` 和 `remaining_to_check`，不指路。
- 两个动作均为只读，并在 `REPLAY_ACTIONS` 中声明为可重放：带相同 `Idempotency-Key` 的断线重试回读首次答复，即使期间发布了新版次；不带键的新请求按当前最新版次重新指路。

## 边界和失败处理

- UTC 时间相同的公告按编号索引，翻页会继续返回同时间的下一条。
- 相同绝对时间的时区写法归并为相同过滤条件。时间范围包含起点，排除终点。
- 旧游标翻页期间发布的公告插入、改期和取消只体现于新版本。
- 修改游标签名、过滤选项、页大小或版次会被拒绝。
- 服务重启后沿用数据库里的签名密钥及冻结水位。
- 废旧版本号提交、未变更的公告更新、没有待发布公告的版次提交会被拒绝。
- 取消公告仍可在新版本查询历史状态。日程查询默认只显示排期待开公告。
- 待定和取消公告的状态更改保留原庭期位置。改期须发布为排期待开。
- 写入接口会拒绝额外字段，避免将模拟之外的联络信息写入公开索引。
