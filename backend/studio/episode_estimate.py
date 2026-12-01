"""Estimate visual generation time from this episode's measured ComfyUI executions."""
import logging
import math
import sqlite3


MINIMUM_SAMPLES = 3


def record_execution(store, job_id, prompt_id, messages):
    """Comfy timestamps are milliseconds. Job submission and collection can be hours apart after a restart."""
    started = None
    for event in messages or ():
        if not isinstance(event, (tuple, list)) or len(event) != 2:
            continue
        name, details = event
        if not isinstance(details, dict) or not prompt_id or details.get('prompt_id') != prompt_id:
            continue
        stamp = details.get('timestamp')
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0:
            continue
        if name == 'execution_start':
            started = stamp
        elif name in ('execution_success', 'execution_error', 'execution_interrupted') and started and stamp > started:
            try:
                store.execute('INSERT OR IGNORE INTO visual_execution_times VALUES(?,?,?)',
                              (job_id, started / 1000, stamp / 1000))
            except sqlite3.Error:
                logging.getLogger(__name__).exception('Could not save execution timing for job %s', job_id)
            return


def estimate(store, episode_id, remaining_shots):
    # Keep one row per execution. Multiple files from a take do not add machine time.
    result = store.one("""
        WITH accepted AS MATERIALIZED (
            SELECT s.id, s.project_id FROM production_sequences q
            JOIN scenes s ON s.project_id=q.project_id
            JOIN assets a ON a.id=s.selected_video_id AND a.scene_id=s.id AND a.project_id=s.project_id
            JOIN jobs selected ON selected.id=a.job_id AND selected.scene_id=s.id AND selected.project_id=s.project_id
            WHERE q.episode_id=? AND NOT COALESCE(json_extract(s.body,'$.disabled'),0)
              AND a.kind='video' AND a.approved=1 AND selected.kind='video' AND selected.status='completed'
              AND a.source_asset_id IS s.selected_image_id
              AND COALESCE(json_extract(a.metadata,'$.provenance'),'')!='user_import'
              AND json_type(a.metadata,'$.duration') IN ('integer','real') AND json_extract(a.metadata,'$.duration')>0
        ), attempts AS (
            SELECT a.id AS shot, j.id, t.started, t.finished
            FROM accepted a JOIN jobs j ON j.project_id=a.project_id AND j.scene_id=a.id AND j.kind IN ('image','video')
            LEFT JOIN visual_execution_times t ON t.job_id=j.id
            WHERE j.status='completed' OR t.job_id IS NOT NULL OR j.started IS NOT NULL
        ), measured AS (
            SELECT shot FROM attempts GROUP BY shot HAVING COUNT(*)=COUNT(finished)
        ), intervals AS (
            SELECT a.*, MAX(finished) OVER (ORDER BY started,finished,id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) previous_end
            FROM attempts a JOIN measured m ON m.shot=a.shot
        ), shots AS (
            SELECT shot, COUNT(*) n, SUM(MAX(0, finished-MAX(started,COALESCE(previous_end,started)))) seconds
            FROM intervals GROUP BY shot
        )
        SELECT COUNT(*) sample_shots, COALESCE(SUM(n),0) attempts, MIN(seconds) fastest, MAX(seconds) slowest
        FROM shots WHERE seconds>0
        """, (episode_id,))
    enough = result['sample_shots'] >= MINIMUM_SAMPLES and remaining_shots > 0
    return {'sample_shots': result['sample_shots'], 'attempts': result['attempts'],
            'remaining_shots': remaining_shots, 'minimum_samples': MINIMUM_SAMPLES,
            'low_seconds': math.floor(result['fastest'] * remaining_shots) if enough else None,
            'high_seconds': math.ceil(result['slowest'] * remaining_shots) if enough else None}
