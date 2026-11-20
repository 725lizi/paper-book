#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成两本选中绘本的分镜提示词交接包（给吴宇婷，离线使用）。

- 不依赖模型也能跑：根据逐页真实内容拼出每个镜头的画面提示词（visual_prompt）
  和负面提示词（negative_prompt）。
- 若在 .env 或环境变量里配置了 DEEPSEEK_API_KEY，则自动调用 DeepSeek 把画面
  提示词润色得更适合文生图模型；任何失败都回退到基础版，流程不中断。
- 输出每个语种的 .json（程序用）和 .md（人工查看、复制提示词）。

用法：
  python build_storyboards.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent
GATEWAY = PROJECT_ROOT / "model_gateway"
# model_gateway 是仓库根目录下的包，因此把“根目录”加入搜索路径，才能 import model_gateway
sys.path.insert(0, str(PROJECT_ROOT))

# 让网关能读到项目根目录的 .env
try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
except Exception:
    pass

NEGATIVE = "角色换脸，服装漂移，画风突变，肢体畸变，文字乱码，恐怖，暴力，成人化"

# ---------------------------------------------------------------------------
# 中文《一起搭积木吧》：12 页 × 9 秒 = 108 秒
# ---------------------------------------------------------------------------
ZH_STYLE = "明亮温暖水彩儿童绘本，圆润线条，柔和色彩"
ZH_CHARS = {
    "花花": "花花，冲天辫、红蘑菇发卡、橙色瓢虫背带裤，保持绘本原外貌与主色一致",
    "小满": "小满，双丸子头、粉花发饰、粉上衣配红白条纹裤，保持绘本原外貌与主色一致",
    "黄米团": "黄米团，浅黄色小狗、立耳、戴红项圈，保持绘本原外貌一致",
}
# 每条：页码, 场景, 动作, [角色], [物件], 旁白, 是否重点动态
ZH_PAGES = [
    (1, "封面", "封面展示两个孩子和一座积木城堡，点题《一起搭积木吧》", ["花花", "小满"], ["积木城堡"],
     "今天，花花和小满要一起搭一座积木城堡。", False),
    (2, "雨天的家中", "下雨天两人摊开积木，开始一起搭城堡，数积木", ["花花", "小满"], ["积木"],
     "滴答滴答下雨了，花花和小满在家摊开积木，一起搭城堡，搭高高，还不倒。", False),
    (3, "室内搭建区", "积木越搭越高，从三块一直数到九块", ["花花", "小满"], ["九块积木"],
     "三块、四块、五块……积木越搭越高，一直数到九块，城堡还没有倒！", False),
    (4, "室内搭建区", "花花装上小木门、小满装上小木窗，积木开始晃动", ["花花", "小满"], ["木门", "木窗"],
     "花花放上小木门，小满放上小木窗。高高积木动了动，晃了三晃。", True),
    (5, "室内", "花花打了个大喷嚏，积木城堡整个倒塌、积木飞散", ["花花", "小满"], ["积木"],
     "阿嚏！花花一个大喷嚏，积木城堡一下子倒了，积木满地跑。", True),
    (6, "室内与门口", "两人面对面吵架，小满哭着跑出门", ["花花", "小满"], [],
     "花花很生气，两人吵了起来。小满哭着说：我又不是故意的！然后跑出门。", False),
    (7, "花花家中与草地", "花花一个人在家，小满独自坐在草地上，两人都想念对方", ["花花", "小满"], [],
     "一个人真不好玩。花花想出去找小满，小满坐在草地上，也想和花花一起玩。", False),
    (8, "花花家中窗边", "花花对着生日蛋糕和气球，望着窗外不开心", ["花花"], ["生日蛋糕", "气球"],
     "花花的生日到了，可她一点儿也不开心，她想和小满一起过生日。", False),
    (9, "小满家与路上", "小满画好生日卡片，小狗黄米团叼起卡片跑走", ["小满", "黄米团"], ["生日卡片"],
     "小满画好了生日卡片。黄米团叼起卡片，一溜烟跑了出去。", True),
    (10, "花花窗下", "黄米团把卡片送到花花窗下，小满和花花见面", ["小满", "花花", "黄米团"], ["生日卡片"],
     "黄米团把卡片送到花花窗下。小满追上来说：花花，生日快乐！", False),
    (11, "室内", "两人一起捧蛋糕、拥抱和好", ["花花", "小满"], ["蛋糕"],
     "花花，对不起！两人紧紧拥抱，花花早就不生气了，开心极了。", False),
    (12, "室内", "两人重新搭出更稳更漂亮的新城堡，旁边摆多米诺骨牌", ["花花", "小满"], ["新城堡", "多米诺骨牌"],
     "两个好朋友又一起搭城堡，搭高高，还不倒。这一次的城堡又稳又漂亮。", False),
]

