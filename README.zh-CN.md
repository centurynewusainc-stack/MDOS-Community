# MDOS Community

**[English](README.md)** · [参与贡献](CONTRIBUTING.md) · [讨论与任务](https://github.com/centurynewusainc-stack/MDOS-Community/issues) · [第三方致谢](THIRD_PARTY_NOTICES.md)

MDOS 是面向小团队的 AI 工作助手。它把原始资料、行动建议、决策依据和后续结果联系起来，方便团队回头核对。这个实验性版本公开了 **Web 工作区和 Python API**，界面以简体中文为主。

举个例子，供应商在第二份交付说明里改了日期。你可以把两个版本放进知识库，找到变化的原文，记录团队采用哪个日期，再把确认过的跟进建议转成任务草稿。等货物到达后，回到原来的决策记录补上实际结果。我们尤其希望和贡献者一起打磨这条从证据到复盘的路径。

## 已有能力与边界

| 模块 | 可以探索的内容 | 当前限制 |
| --- | --- | --- |
| 知识库 | 上传、解析、阅读、检索、批注，查看文档版本并定位引用来源 | 索引依赖 Qdrant。解析效果会受文件格式和排版影响 |
| 工作助手 | 查看每日简报、核对证据、处理候选事项、生成任务草稿 | 生成式能力需要可用模型。示例配置关闭自动准备和定时提醒 |
| 记忆与决策 | 确认候选事实、比较不同证据、记录假设、复盘结果 | 建议需要人工判断，尚无公开准确率基准 |
| 协作 | 工作区、成员角色、项目、任务、评论和工作流历史 | 面向开发环境，不包含托管平台或商业计费设施 |
| 外部连接 | 保留模型、授权资料源和连续输入的接口 | 邮件、日历及桌面能力有实验开关或额外依赖。此版不含原生应用、macOS 桥接、部署脚本或既有数据库 |

数据库结构与代码版本一致时，API 会尝试恢复未完成的资料处理任务，并运行云端资料源调度循环。请只使用独立的空白开发库，不要连接真实业务资料源。旧版 CalDAV 路径还需要标准安装之外的依赖。

新工作区默认关闭模型执行。代码区分本地模型、云端模式与内容访问策略。没有模型密钥时可使用本地哈希索引，其检索特性与训练得到的向量模型不同。启用云端服务后，选中的内容可能被发送至服务商。建议先用虚构资料，密钥始终留在本机。

## 先跑测试

建议使用 Python 3.11、Node.js 22.23 和 npm 10。以下命令适用于 POSIX 终端。安装依赖需要访问软件仓库。安装完成后，运行这些测试无需 PostgreSQL、Redis、Qdrant 或模型账号。

```sh
git clone https://github.com/centurynewusainc-stack/MDOS-Community.git
cd MDOS-Community
cd backend
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run_tests.py
cd ../mainos
npm ci
npm run check
npm test
npm run build:dev
```

后端测试在临时工作目录中使用合成样例和一次性 SQLite 数据，禁止网络连接，同时验证迁移关系并生成 OpenAPI 结构。前端测试覆盖逻辑、接口约定和组件渲染。实际 PostgreSQL 迁移、原生应用与外部服务联调仍需单独验证。

## 在本地体验 Web 工作区

1. 单独准备一个名为 `mdos_community` 的**全新空白 PostgreSQL 开发库**，以及独立的本地 Redis 和 Qdrant。示例端口依次为 5432、6379、6333。建议使用只拥有这个开发库权限的角色。所有服务只监听回环地址。
2. 从仓库根目录开始，生成本地配置。下面的命令会拒绝覆盖已有文件，将两条随机密钥直接写入 `backend/.env`。保留已保存的设置时，也要妥善保管对应的加密密钥。

```sh
cd backend
(
  umask 077
  .venv/bin/python - <<'PY'
from pathlib import Path
from secrets import token_urlsafe
with Path(".env").open("x", encoding="utf-8") as out:
    out.write(Path(".env.example").read_text(encoding="utf-8"))
    for name in ("SECRET_KEY", "SETTINGS_ENCRYPTION_KEY"):
        out.write(f"{name}={token_urlsafe(48)}\n")
PY
)
```

3. 按本机 PostgreSQL 的认证方式，在 Git 已忽略的 `backend/.env` 里填入开发库角色等必要信息。**迁移前核对目标。** Alembic 会写入实际生效的 `DATABASE_URL`。进程中导出的数据库地址、Redis 和 Qdrant 地址、签名密钥及第三方密钥，优先级都高于配置文件。下面的命令在 `backend/` 目录运行，清除继承的环境配置，并限制首次迁移只能访问示例中的本机开发库。

```sh
env -i HOME="$HOME" PATH="$PATH" .venv/bin/python - <<'PY'
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from app.config import settings
url = make_url(settings.DATABASE_URL)
if (url.drivername, url.host, url.port, url.database) != ("postgresql+asyncpg", "127.0.0.1", 5432, "mdos_community") or url.query:
    raise SystemExit("Expected the isolated local mdos_community database")
command.upgrade(Config("alembic.ini"), "head")
PY
env -i HOME="$HOME" PATH="$PATH" .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

4. 另开一个终端，从仓库根目录启动前端。Vite 会将 `/api` 请求转发给本地 API。

```sh
cd mainos
env -i HOME="$HOME" PATH="$PATH" npm run dev
```

5. 检查 [API 存活状态](http://127.0.0.1:8000/health/live) 和 [依赖就绪状态](http://127.0.0.1:8000/health/ready)。首次使用时，在 [本地 API 控制台](http://127.0.0.1:8000/docs) 调用一次 `POST /api/v1/auth/register`，填写测试邮箱、独立密码、姓名和可选的工作区名称。请勿分享响应中的访问令牌。随后在 [工作区登录页](http://127.0.0.1:8080/login/) 使用相同邮箱和密码登录。登录页也支持接受邀请。

初次体验可以先上传两份围绕同一决策的虚构文本，检索其中一个细节、核对原文，再记录一条判断依据。需要模型的步骤可以暂时跳过。请勿将此开发环境直接开放到公网。

## 可以从哪里参与

- 给 [文档解析](backend/app/services/document_processor.py) 和 [检索](backend/app/services/rag_service.py) 增加重复资料、版本变化、相互矛盾的证据样例。
- 在 [工作助手](backend/app/services/work_secretary_service.py) 和 [界面组件](mainos/src/components) 中解释建议为什么过期、为什么无法访问原文、模型为什么暂不可用。
- 为 [API](backend/app/api/v1) 和 [迁移脚本](backend/migrations) 增加一次性 PostgreSQL 环境下的集成验证。也欢迎参与英文界面和键盘操作改进。

首次贡献可以先看 [双语参与指南](CONTRIBUTING.md)。发报告之前请阅读 [安全说明](SECURITY.md)。

## 致谢与许可

感谢 FastAPI、SQLAlchemy、Alembic、MarkItDown、Qdrant、React、TanStack、Tiptap、Tailwind CSS、shadcn/ui、Radix、Lucide、Vite、Lovable 构建工具、Unicode CLDR，以及 [第三方致谢清单](THIRD_PARTY_NOTICES.md) 所列项目的维护者。

MDOS 原创部分采用 [MIT 许可](LICENSE)。随仓库分发的上游组件及数据保留 [各自的许可](LICENSES)。
