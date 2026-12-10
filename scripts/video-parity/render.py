import asyncio
import json
from pathlib import Path
import subprocess
import sys
from PIL import Image, ImageChops, ImageStat
from itertools import groupby

from services.presentation_video_service import (
    SlideTiming, VideoRenderOptions, _capture_slide_stills, _video_preview_window, _write_concat_file,
    build_animated_ffmpeg_args, build_composition_slides, build_ffmpeg_args,
    plan_animated_segments, trim_video_encode_args,
)
from utils.ffmpeg_utils import get_ffmpeg_binary, run_ffmpeg
from utils.hyperframes_composition import write_hyperframes_project
from utils.hyperframes_runner import gsap_script_path, render_hyperframes_project, HyperFramesRenderError
from utils.llm_calls.generate_slide_animations import SlideTween
from utils.subtitle_utils import Cue, write_webvtt

async def main():
    directory = Path(sys.argv[1])
    metadata = json.loads((directory / 'slides.json').read_text())
    ffmpeg = get_ffmpeg_binary()
    avatar = str(directory / 'avatar.mp4')
    await run_ffmpeg([
        '-f', 'lavfi', '-i', 'color=c=green:s=160x90:r=30:d=1',
        '-pix_fmt', 'yuv420p', avatar,
    ])
    captions = str(directory / 'captions.vtt')
    write_webvtt([Cue(.3, .7, 'Una card con sottotitoli')], captions)
    for resolution, fps in [('720p', 24), ('1080p', 30), ('1440p', 24)]:
        out = directory / resolution
        out.mkdir(exist_ok=True)
        subtitles = {'720p': 'burned', '1080p': 'soft', '1440p': 'none'}[resolution]
        options = VideoRenderOptions(
            resolution=resolution, fps=fps, crossfade_seconds=0.25, subtitles_mode=subtitles,
        )
        timings = [
            SlideTiming(0, 0, None, '', 0, 0.0, 1.0, actor='video',
                        avatar_path=avatar, avatar_box=(900, 80, 160, 90)),
            SlideTiming(1, 1, None, '', 0, 1.0, 1.0),
        ]
        pages = await _capture_slide_stills(metadata, options, str(out))
        concat = str(out / 'slides.txt')
        _write_concat_file(pages, timings, concat)
        still = str(out / 'static.mp4')
        args = build_ffmpeg_args(
            concat_path=concat, image_paths=[p.path for p in pages], timings=timings,
            vtt_path=captions if subtitles != "none" else None, options=options, language_code='it', output_path=still,
        )
        await run_ffmpeg(args)
        segments = plan_animated_segments(timings, [0.25, None], fps)
        tweens = [[SlideTween('e0', {'opacity': 0, 'y': 35}, .25, 0, 'power2.out')], []]
        markup = [entry['html'] for entry in metadata['slides']]
        project = str(out / 'hyperframes')
        clip = str(out / 'clip.mp4')
        write_hyperframes_project(
            project, build_composition_slides(segments, markup, tweens, fps),
            width=options.width, height=options.height, gsap_path=str(gsap_script_path()),
            chart_scripts=metadata["chart_scripts"],
        )
        try:
            await render_hyperframes_project(project, clip, fps=fps)
        except HyperFramesRenderError as exc:
            print(exc.stderr_tail, flush=True)
            raise
        animated = str(out / 'animated.mp4')
        args = build_animated_ffmpeg_args(
            clip_path=clip, segments=segments, timings=timings, vtt_path=captions if subtitles != "none" else None,
            options=options, language_code='it', output_path=animated,
        )
        await run_ffmpeg(args)
        preview = str(out / 'preview.mp4')
        start, end = _video_preview_window(timings, 1, options)
        args[-1] = preview
        trim_video_encode_args(args, start / fps, end / fps)
        await run_ffmpeg(args)

        def frame(source, index, filename):
            subprocess.run([
                ffmpeg, '-v', 'error', '-y', '-i', source, '-vf', f'select=eq(n\\,{index})',
                '-frames:v', '1', str(filename),
            ], check=True)
            return Image.open(filename).convert('RGB')

        for index in (start, fps, end - 2):
            a = frame(animated, index, out / f'full-{index}.png')
            b = frame(preview, index - start, out / f'preview-{index}.png')
            assert max(ImageStat.Stat(ImageChops.difference(a, b)).mean) <= 5, (resolution, index)

        for key, t in [('card', '0.75'), ('smart', '1.5')]:
            for path in [still, animated]:
                filename = path.replace('.mp4', f'-{key}.png')
                subprocess.run([get_ffmpeg_binary(), '-v', 'error', '-y', '-ss', t, '-i', path,
                                '-frames:v', '1', filename], check=True)
            def read(name):
                return Image.open(out / f'{name}-{key}.png').convert('RGB').resize((1280,720))
            a, b = read('static'), read('animated')
            reference = (81,128,204) if key == 'card' else (202,68,68)
            position = (700,100) if key == 'card' else (700,500)
            for image in [a,b]:
                assert max(abs(p-q) for p,q in zip(image.getpixel(position),reference)) <= 10, (resolution,key,image.getpixel(position))
            # Compare the ink bounds of each separate line; two different wraps
            # can have the same total number of dark rows.
            if key == 'card':
                def line_boxes(image):
                    mask = image.crop((100, 80, 667, 235)).convert('L').point(lambda p: 255 if p < 120 else 0)
                    rows = [y for y in range(mask.height) if mask.crop((0, y, mask.width, y + 1)).getbbox()]
                    boxes = []
                    for _, group in groupby(enumerate(rows), lambda pair: pair[1] - pair[0]):
                        line = [y for _, y in group]
                        left, _, right, _ = mask.crop((0, line[0], mask.width, line[-1] + 1)).getbbox()
                        boxes.append((left, line[0], right, line[-1]))
                    return boxes

                editor = Image.open(directory / 'preview.png').convert('RGB')
                expected = line_boxes(editor)
                assert len(expected) >= 2
                for image in [a, b]:
                    measured = line_boxes(image)
                    assert len(expected) == len(measured), (resolution, expected, measured)
                    for target, box in zip(expected, measured):
                        assert box[0] >= 26 and box[2] <= 542
                        assert max(abs(p-q) for p,q in zip(target, box)) <= 2, (resolution, target, box)
                    chart = (100, 295, 500, 475)
                    assert max(ImageStat.Stat(ImageChops.difference(editor.crop(chart), image.crop(chart))).mean) <= 5
            else:
                editor = Image.open(directory / 'preview-smart.png').convert('RGB')
                label = (0, 0, 120, 55)
                for image in [a, b]:
                    assert max(ImageStat.Stat(ImageChops.difference(editor.crop(label), image.crop(label))).mean) <= 5
        print(resolution, fps, 'static and animated frames verified', flush=True)

asyncio.run(main())