# ---------------------------------------------------------------------------
# 英文《Going to the Cinema》：28 页 × 约 5.71 秒 = 160 秒
# ---------------------------------------------------------------------------
EN_STYLE = "暗色影院氛围搭配温暖人物插画，钢笔马克笔手绘质感"
EN_CHARS = {
    "Kuan": "Kuan, a boy with spiky hair, blue top and yellow bow tie, consistent with the book",
    "Dad": "Dad (same character has two looks in the book: glasses with red-brown hair and green coat; or bald bearded man in burgundy top)",
    "Robot": "a blue robot with round body, square head, green eyes and an antenna",
}
EN_PAGES = [
    (1, "night city cover", "cover shows the city at night, titled Going to the Cinema", ["Kuan"], [],
     "Tonight, Kuan is going to the cinema.", False),
    (2, "cinema poster wall", "three film posters: Kung Fu, Charlie Chaplin and Cars", ["Kuan"], ["film posters"],
     "There are three posters: Kung Fu, Charlie Chaplin, and Cars.", False),
    (3, "poster wall", "a red poster of a talking car", ["Kuan"], ["Cars poster"],
     "Kuan likes films with action, comedy, and cars that can talk.", False),
    (4, "musical scene", "Kuan cries and a musical actress hands him a tissue", ["Kuan"], ["tissue"],
     "Kuan does not like musicals; when people sing and dance, he knows he will cry.", False),
    (5, "musical scene", "the musical actors are dancing", [], [],
     "The actors are dancing in the musical.", False),
    (6, "inside the cinema", "a nervous little girl is comforted by a lady", [], [],
     "A little girl looks nervous, and a lady comforts her.", False),
    (7, "cinema seats", "Kuan is scared, hugs the robot and drops the popcorn", ["Kuan", "Robot"], ["popcorn"],
     "For a long time, Kuan has been afraid and buries his head into Dad's chest.", False),
    (8, "cinema seats", "the robot covers its eyes; Kuan gives a thumbs up and holds a drink, braver now", ["Kuan", "Robot"], ["drink"],
     "He is braver now and only covers his eyes a little.", False),
    (9, "cinema seats", "Kuan sits beside the bald, bearded Dad with no dialogue", ["Kuan", "Dad"], [],
     "Kuan sits beside his dad. Dad has two different looks in the book.", False),
    (10, "arcade hall", "the boy plays an arcade game, robot beside him, screen shows SCORE 368", ["Kuan", "Robot"], ["arcade machine"],
     "The cinema has lots of video games, and the score is 368.", False),
    (11, "snack bar entrance", "Kuan and the robot walk toward the snack bar", ["Kuan", "Robot"], [],
     "Kuan and the robot walk toward the snack bar.", False),
    (12, "snack bar", "close-up of the popcorn machine", [], ["popcorn machine"],
     "Here is the popcorn machine.", False),
    (13, "snack bar", "a saleswoman, chips and ice cream, with Super Man and Iron Man posters", [], ["popcorn", "chips", "ice cream"],
     "There is popcorn, chips, and sugar on everything.", False),
    (14, "snack bar", "close-up of the blue robot", ["Robot"], [],
     "The robot wonders who should buy the popcorn.", False),
    (15, "snack bar", "Kuan and the robot, with Dad's shoes visible at the corner", ["Kuan", "Robot", "Dad"], [],
     "Dad's shoes appear at the corner, hinting that he might buy it.", False),
    (16, "snack bar", "the robot and Kuan look up", ["Kuan", "Robot"], [],
     "Kuan and the robot have saved some money.", False),
    (17, "snack bar", "the glasses-wearing Dad bends over and whispers to Kuan", ["Kuan", "Dad"], [],
     "Dad whispers that Kuan can buy it.", False),
    (18, "snack bar", "the robot's hand holds banknotes and coins", ["Robot"], ["money"],
     "They decide to use their saved money to buy snacks.", False),
    (19, "cashier", "two hands exchange money", [], ["money"],
     "They hand over the money and pay.", False),
    (20, "theater hall", "the audience takes seats and the lights go dark", ["Kuan"], [],
     "They bring their snacks in; the lights go dark and the film comes on.", False),
    (21, "theater hall", "silhouettes of the audience under the projector beam", [], ["projector beam"],
     "The projector beam shines over the audience.", False),
    (22, "theater seat", "Kuan holds popcorn and eats it", ["Kuan"], ["popcorn"],
     "Kuan eats the popcorn while watching.", False),
    (23, "theater hall", "close-up of Kuan, nervous and expectant", ["Kuan"], [],
     "Kuan always gets a little nervous, hoping the film is interesting.", False),
    (24, "film scene", "an anthropomorphic purple kung fu car among red cinema seats", [], ["kung fu car"],
     "The film has a car that knows karate.", True),
    (25, "film scene", "the car scene with a KARATE sign", [], ["KARATE sign"],
     "The sign says KARATE.", True),
    (26, "home dinner table", "Dad reads the newspaper, Kuan holds a toy car, a spotted dog leans on the table", ["Kuan", "Dad"], ["toy car", "spotted dog"],
     "At home, Kuan holds a toy car at the dinner table.", False),
    (27, "dinner table", "the robot, mom and soup; the family talks and laughs", ["Robot"], ["soup"],
     "They laugh and talk about the film at the dinner table.", False),
    (28, "cinema seat", "Dad falls asleep snoring, his hand hanging down", ["Dad"], [],
     "Dad does not stay awake; he is snoring.", False),
]


