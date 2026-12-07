# 公开民事模拟庭期操作演示

在新数据库中运行 `python3 -m service --db state/demo.sqlite3 demo`。输出包含逐步的动作名和结构化结果。下表按顺序列出动作与每步预期响应。

| 步骤 | 动作 | 预期响应字段 |
| --- | --- | --- |
| 1 | `record_hearing` | revision |
| 2 | `record_hearing` | revision |
| 3 | `record_hearing` | revision |
| 4 | `check_room_conflicts` | conflict_count |
| 5 | `publish_edition` | watermark, published_count |
| 6 | `agenda_page` | edition_id, has_more |
| 7 | `record_hearing` | revision |
| 8 | `record_hearing` | revision |
| 9 | `record_hearing` | revision |
| 10 | `walk_agenda` | hearing_count, pages |
| 11 | `publish_edition` | watermark, published_count |
| 12 | `walk_agenda` | edition_id, pages, complete |
| 13 | `walk_agenda` | edition_id, pages, duplicates |
| 14 | `agenda_facets` | matching_count |
| 15 | `edition_changes` | changed_count |
| 16 | `public_notice` | start_at, revision |
| 17 | `public_notice` | start_at, revision |
| 18 | `notice_position` | position |
| 19 | `notice_position` | position |
| 20 | `publish_edition` | HTTP 422 |

## 咨询台六场庭期

`python3 -m service --db state/helpdesk.sqlite3 demo --scenario fixtures/helpdesk.json`
回放咨询台场景：六场庭期分布在四家法院，其中三场同在 SOUTH；三个庭室各有两场。

| 阶段 | 动作 | 预期响应字段 |
| --- | --- | --- |
| 提问 | `recommend_helpdesk_question` | `recommended_dimension` 为 `court`，法院维度 `direct_count` 3、`worst_remaining` 2，庭室维度 0 和 1 |
| 答复 | `resolve_helpdesk_answer`（NORTH/EAST 等单例法院） | `resolved` 为真，`remaining_to_check` 0 |
| 答复 | `resolve_helpdesk_answer`（SOUTH） | 候选 H-04/H-05/H-06，`remaining_to_check` 2，不指路 |
| 发版 | 记录 H-04 换庭、H-02 取消后发布 E-2 | watermark、published_count |
| 再答复 | 仍按 E-1 的答案找场，按 E-2 指路 | 换庭报新庭室，取消的 `guidance` 为空 |
