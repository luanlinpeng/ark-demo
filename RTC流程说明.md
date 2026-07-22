# 项目 RTC 流程说明

本文档用于梳理项目中 RTC 的整体调用链路、前端负责内容、服务端负责内容，以及涉及的核心代码位置，便于快速理解和排查问题。

## 1. 总体流程

项目的 RTC/AIGC 主链路可以概括为：

1. 前端进入主页面后，请求服务端 `/getScenes`。
2. 服务端读取场景配置，返回场景信息、RTC 进房信息和 Token。
3. 前端根据场景配置展示 UI，并在用户点击“通话”后进入房间。
4. 前端通过 RTC Web SDK 加入房间，完成麦克风/摄像头/屏幕等设备控制。
5. 前端调用服务端 `/proxy`，由服务端代签并转发 `StartVoiceChat` / `StopVoiceChat` 到火山 RTC OpenAPI。
6. RTC 在会话过程中把用户语音转写、回调到服务端的 LLM 接口。
7. 服务端在回调中执行 RAG 检索与 LLM 流式生成，再把结果以 SSE 流返回给 RTC。
8. RTC/TTS 继续把回答播报给用户，形成完整的 AIGC 对话链路。

### 时序概览

```text
前端启动
  ↓
请求 /getScenes
  ↓
服务端返回 scene + rtc 配置
  ↓
用户点击“通话”
  ↓
前端 join RTC 房间
  ↓
调用 /proxy?Action=StartVoiceChat
  ↓
服务端签名后转发到火山 RTC OpenAPI
  ↓
RTC 语音识别 / 回调 / 大模型生成 / TTS 播报
  ↓
用户结束对话
  ↓
调用 /proxy?Action=StopVoiceChat
  ↓
服务端签名后转发结束任务
```

---

## 2. 前端做了什么

前端主要负责三件事：

- 拉取场景和 RTC 配置
- 通过 RTC Web SDK 加入/离开房间
- 控制音频、视频、屏幕、AIGC 开关等交互

### 2.1 获取场景配置

入口在 `src/pages/MainPage/index.tsx`。

页面加载后会调用 `Apis.Basic.getScenes()`，拿到后端返回的场景列表，并写入 Redux：

- 当前选中的场景 `scene`
- 场景配置表 `sceneConfigMap`
- RTC 配置表 `rtcConfigMap`

核心作用：

- 让前端知道当前可用哪些场景
- 拿到每个场景对应的 `RoomId`、`UserId`、`Token`
- 初始化后续进入房间所需的配置

### 2.2 展示主界面和入口按钮

入口组件在 `src/pages/MainPage/MainArea/index.tsx`，根据是否已加入房间切换：

- 未进房：显示 `Antechamber`
- 已进房：显示 `Room`

`src/pages/MainPage/MainArea/Antechamber/index.tsx` 中的“通话”按钮负责触发加入流程。

### 2.3 加入房间与启动 AIGC

核心逻辑在 `src/lib/useCommon.ts` 的 `useJoin`。

用户点击通话后会执行：

1. `RtcClient.createEngine()` 创建 RTC 引擎
2. `RtcClient.addEventListeners(...)` 绑定事件
3. `RtcClient.joinRoom()` 进入 RTC 房间
4. `RtcClient.getDevices()` 获取设备并申请权限
5. `switchMic()` 打开麦克风并发布音频流
6. `RtcClient.startAgent(sceneId)` 启动 AIGC 对话能力

### 2.4 设备控制

仍然在 `src/lib/useCommon.ts` 中完成：

- `switchMic()`：控制麦克风开关和音频发布
- `switchCamera()`：控制摄像头开关和视频发布
- `switchScreenCapture()`：控制屏幕共享开关

底层能力由 `src/lib/RtcClient.ts` 封装的 RTC SDK 提供。

### 2.5 调用开始/停止对话接口

`src/lib/RtcClient.ts` 中：

