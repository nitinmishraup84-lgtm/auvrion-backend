import os
import subprocess
import uuid
import cv2
import numpy as np
import imageio_ffmpeg

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()


def detect_scene_cuts(video_path, threshold=24.0):
    """Reference reel se fast scene cuts nikalta hai (max 15 sec)."""
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = min(total_frames / fps, 15.0) if fps > 0 else 10.0

    prev_hist = None
    cut_timestamps = [0.0]
    frame_idx = 0

    while True:
        ret, frame = cap.read()
        if not ret or (frame_idx / fps) > duration:
            break

        if frame_idx % 4 == 0:
            small = cv2.resize(frame, (160, 90))
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [30, 32], [0, 180, 0, 256])
            cv2.normalize(hist, hist, 0, 1, cv2.NORM_MINMAX)

            if prev_hist is not None:
                diff = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA) * 100
                current_time = frame_idx / fps
                if diff > threshold and (current_time - cut_timestamps[-1]) >= 0.9:
                    cut_timestamps.append(round(current_time, 2))
            prev_hist = hist

        frame_idx += 1

    cap.release()

    if len(cut_timestamps) < 4 and duration > 3.0:
        cut_timestamps = [round(t, 2) for t in np.arange(0, duration, 1.4)]

    if cut_timestamps[-1] < duration - 0.3:
        cut_timestamps.append(round(duration, 2))

    durations = [
        round(cut_timestamps[i + 1] - cut_timestamps[i], 2)
        for i in range(len(cut_timestamps) - 1)
        if (cut_timestamps[i + 1] - cut_timestamps[i]) >= 0.5
    ]
    return durations if durations else [2.0, 2.0, 2.0]


def get_video_duration(path):
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
    cap.release()
    return max(frames / fps, 1.0)


