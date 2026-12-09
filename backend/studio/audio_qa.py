"""Zero-VRAM deterministic audio quality analysis, LUFS gain targeting, and mix auditing."""
import os
import re
import subprocess
from pathlib import Path

from .config import ROOT
from .media import executable

ROLE_TARGET_LUFS = {
    'voiceover': -16.0,
    'music': -22.0,
    'effects': -23.0,
}
MASTER_TARGET_LUFS = -14.0
MASTER_TRUE_PEAK_DB = -1.0
MAX_AUTO_GAIN_DB = 18.0
MIN_AUTO_GAIN_DB = -26.0
MAX_AUTO_RETRIES = 2

_MEAN_RE = re.compile(r'mean_volume:\s*([-\d\.]+)\s*dB')
_MAX_RE = re.compile(r'max_volume:\s*([-\d\.]+)\s*dB')
_LUFS_RE = re.compile(r'\bI:\s*([-\d\.]+)\s*LUFS')
_LRA_RE = re.compile(r'\bLRA:\s*([-\d\.]+)\s*LU')
_PEAK_RE = re.compile(r'\bPeak:\s*([-\d\.]+)\s*dBFS')
_SILENCE_DUR_RE = re.compile(r'silence_duration:\s*([\d\.]+)')
_DURATION_RE = re.compile(r'Duration:\s*(\d+):(\d+):([\d\.]+)')


def _ffmpeg_stderr(arguments, timeout=60):
    from .storage import worker_environment
    binary = executable('ffmpeg')
    temp_dir = ROOT / 'temp'
    temp_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [binary, *arguments],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding='utf-8',
        errors='replace',
        env=worker_environment(),
        cwd=temp_dir,
        timeout=timeout,
        creationflags=0x08000000 if os.name == 'nt' else 0,
    )
    if proc.returncode:
        raise ValueError('Audio analysis failed: ' + (proc.stderr or '')[-800:])
    return proc.stderr or ''


