"""Compact destinations for waits that require a creator's decision."""
from .store import encode


def add_wait_context(store, items):
    queued = {}
    for job in items:
        reason = (job.get('error') or '').lower()
        if job['status'] == 'awaiting_review':
            if 'storyboard' in reason or 'approve planning' in reason:
                job['approval_kind'] = 'storyboard'
            elif job['kind'] == 'video' and job['source_asset_id'] and 'still' in reason:
                job['approval_kind'] = 'photo'
        if job['status'] == 'queued':
            queued[job['id']] = job
    if not queued:
        return
    ids = encode(list(queued))
    with store.connect() as con:
        tables = {r[0] for r in con.execute("""SELECT name FROM sqlite_master WHERE type='table' AND name IN
            ('episode_workflows','production_sequences','production_episodes','production_state','production_runs')""")}
        if {'episode_workflows','production_sequences','production_episodes'} <= tables:
            for r in con.execute("""SELECT j.id,e.id episode_id,e.production_id FROM jobs j
                JOIN episode_workflows w ON w.paused=1 AND (w.episode_id=json_extract(j.snapshot,'$.episode_beats') OR EXISTS (
                    SELECT 1 FROM production_sequences s WHERE s.episode_id=w.episode_id AND
                    (s.project_id=j.project_id OR (j.kind='master_export' AND s.project_id IN (
                        SELECT json_extract(value,'$.project_id') FROM json_each(j.snapshot,'$.master_sequences'))))))
                JOIN production_episodes e ON e.id=w.episode_id WHERE j.id IN (SELECT value FROM json_each(?))""", (ids,)):
                queued[r['id']]['wait'] = {'kind':'episode_paused','episode_id':r['episode_id'],'production_id':r['production_id']}
        if {'production_state','production_runs'} <= tables:
            for r in con.execute("""SELECT j.id FROM jobs j JOIN production_state p ON p.project_id=j.project_id AND p.paused=1
                LEFT JOIN production_runs r ON r.project_id=j.project_id WHERE j.id IN (SELECT value FROM json_each(?))
                AND NOT (COALESCE(json_extract(j.snapshot,'$.automatic'),0)=0
                    AND (j.kind IN ('export','master_export','qa') OR COALESCE(json_extract(j.snapshot,'$.manual_override'),0)=1)
                    AND COALESCE(json_extract(j.snapshot,'$.manual_requested_at'),j.created)>COALESCE(r.paused_at,0))""", (ids,)):
                queued[r['id']].setdefault('wait', {'kind':'project_paused'})
        for r in con.execute("""SELECT j.id, dependency.value dependency_id, previous.status FROM jobs j, json_each(j.dependencies) dependency
            LEFT JOIN jobs previous ON previous.id=dependency.value WHERE j.id IN (SELECT value FROM json_each(?))
            AND previous.status IS NOT 'completed' ORDER BY CASE WHEN previous.status IN ('failed','cancelled','superseded','needs_attention')
            THEN 0 ELSE 1 END,dependency.key""", (ids,)):
            queued[r['id']].setdefault('wait', {'kind':'dependency','job_id':r['dependency_id'],'status':r['status']})