def build_shots(pages, style, chars, seconds_per_shot):
    shots = []
    for i, (page_no, scene, action, shot_chars, objects, narration, dynamic) in enumerate(pages):
        start = round(i * seconds_per_shot, 2)
        end = round((i + 1) * seconds_per_shot, 2)
        char_line = "、".join(shot_chars)
        visual = (
            f"{style}。场景：{scene}。动作：{action}。角色：{char_line}。"
            "角色外观严格参考角色卡与当前页参考图，构图温暖，适合4至8岁儿童。"
        )
        shots.append({
            "shot_id": f"S{i + 1:03d}",
            "page_no": page_no,
            "order": i + 1,
            "duration_seconds": round(seconds_per_shot, 2),
            "start": start,
            "end": end,
            "scene": scene,
            "action": action,
            "characters": shot_chars,
            "objects": objects,
            "key_dynamic": dynamic,
            "visual_prompt": visual,
            "negative_prompt": NEGATIVE,
            "narration": narration,
            "transition": "尾帧与下一镜起始状态衔接",
        })
    return shots


def enhance_with_deepseek(shots, lang):
    """用 DeepSeek 润色画面提示词；失败则原样返回基础版。"""
    if not os.getenv("DEEPSEEK_API_KEY"):
        return shots, "no_key"
    try:
        from model_gateway import ChatRequest, Message, get_provider
        provider = get_provider("deepseek")
        payload = [
            {"shot_id": s["shot_id"], "scene": s["scene"], "action": s["action"],
             "characters": s["characters"], "visual_prompt": s["visual_prompt"]}
            for s in shots
        ]
        lang_hint = "保持中文输出" if lang == "zh" else "keep the prompt in English"
        prompt = (
            "你是儿童绘本视频分镜师。请把下面每个镜头的 visual_prompt 优化成更适合文生图模型"
            "的画面描述，保持温暖儿童绘本风格、角色与场景一致、角色不换脸、画风不跳变，"
            f"{lang_hint}。只返回 JSON 数组，每个元素含 shot_id 和 visual_prompt，不要其它文字：\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        resp = provider.chat(ChatRequest(
            messages=[Message.user(prompt)], temperature=0.4, json_mode=True
        ))
        text = resp.content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text[text.find("["):]
        enhanced = json.loads(text)
        mapping = {item["shot_id"]: item["visual_prompt"] for item in enhanced}
        for s in shots:
            if s["shot_id"] in mapping and mapping[s["shot_id"]].strip():
                s["visual_prompt"] = mapping[s["shot_id"]].strip()
        return shots, "enhanced"
    except Exception as exc:  # 任何异常都回退
        print(f"[warn] DeepSeek 润色失败，使用基础版：{exc}")
        return shots, "fallback"


