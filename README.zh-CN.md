![SQLite Rehearsal Studio 真实跨版本回归矩阵](docs/media/cover.png)

# SQLite 数据库迁移演练工作台

[English](README.md) · [打开故障矩阵](https://master-626.github.io/sqlite-rehearsal-studio/field-regression.html) · [实录视频](https://master-626.github.io/sqlite-rehearsal-studio/#watch) · [v0.1.0 发行包](https://github.com/Master-626/sqlite-rehearsal-studio/releases/tag/v0.1.0)

维修工单里的“没记录工时”不能变成“工时是零”。两个离线客户端沿不同升级路径抵达同一版，新表和索引都建好了，但旧客户端的业务数据变了。**这个工作台帮你在发布前指出：哪一代客户端、哪一步、哪条断言失败。**

面向维护桌面软件和离线应用的开发者。你提供自己审过的 SQL、静止的合成样本，以及能独立核对业务数据的命名断言；工具在每份样本的独立副本上重放，输出可直接打开的无服务器 HTML 工作台和同一份 JSON 证据。它不生成迁移、不接管部署，也不把 SQLite 连接指向源库。

## 复现：先看到真实失败，再看修复

需要 Python 3.11+；自带案例用到 SQLite 3.35+ 的 DROP COLUMN。建议在虚拟环境中运行，安装后演练和浏览报告都不需要网络。

```sh
python -m pip install https://github.com/Master-626/sqlite-rehearsal-studio/releases/download/v0.1.0/sqlite_rehearsal_studio-0.1.0-py3-none-any.whl
sqlite-rehearsal-demo --out fleet
sqlite-rehearsal-studio plan fleet/matrix-regression.json
sqlite-rehearsal-studio run fleet/matrix-regression.json --json failed.json --html failed.html
```

最后一条**预期退出码为 1**。打开 `failed.html`，展开 `depot-v1`：两段 SQL 都完成了，但旧版中没有工时记录的工单被补成零。用独立工时单核对时，`minutes-match-independent-slips` 预期 **0** 条不一致，实际 **1** 条。同一套脚本和断言在 `handset-v2` 上通过。

```sh
sqlite-rehearsal-studio run fleet/matrix-good.json --json fixed.json --html fixed.html
sqlite-rehearsal-studio run fleet/matrix-good.json --json repeat.json
sqlite-rehearsal-studio compare fixed.json repeat.json
sqlite-rehearsal-studio compare failed.json fixed.json --json delta.json
```

修正版保留未知工时。两条路线分别通过四条业务断言，最终结构指纹一致。两次修正版证据相同，比较退出 0；故障版与修复版证据不同，比较退出 1，并列出具体差异。输出一律不覆盖已有文件。另有 `matrix-constraint.json`：旧工单允许多张工时单，错误的唯一索引会在第 4 条语句、第 9 行失败。

[![真实工作台：断言与结构变更详情](docs/media/detail.png)](https://master-626.github.io/sqlite-rehearsal-studio/field-regression.html)

### 在自己的项目里用

从生成的 `fleet/matrix-good.json` 起步：每个样本写明标识、相对路径和实际 `user_version`；每条迁移边写明起止版本和本地 SQL 路径；每条断言用独立依据返回一个标量及预期值。每个起始版本至多一条向前的边，所有样本必须能走到目标版本。单条路线遇错停止，其他路线继续。即使单库都通过，多个成功样本的最终结构未收敛也会让整个矩阵失败。

| 命令 | 用途 |
| --- | --- |
| `plan 清单 [--baseline ID]... [--json plan.json]` | 不打开数据库，列出路线、语句数和脚本指纹。 |
| `run 清单 --json result.json [--baseline ID]... [--html report.html] [--timeout 秒]` | 每个样本用独立临时文件重放；每条路线默认 30 秒协作式时间预算。 |
| `report result.json --html report.html` | 只读证据重建 HTML，不需要 SQL 或数据库。 |
| `compare before.json after.json [--json delta.json]` | 按样本、断言标识比较证据；不是全库逐行比较。 |

返回码：0 为成功、通过或相同；1 为完成演练但失败，或两份证据不同；2 为参数、输入或输出错误。使用源码可运行 `python -m sqlite_rehearsal`。

### 只复查指定客户端

使用可重复的 `--baseline ID` 选择一个或多个样本，无需修改清单：

```sh
sqlite-rehearsal-studio plan fleet/matrix-good.json --baseline depot-v1
sqlite-rehearsal-studio run fleet/matrix-good.json --baseline depot-v1 --json depot.json --html depot.html
sqlite-rehearsal-studio run fleet/matrix-good.json --baseline depot-v1 --baseline handset-v2 --json selected.json
```

ID 精确匹配并区分大小写；重复指定只运行一次，顺序遵循清单。未知 ID 返回输入错误（退出码 2）。完整清单中的路径、迁移脚本与升级路线仍全部校验，随后只捕获并演练所选数据库。计划保留完整迁移清单，计划指纹纳入所选样本列表；显式选择全部样本时，计划与证据均与默认运行一致。

矩阵结论和结构收敛仅覆盖所选样本。只有一个成功样本时，收敛状态为 `insufficient`，因为缺少第二份结构用于比较。发布前审查完整矩阵时省略筛选参数。筛选结果仍使用 v1 证据格式，可继续交给 `report` 与 `compare`。

Python API 支持同样的筛选：`baseline_ids` 为非空的 ID 可迭代对象；省略或传入 `None` 表示全部样本。

```python
from sqlite_rehearsal.engine import plan, rehearse

selected = plan("fleet/matrix-good.json", baseline_ids=["depot-v1"])
evidence = rehearse("fleet/matrix-good.json", baseline_ids=["depot-v1"], timeout_seconds=30)
```

### 源库、信任与大表边界

- **先停写。** 只按字节读取源主文件及 WAL，在私有目录重建共享内存索引并备份；有非空回滚日志时拒绝。在运行中的主库上顺序复制文件不是原子快照。需要在线采样时，请由数据库所有者先提供一致的导出或文件系统快照。
- **只用可信本地输入。** SQLite 授权回调、防止跨库写入等措施不是隔离沙箱。不接受互联网上的不可信 SQL。工具不修复源库、不做生产回滚。
- **不要把“已回滚”当作全库等价证明。** 核验的是候选副本的事务状态、结构和版本。断言覆盖到哪些业务语义，由项目维护者决定。
- **大表看工作量，不只看行数。** 逐样本运行；临时空间要容纳捕获副本、候选库和日志、索引等 SQLite 临时数据。断言和建索引可能触发全表扫描，超时不是进程硬配额。[测量记录](docs/performance.md)。
- **证据不自动脱敏。** 至少含对象名、DDL、断言值和指纹；不要直接发布真实用户证据。这里的样例、截图、视频全部来自合成数据。

### 开发与验证

在源码目录和虚拟环境中安装固定版本的开发工具，然后运行 lint 与测试：

```sh
python -m pip install setuptools==80.9.0 wheel==0.45.1 ruff==0.14.10 pytest==8.4.2
python -m ruff check .
python -m pytest
```

Pytest 已配置从 `src/` 导入包，无需先安装本项目。测试在临时目录生成合成数据库，可离线运行；运行时仍仅依赖 Python 标准库。

继续检查可复现构建及安装后的命令入口：

```sh
python scripts/build_wheel.py --out dist
python -m pip install --force-reinstall --no-index --no-deps --find-links=dist sqlite-rehearsal-studio==0.1.0
python -m unittest discover -s tests -v
python scripts/installed_smoke.py
```

构建脚本在两份全新目录中使用固定时间戳，要求两次 wheel 完全一致；输出不覆盖已有文件，重复构建请使用新的输出目录。CI 在 push 与 pull request 上运行 Ruff、pytest、原有 unittest、构建及安装包验收，保留 Linux、Windows、macOS 矩阵。

[架构与限制](docs/architecture.md) · [证据协议](docs/protocol.md) · [具体验收命令](CONTRIBUTING.md) · [调研与差异](docs/research.md) · [公开 CI](https://github.com/Master-626/sqlite-rehearsal-studio/actions/workflows/verify.yml)。AI 辅助开发；实现、样例和演示素材为本项目原创。[MIT 许可证](LICENSE)。
