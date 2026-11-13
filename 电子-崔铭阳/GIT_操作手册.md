# Git 协作说明

> 仓库：https://github.com/725lizi/paper-book ｜ 账号：`miang26` ｜ 个人分支：`feature/cui` ｜ 目录：`电子-崔铭阳/`
> 原则：只修改自己的目录，不覆盖他人文件，不提交密钥与运行日志。

## 一、当前状态

| 项 | 状态 |
|---|---|
| 本地仓库 | 已克隆至工作区 `paper-book/` |
| 分支 | `feature/cui`（从 `main` 拉出） |
| 提交 | 已提交（哈希见 `git log -1`） |
| 推送 / PR | 待执行（`git push` + 网页发起 Pull Request） |

## 二、首次准备

1. 接受仓库邀请（GitHub 通知或邮件中的 Accept invitation）。
2. 配置提交身份（本仓库已配置，只需一次）：

```bash
git config user.name "miang26"
git config user.email "<GitHub 邮箱>"
```

3. 克隆并创建分支：

```bash
cd /e/ds
git clone https://github.com/725lizi/paper-book.git
cd paper-book
git checkout -b feature/cui
```

4. 确认目录：

```bash
ls
```

## 三、日常同步

```bash
cd /e/ds/paper-book
git checkout main
git pull origin main
git checkout feature/cui
git merge main
```

出现冲突时不要强制覆盖：先用 `git status` 查看冲突文件，再与相关同学确认后处理。

## 四、提交与 PR

```bash
cd /e/ds/paper-book
git add 电子-崔铭阳/
git status --short
git commit -m "崔铭阳：M0 设备侧交付（探针/埋点/降级/联调/部署）"
git push -u origin feature/cui
```

推送后在仓库网页发起 Pull Request（`feature/cui` → `main`），说明文字使用 `PR_说明.md`。

## 五、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `Repository not found` | 未接受邀请 / 账号不符 / 未登录 | 接受邀请并确认登录账号为 `miang26` |
| 频繁要求输入密码 | 未配置凭据管理器 | 安装 Git Credential Manager 或使用 PAT，切勿把令牌写入命令历史 |
| 中文文件名显示乱码 | `core.quotepath` 设置 | `git config --global core.quotepath false`（仅影响显示） |
| 整文件 diff | 换行符差异 | 本包已配置 `.gitattributes`，不要全仓格式化 |
| 提交后发现包含日志 | `.gitignore` 未覆盖 | 本包已排除 `logs/`；若误提交，`git rm -r --cached logs` 后重新提交 |

## 六、安全与合规

- 不提交 `deploy/.env`、API Key、日志中的用户数据；
- 不使用 `git push --force`，不删除他人文件；
- 视频、模型权重等大文件不入库，放在对象存储并在文档中注明链接。