def to_markdown(book_title, style, chars, shots):
    lines = [f"# {book_title} · 分镜交接（含逐镜提示词）", "", "## 风格", style, "", "## 角色卡"]
    for name, desc in chars.items():
        lines.append(f"- {name}：{desc}")
    lines += ["", "## 分镜"]
    for s in shots:
        lines += [
            f"### {s['shot_id']} · 第{s['page_no']}页 · {s['start']}-{s['end']}秒"
            + ("（重点动态）" if s["key_dynamic"] else ""),
            f"- 场景：{s['scene']}",
            f"- 动作：{s['action']}",
            f"- 角色：{'、'.join(s['characters']) if s['characters'] else '（无主要角色）'}",
            f"- 旁白：{s['narration']}",
            f"- 画面提示词：{s['visual_prompt']}",
            f"- 负面提示词：{s['negative_prompt']}",
            "",
        ]
    return "\n".join(lines)


def main():
    books = [
        {
            "lang": "zh", "title": "一起搭积木吧", "style": ZH_STYLE, "chars": ZH_CHARS,
            "pages": ZH_PAGES, "seconds": 9.0,
        },
        {
            "lang": "en", "title": "Going to the Cinema", "style": EN_STYLE, "chars": EN_CHARS,
            "pages": EN_PAGES, "seconds": 160.0 / 28.0,
        },
    ]
    for book in books:
        out_dir = ROOT / book["lang"]
        out_dir.mkdir(parents=True, exist_ok=True)
        shots = build_shots(book["pages"], book["style"], book["chars"], book["seconds"])
        shots, status = enhance_with_deepseek(shots, book["lang"])
        package = {
            "schema_version": "m2.0",
            "book": {"title": book["title"], "language": book["lang"]},
            "style_guide": {"global_style": book["style"]},
            "characters": [{"name": k, "visual_prompt": v} for k, v in book["chars"].items()],
            "shots": shots,
            "prompt_status": status,
            "delivery_note": "每镜先生成关键帧，再用参考图和头尾状态生成视频；失败只重跑单个 shot。",
        }
        base = out_dir / f"{book['title']}-分镜交接"
        base.with_suffix(".json").write_text(
            json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
        base.with_suffix(".md").write_text(
            to_markdown(book["title"], book["style"], book["chars"], shots), encoding="utf-8")
        total = round(shots[-1]["end"], 2)
        print(f"[{book['lang']}] {len(shots)} shots, total {total}s, status={status} -> {out_dir}")


if __name__ == "__main__":
    main()
