# 项目通话到语音播放流程说明

本文档梳理的是项目中“前端点击通话 → 加入 RTC 房间 → 启动 AIGC 会话 → 生成语音流并播放给前端”的完整链路，并标出每一步的关键代码位置，方便快速理解和排查问题。

## 1. 整体链路概览

从用户点击“通话”开始，整个链路可以拆成 6 段：

1. 前端先从服务端拉取场景配置和 RTC 配置。
2. 用户点击“通话”后，前端初始化 RTC 引擎并加入房间。
3. 前端打开麦克风并开始发布音频流。
4. 前端通过服务端代理接口启动 VoiceChat/AIGC 会话。
5. RTC 平台把用户语音转写后回调服务端，服务端再把问题送入大模型链路。
6. 服务端把大模型回答流式返回给 RTC，RTC 再通过 TTS 生成语音流并播放给前端。

### 一句话版时序

```text
页面加载
  ↓
getScenes 获取场景配置
  ↓
用户点击“通话”
  ↓
createEngine + joinRoom
  ↓
startAudioCapture + publishStream
  ↓
StartVoiceChat 启动智能体
  ↓
ASR 转写用户语音
  ↓
服务端 LLM / RAG 流式生成
  ↓
TTS 合成语音
  ↓
RTC 播放到前端
```

---

## 2. 前端入口：点击“通话”是怎么触发的

### 2.1 入口按钮

通话按钮本身在待机页里，负责接收用户点击。

关键代码：

```12:27:F:/code/ai_agent/ark_aigc_demo/src/pages/MainPage/MainArea/Antechamber/InvokeButton/index.tsx
function InvokeButton(props: IInvokeButtonProps) {
  const { loading, className, ...rest } = props;

  return (
    <div className={`${style.wrapper} ${loading ? '' : style.cursor} ${className}`} {...rest}>
      <div className={style.btn}>
        <img src={CallButtonSVG} alt="call" />
        {loading ? (
          <Loading className={style.icon} />
        ) : (
          <img src={PhoneSVG} className={style.icon} alt="phone" />
        )}
      </div>
      <div className={style.text}>{loading ? '连接中' : '通话'}</div>
    </div>
  );
}
```

### 2.2 点击后触发加入流程

点击按钮后，`Antechamber` 里执行 `handleJoinRoom()`，这一步会先更新界面状态，然后调用 `dispatchJoin()` 开始真正的 RTC 接入。

关键代码：

```11:31:F:/code/ai_agent/ark_aigc_demo/src/pages/MainPage/MainArea/Antechamber/index.tsx
function Antechamber() {
  const dispatch = useDispatch();
  const [joining, dispatchJoin] = useJoin();
  const { isScreenMode, isAvatarScene } = useScene();

  const handleJoinRoom = () => {
    dispatch(updateFullScreen({ isFullScreen: !isMobile() && !isScreenMode && !isAvatarScene })); // 初始化
    dispatch(updateShowSubtitle({ isShowSubtitle: !isAvatarScene }));

    if (!joining) {

      // 开启RTC服务，你进来，Ai进来，开始通话
      dispatchJoin();
    }
  };
```

这里可以把它理解成“通话总开关”：

- UI 切换到房间态
- 启动 RTC 连接流程

---

## 3. 前端如何拿到房间和语音会话所需配置

前端并不是手写房间号、用户 ID、Token，而是先从后端拉场景配置。

### 3.1 API 定义

关键代码：

```1:22:F:/code/ai_agent/ark_aigc_demo/src/app/api.ts
export const BasicAPIs = [
  {
    action: 'getScenes',
    apiPath: '/getScenes',
    method: 'post',
  },
] as const;

export const AigcAPIs = [
  {
    action: 'StartVoiceChat',
    apiPath: '/proxy',
    method: 'post',
  },
  {
    action: 'StopVoiceChat',
    apiPath: '/proxy',
    method: 'post',
  },
] as const;
```

### 3.2 API 挂载

关键代码：

```1:13:F:/code/ai_agent/ark_aigc_demo/src/app/index.ts
import { AigcAPIs, BasicAPIs } from './api';
import { generateAPIs } from './base';

const VoiceChat = generateAPIs(AigcAPIs);
const Basic = generateAPIs(BasicAPIs);

export default {
  VoiceChat,
  Basic,
};
```

