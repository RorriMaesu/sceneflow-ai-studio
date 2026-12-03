"""Open the bundled After Hours exercise as an ordinary, independently editable project."""
from contextlib import ExitStack
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from .config import APP_ROOT
from .exports import rebuild_timeline, save_timeline
from .media import add_asset, select_asset
from .security import require_session
from .store import Conflict, db, encode

router = APIRouter(prefix='/api/tutorial')


class PracticeEdit(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    title: str = Field(default='After Hours', min_length=1, max_length=160)
    take: Literal['wide', 'close'] = 'wide'
    trim: Literal[2, 4] = 2


def media_folder():
    for build in ('dist', 'public'):
        folder = APP_ROOT / 'frontend' / build / 'tutorial'
        if all((folder / (stem + extension)).is_file()
               for stem in ('arrival-wide', 'arrival-close', 'clock')
               for extension in ('.jpg', '.mp4')):
            return folder
    raise ValueError('The After Hours practice footage is missing. Reopen the SceneFlow installer to restore it.')


def add_practice_scene(project_id, title, description, movement, takes, selected, folder, rollback):
    scene = db.add_scene(project_id, title, {
        'summary': description, 'image_prompt': description, 'video_prompt': movement, 'duration': 4,
    })
    for stem in takes:
        metadata = {'provenance': 'bundled_tutorial', 'practice_take': stem}
        image = add_asset(project_id, scene['id'], None, 'image', folder / (stem + '.jpg'),
                          extra=metadata, rollback=rollback)
        video = add_asset(project_id, scene['id'], None, 'video', folder / (stem + '.mp4'),
                          source_asset_id=image['id'], extra=metadata, rollback=rollback)
        if stem == selected:
            select_asset(image['id'], approve=True)
            select_asset(video['id'], approve=True)


def open_practice_edit(edit):
    # A duplicate network request returns this exact project, even if it has
    # since been renamed or recut. A different request creates a fresh project.
    request_id = str(edit.request_id)
    recipe = encode([edit.title, edit.take, edit.trim])
    with ExitStack() as rollback:
        with db.transaction() as con:
            con.execute('''CREATE TABLE IF NOT EXISTS tutorial_project_requests(
                request_id TEXT PRIMARY KEY, recipe TEXT NOT NULL,
                project_id TEXT NOT NULL REFERENCES projects(id))''')
            previous = con.execute('''SELECT r.recipe, p.id, p.archived FROM tutorial_project_requests r
                JOIN projects p ON p.id=r.project_id WHERE r.request_id=?''', (request_id,)).fetchone()
            if previous:
                if previous['recipe'] != recipe:
                    raise Conflict('These practice choices changed. Restart the practice edit to make a new copy.')
                if previous['archived']:
                    raise Conflict('This practice project was archived. Restart the practice edit to make a new copy.')
                return db.project(previous['id'])

            folder = media_folder()
            project = db.create_project(edit.title, 'The last train rolls into Meridian Station as its clock reaches midnight.',
                                        mode='manual', settings={'paused': True, 'auto_export': False})
            pid = project['id']
            add_practice_scene(pid, 'Arrival', 'Meridian Station at blue hour. A teal train arrives with amber-lit windows.',
                               'Follow the last train into the station.', ('arrival-wide', 'arrival-close'),
                               'arrival-' + edit.take, folder, rollback)
            add_practice_scene(pid, 'Platform clock', 'A cream clock under the platform canopy, with the train behind it.',
                               'Hold on the clock as the train rolls past and the hands reach midnight.',
                               ('clock',), 'clock', folder, rollback)
            timeline = rebuild_timeline(pid)
            clips = timeline['clips']
            clips[1]['trim_out'] = edit.trim
            save_timeline(pid, timeline['revision'], clips, [], {
                **timeline['settings'], 'width': 768, 'height': 432, 'fps': 24,
                'audio_mode': 'silent', 'export_title': edit.title,
            })
            con.execute('INSERT INTO tutorial_project_requests VALUES(?,?,?)', (request_id, recipe, pid))
        rollback.pop_all()
    return db.project(pid)


@router.post('/project')
def create_practice_project(edit: PracticeEdit, session=Depends(require_session)):
    return open_practice_edit(edit)
