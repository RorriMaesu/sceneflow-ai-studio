from .test_foundation import connected
from studio import production


def test_activity_reports_the_current_pause_without_hiding_explicit_work(connected):
    client, headers, store = connected
    project = store.create_project('Interviews', mode='hybrid')
    key = project['id']
    auto = production.queue_snapshot('director', {'project_id': key, 'scene_id': None}, automatic=True)
    production.pause(key)
    manual = production.queue_snapshot('export', {'project_id': key, 'scene_id': None, 'title': 'Cut after pause'})
    rows = client.get('/api/jobs', params={'project_id': key}, headers=headers).json()
    jobs = {job['id']: job for job in rows}
    assert 'paused' in jobs[auto['id']]['wait_reason']
    assert 'wait_reason' not in jobs[manual['id']]
    production.pause(key, False)
    assert all('wait_reason' not in job for job in production.activity_jobs(key))
