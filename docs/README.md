# Ruopu 文档

> 版本基线：v0.2.0。文档与代码同仓维护；项目规模类数字由 `node scripts/gen_facts.mjs` 生成（见 [project-facts.md](project-facts.md)）。

## 项目主站

| 入口 | 用途 |
| --- | --- |
| [GitHub 主站](https://github.com/zhangzhe0707/ruopu) | 代码主仓、Issue、Pull Request、安全报告、CI |
| [项目官网](https://zhangzhe0707.github.io/ruopu/) | 能力、架构、部署与许可概览，文档门户 |
| [Gitee 镜像](https://gitee.com/zhagnzhe0707/Ruopu-ai) | 国内访问镜像（不处理 issue / PR） |
| [COMMERCIAL.md](../COMMERCIAL.md) | 开源核心 + 商业版双许可说明 |
| [CLA.md](../CLA.md) | 外部贡献者许可协议 |

## 文档地图

| 文档 | 讲什么 | 什么时候读 |
| --- | --- | --- |
| [../README.md](../README.md) | 项目定位、特性、5 分钟启动 | 第一次接触 |
| [architecture.md](architecture.md) | 架构、分层、关键设计取舍 | 评估 / 二次开发前 |
| [design-system.md](design-system.md) | 设计系统（OpenDesign · IBM 参考）与令牌口径 | 改界面前 |
| [deployment.md](deployment.md) | 私有化与离线安装、目标机要求、内网模型接法 | 准备部署时 |
| [configuration.md](configuration.md) | 环境变量清单与默认值 | 改配置时 |
| [security.md](security.md) | 租户隔离、认证、密钥、RLS、审计 | 安全评审 / 上线前 |
| [operations.md](operations.md) | 备份恢复、故障处置、回滚、升级 | 上线后日常运维 |
| [development.md](development.md) | 本地开发、测试、CI 门禁、黄金用例 | 提交代码前 |
| [api.md](api.md) | 接口约定与分组 | 集成开发 |
| [fde.md](fde.md) | FDE 实施部署平台：六阶段台账、CLI、部署引擎 | 做客户交付时 |
| [project-facts.md](project-facts.md) | 工程事实（表数、接口数、页面数，脚本生成） | 需要引用规模数字时 |
| [user-guide/README.md](user-guide/README.md) | 面向终端用户的 12 篇使用手册 | 产品使用 |

## 按角色阅读

- **第一次接触**：根 README → [architecture.md](architecture.md) → [deployment.md](deployment.md)
- **平台运维**：[deployment.md](deployment.md) → [operations.md](operations.md) → [security.md](security.md)
- **二次开发**：[development.md](development.md) → [architecture.md](architecture.md) → [api.md](api.md)
- **实施交付**：[deployment.md](deployment.md) → [fde.md](fde.md) → [operations.md](operations.md)

## 约定

- 文档里的命令默认在仓库根执行；
- 「实测」数字以 [project-facts.md](project-facts.md) 与黄金用例结果为准，不手写；
- 私有化形态（`private`）默认不暴露 `/api/docs`，需要时设 `API_DOCS_ENABLED=1`；
- 内部过程文档、验收证据与演练脚本不随公开仓库发布。