def clone_reel_style(reference_path, raw_video_paths, output_path, quality="1080p"):
    """Feature 1: Direct FFmpeg fast Reel Clone with Beat Cuts, Zooms, Color Pop & Reference Audio."""
    w, h = (720, 1280) if quality != "4k" else (1080, 1920)
    shot_durations = detect_scene_cuts(reference_path)
    raw_durations = [get_video_duration(p) for p in raw_video_paths]

    temp_id = uuid.uuid4().hex[:8]
    temp_dir = os.path.dirname(output_path)
    seg_files = []
    offsets = [0.0] * len(raw_video_paths)

    try:
        for idx, dur in enumerate(shot_durations):
            src_idx = idx % len(raw_video_paths)
            src_path = raw_video_paths[src_idx]
            src_dur = raw_durations[src_idx]

            start_t = offsets[src_idx]
            if start_t + dur > src_dur:
                start_t = 0.0
            clip_dur = min(dur, src_dur)
            offsets[src_idx] = start_t + clip_dur

            seg_path = os.path.join(temp_dir, f"seg_{temp_id}_{idx}.mp4")

            # Alternate Punch-In Zoom + Rich Contrast & Saturation
            if idx % 2 == 0:
                vf = (
                    f"scale={int(w*1.15)}:{int(h*1.15)}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h},eq=contrast=1.18:saturation=1.25:brightness=0.03"
                )
            else:
                vf = (
                    f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h},fade=t=in:st=0:d=0.15,eq=contrast=1.15:saturation=1.2"
                )

            cmd = [
                FFMPEG_EXE, "-y", "-ss", str(start_t), "-t", str(clip_dur),
                "-i", src_path, "-vf", vf, "-r", "30",
                "-c:v", "libx264", "-preset", "ultrafast", "-an", seg_path
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            seg_files.append(seg_path)

        concat_list = os.path.join(temp_dir, f"list_{temp_id}.txt")
        with open(concat_list, "w", encoding="utf-8") as f:
            for sf in seg_files:
                f.write(f"file '{os.path.abspath(sf).replace(chr(92), '/')}'\n")

        merged_no_audio = os.path.join(temp_dir, f"merged_{temp_id}.mp4")
        subprocess.run([
            FFMPEG_EXE, "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
            "-c", "copy", merged_no_audio
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        # Reference reel ka original music/audio attach karein
        subprocess.run([
            FFMPEG_EXE, "-y", "-i", merged_no_audio, "-i", reference_path,
            "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "copy", "-c:a", "aac",
            "-shortest", output_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    finally:
        for sf in seg_files:
            if os.path.exists(sf):
                os.remove(sf)
        for extra in [f"list_{temp_id}.txt", f"merged_{temp_id}.mp4"]:
            p = os.path.join(temp_dir, extra)
            if os.path.exists(p):
                os.remove(p)

    return output_path


def auto_trending_edit(raw_video_path, output_path, quality="1080p", preset="BEAT_MIX"):
    """Feature 2: Direct FFmpeg Famous Editors Presets (3-5 sec render)."""
    w, h = (720, 1280) if quality != "4k" else (1080, 1920)
    duration = min(get_video_duration(raw_video_path), 15.0)

    gap_map = {"VELOCITY": 0.9, "GLITCH": 1.0, "SLOW_MO": 2.0, "BEAT_MIX": 1.3}
    step = gap_map.get(preset, 1.3)
    cuts = [round(t, 2) for t in np.arange(0, duration, step)]
    if cuts[-1] < duration - 0.3:
        cuts.append(round(duration, 2))

    temp_id = uuid.uuid4().hex[:8]
    temp_dir = os.path.dirname(output_path)
    seg_files = []

    try:
        for idx in range(len(cuts) - 1):
            start_t = cuts[idx]
            clip_dur = round(cuts[idx + 1] - start_t, 2)
            seg_path = os.path.join(temp_dir, f"tseg_{temp_id}_{idx}.mp4")

            if preset == "VELOCITY" and idx % 2 == 1:
                vf = (
                    f"setpts=0.75*PTS,scale={int(w*1.18)}:{int(h*1.18)}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h},eq=contrast=1.22:saturation=1.3"
                )
            elif preset == "GLITCH":
                zoom = 1.15 if idx % 2 == 0 else 1.0
                vf = (
                    f"scale={int(w*zoom)}:{int(h*zoom)}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h},fade=t=in:st=0:d=0.12,eq=contrast=1.3:saturation=1.35"
                )
            elif preset == "SLOW_MO":
                vf = (
                    f"setpts=1.25*PTS,scale={w}:{h}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h},eq=contrast=1.12:saturation=1.15:brightness=-0.02"
                )
            else:
                zoom = 1.15 if idx % 2 == 0 else 1.0
                vf = (
                    f"scale={int(w*zoom)}:{int(h*zoom)}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h},fade=t=in:st=0:d=0.15,eq=contrast=1.18:saturation=1.22"
                )

            subprocess.run([
                FFMPEG_EXE, "-y", "-ss", str(start_t), "-t", str(clip_dur),
                "-i", raw_video_path, "-vf", vf, "-r", "30",
                "-c:v", "libx264", "-preset", "ultrafast", "-an", seg_path
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            seg_files.append(seg_path)

        concat_list = os.path.join(temp_dir, f"tlist_{temp_id}.txt")
        with open(concat_list, "w", encoding="utf-8") as f:
            for sf in seg_files:
                f.write(f"file '{os.path.abspath(sf).replace(chr(92), '/')}'\n")

        merged_no_audio = os.path.join(temp_dir, f"tmerged_{temp_id}.mp4")
        subprocess.run([
            FFMPEG_EXE, "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
            "-c", "copy", merged_no_audio
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        subprocess.run([
            FFMPEG_EXE, "-y", "-i", merged_no_audio, "-i", raw_video_path,
            "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "copy", "-c:a", "aac",
            "-shortest", output_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    finally:
        for sf in seg_files:
            if os.path.exists(sf):
                os.remove(sf)
        for extra in [f"tlist_{temp_id}.txt", f"tmerged_{temp_id}.mp4"]:
            p = os.path.join(temp_dir, extra)
            if os.path.exists(p):
                os.remove(p)

    return output_path
clone_reel = clone_reel_style