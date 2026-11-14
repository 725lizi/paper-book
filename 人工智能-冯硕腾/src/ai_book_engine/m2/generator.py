from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from model_gateway.base import ChatRequest, Message
from model_gateway.factory import get_provider
from ..m1.model_gateway import parse_json_object


NEGATIVE_PROMPT = '角色换脸，服装漂移，画风突变，肢体畸变，文字乱码，恐怖，暴力，成人化'


def _clean_text(text: str) -> str:
    value = re.sub(r'\s+', ' ', text or '').strip()
    if re.search(r'[\u4e00-\u9fff]', value):
        value = re.sub(r'\s+', '', value)
    return value


def _sentence(text: str) -> str:
    value = _clean_text(text)
    if not value or value.endswith(('.', '!', '?', '\u3002', '\uff01', '\uff1f')):
        return value
    return value + ('\u3002' if re.search(r'[\u4e00-\u9fff]', value) else '.')


def _fragment(text: str) -> str:
    return _clean_text(text).rstrip('.;;\u3002\uff1b\uff1a')


def _character_cards(state: dict[str, Any]) -> list[dict[str, Any]]:
    cards = []
    pages = state['pages']
    language = state['book'].get('language', 'zh')
    for character in state['story']['characters']:
        refs = []
        for page_no in character.get('pages', []):
            page = next((p for p in pages if p['page_no'] == page_no), None)
            if page:
                refs.append(page['image_path'])
        if language == 'en':
            visual_prompt = (
                f"{character['canonical_name']}, keep the same face, outfit, body shape, accessories and main colours "
                'as the original picture book; rounded child-book illustration style'
            )
        else:
            visual_prompt = (
                f"{character['canonical_name']}，保持绘本原有外貌、服装、体型、"
                '配饰与主色一致，儿童绘本圆润轮廓'
            )
        cards.append({
            'character_id': character['character_id'],
            'name': character['canonical_name'],
            'aliases': character.get('aliases', []),
            'appearance': character.get('appearance') or character['canonical_name'],
            'reference_images': refs,
            'visual_prompt': visual_prompt,
        })
    return cards


