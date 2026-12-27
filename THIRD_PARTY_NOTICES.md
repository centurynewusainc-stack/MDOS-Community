# Third-party notices · 第三方致谢与许可

The [project license](LICENSE) applies to original MDOS contributions. Retain the following upstream notices with their respective code or data. Dependencies installed separately remain under their own terms.

[项目许可](LICENSE) 适用于 MDOS 原创部分。分发下列组件或数据时请保留相应的上游声明。单独安装的软件包使用各自的许可。

| Included material · 随仓库分发 | Upstream · 上游 | Notice · 许可 |
| --- | --- | --- |
| UI primitives and helper patterns in [mainos/src/components/ui](mainos/src/components/ui) and related hooks · 基础界面组件与辅助函数 | [shadcn/ui](https://github.com/shadcn-ui/ui/blob/main/LICENSE.md) | Copyright (c) 2023 shadcn · [MIT](LICENSES/shadcn-MIT.txt) |
| [Default Windows to IANA time zone mappings](backend/app/services/cldr_windows_zones.py), territory 001 · 默认时区映射 | [Unicode CLDR 46.1](https://github.com/unicode-org/cldr/blob/release-46-1/common/supplemental/windowsZones.xml) · [License source](https://github.com/unicode-org/cldr/blob/release-46-1/LICENSE) | Copyright © 2004-2024 Unicode, Inc. · [Unicode License v3](LICENSES/Unicode-3.0.txt) |

## Tools and dependencies · 工具与依赖

Thank you to the maintainers of the following projects. The lists below highlight the main building blocks. The linked manifests contain the direct dependency declarations and the npm lockfile includes the resolved web dependency tree.

感谢下列项目的维护者。以下列出主要的技术依赖。完整的直接依赖以清单为准，npm 锁文件还记录了前端解析后的依赖树。

- [Backend requirements](backend/requirements.txt) · FastAPI, Uvicorn, SQLAlchemy, asyncpg, Alembic, Pydantic, Redis, Qdrant, HTTPX, Boto3, Celery, Passlib, bcrypt, python-jose, PyOTP and the Python community.
- [Document and model integrations](backend/requirements.txt) · Microsoft MarkItDown, pypdf, python-docx, python-pptx, openpyxl, Markdown, Beautiful Soup, LangChain, OpenAI and Anthropic SDKs.
- [Web dependencies](mainos/package.json) · React, TanStack Start, Router and Query, Tiptap, Radix UI, Lucide, Tailwind CSS, Sonner, React Hook Form and Zod.
- [Web lockfile](mainos/package-lock.json) · TypeScript, Vite, the Lovable TanStack build preset, ESLint, Prettier, jsdom and transitive packages. TanStack Router generates the route tree. Alembic supplies migration scaffolding.

Service names identify optional integrations. No provider accounts, model weights, hosted services, service trademarks or licenses to third-party user content are supplied.

服务名称用于标明可选集成。仓库不提供服务商账号、模型权重、托管服务、商标授权或第三方用户内容的使用授权。
