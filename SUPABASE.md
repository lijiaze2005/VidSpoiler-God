# Supabase 接入说明

目标：客户端直接使用 Supabase Auth/PostgREST；本地 Django 管理后台连接同一个
Supabase Postgres，并通过 Supabase Auth Admin API 封禁用户、重置密码和调整额度。
不需要公网 Django 服务器。

## 1. 创建 Supabase 项目

1. 在 <https://supabase.com/> 创建项目。
2. 进入 **Authentication → Providers**：
   - 开启 **Email**。
   - 关闭 **Confirm email**（客户端使用合成的 `手机号@vtw.local` 邮箱，不接收邮件）。
   - 不需要开启 Phone provider，也不会发短信。
3. 进入 **SQL Editor**，执行 [0001_init.sql](supabase/migrations/0001_init.sql)。

这个脚本会创建 `profiles`、`cloud_documents`、`cloud_summaries`、`sync_logs`，
以及注册触发器、RLS 策略、`sync_push`/`spend_minutes` 等函数。

## 2. 填写客户端环境变量

把根目录 `.env.local` 里的两项填上：

```env
VTW_SUPABASE_URL=https://<project-ref>.supabase.co
VTW_SUPABASE_ANON_KEY=<anon public key>
```

`anon key` 可以公开；不要在这里填 `service_role`。

## 3. 填写本地 Django 环境变量

编辑 `server/.env`：

```env
VTW_SERVER_SECRET_KEY=<随机长字符串>
VTW_SERVER_DEBUG=true
VTW_SERVER_ALLOWED_HOSTS=127.0.0.1,localhost

# Supabase → Project Settings → Database → Connection string → Session pooler
VTW_SERVER_DATABASE_URL=postgresql://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres?sslmode=require
VTW_SERVER_DB_SSLMODE=require

# Supabase → Project Settings → API
VTW_SUPABASE_URL=https://<project-ref>.supabase.co
VTW_SUPABASE_SERVICE_ROLE_KEY=<service_role key>
```

用 **Session Pooler** 的 5432 端口，不要用 Transaction Pooler 的 6543 端口；
Django 后台、迁移和会话更适合 Session Pooler。连接串里的密码特殊字符要 URL 编码。

## 4. 安装依赖并初始化 Django

```powershell
cd server
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py createsuperuser
```

`migrate` 只创建 Django 自己的管理员账号/会话表；`profiles` 和云端业务表由
`0001_init.sql` 创建，Django 以 `managed=False` 方式管理它们。

启动本地后台：

```powershell
.\.venv\Scripts\python manage.py runserver 127.0.0.1:8000
```

打开 <http://127.0.0.1:8000/admin/>。

## 5. 启动客户端

```powershell
cd backend
.\.venv\Scripts\python -m uvicorn app.main:app --reload --port 8765
```

打开客户端后注册一个手机号。客户端实际会用
`sha256(手机号)@vtw.local` 作为 Supabase Auth 邮箱；用户界面只显示手机号。
注册成功后，本地 Django 后台的「用户（Supabase）」里就能看到这个账号。

## 6. 后台能做什么

- **用户（Supabase）**：查看手机号、昵称、启用状态、额度、已用时长。
- **额度动作**：开通无限、设为 60 分钟、关闭额度、清零已用时长。
- **封禁**：调用 Supabase Admin API，并把 `profiles.is_active=false`；RLS 会立即拒绝该账号的云端读写。
- **重置密码**：把密码改为初始密码 `12345678`，并标记「管理员已重置」。
- **强制下线**：调用 Supabase Admin API 的 logout 端点（旧版 API 没有该端点时忽略）。
- **云端文案 / 总结稿 / 同步记录**：只读查看。

`service_role key` 只存在于本地 `server/.env`，不会进入客户端、日志或 Git。

## 7. 测试

```powershell
cd server
.\.venv\Scripts\python -m pytest -q
```

测试使用 `config.settings_test`，始终走本地 SQLite，不会在 Supabase 上建测试库。

## 8. 现有 SQLite 数据

这次改造默认 Supabase 从空库开始。现有本机 Django SQLite 里的旧云端副本不会自动
迁移；如果需要，可以再写一个导出/导入脚本，把旧表按手机号映射到 Supabase Auth
用户，再写入新表。