- `startAgent(scene)` 会调用 `Apis.VoiceChat.StartVoiceChat({ SceneID: scene })`
- `stopAgent(scene)` 会调用 `Apis.VoiceChat.StopVoiceChat({ SceneID: scene })`

也就是说，前端不会直接调用火山 RTC OpenAPI，而是先请求自己的服务端，由服务端完成签名和转发。

---

## 3. 服务端做了什么

服务端主要负责三类工作：

- 下发场景和 Token
- 代签并转发 RTC OpenAPI
- 处理 LLM 回调和知识库检索

### 3.1 场景下发与 Token 生成

核心接口是 `server_python/main.py` 中的 `/getScenes`。

这个接口会：

1. 读取 `./scenes` 目录下的 JSON 配置
2. 读取每个场景的 `SceneConfig`、`RTCConfig`、`VoiceChat`
3. 如果 `RoomId / UserId / Token` 未配置，则自动生成
4. 使用 `AppId + AppKey + RoomId + UserId` 签发 RTC Token
5. 移除敏感字段 `AppKey`
6. 返回前端可直接消费的场景数组

这一步的意义是：

- 前端可以直接拿到可进房参数
- `AppKey` 不暴露给浏览器
- 场景统一由服务端管理

### 3.2 RTC OpenAPI 代理

核心接口是 `server_python/main.py` 中的 `/proxy`。

它会根据请求里的 `Action` 分支处理：

#### `StartVoiceChat`

- 从场景配置中读取 `VoiceChat`
- 组装请求体
- 检查 `AppId / RoomId / TaskId` 等必要参数
- 使用 `Signer` 生成鉴权头
- 请求火山 RTC OpenAPI

#### `StopVoiceChat`

- 读取当前场景对应的 `AppId / RoomId / TaskId`
- 重新签名并调用火山 RTC OpenAPI
- 结束对话任务

### 3.3 LLM 回调与流式输出

服务端在 `server_python/main.py` 中定义了 `/api/chat_callback`。

当 RTC 把用户发言转成文本后，会调用这个接口。流程如下：

1. 接收 RTC 回调数据
2. 检查最后一条消息是否为用户发言
3. 调用 `rag_service.retrieve(...)` 做知识库检索
4. 调用 `llm_service.chat_stream(...)` 生成回答
5. 将结果封装为 SSE 流返回给 RTC

这部分代码决定了：

- 用户问题如何进入大模型
- 检索到的知识如何影响回答
- 回答如何流式输出给 RTC/TTS

---

## 4. 核心代码位置

### 4.1 前端核心代码

- `src/pages/MainPage/index.tsx`

  - 页面初始化
  - 请求 `/getScenes`
  - 写入场景与 RTC 配置到状态管理

- `src/pages/MainPage/MainArea/index.tsx`

  - 根据是否进房切换页面内容

- `src/pages/MainPage/MainArea/Antechamber/index.tsx`

  - 通话入口按钮
  - 触发加入房间

- `src/lib/useCommon.ts`

  - `useJoin()`：完整进房流程
  - `useLeave()`：退出房间流程
  - `useDeviceState()`：设备控制

- `src/lib/RtcClient.ts`

  - RTC SDK 封装
  - `joinRoom()` / `leaveRoom()`
  - `startAgent()` / `stopAgent()`
  - `startAudioCapture()` / `startVideoCapture()` / `startScreenCapture()`

- `src/app/api.ts`
  - API 路由定义
  - `getScenes` 对应 `/getScenes`
  - `StartVoiceChat` / `StopVoiceChat` 对应 `/proxy`

### 4.2 服务端核心代码

- `server_python/main.py`

  - `/getScenes`
  - `/proxy`
  - `/api/chat_callback`
  - `/debug/chat`
  - `/debug/rag`

- `server_python/token_builder.py`

  - RTC Token 生成