### 3.3 服务端生成场景和 RTC 参数

服务端 `/getScenes` 会读取 `Server/scenes/*.json`，并在必要时自动生成 `RoomId`、`UserId` 和 `Token`，再返回给前端。

关键代码：

```39:72:F:/code/ai_agent/ark_aigc_demo/Server/app.js
    wrapper({
      ctx,
      apiName: 'getScenes',
      logic: () => {
      const scenes = Object.keys(Scenes).map((scene) => {
        const { SceneConfig, RTCConfig = {}, VoiceChat } = Scenes[scene];
        const { AppId, RoomId, UserId, AppKey, Token } = RTCConfig;
        assert(AppId, `${scene} 场景的 RTCConfig.AppId 不能为空`);
        if (AppId && (!Token || !UserId || !RoomId)) {
          RTCConfig.RoomId = VoiceChat.RoomId = RoomId || uuid.v4();
          RTCConfig.UserId = VoiceChat.AgentConfig.TargetUserId[0] = UserId || uuid.v4();

          assert(AppKey, `自动生成 Token 时, ${scene} 场景的 AppKey 不可为空`);
          const key = new TokenManager.AccessToken(AppId, AppKey, RTCConfig.RoomId, RTCConfig.UserId);
          key.addPrivilege(Privileges.PrivSubscribeStream, 0);
          key.addPrivilege(Privileges.PrivPublishStream, 0);
          key.expireTime(Math.floor(new Date() / 1000) + (24 * 3600));
          RTCConfig.Token = key.serialize();
        }
```

这一步的作用是：

- 前端不需要关心鉴权细节
- 后端统一生成可用于进房的 RTC Token
- 同时把场景特性也一起带给前端（例如 `isAvatarScene`、`isScreenMode`）

---

## 4. 前端加入 RTC 房间

真正的 RTC 接入流程在 `useJoin()` 里。

### 4.1 加入前先检查浏览器能力

关键代码：

```86:113:F:/code/ai_agent/ark_aigc_demo/src/lib/useCommon.ts
  async function disPatchJoin(): Promise<boolean | undefined> {
    if (joining) {
      return;
    }

    const isSupported = await VERTC.isSupported();
    if (!isSupported) {
      Modal.error({
        title: '不支持 RTC',
        content: '您的浏览器可能不支持 RTC 功能，请尝试更换浏览器或升级浏览器后再重试。',
      });
      return;
    }

    setJoining(true);

    /** 1. Create RTC Engine */
    await RtcClient.createEngine();

    /** 2.1 Set events callbacks */
    RtcClient.addEventListeners(listeners);

    /** 2.2 RTC starting to join room */
    await RtcClient.joinRoom();
```

### 4.2 RTC 引擎创建与房间加入

`RtcClient.createEngine()` 会创建 RTC 实例；`RtcClient.joinRoom()` 会用 `app_id / room_id / user_id / token` 加入房间。

关键代码：

```39:77:F:/code/ai_agent/ark_aigc_demo/src/lib/RtcClient.ts
  createEngine = async () => {
    this.engine = VERTC.createEngine(this.basicInfo.app_id);
    try {
      const AIAnsExtension = new RTCAIAnsExtension();
      await this.engine.registerExtension(AIAnsExtension);
      AIAnsExtension.enable();
    } catch (error) {
      console.warn(
        `当前环境不支持 AI 降噪, 此错误可忽略, 不影响实际使用, e: ${(error as any).message}`
      );
    }
  };

  joinRoom = () => {
    console.log(' ------ userJoinRoom\n', `roomId: ${this.basicInfo.room_id}\n`, `uid: ${this.basicInfo.user_id}`);
    console.log(' ------ joinRoom\n', `token: ${this.basicInfo.token}\n`, `roomId: ${this.basicInfo.room_id}\n`, `uid: ${this.basicInfo.user_id}`);
    return this.engine.joinRoom(
      this.basicInfo.token!,
      `${this.basicInfo.room_id!}`,
      {
        userId: this.basicInfo.user_id!,
        extraInfo: JSON.stringify({
          call_scene: 'RTC-AIGC',
          user_name: this.basicInfo.user_id,
          user_id: this.basicInfo.user_id,
        }),
      },
      {
        isAutoPublish: true,
        isAutoSubscribeAudio: true,
        roomProfileType: RoomProfileType.chat,
      }
    );
  };
```

