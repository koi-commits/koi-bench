# 原始基线

| 文件 | SHA-256 | 说明 |
|---|---|---|
| koi-bench-rc4.zip | e1947292b097a47ef4b25a0f1bf6eae4ecfbbe6a44a8bddd8545f306b94ded39 | Round 04 交付，仅作历史留存 |
| koi-bench-rc5.zip | 5793f3e125d85b5428c0bf5fe66593993c3c6d079517540721312a140ac81902 | 开发基线（Round 05），由 ChatGPT 独立复测：23/23 个哈希一致，63/63 项检查通过，4/4 个场景符合预期 |

- `rc5.SHA256SUMS` 与 `rc4.SHA256SUMS` 是两个包内原有的校验清单。
- rc5 已经原样解压到仓库根目录（`g0/`、`tests/`、`CHANGELOG.md`），在根目录执行 `sha256sum -c baseline/rc5.SHA256SUMS` 即可校验。
- rc5 是开发基线，**不是**真实执行的安全认证版本。
- rc5 已知缺陷：`g1_report()` 门禁不完整，由 I01 修复。