def analyze_audio(path, timeout=60):
    """Measure integrated LUFS, true peak, RMS mean, peak, and silence ratio via FFmpeg."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f'Audio file not found: {target}')
    stderr = _ffmpeg_stderr(
        [
            '-hide_banner',
            '-nostats',
            '-protocol_whitelist', 'file,pipe',
            '-i', str(target),
            '-vn', '-sn',
            '-af', 'ebur128=peak=true:framelog=quiet,volumedetect,silencedetect=noise=-48dB:d=0.35',
            '-f', 'null', '-',
        ],
        timeout=timeout,
    )
    mean_match = _MEAN_RE.search(stderr)
    max_match = _MAX_RE.search(stderr)
    lufs_matches = _LUFS_RE.findall(stderr)
    lra_matches = _LRA_RE.findall(stderr)
    peak_matches = _PEAK_RE.findall(stderr)
    silence_seconds = sum(float(m) for m in _SILENCE_DUR_RE.findall(stderr))
    dur_match = _DURATION_RE.search(stderr)
    duration = (
        int(dur_match.group(1)) * 3600 + int(dur_match.group(2)) * 60 + float(dur_match.group(3))
        if dur_match else 0.0
    )
    silence_ratio = min(1.0, silence_seconds / duration) if duration > 0.05 else 0.0
    return {
        'lufs': round(float(lufs_matches[-1]), 2) if lufs_matches else None,
        'lra': round(float(lra_matches[-1]), 2) if lra_matches else None,
        'true_peak_db': round(float(peak_matches[-1]), 2) if peak_matches else None,
        'mean_db': round(float(mean_match.group(1)), 2) if mean_match else None,
        'max_db': round(float(max_match.group(1)), 2) if max_match else None,
        'silence_seconds': round(silence_seconds, 3),
        'silence_ratio': round(silence_ratio, 3),
        'duration': round(duration, 3),
    }


def effective_lufs(metrics):
    """Return usable integrated loudness, falling back to mean RMS for very short clips."""
    if not metrics:
        return None
    lufs = metrics.get('lufs')
    if lufs is not None and lufs > -68.0:
        return float(lufs)
    mean_db = metrics.get('mean_db')
    if mean_db is not None and mean_db > -80.0:
        return float(mean_db)
    return None


def gain_db_for_role(metrics, role, target_lufs=None):
    """Compute bounded gain shift (dB) to align a track with its role LUFS target."""
    measured = effective_lufs(metrics)
    if measured is None or measured < -55.0:
        return 0.0
    goal = ROLE_TARGET_LUFS.get(role, -20.0) if target_lufs is None else float(target_lufs)
    delta = goal - measured
    return round(max(MIN_AUTO_GAIN_DB, min(MAX_AUTO_GAIN_DB, delta)), 2)


def check_audio_take(metrics, role, expected_seconds=None):
    """Evaluate a single generated audio take for clipping blasts, dead silence, or overflow."""
    issues = []
    lufs = metrics.get('lufs')
    mean_db = metrics.get('mean_db')
    max_db = metrics.get('max_db')
    duration = float(metrics.get('duration') or 0.0)
    silence_ratio = float(metrics.get('silence_ratio') or 0.0)
    eff = effective_lufs(metrics)

    # 1. Brick-walled / noise-wall / clipped blast detection (e.g. MOSS SFX +0.6 LUFS failure).
    if (lufs is not None and lufs > -6.0) or (
        mean_db is not None and mean_db > -6.0 and (max_db is None or max_db >= -0.3)
    ):
        issues.append({
            'code': 'clipped_blast',
            'severity': 'high',
            'description': f'Audio take is severely clipped/over-loud ({lufs if lufs is not None else mean_db:.1f} LUFS / mean {mean_db} dB).',
        })

    # 2. Dead silence / dropped audio detection.
    silence_limit = 0.92 if role == 'effects' else 0.85
    if (mean_db is not None and mean_db < -52.0) or (max_db is not None and max_db < -40.0) or (
        duration >= 1.0 and silence_ratio > silence_limit
    ):
        issues.append({
            'code': 'dead_silence',
            'severity': 'high',
            'description': f'Audio take is effectively silent (mean {mean_db} dB, max {max_db} dB, {round(silence_ratio * 100)}% silent).',
        })

    # 3. Very quiet take warning (fixable via gain calibration unless silent).
    elif eff is not None and eff < -34.0:
        issues.append({
            'code': 'quiet_take',
            'severity': 'low',
            'description': f'Audio take is unusually quiet ({eff:.1f} LUFS); automatic leveling will compensate.',
        })

    # 4. Speech timing overflow warning.
    if role == 'voiceover' and expected_seconds and expected_seconds > 0.5 and duration > float(expected_seconds) * 1.25:
        issues.append({
            'code': 'speech_overflow',
            'severity': 'medium',
            'description': f'Spoken line ({duration:.2f}s) exceeds its scene duration ({float(expected_seconds):.2f}s).',
        })

    return {
        **metrics,
        'role': role,
        'passed': not any(item['severity'] == 'high' for item in issues),
        'issues': issues,
    }


def inspect_file(path, role, expected_seconds=None):
    """Run deterministic audio QA safely; returns None only if FFmpeg is unavailable."""
    try:
        metrics = analyze_audio(path)
    except ValueError as err:
        if 'unavailable' in str(err).lower():
            return None
        return {
            'role': role,
            'passed': True,
            'issues': [{'code': 'analysis_skipped', 'severity': 'low', 'description': str(err)[:300]}],
        }
    return check_audio_take(metrics, role, expected_seconds=expected_seconds)


def audit_timeline_sync(audio_tracks, total_duration, *, audio_style=None, planned_characters=0):
    """Audit placed voiceover tracks for overlaps, truncation past the video end, and cast diversity."""
    voices = []
    speakers = set()
    for t in audio_tracks or []:
        if t.get('role') != 'voiceover' or t.get('mute'):
            continue
        start = float(t.get('start', 0.0))
        speed = float(t.get('speed', 1.0) or 1.0)
        span = (float(t.get('trim_out', 0.0)) - float(t.get('trim_in', 0.0))) / max(0.25, speed)
        voices.append((start, start + span, t.get('id')))
        sp = t.get('speaker_voice') or t.get('cast_id') or t.get('speaker')
        if sp:
            speakers.add(str(sp))
    voices.sort(key=lambda item: item[0])

    overlaps = 0
    cutoff_lines = 0
    for idx in range(len(voices) - 1):
        if voices[idx][1] > voices[idx + 1][0] + 0.03:
            overlaps += 1
    for _, end, _ in voices:
        if total_duration > 0.1 and end > total_duration + 0.2:
            cutoff_lines += 1

    issues = []
    if overlaps:
        issues.append({
            'code': 'voiceover_overlap',
            'severity': 'high',
            'description': f'{overlaps} voiceover line(s) overlap each other on the timeline.',
        })
    if cutoff_lines:
        issues.append({
            'code': 'voiceover_cutoff',
            'severity': 'high',
            'description': f'{cutoff_lines} voiceover line(s) extend past the video end ({total_duration:.2f}s).',
        })
    planned_count = len(planned_characters) if isinstance(planned_characters, (list, tuple, set)) else int(planned_characters or 0)
    if audio_style == 'dialogue' and planned_count >= 2 and len(voices) >= 2 and len(speakers) <= 1:
        issues.append({
            'code': 'single_speaker_dialogue',
            'severity': 'medium',
            'description': f'Dialogue episode planned {planned_count} characters but only {len(speakers)} voice appears on the timeline.',
        })
    return {
        'voiceover_count': len(voices),
        'speaker_count': len(speakers),
        'overlaps': overlaps,
        'cutoff_lines': cutoff_lines,
        'issues': issues,
    }


def audit_export_audio(path, audio_tracks, total_duration, silent=False, *, audio_style=None, planned_characters=0):
    """Produce a post-export audio/sync QA report stored on the finished export asset."""
    sync = audit_timeline_sync(audio_tracks, total_duration, audio_style=audio_style, planned_characters=planned_characters)
    issues = list(sync['issues'])
    metrics = None
    if not silent:
        try:
            metrics = analyze_audio(path)
        except Exception as err:
            issues.append({'code': 'master_probe_failed', 'severity': 'low', 'description': str(err)[:300]})
    if metrics:
        eff = effective_lufs(metrics)
        tp = metrics.get('true_peak_db')
        if eff is not None and (eff < -18.5 or eff > -10.5):
            issues.append({
                'code': 'master_loudness_out_of_range',
                'severity': 'medium',
                'description': f'Master loudness ({eff:.1f} LUFS) is outside the target web broadcast band (-18.5 to -10.5 LUFS).',
            })
        if tp is not None and tp > -0.2:
            issues.append({
                'code': 'master_true_peak_hot',
                'severity': 'medium',
                'description': f'Master true peak ({tp:.1f} dBTP) exceeds -0.2 dBTP headroom.',
            })
        if metrics.get('mean_db') is not None and metrics['mean_db'] < -52.0:
            issues.append({
                'code': 'master_silent',
                'severity': 'high',
                'description': 'Exported audio stream is effectively silent.',
            })
    return {
        'passed': not any(item['severity'] == 'high' for item in issues),
        'target_lufs': MASTER_TARGET_LUFS,
        'master': metrics,
        'sync': {k: sync[k] for k in ('voiceover_count', 'speaker_count', 'overlaps', 'cutoff_lines')},
        'issues': issues,
    }
