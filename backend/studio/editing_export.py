"""CPU-only assembly from frozen, verified media references."""
import hashlib
import json
import math
import re
from functools import lru_cache

from .media import add_asset,asset_path,executable,probe,run_tool
from .store import db


def export_space_plan(job_id,snapshot):
    """Cold-run estimate by allocation site. Later stage checks can use measured compressed sizes."""
    from . import storage
    from .audio_windows import RATE,WINDOW_SAMPLES
    timeline=snapshot['timeline'];config=timeline['settings'];clips=timeline['clips']
    fps=config.get('fps',30)
    seconds=sum(round((c['trim_out']-c.get('trim_in',0))/c.get('speed',1)*fps)/fps for c in clips)
    repeated=seconds*config.get('repeats',1)
    # The intermediate has one video stream and stereo lossless audio. Content entropy determines its actual size.
    video_rate=config.get('width',1920)*config.get('height',1080)*fps*.04
    intermediate=math.ceil(seconds*(video_rate+192000))
    all_cuts=all(c.get('transition','inherit')=='cut' or
                 (c.get('transition','inherit')=='inherit' and config.get('transition','cut')=='cut') for c in clips[:-1])
    layers=1+math.ceil(math.log(max(1,len(clips)),8 if all_cuts else 2))
    tracks=timeline.get('audio',[]) if config.get('audio_mode')=='mixed' else []
    overlay_bytes=math.ceil(repeated*RATE*8) if tracks else 0
    delivery=max(1024**2,math.ceil(repeated*(video_rate+32000)))
    scratch=delivery+(math.ceil(repeated*32000) if tracks else 0)+min(2,(max(1,len(tracks))-1)//7)*WINDOW_SAMPLES*8
    if config.get('loop') in ('crossfade','fade_black'):scratch+=intermediate
    if config.get('repeats',1)>1:scratch+=intermediate*config['repeats']
    scratch_folder=storage.export_folder(job_id);scratch_folder.mkdir(parents=True,exist_ok=True)
    return [('cache',storage.role_folder('cache'),layers*intermediate+overlay_bytes),
            ('scratch',scratch_folder,scratch),('delivery',storage.role_folder('exports'),delivery)]


def verified_source(item):
    path=asset_path(item['asset_id'])
    with path.open('rb') as file:
        digest=hashlib.file_digest(file,'sha256').hexdigest()
    if digest!=item['source_sha256']:
        raise ValueError('A frozen export source changed on disk. Reimport it before creating a new export.')
    return path


def tempo(speed):
    pieces=[]
    while speed<.5:pieces.append('atempo=0.5');speed/=.5
    while speed>2:pieces.append('atempo=2');speed/=2
    pieces.append(f'atempo={speed}')
    return ','.join(pieces)


def ffmpeg(args,timeout=1200):
    return run_tool([executable('ffmpeg'),'-y','-v','error','-filter_complex_threads','1',*args],timeout=timeout)


def encode_options(settings):
    codec='libx265' if settings.get('codec')=='h265' else 'libx264'
    extra=['-x265-params','pools=2:frame-threads=2:log-level=error','-tag:v','hvc1'] if codec=='libx265' else []
    return ['-c:v',codec,*extra,'-preset','fast','-crf',str(int(settings.get('crf',18))),'-threads','2','-pix_fmt','yuv420p','-c:a','aac','-ar','48000','-ac','2','-movflags','+faststart']


@lru_cache(maxsize=4)
def filter_file_option(binary):
    match=re.search(r'version (?:n)?(\d+)',run_tool([binary,'-version']))
    return '-/filter_complex' if match and int(match[1])>=7 else '-filter_complex_script'


def compatible_master(clips, durations, cache, root, source_for):
    """Stream-copy only whole, already verified sequence exports with matching decoder configuration."""
    from .audio_windows import concat_file
    from .media import MediaCancelled
    from .store import uid
    fps=cache.settings['fps']
    sources=[]
    signature=None
    for clip,seconds in zip(clips,durations):
        if clip.get('trim_in',0)!=0 or clip.get('speed',1)!=1 or clip.get('volume',1)!=1:return None
        row=db.one('SELECT kind,metadata FROM assets WHERE id=?',(clip['asset_id'],))
        if not row or row['kind']!='export':return None
        meta=json.loads(row['metadata'])
        if (meta.get('validation')!='decoded_and_probed' or meta.get('frames')!=round(seconds*fps)
                or meta.get('width')!=cache.settings['width'] or meta.get('height')!=cache.settings['height']
                or abs(meta.get('fps',0)-fps)>.0001 or meta.get('codec')!=('hevc' if cache.settings['codec']=='h265' else 'h264')):
            return None
        path=source_for(clip)
        streams=json.loads(run_tool([executable('ffprobe'),'-v','error','-show_streams','-show_data_hash','sha256',
                                     '-of','json',str(path)]))['streams']
        video=next((s for s in streams if s['codec_type']=='video'),{})
        if not video.get('extradata_hash') or video.get('pix_fmt')!='yuv420p' or float(video.get('start_time',0))!=0:return None
        fields=('codec_type','codec_name','codec_tag_string','profile','level','pix_fmt','extradata_hash','sample_aspect_ratio',
                'time_base','width','height','color_range','color_space','color_transfer','color_primaries',
                'sample_rate','channel_layout','channels')
        current=tuple(tuple(s.get(k) for k in fields) for s in streams)
        if signature is not None and current!=signature:return None
        signature=current
        sources.append(path)
    muted={bool(c.get('mute')) for c in clips}
    if len(muted)!=1:return None
    audible=not next(iter(muted)) and any(s['codec_type']=='audio' for s in streams)
    total=sum(round(d*fps) for d in durations)
    def build(output):
        listing=root/('master-'+uid()+'.txt')
        try:
            concat_file(listing,sources,durations)
            # Keep the movie's zero origin. The concat demuxer exposes AAC priming at
            # negative time; rebasing every stream to that packet delays the picture.
            args=['-copyts','-f','concat','-safe','0','-i',str(listing)]
            if not audible:args+=['-f','lavfi','-i','anullsrc=r=48000:cl=stereo']
            args+=['-map','0:v:0','-c:v','copy','-map','0:a:0' if audible else '1:a:0',
                   '-af',f'aresample=48000:async=1:first_pts=0,apad,atrim=end_sample={round(total/fps*48000)}',
                   '-c:a','alac','-ar','48000','-ac','2','-t',str(total/fps),'-video_track_timescale',str(fps*1000)]
            ffmpeg(args+[str(output)],timeout=max(1200,total/fps*4))
        finally:listing.unlink(missing_ok=True)
    try:
        node=cache.section({'stage':'verified-master-copy-v2','files':[c['source_sha256'] for c in clips],
                            'durations':durations,'audio':audible},total,build,inputs=2)
    except MediaCancelled:raise
    except ValueError as error:
        # A demuxer can discover incompatible timing only after opening the later files.
        if not str(error).startswith(('Media processing failed:', 'A rendered section failed')):raise
        return None
    return {**node,'first':0,'last':len(clips)-1},audible


def execute(job,snapshot):
    from .media import export_owner
    from .storage import export_folder
    folder=export_folder(job['id']);folder.mkdir(parents=True,exist_ok=True)
    token=export_owner.set({'job_id':job['id'],'store':db,'folder':folder})
    try:
        result=render(job,snapshot)
        for name in ('mix.m4a','delivery.mp4'):
            (folder/name).unlink(missing_ok=True)
            (folder/(name+'.checkpoint.json')).unlink(missing_ok=True)
        return result
    finally:
        export_owner.reset(token)
        # Only disposable files created by this renderer. Source media and reusable sections live elsewhere.
        for filename in ('loop.mp4', 'repeated.mp4', 'mixed.mp4', 'silent.mp4', 'captioned.mp4',
                         'captions.srt', 'overlay-concat.txt', 'repeat-concat.txt', 'audio.filters'):
            (folder / filename).unlink(missing_ok=True)


def render(job,snapshot):
    if db.one("SELECT id FROM assets WHERE job_id=? AND kind='export'",(job['id'],)):
        return
    timeline=snapshot['timeline'];settings=timeline['settings'];clips=timeline['clips']
    width=int(settings.get('width',1920));height=int(settings.get('height',1080));fps=int(settings.get('fps',30))
    durations=[round((float(c['trim_out'])-float(c.get('trim_in',0)))/float(c.get('speed',1))*fps)/fps for c in clips]
    if min(durations)<1/fps:
        raise ValueError('A trimmed clip is shorter than one export frame.')
    expected=sum(durations)
    from . import storage
    root=storage.export_folder(job['id']);root.mkdir(parents=True,exist_ok=True)
    from .render_cache import RenderCache,checkpoint
    cache=RenderCache(job,db,{'width':width,'height':height,'fps':fps,'codec':settings.get('codec','h264'),'crf':settings.get('crf',18),'fit':settings.get('fit','pad')})
    cache.stats['cold_space_estimate']={role:size for role,_,size in export_space_plan(job['id'],snapshot)}
    normalized=[];has_audio=False;verified={}
    def source_for(item):
        key=(item['asset_id'],item['source_sha256'])
        if key not in verified:verified[key]=verified_source(item)
        return verified[key]
    def intermediate_options():
        options=encode_options(settings)
        at=options.index('-c:a');options[at+1]='alac'
        return options+['-video_track_timescale',str(fps*1000)]
    def progress(value):
        db.execute('UPDATE jobs SET progress=? WHERE id=?',(value,job['id']))
    def progress_span(low,high,seconds):
        from .media import export_owner
        owner=export_owner.get()
        if owner:owner['progress_span']=(low,high,max(seconds,.001))

    # Normalize trim/speed/audio together; each clip has exactly one stereo track.
    progress_span(.05,.5,expected)
    master=compatible_master(clips,durations,cache,root,source_for) if snapshot.get('master_sequences') else None
    cache.stats['master_video_stream_copy']=bool(master)
    if master:
        node,has_audio=master
        normalized.append(node)
    for index,(clip,duration) in enumerate(zip([] if master else clips,durations)):
        progress_span(.05+.45*index/len(clips),.05+.45*(index+1)/len(clips),duration)
        source=source_for(clip);asset=db.one('SELECT kind,metadata FROM assets WHERE id=?',(clip['asset_id'],));metadata=json.loads(asset['metadata'])
        start=float(clip.get('trim_in',0));span=float(clip['trim_out'])-start;speed=float(clip.get('speed',1))
        args=['-protocol_whitelist','file,pipe','-ss',str(start),'-t',str(span)]
        if asset['kind']=='image':args=['-loop','1','-t',str(span)]
        args+=['-i',str(source)]
        sidecar=clip.get('audio_asset_id') and not metadata.get('audio_streams') and not clip.get('mute') and settings.get('audio_mode','silent')!='silent'
        if sidecar:
            audio_path=source_for({'asset_id':clip['audio_asset_id'],'source_sha256':clip['audio_source_sha256']})
            args+=['-protocol_whitelist','file,pipe','-i',str(audio_path)]
        if (not metadata.get('audio_streams') and not sidecar) or clip.get('mute') or settings.get('audio_mode','silent')=='silent':
            args+=['-f','lavfi','-t',str(duration),'-i','anullsrc=r=48000:cl=stereo'];audio='1:a:0';audio_filter='asetpts=PTS-STARTPTS'
        else:
            has_audio=True;audio='1:a:0' if sidecar else '0:a:0'
            audio_filter=f"asetpts=PTS-STARTPTS,{tempo(speed)},volume={float(clip.get('volume',1))}"
            if sidecar:
                audio_filter=(f'aresample=48000,atrim=start_sample={round(start*48000)}:'
                              f'end_sample={round((start+span)*48000)},'+audio_filter)
        fit='increase' if settings.get('fit')=='crop' else 'decrease'
        sizing=f'scale={width}:{height}:force_original_aspect_ratio={fit},'+(f'crop={width}:{height}' if fit=='increase' else f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black')
        video=f'setpts=(PTS-STARTPTS)/{speed},{sizing},setsar=1,fps={fps},format=yuv420p'
        frames=round(duration*fps)
        # Lossless audio in intermediates avoids AAC encoder delay at every edit.
        graph=f'[0:v]{video},tpad=stop_mode=clone:stop_duration=1[v];[{audio}]{audio_filter},aresample=48000,apad,atrim=end_sample={round(duration*48000)}[a]'
        recipe={'stage':'normalize','source':clip['source_sha256'],'kind':asset['kind'],'start':start,'span':span,'speed':speed,'graph':graph,'sidecar':clip.get('audio_source_sha256')}
        node=cache.section(recipe,frames,lambda output:ffmpeg(args+['-filter_complex',graph,'-map','[v]','-map','[a]','-t',str(duration),'-frames:v',str(frames),*intermediate_options(),str(output)]),inputs=2)
        normalized.append({**node,'first':index,'last':index})
        progress(.05+.45*(index+1)/len(clips))
    def boundary(index):
        choice=clips[index].get('transition','inherit')
        return settings.get('transition','cut') if choice=='inherit' else choice
    def combine(nodes,transition='cut'):
        frames=sum(n['frames'] for n in nodes)
        fade_frames=0
        if transition!='cut':
            boundary_index=nodes[0]['last']
            fade_frames=max(1,round(min(float(settings.get('transition_duration',.35)),durations[boundary_index]/3,durations[boundary_index+1]/3)*fps))
            frames-=fade_frames
        def build(output):
            if transition=='cut':
                # Relative cache names contain only hex digits; durations are explicit.
                listing=root/('concat-'+nodes[0]['key'][:12]+'-'+nodes[-1]['key'][:12]+'.txt')
                listing.write_text(''.join("file '"+str(n['path']).replace('\\','/').replace("'", "'\\''")+"'\nduration "+str(n['frames']/fps)+"\n" for n in nodes),encoding='utf-8')
                ffmpeg(['-f','concat','-safe','0','-i',str(listing),'-map','0:v:0','-map','0:a:0','-c:v','copy','-af',f'aresample=48000:async=1:first_pts=0,apad,atrim=end_sample={round(frames/fps*48000)}','-c:a','alac','-ar','48000','-ac','2','-t',str(frames/fps),'-video_track_timescale',str(fps*1000),str(output)],timeout=7200)
            else:
                length=fade_frames/fps;effect='fadeblack' if transition=='fade_black' else 'dissolve' if transition=='dissolve' else 'fade'
                graph=f'[0:v]settb=AVTB,setpts=PTS-STARTPTS[l];[1:v]settb=AVTB,setpts=PTS-STARTPTS[r];[l][r]xfade=transition={effect}:duration={length}:offset={nodes[0]["frames"]/fps-length},fps={fps},tpad=stop_mode=clone:stop_duration=1[v];[0:a][1:a]acrossfade=d={length}:c1=tri:c2=tri,apad,atrim=end_sample={round(frames/fps*48000)}[a]'
                ffmpeg(['-i',str(nodes[0]['path']),'-i',str(nodes[1]['path']),'-filter_complex',graph,'-map','[v]','-map','[a]','-frames:v',str(frames),'-t',str(frames/fps),*intermediate_options(),str(output)],timeout=7200)
        result=cache.section({'stage':'join','nodes':[n['key'] for n in nodes],'transition':transition,'fade_frames':fade_frames},frames,build,inputs=len(nodes))
        return {**result,'first':nodes[0]['first'],'last':nodes[-1]['last']}
    nodes=normalized
    progress_span(.5,.60,expected)
    cuts=all(boundary(i)=='cut' for i in range(len(clips)-1))
    while len(nodes)>1:
        next_level=[];size=8 if cuts else 2
        for offset in range(0,len(nodes),size):
            group=nodes[offset:offset+size]
            next_level.append(group[0] if len(group)==1 else combine(group,'cut' if cuts else boundary(group[0]['last'])))
        nodes=next_level;progress(.6)
    movie=nodes[0]['path'];elapsed=nodes[0]['frames']/fps
    expected=elapsed
    loop=settings.get('loop','none')
    repeats=int(settings.get('repeats',1))
    tracks=timeline.get('audio',[]) if settings.get('audio_mode')=='mixed' else []
    # Compressed intermediates are now known. Account for coexisting scratch and durable output
    # together if their configured destinations resolve to the same physical volume.
    base_bytes=movie.stat().st_size
    delivery_bytes=max(1024**2, base_bytes*repeats, round(expected*repeats*32000))
    scratch_bytes=delivery_bytes + (base_bytes if loop in ('fade_black','crossfade') else 0)
    if tracks:scratch_bytes+=round(expected*repeats*32000)
    if repeats>1:scratch_bytes+=base_bytes*repeats
    storage.require_volume_space([(root,scratch_bytes), (storage.role_folder('exports'),delivery_bytes)])
    from .audio_windows import overlay_windows,concat_file
    if loop in ['fade_black','crossfade']:
        length=max(1/fps,round(min(.5,expected/4)*fps)/fps);output=root/'loop.mp4'
        if loop=='fade_black':
            graph=f'[0:v]fade=t=in:d={length},fade=t=out:st={expected-length}:d={length}[v];[0:a]afade=t=in:d={length},afade=t=out:st={expected-length}:d={length}[a]'
        else:
            graph=f'[0:v]split=3[body][tail][head];[body]trim=start={length}:end={expected-length},setpts=PTS-STARTPTS[b];[tail]trim=start={expected-length},setpts=PTS-STARTPTS[t];[head]trim=end={length},setpts=PTS-STARTPTS[h];[t][h]xfade=transition=fade:duration={length}:offset=0[x];[b][x]concat=n=2:v=1:a=0[v];[0:a]asplit=3[ab][at][ah];[ab]atrim=start={length}:end={expected-length},asetpts=PTS-STARTPTS[ba];[at]atrim=start={expected-length},asetpts=PTS-STARTPTS[ta];[ah]atrim=end={length},asetpts=PTS-STARTPTS[ha];[ta][ha]acrossfade=d={length}[xa];[ba][xa]concat=n=2:v=0:a=1[a]'
            expected-=length
        graph=graph.replace('[v]','[loopv]').replace('[a]','[loopa]')+f';[loopv]fps={fps},tpad=stop_mode=clone:stop_duration=1[v];[loopa]apad[a]'
        ffmpeg(['-i',str(movie),'-filter_complex',graph,'-map','[v]','-map','[a]','-t',str(expected),*intermediate_options(),str(output)],timeout=max(1200,expected*12));movie=output
    if repeats>1:
        listing=root/'repeat-concat.txt'
        concat_file(listing, [movie]*repeats)
        expected*=repeats
        output=root/'repeated.mp4'
        ffmpeg(['-f','concat','-safe','0','-i',str(listing),'-map','0:v:0','-map','0:a:0','-c:v','copy',
                '-af',f'aresample=48000:async=1:first_pts=0,apad,atrim=end_sample={round(expected*48000)}',
                '-c:a','alac','-video_track_timescale',str(fps*1000),'-t',str(expected),str(output)],
               timeout=max(1200,expected*4))
        movie=output
    picture_recipe=[cache.tool, nodes[0]['key'], loop, repeats, expected]
    has_audio=has_audio or any(not track.get('mute') for track in tracks)
    silent=settings.get('audio_mode','silent')=='silent' or not has_audio
    args=['-i',str(movie)]
    maps=['-map','0:v:0','-c:v','copy']
    input_count=1
    if tracks and not silent:
        progress_span(.64,.76,expected)
        windows=overlay_windows(tracks,expected,cache,root,source_for,ffmpeg,filter_file_option)
        listing=root/'overlay-concat.txt'
        concat_file(listing,windows)
        # One continuous limiter preserves look-ahead and release through every window boundary.
        overlay_recipe=[path.stem for path in windows]
        mix=root/'mix.m4a'
        progress_span(.76,.85,expected)
        def finish_mix(target):
            ffmpeg(['-i',str(movie),'-f','concat','-safe','0','-i',str(listing),'-filter_complex',
                    '[0:a][1:a]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[mixed]',
                    '-map','[mixed]','-c:a','aac','-ar','48000','-ac','2','-t',str(expected),str(target)],
                   timeout=max(1200,expected*4))
        cache.stats['mix_resumed']=checkpoint(mix,['continuous-mix-v1',picture_recipe,overlay_recipe],finish_mix)
        args+=['-i',str(mix)]
        maps+=['-map','1:a:0','-c:a','copy']
        input_count+=1
    elif not silent:
        maps+=['-map','0:a:0','-c:a','aac','-ar','48000','-ac','2']
    subtitle_items=snapshot.get('captions',[])
    if subtitle_items:
        from .music_planning import subtitle_text
        if any(item['end']>expected+.25 for item in subtitle_items):raise ValueError('Captions extend past the video. Trim their times or lengthen your saved edit before exporting.')
        subtitle=root/'captions.srt';subtitle.write_text(subtitle_text(subtitle_items),encoding='utf-8')
        args+=['-f','srt','-i',str(subtitle)]
        maps+=['-map',f'{input_count}:s:0','-c:s','mov_text','-metadata:s:s:0','language=und']
    movie=root/'delivery.mp4'
    progress_span(.85,.90,expected)
    delivery_recipe=['delivery-v1',picture_recipe,overlay_recipe if tracks and not silent else [],silent,subtitle_items]
    cache.stats['mux_resumed']=checkpoint(movie,delivery_recipe,lambda target:ffmpeg(
        args+maps+['-t',str(expected),'-movflags','+faststart',str(target)],timeout=max(1200,expected*4)))
    progress(.9)
    progress_span(.90,.99,expected)
    def validate_delivery(validation):
        if validation['frames']!=round(expected*fps) or abs(validation.get('video_start',0))>.001:
            raise ValueError('The finished picture did not start at zero with the expected frame count. Completed sections are kept.')
        if validation.get('av_duration_difference',0)>max(.05,1/fps):raise ValueError('The finished audio and video lengths differ. Completed sections are kept; inspect the source timing before retrying.')
        if validation.get('subtitle_streams',0)!=(1 if subtitle_items else 0):raise ValueError('The finished video did not contain the expected caption track.')
        if validation['width']!=width or validation['height']!=height or abs(validation['fps']-fps)>.02 or abs(validation['duration']-expected)>max(.25,len(clips)/fps) or validation['audio_streams']!=(0 if silent else 1):
            raise ValueError(f'Export validation failed: observed {validation}; expected {width}x{height}, {fps} fps, {expected:.6f} seconds, {0 if silent else 1} audio tracks.')
    partial=bool(settings.get('partial'))
    add_asset(job['project_id'],None,job['id'],'export',movie,validate_output=validate_delivery,extra={'title':('Partial preview · ' if partial else '')+snapshot['title'],'partial':partial,'is_editing_preview':snapshot.get('is_editing_preview',False),'timeline_revision':snapshot['timeline_revision'],'caption_revision':snapshot.get('caption_revision',0),'source_asset_ids':[c['asset_id'] for c in clips],'validation':'decoded_and_probed','expected_duration':expected,'export_settings':settings,'loop_note':'Crossfade blends the boundary; it cannot guarantee matching scene content.','audio_tracks':len(tracks),'render_cache':cache.stats,'master_sequences':snapshot.get('master_sequences',[])})
