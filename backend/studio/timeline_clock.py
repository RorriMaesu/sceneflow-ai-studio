"""Frame-aligned clip timing shared by sequence export and dialogue placement."""
import math


def clip_durations(clips, fps):
    return [round((float(c['trim_out'])-float(c.get('trim_in',0)))/float(c.get('speed',1))*fps)/fps for c in clips]


def transition_frames(settings, left, right, fps):
    return max(1,round(min(float(settings.get('transition_duration',.35)),left/3,right/3)*fps))


def scene_starts(timeline):
    settings=timeline['settings']
    clips=timeline['clips']
    fps=int(settings.get('fps',30))
    durations=clip_durations(clips,fps)
    starts={}
    frame=0
    for i,clip in enumerate(clips):
        starts.setdefault(clip['scene_id'],frame/fps)
        frame+=round(durations[i]*fps)
        transition=clip.get('transition','inherit')
        if transition=='inherit':transition=settings.get('transition','cut')
        if i+1<len(clips) and transition!='cut':
            frame-=transition_frames(settings,durations[i],durations[i+1],fps)
    return starts


def move_anchored_speech(tracks,clips,settings):
    if not any(t.get('script_anchor') for t in tracks):return
    starts=scene_starts({'clips':clips,'settings':settings})
    for track in tracks:
        anchor=track.get('script_anchor')
        if not anchor:continue
        if (not isinstance(anchor,dict) or not isinstance(anchor.get('scene_id'),str)
            or any(not isinstance(anchor.get(k),(float,int)) or not math.isfinite(anchor[k]) or anchor[k]<0 for k in ('offset','last_start'))):
            raise ValueError('A dialogue track has an invalid shot anchor.')
        if track.get('start',0)!=anchor['last_start']:
            track.pop('script_anchor')
            continue
        if anchor['scene_id'] not in starts:
            raise ValueError('A dialogue track follows a shot removed from this cut. Remove the track or keep it at a fixed position before saving.')
        track['start']=starts[anchor['scene_id']]+anchor['offset']
        if track['start']>36000:raise ValueError('Dialogue placement exceeds the supported sequence length.')
        track['script_anchor']={**anchor,'last_start':track['start']}
