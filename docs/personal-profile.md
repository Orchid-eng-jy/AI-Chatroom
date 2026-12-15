# 模块技术说明书

## 1. 模块基本信息

- 模块名称：个人资料与头像管理
- 对应任务编号：M7；个人资料与头像为独立拓展功能
- 负责人：待填写
- 模块功能：允许登录用户设置和持久化昵称、简介、预设头像或本地上传头像，并在聊天气泡、历史消息、私聊和成员列表中展示资料。
- 开发语言与依赖：Python、Tkinter、SQLite、Pillow。
- 对外接口：`user.profile.get`、`user.profile.update`。
- 依赖模块：M1 TCP、M2 用户与消息路由、M3 GUI、M4 数据库。

## 2. 模块整体设计

### M7-01 · 信息内容与需求依据

个人资料功能解决成员身份难以辨认、聊天头像缺少个性、个人介绍无法持久保存的问题。目标用户是所有已登录用户：

- 可修改聊天展示昵称、个人简介、预设头像或本地上传头像。
- 普通聊天气泡、私聊、成员列表和历史消息展示最新资料。
- 匿名群聊继续隐藏真实头像和简介，只展示当天匿名昵称。
- 聊天头像和成员头像可点击；本人进入可编辑资料，其他用户进入只读资料弹窗。

该功能依赖 M1 TCP 传输、M2 用户资料路由、M3 客户端 GUI、M4 SQLite 数据持久化。

### M7-02 · 数据结构与实现机制

`users` 表新增字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| `display_name` | TEXT | 聊天展示昵称，长度 1～24 |
| `bio` | TEXT | 个人简介，长度最多 200 |
| `avatar_type` | TEXT | `preset` 或 `upload` |
| `avatar_key` | TEXT | 预设头像编号 `avatar_1` 至 `avatar_12` |
| `avatar_data` | TEXT | 上传头像的 PNG Base64 数据 |

数据库启动时检查并补齐缺失列，不要求重新建库。旧用户会把现有登录用户名初始化为昵称。

## 3. 功能流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant C as Tkinter 客户端
    participant S as 服务端
    participant D as SQLite
    U->>C: 点击个人资料
    C->>S: user.profile.get
    S->>D: 查询用户资料
    D-->>S: 昵称、简介、头像
    S-->>C: user.profile
    U->>C: 修改资料并保存
    C->>S: user.profile.update
    S->>D: 参数校验并更新资料
    D-->>S: 最新资料
    S-->>C: system.success(profile.update)
    C->>C: 更新侧栏和后续聊天头像
```

头像上传流程：

1. 使用系统文件选择框选择 PNG/JPG。
2. Pillow 缩放到最大 256×256，并转换为 RGB PNG。
3. 转为 Base64 后发送给服务端。
4. 服务端限制 Base64 长度约 450000 字符，并限制昵称和简介长度。
5. 聊天、历史和私聊使用最新资料生成头像和昵称。

## 4. 协议

请求：

```json
{
  "version": 1,
  "type": "user.profile.update",
  "request_id": "req-profile-001",
  "payload": {
    "display_name": "阿丽斯",
    "bio": "喜欢聊天和测试",
    "avatar_type": "preset",
    "avatar_key": "avatar_4",
    "avatar_data": ""
  }
}
```

成功响应：

```json
{
  "type": "system.success",
  "payload": {
    "action": "profile.update",
    "user": {
      "user_id": "u_...",
      "username": "alice",
      "display_name": "阿丽斯",
      "bio": "喜欢聊天和测试",
      "avatar_type": "preset",
      "avatar_key": "avatar_4",
      "avatar_data": ""
    }
  }
}
```

## 5. 聊天展示

- 普通群聊和私聊气泡显示用户昵称和头像。
- 历史消息查询重新读取用户资料字段，因此资料更新后后续历史展示使用最新资料。
- 匿名群消息只展示每天分配的匿名昵称，不展示真实头像或简介。
- Agent 回复使用 Agent 专用头像，不读取普通用户资料。
- 聊天气泡中的其他用户头像和右侧成员列表头像可点击，打开只读资料弹窗。
- 个人资料弹窗中的头像和简介来自目标用户的公开资料；匿名昵称不提供资料入口。

## 6. 关键代码

| 文件 | 函数 | 功能 |
|---|---|---|
| `member_b/database.py` | `update_user_profile()` | 校验并持久化资料 |
| `member_b/database.py` | `get_user_by_id()`、`list_users()` | 返回资料及在线用户资料 |
| `member_b/user_service.py` | `authenticate()`、`register()` | 登录和注册时加载资料 |
| `member_b/message_service.py` | `user.profile.get/update` | 资料查询和更新 |
| `client/app.py` | `open_profile()`、`show_profile_dialog()` | 资料弹窗与提交 |
| `client/app.py` | `encode_avatar_file()`、`avatar_photo_for_message()` | 上传压缩和聊天头像展示 |
| `client/wire.py` | `user_info()`、`history_message()` | 协议资料映射 |

## 7. M7-03 效果验证与限制

正常测试：

| 编号 | 操作 | 预期结果 |
|---|---|---|
| P-N01 | 修改昵称和简介并保存 | 重启客户端或登录后资料仍保持 |
| P-N02 |选择预设头像并发送消息 | 本人及其他客户端看到新头像 |
| P-N03 |上传 PNG/JPG | 图片压缩为 256×256 内的 PNG 并持久化 |
| P-N04 |点击本人聊天头像 | 打开可编辑资料弹窗 |
| P-N05 |点击其他用户聊天头像或成员头像 | 打开只读资料弹窗 |
| P-N06 |匿名发送后点击头像 | 匿名头像不可进入真实资料 |

异常测试：

| 编号 | 操作 | 预期结果 |
|---|---|---|
| P-E01 |昵称为空或超过 24 字 | 客户端和服务端拒绝保存 |
| P-E02 |简介超过 200 字 | 返回长度错误，不更新资料 |
| P-E03 |上传超大或非法图片 | 显示处理失败，不提交头像 |
| P-E04 |伪造目标资料并请求更新 | 服务端只能更新登录用户资料 |

验证：资料跨数据库重启保持、昵称和简介长度校验、预设头像持久化、三客户端聊天展示及历史加载。

当前限制：
- 上传头像仅处理 PNG/JPG，不保存原始分辨率和 EXIF。
- 本地头像直接放进 JSON 报文，不使用独立静态文件服务器。
- 简介暂不支持富文本。
- 资料更新不会立即推送给已打开的会话历史缓存，下一条聊天或刷新历史会读取最新资料。