def _fallback_story(state: dict[str, Any]) -> dict[str, Any]:
    cards = _character_cards(state)
    card_map = {card['character_id']: card for card in cards}
    language = state['book'].get('language', 'zh')
    style = state['book'].get('style', 'warm children picture-book style')
    shots = []
    events = []
    cursor = 0.0
    previous_end = None
    shot_duration = min(9.0, 160.0 / max(1, len(state['pages'])))
    for index, page in enumerate(state['pages'], start=1):
        scene = page.get('scene') or {}
        scene_name = _fragment(scene.get('name') or scene.get('summary') or ('picture-book scene' if language == 'en' else '绘本场景'))
        characters = page.get('characters', [])
        names = (', ' if language == 'en' else '、').join(character['name'] for character in characters)
        action = _fragment(page['visual_content'].get('action') or page['visual_content'].get('summary', ''))
        if language == 'en':
            no_character = 'no clearly identified character'
            start_state = previous_end or f'Scene: {scene_name}; characters: {names or no_character}'
            end_state = f'Scene: {scene_name}; after action: {action}; characters: {names or no_character}'
            visual_prompt = (
                f'{_fragment(style)}. Scene: {scene_name}. Action: {action}. Characters: {names or no_character}. '
                'Strictly preserve the character-card appearance and the current page reference image. '
                'Warm composition, child-friendly, suitable for ages 4 to 8.'
            )
            negative_prompt = 'character drift, clothing change, style shift, deformed body, garbled text, horror, violence, adult content'
            transition = 'match cut from the final frame to the next shot' if index < len(state['pages']) else 'fade out'
            style_guide = {
                'global_style': style,
                'palette': 'preserve the original palette with warm, soft, low-contrast lighting',
                'camera': 'child-height camera, one main action per shot',
            }
            fallback_title = 'Untitled picture book'
        else:
            no_character = '无明确人物'
            start_state = previous_end or f'{scene_name}；人物：{names or no_character}'
            end_state = f'{scene_name}；{action}完成后的状态；人物：{names or no_character}'
            visual_prompt = (
                f'{_fragment(style)}。场景：{scene_name}。动作：{action}。人物：{names or no_character}。'
                '角色外观严格参考角色卡和当前页参考图，构图温暖，适合4至8岁儿童。'
            )
            negative_prompt = NEGATIVE_PROMPT
            transition = '尾帧与下一镜起始状态衔接' if index < len(state['pages']) else '淡出'
            style_guide = {
                'global_style': style,
                'palette': '沿用原绘本主色，低对比、温暖、柔和',
                'camera': '以儿童平视视角为主，一镜一个主要动作',
            }
            fallback_title = '未命名绘本'
        duration = shot_duration
        shots.append({
            'shot_id': f'S{index:03d}',
            'page_no': page['page_no'],
            'order': index,
            'duration_seconds': duration,
            'start': round(cursor, 2),
            'end': round(cursor + duration, 2),
            'start_state': start_state,
            'action': action,
            'end_state': end_state,
            'scene': scene_name,
            'objects': page['visual_content'].get('objects', []),
            'character_refs': [
                {
                    'character_id': character['character_id'],
                    'name': character['name'],
                    'visual_prompt': card_map.get(character['character_id'], {}).get('visual_prompt', character['name']),
                    'reference_images': card_map.get(character['character_id'], {}).get('reference_images', []),
                }
                for character in characters
            ],
            'reference_images': [page['image_path']],
            'visual_prompt': visual_prompt,
            'negative_prompt': negative_prompt,
            'narration': _sentence(
                page['text']['normalized'] or page['visual_content'].get('summary', '')
            ),
            'dialogue': [],
            'transition': transition,
        })
        events.append({
            'order': index,
            'page_no': page['page_no'],
            'summary': page['visual_content'].get('summary', ''),
            'characters': [character['name'] for character in characters],
        })
        cursor += duration
        previous_end = end_state
    return {
        'title': state['book'].get('title') or fallback_title,
        'story_text': ' '.join(_sentence(shot['narration']) for shot in shots) if language == 'en' else ''.join(_sentence(shot['narration']) for shot in shots),
        'events': events,
        'shots': shots,
        'style_guide': style_guide,
    }


