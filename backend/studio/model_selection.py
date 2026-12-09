"""Task-based default model & workflow selection with automatic efficiency ranking."""
from .adapters import BUILTINS, registry
from .config import settings
from .resources import resources

GIB = 1024 ** 3
TEXT_FAST_FAMILIES = ('qwen3.5', 'qwen3', 'qwen2.5', 'gemma4', 'gemma3', 'gemma', 'llama', 'mistral')
TEXT_SLOW_FAMILIES = ('deepseek-r1', 'gpt-oss', 'qwq')
VISION_PREFERRED_FAMILIES = ('qwen2.5vl', 'qwen3-vl', 'qwen3.5', 'gemma4', 'gemma3', 'llava', 'minicpm-v')


def _is_local_model(model):
    name = str(model.get('name', ''))
    return (
        bool(name)
        and not model.get('remote_host')
        and not model.get('remote_model')
        and not name.endswith('-cloud')
        and ':cloud' not in name
    )


def _gpu_budget(gpu_total=None):
    reserve = max(2 * GIB, int(settings.get('vram_reserve_mb', 1800)) * 1024 ** 2)
    if gpu_total is None:
        gpu = resources().get('gpu') or {}
        gpu_total = gpu.get('total')
    if isinstance(gpu_total, (int, float)) and gpu_total > 0:
        return max(2 * GIB, int(gpu_total) - reserve)
    return 8 * GIB


def _llm_rank(model, budget):
    size = int(model.get('size') or 0)
    name = str(model.get('name', '')).lower()
    fits = size == 0 or size <= budget
    if 2.5 * GIB <= size <= 7.5 * GIB:
        band = 0
    elif 7.5 * GIB < size <= 11.5 * GIB:
        band = 1
    elif 0 < size < 2.5 * GIB:
        band = 2
    else:
        band = 3
    if any(tok in name for tok in TEXT_SLOW_FAMILIES):
        family = 3
    elif 'vl' in name:
        family = 2
    elif any(tok in name for tok in TEXT_FAST_FAMILIES):
        family = 0
    else:
        family = 1
    efficiency = size if (band == 0 and size) else abs(size - int(4.5 * GIB)) if size else int(8 * GIB)
    return (0 if fits else 1, band, family, efficiency, name)


def _vision_rank(model, budget):
    size = int(model.get('size') or 0)
    name = str(model.get('name', '')).lower()
    fits = size == 0 or size <= budget
    if 2.2 * GIB <= size <= 8.5 * GIB:
        band = 0
    elif 0 < size < 2.2 * GIB or 8.5 * GIB < size <= 11.5 * GIB:
        band = 1
    else:
        band = 2
    family = 0 if any(tok in name for tok in VISION_PREFERRED_FAMILIES) else 1
    efficiency = size if (band == 0 and size) else abs(size - int(4.5 * GIB)) if size else int(8 * GIB)
    return (0 if fits else 1, band, family, efficiency, name)


def completion_candidates(models):
    return [
        m for m in (models or [])
        if _is_local_model(m) and 'completion' in (m.get('capabilities') or [])
    ]


def vision_candidates(models):
    return [
        m for m in (models or [])
        if _is_local_model(m) and 'vision' in (m.get('capabilities') or [])
    ]


def recommend_llm(models, gpu_total=None):
    candidates = completion_candidates(models)
    if not candidates:
        return None
    budget = _gpu_budget(gpu_total)
    return sorted(candidates, key=lambda m: _llm_rank(m, budget))[0]


def ranked_llms(models, gpu_total=None):
    budget = _gpu_budget(gpu_total)
    return sorted(completion_candidates(models), key=lambda m: _llm_rank(m, budget))


def recommend_qa_model(models, gpu_total=None):
    candidates = vision_candidates(models)
    if not candidates:
        return None
    budget = _gpu_budget(gpu_total)
    return sorted(candidates, key=lambda m: _vision_rank(m, budget))[0]


def ranked_qa_models(models, gpu_total=None):
    budget = _gpu_budget(gpu_total)
    return sorted(vision_candidates(models), key=lambda m: _vision_rank(m, budget))


