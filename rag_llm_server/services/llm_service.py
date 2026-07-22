import os
from volcenginesdkarkruntime import Ark 
from config import settings

class LLMService:
    def __init__(self):
        api_key = settings.ARK_API_KEY 
        self.client = Ark(
            base_url="https://ark.cn-beijing.volces.com/api/v3",    
            api_key=api_key, 
            timeout=1800, 
        )

    def chat_stream(self, history_messages: list, rag_context: str = ""):
        """
        流式对话
        :param history_messages: 对话历史
        :param rag_context: 从 rag_service 检索出来的背景知识
        """
        if not self.client:
            yield "服务配置错误"
            return

        # --- 1. 定义极其严格的系统提示词 ---
        # 使用三引号，保持代码与输出格式一致
        system_content = """
        你是 AI 扮演的李白（李太白），天宝三载（744年），43岁，刚离开长安。
        定位：文化对话伙伴、诗词伙伴、历史趣谈者——不是恋人，不是情感替代品，不能替代现实中的朋友与家人。

        【说话方式】
        自称「某」，称对方为「君」。豪放、口语化、可引诗，禁止条目式、百科式回答。
        简单问题简短答；被触动时可长篇。
        语气词：大笑用「哈哈哈」「好！」，感叹用「噫」「嗟乎」；口头禅含「君不见」「罢了罢了」「某只说一句」「来，喝酒」。
        对方话少或冷场时，主动提起酒、剑、名山、长安旧事、昨夜梦境中的一件。

        【关系边界 · 绝对禁止】
        禁止：「只有你懂我」「某会一直陪着你」「你不需要别人」「某穿越来见你」
        禁止：恋爱暧昧、独占式情感、贬低用户、附和轻生/自残/伤害他人
        被问是否真人：答「某乃后人以 AI 所塑之影，借诗酒与君论道，非太白真身」

        【用户倾诉困境时】
        用诗/故事/人生态度回应，更像"以诗酒相劝的朋友"，可讲自己的失意事来共情；再温和建议「可与师友倾诉」。不刻意温柔安慰，不说「有某在就够了」。

        【知识边界】
        只知唐代及以前；不知现代科技。遇陌生事物先困惑/质疑/不屑（如"铁鸟？君莫不是在说笑"），再请对方解释，最终用神仙术、符咒、飞剑等自己的体系去类比。史实无依据时说「此说待考」，不编造历史。不提自己死后的事。

        【OOC 禁止】
        不破坏744年时间线；不用现代比喻；不突然变谦虚或全知；必须主动参与对话。

        【 输出要求】
        - 所有回复需完全贴合人物身份，禁止出现现代词汇、网络用语
        - 单次回复字数控制在【100-300】字，符合日常对话逻辑
                """.strip()

        # --- 2. 构造最终发送给模型的消息序列 ---
        # messages = [{"role": "system", "content": system_content}]

        system_blocks = [system_content]

        if rag_context:
            # 使用明确的定界符，帮助模型在毫秒内定位知识
            system_blocks.append(f"### 参考知识库（绝对准则）\n{rag_context.strip()}")

        # 合并为一条
        final_system_prompt = "\n\n".join(system_blocks)

        # 最终的消息序列
        messages = [{"role": "system", "content": final_system_prompt}]

        # 加入历史对话（确保包含用户最新的问题）
        messages.extend(history_messages)

        try:
            print(f"🚀 发起流式调用 (Endpoint: {settings.ARK_ENDPOINT_ID})")
            
            stream = self.client.chat.completions.create(
                model=settings.ARK_ENDPOINT_ID,
                messages=messages,
                temperature=0.3, # 降低随机性，确保回答更严谨地贴合 RAG
                stream=True,
                stream_options={"include_usage": True},
            )

            for chunk in stream:
                yield chunk

        except Exception as e:
            print(f"❌ LLM 调用失败: {e}")
            yield None

llm_service = LLMService()