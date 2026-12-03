"""Portable production membership and guided-shot identity."""
import json

from .store import now, uid


def production_snapshot(con, identifier):
    row = con.execute('SELECT * FROM productions WHERE id=?', (identifier,)).fetchone()
    if not row:
        raise KeyError('Production not found')
    episodes = con.execute('SELECT * FROM production_episodes WHERE production_id=? ORDER BY season,number', (identifier,))
    sequences = con.execute('''SELECT s.* FROM production_sequences s JOIN production_episodes e ON e.id=s.episode_id
                               WHERE e.production_id=? ORDER BY e.season,e.number,s.position''', (identifier,))
    outlines = con.execute('SELECT * FROM production_outlines WHERE production_id=? ORDER BY created', (identifier,))
    return {'production': dict(row), 'episodes': list(map(dict, episodes)),
            'sequences': list(map(dict, sequences)), 'outlines': list(map(dict, outlines))}


def register(mapping, identifier):
    if not isinstance(identifier, str) or not identifier or identifier in mapping:
        raise ValueError('Bundle identifiers must be nonempty and globally unique.')
    mapping[identifier] = uid()


def check_structure(bundle, members, mapping):
    from .productions import Episode, NewProduction, Outline, Sequence
    if not isinstance(bundle, dict) or set(bundle) != {'production', 'episodes', 'sequences', 'outlines'}:
        raise ValueError('The production backup is missing its episode or sequence index.')
    production = bundle['production']
    NewProduction.model_validate({key: production[key] for key in ('title', 'purpose', 'brief')})
    if not isinstance(production['canon'], str) or len(production['canon']) > 12000:
        raise ValueError('The production story guide is invalid.')
    register(mapping, production['id'])
    root = production['root_project_id']
    if not members or members[0]['project']['id'] != root:
        raise ValueError('The production backup has no matching shared project.')
    episodes, positions, projects, numbers = set(), set(), {root}, set()
    for row in bundle['episodes']:
        Episode.model_validate({key: row[key] for key in Episode.model_fields})
        register(mapping, row['id'])
        key = (row['season'], row['number'])
        if row['production_id'] != production['id'] or key in numbers:
            raise ValueError('The production has a duplicate or unrelated episode.')
        episodes.add(row['id'])
        numbers.add(key)
    for row in bundle['sequences']:
        Sequence.model_validate({'title': row['title']})
        register(mapping, row['id'])
        key = (row['episode_id'], row['position'])
        if (row['episode_id'] not in episodes or row['project_id'] in projects or key in positions
                or not isinstance(row['position'], int) or row['position'] < 1):
            raise ValueError('A sequence has an invalid episode, position or project.')
        projects.add(row['project_id'])
        positions.add(key)
    if projects != {member['project']['id'] for member in members}:
        raise ValueError('The production backup is missing a member project or contains an unrelated project.')
    job_ids = {row['id'] for row in members[0]['tables']['jobs'] if row['kind'] == 'outline'}
    for row in bundle['outlines']:
        register(mapping, row['id'])
        if row['production_id'] != production['id'] or row['job_id'] not in job_ids or row['status'] not in ('pending','applied'):
            raise ValueError('A season outline does not belong to this production.')
        Outline.model_validate_json(row['body'])


def restore_structure(hierarchy, mapping, insert, remap):
    original = hierarchy['production']
    restored = remap(original, mapping)
    restored.update(title=original['title'] + ' — Restored', created=now(), updated=now())
    insert('productions', restored)
    for key, table in [('episodes','production_episodes'), ('sequences','production_sequences'), ('outlines','production_outlines')]:
        for row in hierarchy[key]:
            insert(table, remap(row, mapping))
    return {'id': restored['id'], 'title': restored['title'], 'restore_kind': 'production'}


def guided_info(manifest):
    project = manifest['project']
    scenes = manifest['tables']['scenes']
    if manifest['version'] == 4:
        guide = manifest.get('guided_shot')
        if (not isinstance(guide, dict) or set(guide) != {'scene_id', 'prompt'}
                or guide['scene_id'] not in {s['id'] for s in scenes}
                or not isinstance(guide['prompt'], str) or not 3 <= len(guide['prompt'].strip()) <= 1200):
            raise ValueError('The guided shot is missing its original scene or description.')
        return guide
    # Earlier releases omitted the guide row. Recognize their exact single-shot template.
    if project['mode'] != 'automatic' or not project['title'].startswith('First AI shot - ') or len(scenes) != 1:
        return None
    prompt = project['brief']
    body = json.loads(scenes[0]['body'])
    if (isinstance(prompt, str) and 3 <= len(prompt.strip()) <= 1200 and body.get('video_prompt') == prompt
            and body.get('image_prompt') == 'Opening frame of a single cinematic shot. ' + prompt):
        return {'scene_id': scenes[0]['id'], 'prompt': prompt}
    return None