- `server_python/utils.py`

  - 读取配置、校验参数、响应包装、签名相关工具

- `rag_llm_server/main.py`

  - 另一套基于 FastAPI 的服务实现，包含相似的场景下发、代理和回调逻辑

- `rag_llm_server/services/llm_service.py`

  - LLM 调用与流式输出

- `rag_llm_server/services/rag_service.py`

  - 知识库检索

- `rag_llm_server/services/token_build.py`

  - Token 构建逻辑

- `rag_llm_server/services/utils.py`
  - 签名工具

---

## 5. 前端流程详解

### 5.1 初始化流程

前端页面进入后：

1. 触发 `getScenes()`
2. 服务端返回场景配置与 RTC 配置
3. 前端将数据写入 Redux
4. 页面按场景状态渲染 UI

### 5.2 进房流程

用户点击“通话”按钮后：

1. `Antechamber` 触发 `dispatchJoin()`
2. `useJoin()` 里创建 RTC 引擎
3. 注册事件监听
4. 调用 `joinRoom()` 加入 RTC 房间
5. 读取麦克风设备并授权
6. 打开麦克风并发布音频流
7. 调用 `startAgent(sceneId)` 启动 AIGC

### 5.3 离开流程

离开房间时：

1. 关闭麦克风/摄像头/屏幕共享
2. 调用 `stopAgent(sceneId)` 结束 AIGC 任务
3. 调用 `leaveRoom()` 退出 RTC 房间
4. 清理本地状态

---

## 6. 服务端流程详解

### 6.1 `/getScenes`

服务端负责：

- 遍历场景 JSON
- 自动补齐 `RoomId / UserId / Token`
- 生成前端展示所需字段
- 屏蔽 `AppKey`

输出给前端的数据一般包含：

- `scene.id`
- `scene.botName`
- `scene.isInterruptMode`
- `scene.isVision`
- `scene.isScreenMode`
- `scene.isAvatarScene`
- `rtc.AppId`
- `rtc.RoomId`
- `rtc.UserId`
- `rtc.Token`

### 6.2 `/proxy`

服务端负责：

- 校验 `Action`、`Version`、`SceneID`
- 根据场景读取 `VoiceChat`
- 构造 OpenAPI 请求体
- 使用 `Signer` 签名
- 调用火山 RTC OpenAPI
- 返回结果给前端

### 6.3 `/api/chat_callback`

服务端负责：

- 接收 RTC 传来的消息
- 判断是否为用户主动发言
- 检索知识库
- 调用 LLM 流式生成
- 按 SSE 协议返回给 RTC

---

## 7. 相关配置文件

### 场景配置

- `Server/scenes/Custom.json`

这里通常定义：

- `SceneConfig`
- `AccountConfig`
- `RTCConfig`
- `VoiceChat`

它是整个 RTC 流程的配置源头。

### 前端 API 配置

- `src/app/api.ts`

定义了前端请求服务端的接口路径。

---

## 8. 排查 RTC 问题时的优先检查项

1. `getScenes` 是否返回了正确的 `AppId / RoomId / UserId / Token`
2. `RoomId`、`UserId` 和 Token 是否匹配
3. `AppKey` 是否正确，Token 是否签发成功
4. `/proxy` 是否成功调用到了火山 RTC OpenAPI
5. `StartVoiceChat` 的场景 JSON 是否完整
6. `/api/chat_callback` 是否能收到 RTC 回调
7. `rag_service` 和 `llm_service` 是否正常返回
8. 浏览器麦克风/摄像头权限是否已授权

---

## 9. 一句话总结

这个项目的 RTC 链路本质上是：

**前端负责“进房 + 设备 + 交互”，服务端负责“场景 + 签名 + 回调 + LLM 编排”，火山 RTC 负责“音视频、AIGC 和实时对话能力”。**

如果你想继续深入，我也可以把这份文档再补成一版更适合交付的“架构说明图 + 接口表格版”。
