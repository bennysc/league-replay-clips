"""Render reusable film segments from a compiled reel timeline."""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .reel_timeline import FPS, speed_map

WIDTH, HEIGHT = 1920, 1080


def file_digest(path):
    with open(path, 'rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def draw_card(segment):
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    canvas = Image.new('RGB', (WIDTH, HEIGHT), '#111c2e')
    if segment['art']:
        with Image.open(segment['art']) as art:
            canvas = ImageOps.fit(art.convert('RGB'), canvas.size)
    draw = ImageDraw.Draw(canvas, 'RGBA')
    draw.rectangle((0, 160, WIDTH, 342), fill=(12, 23, 38, 232))
    draw.rectangle((100, 190, 112, 314), fill='#40d6be')
    for label, y, size in [('title', 187, 65), ('subtitle', 270, 38)]:
        value = segment[label]
        while size > 12:
            try:
                font = ImageFont.truetype('DejaVuSans.ttf', size)
            except OSError:
                font = ImageFont.load_default(size=size)
            if draw.textlength(value, font=font) <= WIDTH-260:
                break
            size -= 2
        draw.text((138, y), value, font=font, fill='#f7fbff')
    return canvas


def play_frames(segment):
    import av
    from PIL import ImageEnhance, ImageOps

    with av.open(segment['source']) as media:
        stream = media.streams.video[0]
        codec_frames = (frame for frame in media.decode(stream) if frame.pts is not None)
        current = next(codec_frames)
        first_time = float(current.time)
        following = next(codec_frames, None)
        origin = segment['start']
        decisive = segment['slow_at']
        last_image = None
        for relative in speed_map(segment['end']-origin, None if decisive is None else decisive-origin):
            timestamp = first_time+origin+relative
            while following is not None and float(following.time) <= timestamp + 1e-7:
                current, following = following, next(codec_frames, None)
                last_image = None
            if last_image is None:
                image = ImageOps.pad(current.to_image(), (WIDTH, HEIGHT), color='black')
                if segment['grade']:
                    image = ImageEnhance.Contrast(image).enhance(1.06)
                last_image = image.tobytes()
            yield last_image


def render_segments(timeline, cache, ffmpeg):
    cache.mkdir(parents=True, exist_ok=True)
    engine = file_digest(__file__)
    result = []
    for segment in timeline['segments']:
        assets = [segment.get('art'), segment.get('source')]
        key_data = {key: value for key, value in segment.items() if key != 'timeline_in'}
        key_data.update(engine=engine, assets=[file_digest(path) for path in assets if path])
        key = hashlib.sha256(json.dumps(key_data, sort_keys=True).encode()).hexdigest()
        path = cache / f'{key}.mp4'
        if not path.exists():
            with tempfile.TemporaryDirectory(dir=cache) as temporary:
                target = Path(temporary) / 'segment.mp4'
                command = [*ffmpeg, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{WIDTH}x{HEIGHT}',
                           '-r', str(FPS), '-i', 'pipe:0', '-an', '-c:v', 'libx264', '-preset', 'veryfast',
                           '-crf', '16', '-threads', '4', '-pix_fmt', 'yuv420p', '-color_primaries', 'bt709',
                           '-color_trc', 'bt709', '-colorspace', 'bt709', str(target)]
                with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
                    try:
                        frames = (draw_card(segment).tobytes(),) * segment['frames'] if segment['kind'] == 'card' else play_frames(segment)
                        for frame in frames:
                            encoder.stdin.write(frame)
                    except BaseException:
                        encoder.terminate()
                        raise
                    finally:
                        encoder.stdin.close()
                    if encoder.wait():
                        raise RuntimeError(f'Could not render {segment["kind"]} segment')
                os.replace(target, path)
        result.append(path)
    return result
