# Ruopu 项目官网

本目录是 Ruopu 的项目官网，使用 GitHub Pages 托管，不依赖外部 CDN 或构建工具。

## 页面

| 文件 | 内容 |
| --- | --- |
| `index.html` | 首页：定位、能力、架构、部署、FDE、双许可与社区入口 |
| `docs.html` | 文档门户：按主题索引 GitHub / Gitee 文档，支持前端筛选 |
| `license.html` | 开源核心 + 商业版双许可、边界、FAQ 与商业咨询入口 |
| `404.html` | 404 页面 |
| `assets/site.css`、`assets/site.js` | 样式与交互（主题切换、移动导航、代码复制、文档筛选） |
| `assets/og.png` | Open Graph 预览图（1200×630） |

## 本地预览

```bash
cd site
python -m http.server 5188 --bind 127.0.0.1
```

打开 <http://127.0.0.1:5188/>。

## 部署

`main`/`master` 分支上修改 `site/` 后，GitHub Actions 的 `pages` 工作流会自动部署到
<https://zhangzhe0707.github.io/ruopu/>。工作流文件：`.github/workflows/pages.yml`。

首次启用需要在 GitHub 仓库 Settings → Pages 中把 Source 设为 **GitHub Actions**；
工作流中的 `configure-pages` 会尝试自动启用。

## 约定

- 站点根路径是子路径 `/ruopu/`，所有站内链接使用相对路径；
- 不引入外部 CDN、统计脚本或第三方字体；
- 文档正文不复制到站点，统一链接到 GitHub 主站（Gitee 镜像附后）；
- 新增页面时同步更新 `sitemap.xml` 与 `site/README.md`。
