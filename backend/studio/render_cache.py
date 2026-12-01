"""Content-addressed, verified render sections. Cache loss only costs recomputation."""
import hashlib,json,os
from . import storage
from .media import probe,run_tool,executable
from .store import encode,uid

RECIPE=2
PIN_SCHEMA = '''CREATE TABLE IF NOT EXISTS render_cache_pins(
    directory TEXT, key TEXT, job_id TEXT, PRIMARY KEY(directory,key,job_id))'''


def digest(path):
    with path.open('rb') as handle:return hashlib.file_digest(handle,'sha256').hexdigest()


def checkpoint(path, recipe, build):
    """Resume a completed final stage only when its recipe and committed bytes still agree."""
    key=hashlib.sha256(encode(recipe).encode()).hexdigest()
    record=path.with_suffix(path.suffix+'.checkpoint.json')
    if path.is_file() and record.is_file() and record.stat().st_size<=4096:
        try:
            note=json.loads(record.read_text(encoding='utf-8'))
            if note['key']==key and note['sha256']==digest(path):return True
        except (ValueError,KeyError,OSError):pass
    temporary=path.with_name(path.stem+'.part'+path.suffix)
    note=record.with_suffix('.part')
    try:
        build(temporary)
        note.write_text(encode({'key':key,'sha256':digest(temporary)}),encoding='utf-8')
        os.replace(temporary,path)
        os.replace(note,record)
    finally:
        temporary.unlink(missing_ok=True)
        note.unlink(missing_ok=True)
    return False

class RenderCache:
    def __init__(self,job,store,settings):
        self.job=job;self.store=store;self.settings=settings
        self.root=storage.role_folder('cache')/'render-sections-v2'
        storage.reject_links(self.root);self.root.mkdir(parents=True,exist_ok=True)
        store.execute(PIN_SCHEMA)
        store.execute("""DELETE FROM render_cache_pins WHERE job_id IN
                     (SELECT id FROM jobs WHERE status IN ('completed','cancelled','failed','superseded'))""")
        self.tool=run_tool([executable('ffmpeg'),'-version']).splitlines()[0]
        self.stats={'reused':0,'rendered':0,'invalid':0,'max_inputs':0,'recipe':RECIPE,
                    'audio_reused':0,'audio_rendered':0}

    def pin(self, key):
        self.store.execute('INSERT OR IGNORE INTO render_cache_pins VALUES(?,?,?)',
                           (str(self.root), key, self.job['id']))

    def audio_window(self, recipe, samples, build):
        # Independent of picture geometry, frame rate and source selection.
        key = hashlib.sha256(encode(['overlay-float-v2', self.tool, samples, recipe]).encode()).hexdigest()
        self.pin(key)
        path = storage.reject_links(self.root / (key + '.wv'))
        record = storage.reject_links(self.root / (key + '.audio.json'))
        if path.is_file() and record.is_file():
            try:
                if record.stat().st_size > 4096:
                    raise ValueError()
                entry = json.loads(record.read_text(encoding='utf-8'))
                if entry['samples'] != samples or entry['sha256'] != digest(path):
                    raise ValueError()
                os.utime(record, None)
                self.stats['audio_reused'] += 1
                return path
            except (KeyError, ValueError, OSError):
                self.stats['invalid'] += 1
        storage.require_space(self.root, samples * 8 + 1024**2)
        temporary = self.root / (key + '.' + uid() + '.part.wv')
        note = self.root / (key + '.' + uid() + '.part.json')
        try:
            build(temporary)
            streams = json.loads(run_tool([executable('ffprobe'), '-v', 'error', '-show_streams',
                                           '-of', 'json', str(temporary)]))['streams']
            if (len(streams) != 1 or streams[0].get('codec_name') != 'wavpack' or
                    streams[0].get('time_base') != '1/48000' or streams[0].get('duration_ts') != samples or
                    streams[0].get('channels') != 2 or streams[0].get('sample_fmt') != 'fltp'):
                raise ValueError('The audio window did not contain the requested stereo samples.')
            note.write_text(encode({'samples': samples, 'sha256': digest(temporary)}), encoding='utf-8')
            os.replace(temporary, path)
            os.replace(note, record)
            self.stats['audio_rendered'] += 1
        finally:
            temporary.unlink(missing_ok=True)
            note.unlink(missing_ok=True)
        return path

    def section(self,recipe,frames,build,inputs=1):
        key=hashlib.sha256(encode({'recipe_version':RECIPE,'tool':self.tool,'settings':self.settings,'inputs':recipe,'frames':frames}).encode()).hexdigest()
        self.pin(key)
        path=storage.reject_links(self.root/(key+'.mp4'));record=storage.reject_links(self.root/(key+'.json'))
        self.stats['max_inputs']=max(self.stats['max_inputs'],inputs)
        if path.is_file() and record.is_file():
            try:
                if record.stat().st_size>4096:raise ValueError()
                value=json.loads(record.read_text(encoding='utf-8'))
                if value['frames']!=frames or value['sha256']!=digest(path):raise ValueError()
                os.utime(record, None)
                self.stats['reused']+=1
                return {'path':path,'frames':frames,'key':key}
            except (ValueError,KeyError,OSError):self.stats['invalid']+=1
        storage.require_space(self.root,max(64*1024**2,frames*self.settings['width']*self.settings['height']*.04+frames/self.settings['fps']*192000))
        temporary=storage.reject_links(self.root/(key+'.'+uid()+'.part.mp4'))
        try:
            build(temporary)
            info=probe(temporary)
            if info['frames']!=frames or info['width']!=self.settings['width'] or info['height']!=self.settings['height'] or abs(info['fps']-self.settings['fps'])>.02 or info['audio_streams']!=1:raise ValueError('A rendered section failed its frame, size or audio check. Earlier sections are kept.')
            value={'sha256':digest(temporary),'frames':frames,'bytes':temporary.stat().st_size}
            os.replace(temporary,path)
            note=record.with_name(record.name+'.'+uid()+'.part');note.write_text(encode(value),encoding='utf-8');os.replace(note,record)
            self.stats['rendered']+=1
        finally:temporary.unlink(missing_ok=True)
        return {'path':path,'frames':frames,'key':key}