### 4.3 关键点

这里有几个很重要的默认行为：

- `isAutoPublish: true`：进房后自动发布本地流
- `isAutoSubscribeAudio: true`：自动订阅远端音频
- `roomProfileType: chat`：按聊天场景配置房间模式

这意味着前端一旦进房，就已经在为“和 AI 实时通话”做准备了。

---

## 5. 前端如何打开麦克风并发布音频流

加入房间后，`useJoin()` 会检查设备权限，如果有麦克风权限，就自动开启麦克风。

关键代码：

```113:146:F:/code/ai_agent/ark_aigc_demo/src/lib/useCommon.ts
    const mediaDevices = await RtcClient.getDevices({
      audio: true,
      video: false,
    });

    dispatch(
      localJoinRoom({
        roomId: RtcClient.basicInfo.room_id,
        user: {
          username: RtcClient.basicInfo.user_id,
          userId: RtcClient.basicInfo.user_id,
        },
      })
    );

    setJoining(false);

    if (devicePermissions.audio) {
      try {
        await switchMic();
      } catch (e) {
        logger.debug('No permission for mic');
      }
    }

    handleAIGCModeStart();
```

### 5.1 麦克风开关的实际动作

`switchMic()` 里做了三件事：

1. 发布或取消发布音频流
2. 启动或停止音频采集
3. 更新本地状态

关键代码：

```57:83:F:/code/ai_agent/ark_aigc_demo/src/lib/useCommon.ts
  const switchMic = async (controlPublish = true) => {
    if (controlPublish) {
      await (!isAudioPublished
        ? RtcClient.publishStream(MediaType.AUDIO)
        : RtcClient.unpublishStream(MediaType.AUDIO));
    }
    queryDevices(MediaType.AUDIO);
    await (!isAudioPublished ? RtcClient.startAudioCapture() : RtcClient.stopAudioCapture());
    dispatch(
      updateLocalUser({
        publishAudio: !isAudioPublished,
      })
    );
  };
```

对应到底层 RTC 能力：

- `startAudioCapture()`：采集麦克风
- `publishStream(MediaType.AUDIO)`：把麦克风音频发到房间里

关键代码：

```120:156:F:/code/ai_agent/ark_aigc_demo/src/lib/RtcClient.ts
  startAudioCapture = async (mic?: string) => {
    await this.engine.startAudioCapture(mic || this._audioCaptureDevice);
  };

  stopAudioCapture = async () => {
    await this.engine.stopAudioCapture();
  };

  publishStream = (mediaType: MediaType) => {
    // RTC你准备开始听完说话
    console.log('publishStream 我说话了。。。', mediaType);

    this.engine.publishStream(mediaType);
  };
```

也就是说，用户的语音先进入 RTC 房间，后续才有机会被 ASR 转写。

---

## 6. 前端如何启动 AIGC / VoiceChat 会话

这一步是“真正开始 AI 说话”的开关。

### 6.1 启动会话逻辑

`useJoin()` 里在进房完成后调用 `handleAIGCModeStart()`。

关键代码：

```150:163:F:/code/ai_agent/ark_aigc_demo/src/lib/useCommon.ts
  const handleAIGCModeStart = async () => {
    if (room.isAIGCEnable) {
      await RtcClient.stopAgent(id);
      dispatch(clearCurrentMsg());
      await RtcClient.startAgent(id);
    } else {
      await RtcClient.startAgent(id);
    }
    dispatch(updateAIGCState({ isAIGCEnable: true }));
  };
```

### 6.2 startAgent 调服务端代理接口

`RtcClient.startAgent()` 不直接访问 RTC OpenAPI，而是调用前端自己的 `Apis.VoiceChat.StartVoiceChat()`，也就是 `/proxy`。

关键代码：

