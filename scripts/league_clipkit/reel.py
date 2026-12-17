"""Join approved clips in editorial order with a consistent output format."""
import subprocess
import tempfile
from pathlib import Path

from .sources import write


def produce_reel(project, output):
    import av
    import imageio_ffmpeg
    from .reel_mix import build_mix, measure
    from .reel_render import render_segments
    from .reel_timeline import compile_timeline
    from .media import contact_sheet

    output = Path(output).resolve()
    if output.suffix.lower() != '.mp4' or output.exists():
        raise ValueError('Choose a new .mp4 output path')
    timeline = compile_timeline(project)
    folder = output.with_name(output.stem + '-project')
    folder.mkdir(parents=True, exist_ok=True)
    write(folder/'timeline.json', timeline)
    ffmpeg = [imageio_ffmpeg.get_ffmpeg_exe(), '-hide_banner', '-loglevel', 'error', '-nostdin']
    parts = render_segments(timeline, output.parent/'.reel-cache', ffmpeg)
    report = build_mix(timeline, folder, ffmpeg)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        directory = Path(directory)
        playlist = directory / 'segments.txt'
        # Use fixed relative names so project paths require no ffconcat escaping.
        import os
        import shutil
        names = []
        for index, part in enumerate(parts):
            name = f'{index:04}.mp4'
            try:
                os.link(part, directory/name)
            except OSError:
                shutil.copy2(part, directory/name)
            names.append(f"file '{name}'\n")
        playlist.write_text(''.join(names), encoding='ascii')
        candidate = directory/'film.mp4'
        adjustment = 0.0
        for _ in range(4):
            command = [*ffmpeg, '-y', '-f', 'concat', '-i', str(playlist), '-i', str(folder/'master.wav'),
                       '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '320k']
            if adjustment:
                command += ['-af', f'volume={adjustment}dB']
            subprocess.run([*command, '-movflags', '+faststart', str(candidate)], check=True)
            if report.get('silent'):
                break
            decoded = measure(ffmpeg, candidate)
            if decoded['true_peak_dbtp'] <= -1:
                report.update(decoded_aac=decoded, aac_trim_db=adjustment)
                break
            adjustment -= decoded['true_peak_dbtp'] + 1.1
        else:
            raise RuntimeError('Decoded reel audio failed the true-peak limit')
        with av.open(str(candidate)) as media:
            video, audio = media.streams.video[0], media.streams.audio[0]
            if video.frames != timeline['frames'] or abs(float(video.duration*video.time_base - audio.duration*audio.time_base)) > .05:
                raise RuntimeError('Reel frame count or audio/video duration differs from the timeline')
        candidate.rename(output)
    write(folder/'mix-report.json', report)
    credits = '\n'.join(str(credit) for credit in timeline['credits'])
    (folder/'CREDITS.txt').write_text(credits + '\n', encoding='utf-8')
    contact_sheet(output, folder/'contact.jpg', game_start=0)
    return {'reel': str(output), 'project': str(folder), 'frames': timeline['frames'], 'fps': timeline['fps'],
            'mix_report': report}


def build_reel(clips, output):
    import av
    import imageio_ffmpeg

    output = Path(output).resolve()
    clips = [Path(clip).resolve(strict=True) for clip in clips]
    if output.suffix.lower() != '.mp4' or output.exists():
        raise ValueError('Choose a new .mp4 output path')
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = [imageio_ffmpeg.get_ffmpeg_exe(), '-hide_banner', '-loglevel', 'error', '-nostdin']
    with tempfile.TemporaryDirectory(prefix='league-reel-', dir=output.parent) as directory:
        directory = Path(directory)
        segments = []
        for index, clip in enumerate(clips):
            with av.open(str(clip)) as media:
                if not media.streams.video:
                    raise ValueError(f'Clip has no video: {clip}')
                has_audio = bool(media.streams.audio)
            segment = directory / f'{index:04}.mp4'
            command = [*ffmpeg, '-i', str(clip)]
            if not has_audio:
                command += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
            command += ['-map', '0:v:0', '-map', '0:a:0' if has_audio else '1:a:0',
                        '-vf', ('scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,'
                                'pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30'),
                        '-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-pix_fmt', 'yuv420p',
                        '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709',
                        '-af', 'apad', '-c:a', 'aac', '-ac', '2', '-ar', '48000', '-shortest', str(segment)]
            subprocess.run(command, check=True)
            segments.append(f"file '{segment.name}'\n")
        playlist = directory / 'clips.txt'
        playlist.write_text(''.join(segments), encoding='ascii')
        combined = directory / 'reel.mp4'
        subprocess.run([*ffmpeg, '-f', 'concat', '-i', str(playlist), '-c', 'copy',
                        '-movflags', '+faststart', str(combined)], check=True)
        combined.rename(output)
    return {'reel': str(output), 'clips': len(clips), 'format': '1080p30 with stereo audio'}
