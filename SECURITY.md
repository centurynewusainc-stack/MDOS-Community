# Security · 安全说明

Use an isolated development database and synthetic files. The API can register users, write files, update records and resume jobs. Keep listeners on loopback. Do not use production credentials, cloud mailboxes or shared volumes. Review the effective database target before any migration. The development setup has had no independent production security assessment.

Never put real documents, invitations, tokens, authentication codes, encryption keys, provider responses, database exports or unredacted logs in a public issue. If GitHub offers private vulnerability reporting under the repository's Security tab, use it. Otherwise request a private contact channel without disclosing the vulnerability. Rotate any exposed credentials.

请使用独立的开发数据库和虚构文件。API 可以注册用户、写文件、更新记录和恢复任务。服务只应监听回环地址。请勿使用生产凭据、真实云端邮箱或共享数据卷。迁移前确认生效的目标数据库。此开发版本尚未经过面向生产环境的独立安全评估。

请勿在公开 Issue 中提供真实文档、邀请、令牌、验证码、加密密钥、模型返回、数据库导出或未经脱敏的日志。若仓库 Security 页面提供私密漏洞报告入口，请使用该功能。否则请先联系维护者索取私密沟通渠道，避免公开漏洞细节。已经暴露的凭据请及时轮换。
