导出的表格转成图片再截图回来，水印就完全读不出来了，追责链直接断掉：水印必须在裁剪、缩放、压缩后仍可提取，提取必须校验完整性，水印必须绑定导出批次，不得因格式转换丢失，提取失败必须报告而不是静默返回，批量提取时每个文件必须彼此独立；不变量是经过允许的变换后水印仍能提取，并且水印与导出批次一一对应。

## 仓库说明

本仓库实现表格图片的水印嵌入、变换与提取。carrier 是描述灰度光栅的映射，包含 width、height 与按行排列的 pixels。

## 公开接口

- embed(payload, carrier, key)：嵌入水印并返回新的 carrier。
- transform(carrier, ops)：按顺序执行裁剪、缩放、压缩或格式转换，返回新的 carrier。
- extract(carrier, key)：提取水印，返回包含 ok 与 payload 的字典；失败时抛出 WatermarkError。
- check_integrity(payload, expected)：校验摘要与批次。
- check_batch_id(payload, batch)：校验水印所属批次。
- check_robustness(carrier, ops)：检查变换后是否仍保留足够的水印容量。
- validate_payload(payload)：返回 payload 的问题列表。
- watermark_batch(files, key)：批量提取，返回以文件序号为键的结果字典。

payload 由 batch、digest、data 三个字段组成。watermark_batch 为每个文件单独返回 ok、payload 与 error，单个文件的失败不会影响其他文件。

允许的变换操作包括 crop（left、top、right、bottom）、scale（factor）、compress（quality）与 convert（format）。scale 的 factor 取值范围为 0.5 到 2.0。

## 测试

在仓库根目录运行：

    python -m pytest tests -q

## 字段表

| 字段 | 取值 |
| --- | --- |
| 所属领域 | 安全 |
| 子方向 | 数据防泄漏与溯源 |
| 任务类型 | Bugfix |
| 语言/框架 | Python 3, pytest |
| 环境可复现等级 | 无外部依赖 |