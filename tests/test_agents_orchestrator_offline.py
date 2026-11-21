"""编排骨架离线验证：不发真实网络、不依赖 M1，用假 Agent 验证全链路逻辑。

运行：pytest tests/test_agents_orchestrator_offline.py 或直接 python tests/test_agents_orchestrator_offline.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

# 把项目根目录加入 sys.path，便于直接运行
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def run_checks() -> list[str]:
    from backend.agents import (  # noqa: E402
        BaseAgent,
        ContentSafetyFilter,
        EvaluationCase,
        InteractionAgent,
        M1Retriever,
        Orchestrator,
        PipelineState,
        StoryAgent,
        UnderstandAgent,
        VideoAgent,
        evaluate,
        new_state,
    )

    failures = []

    def check(label, cond):
        print(("PASS" if cond else "FAIL") + " - " + label)
        if not cond:
            failures.append(label)

    WORK = Path(tempfile.mkdtemp(prefix="agents-test-"))

    class OkAgent(BaseAgent):
        name = "ok"

        def run(self, state):
            with state.stage("ok"):
                state.book_state = {"schema_version": "m1.0"}
            return state

    class BoomAgent(BaseAgent):
        name = "boom"

        def run(self, state):
            with state.stage("boom"):
                raise ValueError("模拟失败")
            return state

    # 1. 状态对象创建与序列化
    state = new_state(WORK / "book.pdf", WORK / "job1")
    check("状态初始为 pending", state.status == "pending")
    d = state.to_dict()
    check("to_dict 含关键字段", all(k in d for k in ("job_id", "timeline", "book_state", "work_dir")))

    # 2. 成功埋点：状态、耗时
    with state.stage("probe"):
        pass
    rec = state.timeline[-1]
    check("成功埋点 status=success", rec.status == "success")
    check("成功埋点记录耗时", rec.elapsed_seconds is not None and rec.elapsed_seconds >= 0)

    # 3. 失败埋点：异常继续抛出且标记 failed
    try:
        with state.stage("bad"):
            raise RuntimeError("x")
    except RuntimeError:
        pass
    check("失败埋点 status=failed", state.timeline[-1].status == "failed")
    check("失败埋点记录错误", "RuntimeError" in state.timeline[-1].error)

    # 4. 编排器成功驱动 + 进度回调
    state2 = new_state(WORK / "book.pdf", WORK / "job2")
    progress = []
    result = Orchestrator([OkAgent()]).run(state2, on_progress=lambda x: progress.append(x["status"]))
    check("编排成功 status=success", result.status == "success")
    check("成功后 book_state 已写入", result.book_state.get("schema_version") == "m1.0")
    check("进度回调含最终 success", progress[-1] == "success")

    # 5. 编排器失败兜底：标记 failed、记录错误、异常上抛
    state3 = new_state(WORK / "book.pdf", WORK / "job3")
    raised = False
    try:
        Orchestrator([BoomAgent()]).run(state3)
    except ValueError:
        raised = True
    check("失败时异常向上抛出", raised)
    check("失败状态 status=failed", state3.status == "failed")
    check("失败信息写入 state.error", "模拟失败" in (state3.error or ""))
    check("失败环节埋点 failed", state3.timeline[0].status == "failed")

    # 6. 空 Agent 列表应报错
    try:
        Orchestrator([])
        check("空 Agent 列表报错", False)
    except ValueError:
        check("空 Agent 列表报错", True)

    # 7. M1 未合并时 UnderstandAgent 给友好提示
    # 全量 pytest 时其它测试可能已把 M1 加入 sys.path，这里临时屏蔽该导入，
    # 稳定复现“M1 未合并”的环境（直接运行本文件时该分支同样成立）。
    import builtins  # noqa: E402

    _orig_import = builtins.__import__

    def _import_without_m1(name, *args, **kwargs):
        if name == "ai_book_engine" or name.startswith("ai_book_engine."):
            raise ImportError("模拟 M1 未合并")
        return _orig_import(name, *args, **kwargs)

    state4 = new_state(WORK / "book.pdf", WORK / "job4")
    builtins.__import__ = _import_without_m1
    try:
        try:
            UnderstandAgent().run(state4)
            check("M1 缺失时友好报错", False)
        except RuntimeError as e:
            check("M1 缺失时友好报错", "合并" in str(e))
    finally:
        builtins.__import__ = _orig_import

    # 8. StoryAgent：基础分镜、缺输入报错、LLM 失败降级
    def fake_book_state():
        return {
            "schema_version": "m1.0",
            "pages": [
                {
                    "page_no": 1,
                    "narrative_order": "P001",
                    "text": {"raw": "清晨，小兔朵朵撑着红雨伞走进森林。"},
                    "scene": {"name": "雨天森林入口"},
                    "characters": [{"name": "小兔朵朵", "bbox": [10, 20, 100, 200]}],
                    "visual_content": {
                        "summary": "小兔进森林", "action": "撑着红雨伞",
                        "emotion": "担心", "objects": ["红雨伞", "小蘑菇"],
                    },
                },
                {
                    "page_no": 2,
                    "narrative_order": "P002",
                    "text": {"raw": "朵朵把雨伞移到小松鼠头顶。"},
                    "scene": {"name": "大树下"},
                    "characters": [{"name": "小松鼠", "bbox": None}],
                    "visual_content": {
                        "summary": "分享雨伞", "action": "移雨伞",
                        "emotion": "温暖", "objects": ["大树"],
                    },
                },
            ],
        }

    state5 = new_state(WORK / "book.pdf", WORK / "job5")
    state5.book_state = fake_book_state()
    StoryAgent(use_llm=False).run(state5)
    shots = state5.shots
    check("分镜数=页数", len(shots) == 2)
    check("旁白取自正文", shots[0]["narration"] == "清晨，小兔朵朵撑着红雨伞走进森林。")
    check("角色与场景正确", shots[0]["characters"] == ["小兔朵朵"] and shots[0]["scene"] == "雨天森林入口")
    check("可点目标含 bbox", shots[0]["click_targets"][0]["name"] == "小兔朵朵")
    check("story 埋点 provider=deepseek", state5.timeline[0].provider == "deepseek")

    state6 = new_state(WORK / "book.pdf", WORK / "job6")
    try:
        StoryAgent(use_llm=False).run(state6)
        check("story 缺 book_state 报错", False)
    except RuntimeError:
        check("story 缺 book_state 报错", True)

    state7 = new_state(WORK / "book.pdf", WORK / "job7")
    state7.book_state = fake_book_state()
    story_agent = StoryAgent(use_llm=True)
    story_agent._enhance_with_llm = lambda shots: (_ for _ in ()).throw(RuntimeError("模拟模型故障"))
    story_agent.run(state7)
    check("LLM 失败时降级出分镜", len(state7.shots) == 2)
    check("降级后仍标记成功", state7.timeline[0].status == "success")

    # 9. VideoAgent：桩模式资产、缺 shots 报错、真实模式未接入
    state8 = new_state(WORK / "book.pdf", WORK / "job8")
    state8.shots = list(state7.shots)
    VideoAgent(use_real=False).run(state8)
    assets = state8.assets
    check("桩模式资产数=分镜数", len(assets) == 2)
    check("资产状态为 stub", assets[0]["status"] == "stub" and assets[0]["kind"] == "video_clip")
    check("资产关联对应 shot", assets[0]["shot_id"] == state7.shots[0]["shot_id"])
    check("video 埋点 provider=seedance", state8.timeline[0].provider == "seedance")

    state9 = new_state(WORK / "book.pdf", WORK / "job9")
    try:
        VideoAgent().run(state9)
        check("video 缺 shots 报错", False)
    except RuntimeError:
        check("video 缺 shots 报错", True)

    # 真实模式：用假 provider 验证“文生图→图生视频→下载”链路，不发真实网络
    state10 = new_state(WORK / "book.pdf", WORK / "job10")
    state10.shots = list(state7.shots)

    class _FakeImage:
        def __init__(self, url):
            self.url = url

    class _FakeGenProvider:
        image_model = "fake-seedream"
        video_model = "fake-seedance"

        def generate_image(self, request):
            return _FakeImage("https://example.test/keyframe.png")

        def create_video_task(self, prompt, ratio, duration, first_frame_url):
            return "task-123"

        def wait_for_video(self, task_id, poll_interval, timeout):
            return {"status": "succeeded", "content": {"video_url": "https://example.test/clip.mp4"}}

        def extract_video_url(self, task):
            return task["content"]["video_url"]

    import model_gateway  # noqa: E402

    _orig_get_provider = model_gateway.get_provider
    _orig_download = VideoAgent._download

    def _fake_download(url, dest, timeout=60.0):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"fake-bytes")

    model_gateway.get_provider = lambda name=None: _FakeGenProvider()
    VideoAgent._download = staticmethod(_fake_download)
    try:
        VideoAgent(use_real=True).run(state10)
        real_assets = state10.assets
        check("真实模式资产状态为 real", real_assets[0]["status"] == "real")
        check("真实资产含关键帧与任务id", bool(real_assets[0]["image_path"]) and real_assets[0]["video_task_id"] == "task-123")
        check("真实产物已下载到本地", (Path(state10.work_dir) / real_assets[0]["path"]).exists())
    finally:
        model_gateway.get_provider = _orig_get_provider
        VideoAgent._download = staticmethod(_orig_download)

    # 10. InteractionAgent：M1 缺失报错、缺输入报错、触控确定性
    state11 = new_state(WORK / "book.pdf", WORK / "job11")
    state11.book_state = fake_book_state()
    # 重构后文字问答用内置检索，只要 book_state 就绪即可正常初始化，不再被 M1 阻塞
    InteractionAgent().run(state11)
    check("interaction 有 book_state 时就绪",
          any(a.get("kind") == "service" and a.get("status") == "ready" for a in state11.assets))

    state12 = new_state(WORK / "book.pdf", WORK / "job12")
    try:
        InteractionAgent().run(state12)
        check("interaction 缺 book_state 报错", False)
    except RuntimeError:
        check("interaction 缺 book_state 报错", True)

    # 触控不依赖 M1，可直接验证
    state13 = new_state(WORK / "book.pdf", WORK / "job13")
    state13.book_state = fake_book_state()
    tap_hit = InteractionAgent().tap(state13, "小兔朵朵", page_no=1)
    check("触控命中对象信息", tap_hit["target"] == "小兔朵朵" and tap_hit["page_no"] == 1)
    check("触控返回 bbox", tap_hit["bbox"] == [10, 20, 100, 200])
    check("角色触控标记 kind=character", tap_hit["kind"] == "character")
    # 物品（物体）触控
    tap_obj = InteractionAgent().tap(state13, "小蘑菇", page_no=1)
    check("物品触控命中", tap_obj["kind"] == "object" and tap_obj["target"] == "小蘑菇")
    check("物品无坐标时 bbox 诚实为 None", tap_obj["bbox"] is None)
    check("物品信息含场景", "雨天森林入口" in tap_obj["info"])
    tap_miss = InteractionAgent().tap(state13, "不存在的角色")
    check("触控未命中友好提示", "没有找到" in tap_miss["info"])

    # 文字问答（内置证据检索，不依赖 M1 是否合并）
    state14 = new_state(WORK / "book.pdf", WORK / "job14")
    state14.book_state = fake_book_state()
    ia = InteractionAgent()
    ia.run(state14)
    r = ia.ask(state14, "小松鼠在哪里？")
    check("问答命中证据页", 2 in r["evidence_pages"])
    check("问答带置信度", r["confidence"] > 0)
    r_who = ia.ask(state14, "谁在森林里？")
    check("角色问题返回角色", "小兔朵朵" in r_who["characters"])
    r_none = ia.ask(state14, "宇宙飞船火箭zzz")
    check("无关问题不硬答", r_none["evidence_pages"] == [] and r_none["confidence"] == 0.0)

    # 边界：空问题、纯标点、纯停用词都不硬答
    for index, empty_q in enumerate(["", "？？？", "的吗呢啊", "   "], start=1):
        r_empty = ia.ask(state14, empty_q)
        check(f"边界不硬答{index}", r_empty["evidence_pages"] == [])

    # 中英文切词与停用词
    from backend.agents.retrieval import content_terms, tokenize  # noqa: E402
    check("英文按整词切分", "rabbit" in tokenize("the rabbit"))
    check("英文停用词被过滤",
          "rabbit" in content_terms("the rabbit") and "the" not in content_terms("the rabbit"))
    check("中文bigram切分", "松鼠" in tokenize("小松鼠"))

    # 未跑 run 直接 ask 也能按需初始化
    state15 = new_state(WORK / "book.pdf", WORK / "job15")
    state15.book_state = fake_book_state()
    r_direct = InteractionAgent().ask(state15, "雨伞")
    check("未初始化时按需检索", 1 in r_direct["evidence_pages"])

    # 多轮指代
    ia2 = InteractionAgent()
    ia2.run(state14)
    ia2.ask(state14, "朵朵怎么了？")
    r_ref = ia2.ask(state14, "她开心吗")
    check("多轮指代被重写", "朵朵" in r_ref.get("rewritten_query", ""))
    check("检索器可独立构建", isinstance(M1Retriever(fake_book_state()), M1Retriever))

    # DeepSeek 润色：默认关闭、失败降级、成功路径
    check("默认不润色", "polished_by" not in ia.ask(state14, "小松鼠在做什么？"))

    state16 = new_state(WORK / "book.pdf", WORK / "job16")
    state16.book_state = fake_book_state()
    ia_fail = InteractionAgent(use_llm=True)
    ia_fail.run(state16)

    def _boom(q, e):
        raise RuntimeError("模型不可用")
    ia_fail._polish_with_llm = _boom
    r_fallback = ia_fail.ask(state16, "小松鼠在做什么？")
    check("润色失败降级不崩", "polished_by" not in r_fallback and bool(r_fallback["answer"]))
    check("降级无残留raw", "raw_answer" not in r_fallback)

    ia_ok = InteractionAgent(use_llm=True)
    ia_ok.run(state16)
    ia_ok._polish_with_llm = lambda q, e: "小朋友，小松鼠在躲雨哦。"
    r_polished = ia_ok.ask(state16, "小松鼠在做什么？")
    check("润色成功替换答案",
          r_polished["answer"] == "小朋友，小松鼠在躲雨哦。" and bool(r_polished["polished_by"]))
    check("润色保留原始答案", "raw_answer" in r_polished)

    # 儿童内容安全过滤
    sf = ContentSafetyFilter()
    check("正常内容放行", sf.check("小兔朵朵在森林里")["safe"] is True)
    blocked = sf.check("小朋友不能玩火哦")
    check("危险内容被拦截", blocked["safe"] is False and "danger" in blocked["blocked_categories"])
    check("拦截替换安全话术", "危险" in blocked["text"])
    check("拦截留审计记录", len(sf.audit_log) == 1)
    check("关闭安全时放行", ContentSafetyFilter(enabled=False).check("玩火")["safe"] is True)
    check("交互默认带安全过滤", InteractionAgent().safety.enabled is True)
    check("具体词库不误伤正常词",
          sf.check("小剪刀剪纸")["safe"] is True and sf.check("流鼻血了")["safe"] is True)

    # 本地评测：标注问题集自动算正确率
    eval_cases = [
        EvaluationCase("c1", "小松鼠在做什么？", expected_pages=[2], must_contain="分享"),
        EvaluationCase("c2", "谁在森林里？", expected_pages=[1]),
        EvaluationCase("c3", "雨伞", expected_pages=[1]),
        EvaluationCase("c4", "外星话题qq", expected_pages=[]),
    ]
    report = evaluate(fake_book_state(), eval_cases)
    check("评测统计总数正确", report["total"] == 4)
    check("评测正确率可计算", 0.0 <= report["accuracy"] <= 1.0)
    check("评测含每条明细", len(report["details"]) == 4)
    c4_detail = next(d for d in report["details"] if d["case_id"] == "c4")
    check("无关用例正确拒绝",
          c4_detail["correct"] is True and c4_detail["expect_no_evidence"] is True)
    check("关键词判定生效",
          next(d for d in report["details"] if d["case_id"] == "c1")["keyword_ok"] is True)
    check("门槛常量为0.60", report["threshold"] == 0.60)
    check("门槛判定与正确率一致",
          report["meets_threshold"] == (report["accuracy"] >= report["threshold"]))

    # 清理临时目录
    shutil.rmtree(WORK, ignore_errors=True)

    return failures


def test_agents_orchestrator_offline():
    failures = run_checks()
    assert not failures, "未通过的检查：" + "；".join(failures)


if __name__ == "__main__":
    _failures = run_checks()
    print(("全部通过" if not _failures else f"{len(_failures)} 项失败：{_failures}"))
    raise SystemExit(1 if _failures else 0)