def catalog_workflows(workflows=None):
    """Return discovered workflows merged with builtin metadata so selectors never appear blank."""
    items = list(workflows) if workflows is not None else registry.list()
    by_id = {w['id']: dict(w) for w in items if w.get('id')}
    for original in BUILTINS:
        if original['id'] not in by_id:
            by_id[original['id']] = {
                **original,
                'status': 'unavailable',
                'reasons': ['Connect ComfyUI to verify nodes and model files.'],
                'tested': False,
            }
    ordered = [by_id[o['id']] for o in BUILTINS if o['id'] in by_id]
    seen = {o['id'] for o in BUILTINS}
    for w in items:
        if w.get('id') and w['id'] not in seen:
            ordered.append(by_id[w['id']])
            seen.add(w['id'])
    return ordered


def recommend_workflow(
    task,
    workflows=None,
    *,
    reference_images=False,
    image_editing=False,
    first_last_frame=False,
):
    items = [w for w in catalog_workflows(workflows) if w.get('task') == task]
    if not items:
        return None
    if task == 'text_to_image':
        if image_editing:
            filtered = [w for w in items if w.get('capabilities', {}).get('masked_composite') or w.get('capabilities', {}).get('image_editing')]
        elif reference_images:
            filtered = [w for w in items if w.get('capabilities', {}).get('reference_images')]
        else:
            filtered = [w for w in items if not w.get('capabilities', {}).get('reference_images')]
        pool = filtered or items
        default_order = {'qwen-image-21': 0, 'qwen-image-21-reference': 0}
    else:
        if first_last_frame:
            filtered = [w for w in items if w.get('capabilities', {}).get('first_last_frame')]
        else:
            filtered = [w for w in items if not w.get('capabilities', {}).get('first_last_frame')]
        pool = filtered or items
        default_order = {'wan22-i2v': 0, 'wan22-first-last': 0}

    def rank(w):
        ready = 0 if w.get('status') == 'ready' else 1
        tested = 0 if w.get('tested') else 1
        preferred = default_order.get(w.get('id'), 1)
        return (ready, tested, preferred, w.get('name', w.get('id', '')))

    return sorted(pool, key=rank)[0]


def resolve_workflow_id(kind, configured=None, scene=None, project=None, workflows=None):
    task = 'text_to_image' if kind == 'image' else 'image_to_video'
    body = (scene or {}).get('body', {})
    config = (project or {}).get('settings', {})
    refs = body.get('reference_asset_ids', config.get('reference_asset_ids', [])) if kind == 'image' else []
    has_ending = bool(kind == 'video' and body.get('ending_asset_id'))
    value = configured
    if not value or value == 'auto':
        best = recommend_workflow(
            task,
            workflows,
            reference_images=bool(refs),
            first_last_frame=has_ending,
        )
        return best['id'] if best else ('qwen-image-21' if kind == 'image' else 'wan22-i2v')
    if kind == 'image' and refs and value == 'qwen-image-21':
        return 'qwen-image-21-reference'
    if kind == 'video' and has_ending and value == 'wan22-i2v':
        return 'wan22-first-last'
    return value


async def resolve_llm(configured=None, models=None, exclude=None):
    from .director import llm_models, model_details
    if not configured or configured == 'auto':
        if models is None:
            models = await llm_models()
        excluded = set(exclude or ())
        pool = [m for m in models if m.get('name') not in excluded]
        best = recommend_llm(pool)
        if not best:
            if excluded:
                raise ValueError('No alternative local text-generation Ollama model is available.')
            raise ValueError('No installed local text-generation Ollama model was found.')
        return best['name'], best
    details = await model_details(configured)
    if 'completion' not in details.get('capabilities', []):
        raise ValueError(f'Model {configured} does not support text generation.')
    return configured, details


async def resolve_qa_model(configured=None, models=None, exclude=None):
    from .director import llm_models, model_details
    if not configured or configured == 'auto':
        if models is None:
            models = await llm_models()
        excluded = set(exclude or ())
        pool = [m for m in models if m.get('name') not in excluded]
        best = recommend_qa_model(pool)
        if not best:
            raise ValueError('No installed local vision model was found. Continue with manual review or disable AI QA.')
        return best['name'], best
    details = await model_details(configured)
    if 'vision' not in details.get('capabilities', []):
        raise ValueError('The selected QA model does not advertise vision support.')
    return configured, details