```228:248:F:/code/ai_agent/ark_aigc_demo/src/lib/RtcClient.ts
  startAgent = async (scene: string) => {
    if (this.audioBotEnabled) {
      await this.stopAgent(scene);
    }
    await Apis.VoiceChat.StartVoiceChat({
      SceneID: scene,
    });
    this.audioBotEnabled = true;
    this.audioBotStartTime = Date.now();
  };

  stopAgent = async (scene: string) => {
    if (this.audioBotEnabled || sessionStorage.getItem('audioBotEnabled')) {
      await Apis.VoiceChat.StopVoiceChat({
        SceneID: scene,
      });
      this.audioBotStartTime = 0;
      sessionStorage.removeItem('audioBotEnabled');
    }
    this.audioBotEnabled = false;
  };
```

### 6.3 服务端代理如何转发

服务端在 `app.js` 中根据 `Action` 判断是启动还是停止会话，并从场景 JSON 里取出 `VoiceChat` 配置，最终转发到火山 RTC OpenAPI。

关键代码：

```1:58:F:/code/ai_agent/ark_aigc_demo/Server/app.js
app.use(async ctx => {
  /**
   * @brief 代理 AIGC 的 OpenAPI 请求
   */
  await wrapper({
    ctx,
    apiName: 'proxy',
    containResponseMetadata: false,
    logic: async () => {
      const { Action, Version = '2024-12-01' } = ctx.query || {};
      assert(Action, 'Action 不能为空');
      assert(Version, 'Version 不能为空');

      const { SceneID } = ctx.request.body;

      assert(SceneID, 'SceneID 不能为空, SceneID 用于指定场景的 JSON');

      const JSONData = Scenes[SceneID];
      assert(JSONData, `${SceneID} 不存在, 请先在 Server/scenes 下定义该场景的 JSON.`);

      const { VoiceChat = {}, AccountConfig = {} } = JSONData;
      assert(AccountConfig.accessKeyId, 'AccountConfig.accessKeyId 不能为空');
      assert(AccountConfig.secretKey, 'AccountConfig.secretKey 不能为空');

      let body = {};
      switch(Action) {
        case 'StartVoiceChat':
          body = VoiceChat;
          break;
```

所以“点击通话”后，前端其实是先完成进房，再通过 `/proxy?Action=StartVoiceChat` 开启 AIGC 语音会话。

---

## 7. 语音流是怎么生成并播放给前端的

这一段是整个链路的核心。

### 7.1 场景配置里定义了 ASR / TTS / LLM

关键配置在 `Server/scenes/Custom.json` 里。

```15:60:F:/code/ai_agent/ark_aigc_demo/Server/scenes/Custom.json
  "VoiceChat": {
    "AppId": "6a60b86f7aed8501772ba442",
    "RoomId": "room_1",
    "TaskId": "5555",
    "AgentConfig": {
      "TargetUserId": [
        "user1"
      ],
      "WelcomeMessage": "你好，我是李白，有什么需要帮忙的吗？",
      "UserId": "agent1",
      "EnableConversationStateCallback": true
    },
    "Config": {
      "ASRConfig": {
        "Provider": "volcano",
        "ProviderParams": {
          "Mode": "smallmodel",
          "AppId": "6a60b86f7aed8501772ba442",
          "Cluster": "volcengine_streaming_common"
        }
      },
      "TTSConfig": {
        "Provider": "volcano",
        "ProviderParams": {
          "app": {
            "appid": "6a60b86f7aed8501772ba442",
            "cluster": "volcano_tts"
          },
```

这里的配置说明：

- `ASRConfig`：用户说话后做语音转文字
- `LLMConfig`：把识别后的文本送去大模型生成回复
- `TTSConfig`：把回复文本合成语音流
- `AgentConfig.TargetUserId`：指定这个智能体和谁对话

### 7.2 服务端只是“发起会话”，真正的语音流生成在平台侧

`StartVoiceChat` 请求发出后，RTC 平台会在内部完成：

1. 收到用户麦克风音频
2. ASR 转写成文本
3. 回调到后端/平台编排的 LLM 链路
4. 大模型生成回答
5. TTS 合成音频流
6. 音频流在 RTC 房间中作为远端流播放给前端

这也是为什么前端只需要：

- 加入房间
- 开麦并发布音频
- 订阅远端音频

### 7.3 前端如何播放语音流

前端不需要自己手动把文本转成语音，RTC SDK 会把远端音频流播放出来。只要订阅成功，就能听到 AI 的声音。

关键代码中，房间加入时开启了自动订阅音频：

