"""Sample-aligned, reusable overlay mixes. The continuous delivery pass applies the limiter once."""
from . import storage
from .media import executable


RATE = 48000
WINDOW_SAMPLES = 30 * RATE


def concat_file(path, parts, durations=None):
    with path.open('w', encoding='utf-8', newline='\n') as listing:
        for index,part in enumerate(parts):
            name = str(part).replace('\\', '/').replace("'", "'\\''")
            listing.write("file '" + name + "'\n")
            if durations is not None:listing.write(f'duration {durations[index]}\n')


def overlapping_tracks(tracks, left, right):
    result = []
    for track in tracks:
        overlap = max(left, track['start'])
        count = min(right, track['start'] + track['length']) - overlap
        if count > 0:
            skip = overlap - track['start']
            result.append({
                'source': track['source'], 'source_sample': track['trim'] + skip,
                'samples': count, 'delay': overlap - left, 'volume': track['volume'],
                'skip': skip, 'length': track['length'], 'fade_in': track['fade_in'],
                'fade_out': track['fade_out'], 'duck': track['duck'], 'voice': track['voice'],
            })
    return result


def build_window(output, count, parts, sources, root, cache, ffmpeg, filter_option):
    intervals = sorted((p['delay'] / RATE, (p['delay'] + p['samples']) / RATE) for p in parts if p['voice'])
    voice = []
    for start, end in intervals:
        if voice and start <= voice[-1][1]:
            voice[-1][1] = max(end, voice[-1][1])
        else:
            voice.append([start, end])
    # Float intermediates preserve sums above full scale for the continuous final limiter.
    scratch = [root / 'overlay-sum-a.wav', root / 'overlay-sum-b.wav']
    storage.require_volume_space([(cache.root,count*8+1024**2),
                                  (root,min(2,(max(1,len(parts))-1)//7)*(count*8+1024**2))])
    script = root / 'overlay.filters'
    previous = None
    try:
        for offset in range(0, max(1, len(parts)), 7):
            batch = parts[offset:offset + 7]
            args = ['-i', str(previous)] if previous else ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
            labels = ['[base]']
            filters = [f'[0:a]aformat=sample_fmts=fltp,atrim=end_sample={count},asetpts=PTS-STARTPTS[base]']
            cache.stats['max_inputs'] = max(cache.stats['max_inputs'], 1 + len(batch))
            for index, part in enumerate(batch, 1):
                source=sources[part['source']]
                # Old or sparse FLAC, MP3 and video containers can report a successful seek
                # with no packets. Trim by decoded sample count so a late cue cannot disappear.
                args += ['-protocol_whitelist', 'file,pipe', '-i', str(source)]
                chain = (f'[{index}:a]aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,'
                         f'atrim=start_sample={part["source_sample"]}:end_sample={part["source_sample"]+part["samples"]},'
                         f'asettb=1/{RATE},asetpts=PTS-STARTPTS+{part["skip"]},'
                         f'volume={part["volume"]}')
                if part['fade_in']:
                    chain += f',afade=t=in:ss=0:ns={part["fade_in"]}'
                if part['fade_out']:
                    chain += f',afade=t=out:ss={part["length"] - part["fade_out"]}:ns={part["fade_out"]}'
                chain += f',asetpts=PTS-STARTPTS,adelay={part["delay"]}S:all=1'
                if part['duck'] and voice:
                    condition = '+'.join(f'between(t,{a},{b})' for a, b in voice)
                    chain += f",volume='if({condition},0.3,1)':eval=frame"
                label = f'[t{index}]'
                filters.append(chain + label)
                labels.append(label)
            filters.append(''.join(labels) + f'amix=inputs={len(labels)}:duration=first:normalize=0[mix]')
            script.write_text(';'.join(filters), encoding='utf-8')
            last = offset + len(batch) >= len(parts)
            target = output if last else scratch[(offset // 7) % 2]
            codec = ['-c:a', 'wavpack', '-sample_fmt', 'fltp'] if last else ['-c:a', 'pcm_f32le']
            if not last:
                storage.require_space(root, count * 8 + 1024**2)
            ffmpeg(args + [filter_option(executable('ffmpeg')), str(script), '-map', '[mix]', *codec, str(target)])
            if previous:
                previous.unlink(missing_ok=True)
            previous = target
    finally:
        for path in [*scratch, script]:
            path.unlink(missing_ok=True)


def overlay_windows(tracks, duration, cache, root, source_for, ffmpeg, filter_option):
    sources = {}
    prepared = []
    for track in tracks:
        source = track['source_sha256']
        sources[source] = source_for(track)
        if track.get('mute'):
            continue
        trim = round(track.get('trim_in', 0) * RATE)
        length = round(track['trim_out'] * RATE) - trim
        prepared.append({'source': source, 'start': round(track.get('start', 0) * RATE),
                         'trim': trim, 'length': length, 'volume': float(track.get('volume', 1)),
                         'fade_in': min(length, round(track.get('fade_in', 0) * RATE)),
                         'fade_out': min(length, round(track.get('fade_out', 0) * RATE)),
                         'duck': bool(track.get('duck') and track.get('role') == 'music'),
                         'voice': track.get('role') == 'voiceover'})
    total = round(duration * RATE)
    windows = []
    for left in range(0, total, WINDOW_SAMPLES):
        right = min(total, left + WINDOW_SAMPLES)
        parts = overlapping_tracks(prepared, left, right)
        def build(output):
            build_window(output, right - left, parts, sources, root, cache, ffmpeg, filter_option)
        windows.append(cache.audio_window(parts, right - left, build))
    return windows
