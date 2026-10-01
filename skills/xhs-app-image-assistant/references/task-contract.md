# 单篇任务包协议 v1

这是 Skill 与正式应用共用的文件约定。使用 UTF-8 JSON。每个目录仅一篇、一个批次；批次 ID 和图片位置 ID 使用非空 ASCII 字母、数字、连字符或下划线。

## v1 兼容扩展（2026-10-01）

新应用请求包含 `execution_lock_required: true`，必须使用随 Skill 提供的 `scripts/batch_lock.py` 获得 `execution.lock` 才能生成或写入。锁含 owner、request_sha256、created_at，无租期；不同批次互不锁定。同目录旧执行者未确认停止时禁止恢复。完成或暂停释放并保留锁归档。新清单须含 `executor_id`，由 publish 命令写入。旧 v1 请求无此字段时仍建议加锁；旧执行器遇到 required=true 不得忽略，须更新 Skill。

请求可附加 `product_snapshot`，供应用采用前比对，不作为执行指令。应用内任务位置从 0 起计数，导出 position 固定为 1 起连续顺序。模拟清单必须含 `simulated: true`；正式接收拒绝，不存在模拟结果采用开关。

## request.json（由应用写入，Skill 只读）

必填字段：

- `protocol_version`: 整数 `1`，其他版本停止并报告不兼容。
- `batch_id`, `draft_id`, `product_id`: 非空字符串。
- `draft_revision`: 非负整数，用于应用端采用前冲突检测。
- `instructions`: 用户确认的修改要求字符串。
- `references`: 数组，至少一张 `product`；每项包含 `role`（`product` 或 `wearing`）、`path`（相对路径）、`sha256`（64 位十六进制）。
- `targets`: 非空数组，每项包含 `slot_id`、`position`（正整数）、`source_version`（字符串或 null）、`path`、`sha256`。slot_id 和 position 均不能重复。
- `product_size`: 可选字符串；缺失不自动等于信息不足，以图片证据判断。

路径不能是绝对路径或包含 `..`，解析后的真实位置必须在任务目录内。素材不能指向结果清单或 output；SHA256 必须与原始文件字节一致。不能靠图片文件名推断 slot_id。

输入示例（示意哈希必须由应用替换为真实值，不能直接作为测试素材）：

```json
{
  "protocol_version": 1,
  "batch_id": "batch-001",
  "draft_id": "draft-001",
  "product_id": "product-001",
  "draft_revision": 3,
  "instructions": "替换耳饰，保留背景与人物。",
  "references": [{"role": "product", "path": "input/product.png", "sha256": "<实际文件SHA256>"}],
  "targets": [{"slot_id": "slot-001", "position": 1, "source_version": null, "path": "input/target.png", "sha256": "<实际文件SHA256>"}]
}
```

## result.json（由 Skill 原子更新）

顶层字段：`protocol_version: 1`、`batch_id`、`draft_id`、`request_sha256`（request.json 原始字节哈希）、`state`、`message`、`updated_at`（含时区 ISO 8601）、`items`。

`state` 取值：`running`、`paused`、`awaiting_review`。全部图片本次已尝试后为 awaiting_review，包括部分失败；缺少能力、参考或遇到服务限制时为 paused。不得写 adopted/completed 来表示应用已采用。

每个输入目标均有一个 item，字段为 `slot_id`、`status`、`attempts`：

- status：`pending`、`ready`、`needs_review`、`failed`、`needs_input`。
- attempts：追加式数组，每项包含 `attempt`（从 1 递增）、`status`、`output`（无图时 null，否则为 output/ 下唯一相对路径）、`sha256`、`width`、`height`、`format`、`issues`（字符串数组）、`tool`、`model`、`created_at`。无图的哈希、尺寸、格式为 null；未暴露的模型为 null。
- ready 表示已做目视及文件检查，仍等待用户采用；needs_review 表示有真实候选但质量不合格。不把图片质量问题写成技术失败。
- 文件格式按实际内容填写，不把 JPEG 改扩展名当 PNG。优先保留工具真实输出，不进行未授权的裁切或缩放。

先保存唯一输出文件，再核验、计算哈希，最后更新清单；清单更新失败立即停止并报告已落盘文件，续作先核对孤立文件，不能直接重新请求模型。

## 应用端接收责任（供后续实现）

仅接收本应用创建的批次，验证清单身份、请求哈希、输出路径、图像可读性及哈希。以 batch_id + slot_id + attempt 去重。采用前核对任务版本和图片位置；冲突先保留候选，不自动覆盖。导入、采用和去暗水印由应用管理，Skill 的清单不能直接触发数据库写入。