def _try_deepseek(fallback: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        provider_name = os.getenv('M1_REASONING_PROVIDER', 'deepseek_flash')
        model_name = os.getenv('M1_DEEPSEEK_FLASH_MODEL', 'deepseek-flash')
        provider = get_provider(provider_name)
        provider.model = model_name
        provider.default_model = model_name
    except Exception as exc:
        return fallback, {'status': 'fallback', 'model': None, 'detail': f'{type(exc).__name__}: {exc}'}
    prompt = {
        'task': '根据绘本结构生成适合4至8岁儿童的故事和分镜，不改变事实',
        'input': {
            'title': state['book'].get('title'),
            'style': state['book'].get('style'),
            'pages': [
                {
                    'page_no': page['page_no'],
                    'text': page['text']['normalized'],
                    'visual': page['visual_content'],
                }
                for page in state['pages']
            ],
        },
        'requirements': {
            'output': 'JSON对象，包含title、story_text、events、shots',
            'facts': '不得添加原绘本没有的情节',
            'continuity': '每镜包含start_state和end_state',
        },
    }
    try:
        response = provider.chat(ChatRequest(
            messages=[
                Message.system('你是儿童绘本故事导演，只输出JSON，保持原文事实和人物一致。'),
                Message.user(json.dumps(prompt, ensure_ascii=False)),
            ],
            temperature=0.2,
            json_mode=True,
            max_tokens=3500,
        ))
        generated = parse_json_object(response.content)
        if not generated.get('shots'):
            raise ValueError('模型没有返回shots')
        if len(generated['shots']) != len(state['pages']):
            raise ValueError('shots数量与页数不一致')
        merged = dict(fallback)
        merged['title'] = generated.get('title') or fallback['title']
        merged['story_text'] = generated.get('story_text') or fallback['story_text']
        merged['events'] = generated.get('events') or fallback['events']
        return merged, {'status': 'ok', 'model': response.model or model_name, 'provider': provider_name}
    except Exception as exc:
        return fallback, {'status': 'fallback', 'model': model_name, 'detail': f'{type(exc).__name__}: {exc}'}
    finally:
        provider.close()


def _validate_story(story: dict[str, Any], page_count: int) -> list[str]:
    errors = []
    shots = story.get('shots', [])
    if len(shots) != page_count:
        errors.append(f'shot count {len(shots)} != page count {page_count}')
    for index, shot in enumerate(shots, start=1):
        for key in ['shot_id', 'page_no', 'start_state', 'end_state', 'visual_prompt', 'narration']:
            if not shot.get(key):
                errors.append(f'shot {index} missing {key}')
        if shot.get('page_no') != index:
            errors.append(f'shot {index} page order mismatch')
    return errors


def write_story_package(package: dict[str, Any], output_dir: Path) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    story_path = output_dir / 'story_package.json'
    wu_json = output_dir / 'wu_storyboard_handoff.json'
    wu_md = output_dir / 'wu_storyboard_handoff.md'
    story_path.write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding='utf-8')
    handoff = {
        'schema_version': package['schema_version'],
        'book': package['book'],
        'style_guide': package['style_guide'],
        'characters': package['characters'],
        'shots': package['story']['shots'],
        'delivery_note': '每个分镜先生成关键帧，再用参考图和头尾状态生成视频；失败时只重跑单个shot。',
    }
    wu_json.write_text(json.dumps(handoff, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = [
        f"# {handoff['book'].get('title') or '绘本'} · M2分镜交接",
        '',
        '## 风格',
        handoff['style_guide'].get('global_style', ''),
        '',
        '## 角色卡',
    ]
    for card in handoff['characters']:
        lines.append(f"- {card['name']}（{card['character_id']}）：{card['visual_prompt']}")
    lines.extend(['', '## 分镜'])
    for shot in handoff['shots']:
        lines.extend([
            f"### {shot['shot_id']} · 第{shot['page_no']}页 · {shot['start']}-{shot['end']}秒",
            f"- 起始状态：{shot['start_state']}",
            f"- 动作：{shot['action']}",
            f"- 结束状态：{shot['end_state']}",
            f"- 旁白：{shot['narration']}",
            f"- 画面提示词：{shot['visual_prompt']}",
            f"- 负面提示词：{shot['negative_prompt']}",
            '',
        ])
    wu_md.write_text('\n'.join(lines), encoding='utf-8')
    return story_path, wu_json, wu_md


def build_story_package(
    m1_state: dict[str, Any],
    output_dir: Path,
    use_deepseek: bool = True,
) -> dict[str, Any]:
    fallback = _fallback_story(m1_state)
    story, generator = _try_deepseek(fallback, m1_state) if use_deepseek else (fallback, {'status': 'disabled'})
    cards = _character_cards(m1_state)
    errors = _validate_story(story, len(m1_state['pages']))
    package = {
        'schema_version': 'm2.0',
        'book': {
            'book_id': m1_state['book']['book_id'],
            'title': m1_state['book'].get('title'),
        },
        'characters': cards,
        'style_guide': story.get('style_guide', {}),
        'story': {
            'title': story.get('title'),
            'story_text': story.get('story_text'),
            'events': story.get('events', []),
            'shots': story.get('shots', []),
        },
        'generator': generator,
        'quality': {'status': 'invalid' if errors else 'pass', 'errors': errors},
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    write_story_package(package, output_dir)
    return package