```67:76:F:/code/ai_agent/ark_aigc_demo/src/lib/RtcClient.ts
      {
        isAutoPublish: true,
        isAutoSubscribeAudio: true,
        roomProfileType: RoomProfileType.chat,
      }
    );
  };
```

也就是说，AI 生成的语音流会作为 RTC 房间里的远端音频被播放出来。

### 7.4 前端如何感知 AI 正在说话

`AudioController` 会根据麦克风音量和当前状态展示“请开始说话 / 点此打断”等交互。

关键代码：

```12:41:F:/code/ai_agent/ark_aigc_demo/src/pages/MainPage/MainArea/Room/AudioController.tsx
function AudioController(props: React.HTMLAttributes<HTMLDivElement>) {
  const { className, ...rest } = props;
  const dispatch = useDispatch();
  const { isInterruptMode, botName } = useScene();
  const room = useSelector((state: RootState) => state.room);
  const volume = room.localUser.audioPropertiesInfo?.linearVolume || 0;
  const { isAudioPublished } = useDeviceState();
  const { isAITalking } = room;
  const isAIReady = room.msgHistory.length > 0;
  const isLoading = volume >= THRESHOLD_VOLUME && isAudioPublished;
```

这部分主要是体验层：

- 提示用户当前是可说话状态还是 AI 播放状态
- 支持中断 AI

---

## 8. 结束通话时怎么收尾

用户离开时，前端会停止麦克风/屏幕/摄像头采集，停止 AIGC 会话，并离开房间。

关键代码：

```166:179:F:/code/ai_agent/ark_aigc_demo/src/lib/useCommon.ts
export const useLeave = () => {
  const dispatch = useDispatch();
  const { id } = useScene();
  const idRef = useRef(id);
  idRef.current = id;

  return async function () {
    await Promise.all([
      RtcClient.stopAudioCapture,
      RtcClient.stopScreenCapture,
      RtcClient.stopVideoCapture,
    ]);
    await RtcClient.stopAgent(idRef.current);
    await RtcClient.leaveRoom();
```

这一步对应的后端代理是 `StopVoiceChat`，同样由 `/proxy` 转发。

---

## 9. 关键代码索引

### 前端入口

- `src/pages/MainPage/MainArea/Antechamber/index.tsx`
- `src/pages/MainPage/MainArea/Antechamber/InvokeButton/index.tsx`

### 进房与设备控制

- `src/lib/useCommon.ts`
- `src/lib/RtcClient.ts`

### VoiceChat API 定义

- `src/app/api.ts`
- `src/app/index.ts`

### 房间页和语音体验

- `src/pages/MainPage/MainArea/Room/index.tsx`
- `src/pages/MainPage/MainArea/Room/AudioController.tsx`

### 服务端场景与代理

- `Server/app.js`
- `Server/scenes/Custom.json`
- `Server/token.js`

---

## 10. 可以把链路理解成什么

这个项目不是“前端自己做语音合成”，而是：

- 前端负责：点击通话、进房、开麦、订阅音频、展示状态
- 服务端负责：场景配置、Token、代理启动/停止 VoiceChat
- 平台负责：ASR → LLM → TTS → 语音流回放

最终用户听到的“AI 语音”，是 RTC 平台在会话链路中生成并通过房间远端音频播放出来的。

---

## 11. 排查问题时建议先看哪里

1. `Server/scenes/Custom.json` 里的 `VoiceChat`、`ASRConfig`、`TTSConfig`、`LLMConfig` 是否完整。
2. `Server/app.js` 里 `/proxy` 有没有成功收到 `StartVoiceChat` 请求。
3. `src/lib/useCommon.ts` 里 `dispatchJoin()` 是否成功执行到 `startAgent()`。
4. `src/lib/RtcClient.ts` 里 `joinRoom()` 的 `token / room_id / user_id` 是否正确。
5. 浏览器麦克风权限是否正常。
6. 房间是否已经自动订阅远端音频。

---

## 12. 结论

从“前端点击通话”到“语音流在前端播放”，核心链路是：

**前端点击按钮 → 加入 RTC 房间 → 开麦并发布音频 → 调用服务端 `/proxy` 启动 `StartVoiceChat` → RTC 平台完成 ASR/LLM/TTS → 语音流作为远端音频回到前端播放。**
