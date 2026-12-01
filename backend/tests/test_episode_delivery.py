"""Opt-in acceptance test. Run directly with python backend/tests/test_episode_delivery.py."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import pytest


@pytest.mark.skipif(
    os.environ.get('SCENEFLOW_EPISODE_ACCEPTANCE') != '1',
    reason='Set SCENEFLOW_EPISODE_ACCEPTANCE=1 to render the 20-minute episode.',
)
def test_episode_delivery():
    # Studio modules bind their database and paths at import. A fresh process
    # also isolates this check when other tests have already imported Studio.
    subprocess.run([sys.executable, '-B', str(Path(__file__).resolve())], check=True, timeout=900)


def media_command(*args):
    result = subprocess.run(args, check=False, capture_output=True, timeout=180)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace'))
    return result.stdout


def make_source(ffmpeg, path, rgb, frequency):
    color = '0x%02x%02x%02x' % rgb
    media_command(
        ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', f'color=c={color}:s=160x90:r=2:d=120',
        '-f', 'lavfi', '-i', f'sine=frequency={frequency}:sample_rate=48000:duration=0.3',
        '-af', 'apad', '-t', '120', '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1',
        '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ac', '2', '-ar', '48000', str(path),
    )


def check_master(ffmpeg, ffprobe, path, colors):
    info = json.loads(media_command(
        ffprobe, '-v', 'error', '-count_frames', '-show_streams', '-show_format', '-of', 'json', str(path),
    ))
    video, audio = info['streams']
    measured = {name: float(stream['duration']) for name, stream in
                [('container', info['format']), ('video', video), ('audio', audio)]}
    assert (video['codec_name'], video['width'], video['height']) == ('h264', 160, 90)
    assert (video['avg_frame_rate'], int(video['nb_read_frames'])) == ('2/1', 2400)
    assert (audio['codec_name'], audio['channels'], int(audio['sample_rate'])) == ('aac', 2, 48000)
    assert all(duration == 1200 for duration in measured.values()), measured
    assert int(video['start_pts']) == int(audio['start_pts']) == 0
    for sequence, expected in enumerate(colors):
        rgb = media_command(
            ffmpeg, '-nostdin', '-v', 'error', '-ss', str(sequence * 120), '-i', str(path),
            '-frames:v', '1', '-vf', 'scale=1:1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1',
        )
        assert len(rgb) == 3 and max(abs(a-b) for a,b in zip(rgb, expected)) <= 8, (sequence, list(rgb))


def render_episode(workspace, ffmpeg, ffprobe):
    from fastapi.testclient import TestClient
    from studio.app import app
    from studio.config import PORT, ROOT, private
    from studio.media import asset_path
    from studio.production import Dispatcher, migrate
    from studio.resource_broker import broker
    from studio.store import db

    assert ROOT == (workspace / 'studio').resolve()
    migrate()
    origin = f'http://127.0.0.1:{PORT}'
    # Send real in-process HTTP requests without starting background services.
    client = TestClient(app, base_url=origin)
    headers = {'Origin': origin}

    def api(method, path, **kwargs):
        response = client.request(method, path, headers=headers, **kwargs)
        assert response.status_code == 200, (path, response.status_code, response.text)
        return response.json()

    async def run_job(dispatcher, job_id, kind):
        job = dispatcher.next_job()
        assert job and (job['id'], job['kind']) == (job_id, kind)
        reason = await broker.acquire(job)
        assert reason is None, reason
        try:
            await dispatcher.execute(job)
        finally:
            await broker.release_if_terminal()
        status = db.one('SELECT status,error FROM jobs WHERE id=?', (job_id,))
        assert status['status'] == 'completed', status

    token = api('POST', '/api/pair', json={'code':private['pair_code']})['token']
    headers['Authorization'] = f'Bearer {token}'
    request = {
        'request_id':'delivery-proof', 'title':'The returning signal', 'premise':'A signal changes at the relay.',
        'target_seconds':1200, 'sequence_seconds':120,
    }
    ids = api('POST', '/api/episode-workflows', json=request)
    assert api('POST', '/api/episode-workflows', json=request) == ids
    production = f"/api/productions/{ids['production_id']}"
    workflow = f"{production}/episodes/{ids['episode_id']}/workflow"
    plan = api('GET', workflow)
    assert not plan['approved'] and len(plan['sequences']) == 10
    beats = [{'title':f'Relay {i}', 'beat':f'The crew hears pulse {i}.'} for i in range(1, 11)]
    plan = api('POST', workflow+'/plan', json={
        'revision':plan['revision'], 'target_seconds':1200, 'sequence_seconds':120, 'beats':beats,
    })
    plan = api('POST', workflow+'/approve', json={'revision':plan['revision']})
    assert plan['approved'] and not plan['ready'] and plan['actual_seconds'] == 0
    assert [s['target_seconds'] for s in plan['sequences']] == [120] * 10

    colors = [(220,25,25), (25,50,220), (25,180,55), (215,185,20), (180,40,190),
              (35,180,190), (200,85,25), (80,45,200), (70,155,100), (180,110,135)]
    dispatcher = Dispatcher()
    for index, sequence in enumerate(plan['sequences']):
        project = f"/api/projects/{sequence['project_id']}"
        scene = api('POST', project+'/scenes', json={'title':beats[index]['title']})
        source = workspace / f'sequence-{index}.mp4'
        make_source(ffmpeg, source, colors[index], 350+index*50)
        with source.open('rb') as upload:
            api('POST', project+'/import-media', params={'scene_id':scene['id']},
                files={'file':(source.name, upload, 'video/mp4')})
        edit = api('POST', project+'/timeline/rebuild', json={'partial':False})
        assert len(edit['clips']) == 1 and edit['clips'][0]['trim_out'] == 120
        edit['settings'].update(width=160, height=90, fps=2, codec='h264', crf=30,
                                audio_mode='preserve', fit='pad', transition='cut', loop='none', repeats=1)
        edit = api('PATCH', project+'/timeline', json=edit)
        queue = api('POST', project+'/export', json={'revision':edit['revision']})
        if index == 5:
            paused = api('POST', workflow+'/pause', json={'revision':plan['revision']})
            assert paused['paused'] and dispatcher.next_job() is None
            dispatcher = Dispatcher()
            assert dispatcher.next_job() is None and api('GET', workflow)['actual_seconds'] == 600
            plan = api('POST', workflow+'/resume', json={'revision':paused['revision']})
        asyncio.run(run_job(dispatcher, queue['job_id'], 'export'))

    completed = api('GET', workflow)
    review = api('GET', production+'/master')
    assert completed['ready'] and completed['actual_seconds'] == 1200
    assert len(review['episodes']) == 1 and review['episodes'][0]['ready']
    assert [s['seconds'] for s in review['episodes'][0]['sequences']] == [120] * 10
    queue = api('POST', production+'/master', json={'revision':review['revision'], 'episode_ids':[ids['episode_id']]})
    asyncio.run(run_job(dispatcher, queue['job_id'], 'master_export'))
    result = api('GET', production+'/master')['exports'][0]
    assert api('GET', workflow)['master_asset_id'] == result['id'] and result['job_id'] == queue['job_id']
    assert result['metadata']['validation'] == 'decoded_and_probed'
    counts = {row['kind']:row['total'] for row in db.all('SELECT kind,COUNT(*) AS total FROM jobs GROUP BY kind')}
    assert counts == {'export':10, 'master_export':1}
    assert [s['start'] for s in result['metadata']['master_sequences']] == list(range(0, 1200, 120))
    movie = asset_path(result['id'])
    ticket = api('POST', f"/api/assets/{result['id']}/download-ticket", json={})
    response = client.get(ticket['url'], headers={'Origin':origin})
    assert response.status_code == 200 and 'attachment;' in response.headers['content-disposition']
    assert response.content == movie.read_bytes()
    check_master(ffmpeg, ffprobe, movie, colors)


if __name__ == '__main__':
    ffmpeg, ffprobe = shutil.which('ffmpeg'), shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        sys.exit('Install FFmpeg with libx264 and FFprobe and add both programs to PATH.')
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='sceneflow-episode-') as directory:
        workspace = Path(directory).resolve()
        os.environ.update(STUDIO_ROOT=str(workspace/'studio'), STUDIO_PORT='8770',
                          TMP=str(workspace), TEMP=str(workspace), TMPDIR=str(workspace))
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        render_episode(workspace, ffmpeg, ffprobe)
    print(f'Passed in {time.monotonic()-started:.1f}s: 10 sequences, 20:00, 2400 frames, stereo AAC at 48 kHz.')