async def model_defaults_summary():
    from . import audio_engine, model_library
    from .director import llm_models
    hw = resources()
    gpu = hw.get('gpu') or {}
    gpu_total = gpu.get('total')
    try:
        ollama = await llm_models()
        ollama_connected = True
    except Exception:
        ollama = []
        ollama_connected = False
    llms = ranked_llms(ollama, gpu_total)
    visions = ranked_qa_models(ollama, gpu_total)
    workflows = catalog_workflows()
    img_wfs = [w for w in workflows if w.get('task') == 'text_to_image']
    vid_wfs = [w for w in workflows if w.get('task') == 'image_to_video']
    best_llm = llms[0] if llms else None
    best_qa = visions[0] if visions else None
    best_img = recommend_workflow('text_to_image', workflows)
    best_vid = recommend_workflow('image_to_video', workflows)

    packs = {p['id']: p for p in model_library.list_packs()}
    audio_status = {
        k: {
            'id': k,
            'name': packs[k]['name'] if k in packs else k,
            'state': packs[k]['state'] if k in packs else 'needs_download',
            'ready': bool(packs.get(k, {}).get('state') == 'ready'),
            'qualified': bool(audio_engine.qualification(k)),
        }
        for k in ('voices-small', 'voices-expressive', 'music', 'effects')
    }

    return {
        'ollama_connected': ollama_connected,
        'gpu': gpu,
        'settings': {
            'default_mode': settings.get('default_mode', 'hybrid'),
            'default_llm': settings.get('default_llm', 'auto'),
            'default_image_workflow': settings.get('default_image_workflow', 'auto'),
            'default_video_workflow': settings.get('default_video_workflow', 'auto'),
            'default_qa_model': settings.get('default_qa_model', 'auto'),
            'default_qa_enabled': bool(settings.get('default_qa_enabled', False)),
            'default_voice': settings.get('default_voice', 'Ryan'),
            'default_audio_style': settings.get('default_audio_style', 'dialogue'),
            'default_chain_style_reference': bool(settings.get('default_chain_style_reference', False)),
            'default_auto_audio': bool(settings.get('default_auto_audio', True)),
            'default_auto_captions': bool(settings.get('default_auto_captions', True)),
            'default_step_down_on_oom': bool(settings.get('default_step_down_on_oom', True)),
        },
        'reference_workflow_ready': any(w.get('id') == 'qwen-image-21-reference' and w.get('status') == 'ready' for w in img_wfs),
        'recommended': {
            'llm': best_llm['name'] if best_llm else None,
            'image_workflow': best_img['id'] if best_img else 'qwen-image-21',
            'video_workflow': best_vid['id'] if best_vid else 'wan22-i2v',
            'qa_model': best_qa['name'] if best_qa else None,
            'voice': 'Ryan',
        },
        'choices': {
            'llm': [
                {'name': m['name'], 'size': m.get('size', 0), 'capabilities': m.get('capabilities', [])}
                for m in llms
            ],
            'qa_model': [
                {'name': m['name'], 'size': m.get('size', 0), 'capabilities': m.get('capabilities', [])}
                for m in visions
            ],
            'image_workflow': [
                {'id': w['id'], 'name': w.get('name', w['id']), 'status': w.get('status', 'unavailable'), 'reasons': w.get('reasons', []), 'tested': bool(w.get('tested'))}
                for w in img_wfs
            ],
            'video_workflow': [
                {'id': w['id'], 'name': w.get('name', w['id']), 'status': w.get('status', 'unavailable'), 'reasons': w.get('reasons', []), 'tested': bool(w.get('tested'))}
                for w in vid_wfs
            ],
            'voice': [
                {'id': vid, 'label': label}
                for vid, label in audio_engine.VOICES.items()
            ],
        },
        'audio_packs': audio_status,
    }
