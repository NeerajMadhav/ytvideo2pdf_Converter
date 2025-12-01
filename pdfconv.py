"""
YouTube Video to PDF Converter (Streaming Mode)
Converts YouTube videos to PDF without downloading the full video file.
Streams video and extracts frames on-the-fly.
"""

import sys
import os
import subprocess
import json
import tempfile
from pathlib import Path
import cv2
import numpy as np
from PIL import Image
import glob
import time
import re
import uuid  # Add this import

# Import functions from yt2vid.py
from yt2vid import (
    check_and_install_ytdlp,
    sanitize_filename,
    get_unique_folder_path,
    format_time,
    format_size,
    parse_progress_line
)

# Import frame extraction logic from vid2img.py
from vid2img import (
    extract_unique_frames,
    convert_images_to_pdf
)

def get_youtube_stream_url(youtube_url):
    """
    Get the direct stream URL from YouTube without downloading.
    
    Args:
        youtube_url: YouTube video URL
    
    Returns:
        Direct stream URL, or None if failed
    """
    try:
        # Get best format URL (video+audio merged)
        cmd = [
            "yt-dlp",
            "-f", "best",  # Best quality
            "-g",  # Get URL only, don't download
            youtube_url
        ]
        
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True
        )
        
        # yt-dlp may return multiple URLs (video and audio separately)
        # For simplicity, we'll use the first one or merge them
        urls = result.stdout.strip().split('\n')
        return urls[0] if urls else None
        
    except subprocess.CalledProcessError as e:
        print(f"  ✗ ERROR: Failed to get stream URL")
        print(f"  Error: {e.stderr}")
        return None
    except FileNotFoundError:
        print("  ✗ ERROR: yt-dlp not found")
        return None

def download_with_progress(youtube_url, output_path):
    """
    Download video with progress tracking.
    
    Returns:
        True if successful, False otherwise
    """
    # Delete file if it exists (from previous failed attempt)
    if os.path.exists(output_path):
        try:
            os.remove(output_path)
            print(f"  Removed existing incomplete file: {os.path.basename(output_path)}")
        except Exception as e:
            print(f"  ⚠ Warning: Could not remove existing file: {e}")
    
    download_cmd = [
        "yt-dlp",
        "-f", "best[height<=720]",  # Lower quality for faster processing
        "-o", output_path,
        "--no-playlist",
        "--newline",  # Print progress on new lines
        "--no-cache-dir",  # Don't use cache
        youtube_url
    ]
    
    print(f"  Downloading video to temporary location...")
    print(f"  Location: {output_path}")
    
    process = subprocess.Popen(
        download_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        universal_newlines=True
    )
    
    last_progress = None
    start_time = time.time()
    
    for line in process.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        
        # Parse progress
        progress = parse_progress_line(line)
        if progress:
            last_progress = progress
            if progress['percent'] < 100:
                elapsed = time.time() - start_time
                eta_seconds = progress['eta'] if progress['eta'] > 0 else 0
                print(f"\r  Progress: {progress['percent']:.1f}% | "
                      f"Size: {format_size(progress['size'])} | "
                      f"Speed: {format_size(progress['speed'])}/s | "
                      f"ETA: {format_time(eta_seconds)}", end='', flush=True)
    
    process.wait()
    
    if process.returncode == 0:
        # Verify file was actually downloaded (not empty)
        if os.path.exists(output_path):
            file_size = os.path.getsize(output_path)
            if file_size > 0:
                elapsed = time.time() - start_time
                print(f"\n  ✓ Download complete! Time: {format_time(elapsed)}")
                print(f"  ✓ File size: {format_size(file_size)}")
                return True
            else:
                print(f"\n  ✗ Download failed: File is empty (0 bytes)")
                try:
                    os.remove(output_path)
                except:
                    pass
                return False
        else:
            print(f"\n  ✗ Download failed: File not found")
            return False
    else:
        print(f"\n  ✗ Download failed with return code {process.returncode}")
        # Clean up incomplete file
        try:
            if os.path.exists(output_path):
                os.remove(output_path)
        except:
            pass
        return False

def download_description_and_transcript(youtube_url, output_folder, video_title, video_id, duration, filesize):
    """
    Download description and transcript/subtitles for the YouTube video.
    
    Args:
        youtube_url: YouTube video URL
        output_folder: Folder to save files
        video_title: Video title for naming
        video_id: Video ID
        duration: Video duration
        filesize: Video file size
    
    Returns:
        Tuple of (description_path, transcript_path) or (None, None) if failed
    """
    output_path = Path(output_folder)
    sanitized_name = sanitize_filename(video_title)
    
    # Download description
    description_path = None
    transcript_path = None
    
    print(f"\n[STEP 3.5/4] Downloading description and transcript...")
    print("-" * 70)
    
    # Get video info again to get description
    try:
        metadata_cmd = [
            "yt-dlp",
            "--dump-json",
            "--no-download",
            youtube_url
        ]
        
        result = subprocess.run(
            metadata_cmd,
            capture_output=True,
            text=True,
            check=True
        )
        
        video_info = json.loads(result.stdout)
        video_description = video_info.get('description', 'No description available.')
        
        # Save description
        description_filename = f"description_{sanitized_name}.txt"
        description_path = output_path / description_filename
        
        try:
            with open(description_path, 'w', encoding='utf-8') as f:
                f.write(f"YouTube Video Information\n")
                f.write(f"{'=' * 70}\n\n")
                f.write(f"Title: {video_title}\n")
                f.write(f"Video ID: {video_id}\n")
                f.write(f"URL: {youtube_url}\n")
                f.write(f"Duration: {format_time(duration)}\n")
                if filesize:
                    f.write(f"File Size: {format_size(filesize)}\n")
                f.write(f"\n{'=' * 70}\n")
                f.write(f"Description:\n")
                f.write(f"{'=' * 70}\n\n")
                f.write(video_description)
                f.write(f"\n")
            
            print(f"  ✓ Description saved: {description_filename}")
            description_path = str(description_path)
        except Exception as e:
            print(f"  ⚠ WARNING: Failed to save description: {e}")
            description_path = None
        
    except Exception as e:
        print(f"  ⚠ WARNING: Could not fetch description: {e}")
    
    # Download transcript/subtitles
    try:
        # Check available subtitles
        list_subs_cmd = [
            "yt-dlp",
            "--list-subs",
            "--skip-download",
            youtube_url
        ]
        
        result = subprocess.run(
            list_subs_cmd,
            capture_output=True,
            text=True,
            check=True
        )
        
        output = result.stdout.lower()
        has_subs = "subtitle" in output or "caption" in output
        
        if not has_subs:
            print(f"  ⚠ No subtitles/transcripts available for this video")
        else:
            # Download subtitles
            transcript_filename = f"transcription_{sanitized_name}.txt"
            transcript_path_full = output_path / transcript_filename
            subtitle_file = output_path / f"subtitles_temp.vtt"
            
            # Download subtitles in VTT format
            download_subs_cmd = [
                "yt-dlp",
                "--write-auto-subs",
                "--write-subs",
                "--sub-lang", "en",
                "--sub-format", "vtt",
                "--skip-download",
                "-o", str(subtitle_file.with_suffix("")),
                youtube_url
            ]
            
            result = subprocess.run(
                download_subs_cmd,
                capture_output=True,
                text=True,
                check=False
            )
            
            # Find the downloaded subtitle file
            subtitle_files = list(output_path.glob("*.vtt"))
            if not subtitle_files:
                subtitle_files = list(output_path.glob("*.srt"))
            
            if subtitle_files:
                subtitle_path = subtitle_files[0]
                
                # Convert VTT/SRT to plain text
                try:
                    with open(subtitle_path, 'r', encoding='utf-8') as f:
                        subtitle_content = f.read()
                    
                    # Parse VTT format and extract text
                    lines = subtitle_content.split('\n')
                    transcript_lines = []
                    
                    for line in lines:
                        line = line.strip()
                        # Skip VTT header, timestamps, and empty lines
                        if (line and 
                            not line.startswith('WEBVTT') and 
                            not line.startswith('NOTE') and
                            not '-->' in line and
                            not line.isdigit() and
                            line != ''):
                            # Remove HTML tags if present
                            clean_line = re.sub(r'<[^>]+>', '', line)
                            if clean_line and clean_line not in transcript_lines:
                                transcript_lines.append(clean_line)
                    
                    # Save as plain text
                    with open(transcript_path_full, 'w', encoding='utf-8') as f:
                        f.write(f"Transcript for: {video_title}\n")
                        f.write("=" * 70 + "\n\n")
                        f.write('\n'.join(transcript_lines))
                        f.write('\n')
                    
                    # Remove temporary VTT file
                    try:
                        subtitle_path.unlink()
                    except:
                        pass
                    
                    print(f"  ✓ Transcript saved: {transcript_filename}")
                    transcript_path = str(transcript_path_full)
                    
                except Exception as e:
                    print(f"  ⚠ WARNING: Failed to convert subtitle to text: {e}")
                    # Keep the VTT file as fallback
                    if subtitle_path.exists():
                        transcript_path = str(subtitle_path)
            else:
                print(f"  ⚠ Could not download subtitles (may not be available)")
                
    except Exception as e:
        print(f"  ⚠ WARNING: Could not download transcript: {e}")
    
    return (description_path, transcript_path)

def get_video_estimates(youtube_url):
    """
    Get video metadata and calculate estimates for download time, storage, and processing.
    
    Returns:
        Dict with video info and estimates, or None if failed
    """
    try:
        metadata_cmd = [
            "yt-dlp",
            "--dump-json",
            "--no-download",
            youtube_url
        ]
        
        result = subprocess.run(
            metadata_cmd,
            capture_output=True,
            text=True,
            check=True
        )
        
        video_info = json.loads(result.stdout)
        video_title = video_info.get('title', 'Untitled Video')
        video_id = video_info.get('id', 'unknown')
        duration = video_info.get('duration', 0)  # in seconds
        filesize = video_info.get('filesize') or video_info.get('filesize_approx', 0)
        
        # Calculate estimates
        # Assume average download speed of 5 MB/s
        download_speed_mbps = 5 * 1024 * 1024  # 5 MB/s in bytes/s
        estimated_download_time = filesize / download_speed_mbps if filesize > 0 else duration * 0.1
        
        # Frame extraction time: roughly 10% of video duration
        estimated_extraction_time = duration * 0.1
        
        # PDF creation: roughly 30 seconds for average video, scales with number of frames
        # Estimate frames: duration * fps (assume 30 fps)
        estimated_fps = 30
        estimated_frames = duration * estimated_fps
        # Assume extracting ~20-30 unique frames per 7 minutes
        frames_per_minute = 3  # conservative estimate
        estimated_unique_frames = max(10, int((duration / 60) * frames_per_minute))
        estimated_pdf_time = max(10, estimated_unique_frames * 0.5)  # 0.5 seconds per frame
        
        total_estimated_time = estimated_download_time + estimated_extraction_time + estimated_pdf_time
        
        return {
            'title': video_title,
            'video_id': video_id,
            'duration': duration,
            'filesize': filesize,
            'estimated_download_time': estimated_download_time,
            'estimated_extraction_time': estimated_extraction_time,
            'estimated_pdf_time': estimated_pdf_time,
            'total_estimated_time': total_estimated_time,
            'estimated_unique_frames': estimated_unique_frames
        }
        
    except Exception as e:
        print(f"  ✗ ERROR: Failed to fetch video information: {e}")
        return None

def ask_user_to_save_video():
    """
    Ask user if they want to save the video file.
    
    Returns:
        True if user wants to save video, False otherwise
    """
    while True:
        response = input("\n  Do you want to save the video file? (yes/no): ").strip().lower()
        if response in ['yes', 'y']:
            return True
        elif response in ['no', 'n']:
            return False
        else:
            print("  Please enter 'yes' or 'no'")

def stream_video_to_frames(youtube_url, output_folder, save_video=False, threshold=0.98, 
                          min_frame_gap=150, hash_threshold=22, lookback_frames=3, 
                          static_content_duration=0.8, download_description=True, download_transcript=True):
    """
    Download YouTube video and extract frames to create PDF.
    
    Args:
        youtube_url: YouTube video URL
        output_folder: Folder to save extracted frames and PDF
        save_video: If True, save video in output folder. If False, use temp file and delete.
        threshold, min_frame_gap, etc.: Frame extraction parameters
    
    Returns:
        Tuple of (pdf_path, description_path, transcript_path, video_path) or (None, None, None, None) if failed
    """
    overall_start_time = time.time()
    output_path = Path(output_folder).parent  # Parent folder for video/description/transcript
    video_path = None
    
    print("=" * 70)
    if save_video:
        print("VIDEO WILL BE SAVED in the output folder")
    else:
        print("VIDEO WILL NOT BE SAVED (temporary file, deleted after processing)")
    print("=" * 70)
    
    # Step 1: Get video metadata (already done, but get it again for processing)
    print("\n[STEP 1/4] Fetching video information...")
    print("-" * 70)
    
    video_info = None
    video_title = None
    video_id = None
    duration = 0
    filesize = 0
    
    try:
        metadata_cmd = [
            "yt-dlp",
            "--dump-json",
            "--no-download",
            youtube_url
        ]
        
        result = subprocess.run(
            metadata_cmd,
            capture_output=True,
            text=True,
            check=True
        )
        
        video_info = json.loads(result.stdout)
        video_title = video_info.get('title', 'Untitled Video')
        video_id = video_info.get('id', 'unknown')
        duration = video_info.get('duration', 0)
        filesize = video_info.get('filesize') or video_info.get('filesize_approx', 0)
        
        print(f"  ✓ Title: {video_title}")
        print(f"  ✓ Duration: {format_time(duration)}")
        if filesize:
            print(f"  ✓ Estimated size: {format_size(filesize)}")
        
    except Exception as e:
        print(f"  ✗ ERROR: Failed to fetch video information: {e}")
        return (None, None, None, None)
    
    # Step 2: Download video
    print("\n[STEP 2/4] Downloading video...")
    print("-" * 70)
    print(f"  Overall Progress: 25% (Step 2 of 4)")
    
    if save_video:
        # Save video in output folder
        sanitized_title = sanitize_filename(video_title)
        video_filename = f"{sanitized_title}.mp4"
        video_path = output_path / video_filename
        
        # Check if file already exists
        if video_path.exists():
            print(f"  ⚠ Video file already exists: {video_path.name}")
            # Auto-overwrite for API calls (no user input)
            try:
                video_path.unlink()
                print("  Removing existing file...")
            except:
                pass
        
        if not video_path.exists():
            if not download_with_progress(youtube_url, str(video_path)):
                print("  ✗ Failed to download video. Cannot proceed.")
                return (None, None, None, None)
        else:
            print(f"  ✓ Using existing video file: {video_path.name}")
    else:
        # Use temporary file
        temp_filename = f"yt_video_{uuid.uuid4().hex[:8]}.mp4"
        video_path = Path(tempfile.gettempdir()) / temp_filename
        
        # Ensure temp file doesn't exist
        if video_path.exists():
            try:
                video_path.unlink()
            except:
                pass
        
        if not download_with_progress(youtube_url, str(video_path)):
            print("  ✗ Failed to download video. Cannot proceed.")
            return (None, None, None, None)
    
    # Verify video file is valid
    print("  Verifying video file...")
    try:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            print("  ✗ ERROR: Downloaded file is not a valid video file")
            if not save_video and video_path.exists():
                try:
                    video_path.unlink()
                except:
                    pass
            return (None, None, None, None)
        
        fps = cap.get(cv2.CAP_PROP_FPS)
        frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        cap.release()
        
        if fps <= 0 or frame_count <= 0:
            print("  ✗ ERROR: Video file appears to be corrupted or incomplete")
            if not save_video and video_path.exists():
                try:
                    video_path.unlink()
                except:
                    pass
            return (None, None, None, None)
        
        print(f"  ✓ Video file verified: {int(frame_count)} frames @ {fps:.2f} fps")
        
    except Exception as e:
        print(f"  ✗ ERROR: Could not verify video file: {e}")
        if not save_video and video_path.exists():
            try:
                video_path.unlink()
            except:
                pass
        return (None, None, None, None)
    
    # Step 3: Download description and transcript (if requested)
    description_path = None
    transcript_path = None
    if download_description or download_transcript:
        desc_path, trans_path = download_description_and_transcript(
            youtube_url, output_path, video_title, video_id, duration, filesize
        )
        if download_description:
            description_path = desc_path
        else:
            # Delete description file if not requested
            if desc_path and Path(desc_path).exists():
                try:
                    Path(desc_path).unlink()
                except:
                    pass
        
        if download_transcript:
            transcript_path = trans_path
        else:
            # Delete transcript file if not requested
            if trans_path and Path(trans_path).exists():
                try:
                    Path(trans_path).unlink()
                except:
                    pass
    
    # Step 4: Extract frames and create PDF
    print("\n[STEP 3/4] Extracting unique frames and creating PDF...")
    print("-" * 70)
    print(f"  Overall Progress: 50% (Step 3 of 4)")
    print(f"  This step includes:")
    print(f"    - Frame extraction (processing video)")
    print(f"    - PDF creation (combining frames)")
    print(f"  Location: {output_folder}")
    
    try:
        # Extract frames
        extract_unique_frames(
            video_path=str(video_path),
            output_folder=output_folder,
            threshold=threshold,
            min_frame_gap=min_frame_gap,
            hash_threshold=hash_threshold,
            lookback_frames=lookback_frames,
            static_content_duration=static_content_duration,
            use_multithreading=True,
            max_workers=4,
            max_segment_minutes=30
        )
        
        print(f"\n  ✓ Frame extraction complete!")
        print(f"  Overall Progress: 90% (Frame extraction done, creating PDF...)")
        
    except Exception as e:
        print(f"  ✗ ERROR during frame extraction: {e}")
        import traceback
        traceback.print_exc()
        if not save_video and video_path.exists():
            try:
                video_path.unlink()
            except:
                pass
        return (None, description_path, transcript_path, video_path if save_video else None)
    
    # Step 5: Cleanup and finalize
    print("\n[STEP 4/4] Finalizing...")
    print("-" * 70)
    print(f"  Overall Progress: 95% (Cleaning up...)")
    
    # Clean up temp file if not saving video
    if not save_video:
        try:
            if video_path.exists():
                file_size = video_path.stat().st_size
                video_path.unlink()
                print(f"  ✓ Temporary video file deleted ({format_size(file_size)} freed)")
                video_path = None
        except Exception as e:
            print(f"  ⚠ Warning: Could not delete temp file: {e}")
    else:
        print(f"  ✓ Video file saved: {video_path.name}")
    
    # Find PDF
    pdf_files = list(Path(output_folder).glob("*.pdf"))
    if pdf_files:
        pdf_path = str(pdf_files[0])
        pdf_size = Path(pdf_path).stat().st_size
        
        total_time = time.time() - overall_start_time
        
        print(f"\n  ✓ PDF created successfully!")
        print(f"  Overall Progress: 100% COMPLETE!")
        print(f"\n  Final Results:")
        print(f"    - PDF Location: {pdf_path}")
        print(f"    - PDF Size: {format_size(pdf_size)}")
        if video_path:
            print(f"    - Video: {video_path.name} ({format_size(video_path.stat().st_size)})")
        if description_path:
            print(f"    - Description: {Path(description_path).name}")
        if transcript_path:
            print(f"    - Transcript: {Path(transcript_path).name}")
        print(f"    - Total Time: {format_time(total_time)}")
        
        return (pdf_path, description_path, transcript_path, str(video_path) if video_path else None)
    
    print(f"  ✗ ERROR: PDF file not found in {output_folder}")
    return (None, description_path, transcript_path, str(video_path) if (save_video and video_path) else None)

def youtube_to_pdf_streaming(youtube_url, output_base_dir="downloads", save_video=None, 
                             download_description=True, download_transcript=True):
    """
    Convert YouTube video to PDF with user choice to save video or not.
    
    Args:
        youtube_url: YouTube video URL
        output_base_dir: Base directory for output
        save_video: If None, asks user. If True/False, uses that value (for API use)
    
    Returns:
        Tuple of (pdf_path, description_path, transcript_path, video_path) or (None, None, None, None) if failed
    """
    print("=" * 70)
    print("YouTube Video to PDF Converter")
    print("=" * 70)
    print(f"YouTube URL: {youtube_url}")
    print(f"Output directory: {output_base_dir}")
    print("=" * 70)
    
    # Check yt-dlp
    if not check_and_install_ytdlp():
        print("\n✗ Cannot proceed without yt-dlp.")
        return (None, None, None, None)
    
    # Step 0: Get video estimates and show to user
    print("\n[ANALYZING] Fetching video information and calculating estimates...")
    print("-" * 70)
    
    estimates = get_video_estimates(youtube_url)
    if not estimates:
        print("\n✗ Failed to get video information.")
        return (None, None, None, None)
    
    # Display estimates
    print(f"\n  Video Information:")
    print(f"    Title: {estimates['title']}")
    print(f"    Duration: {format_time(estimates['duration'])}")
    print(f"    Estimated Storage: {format_size(estimates['filesize'])}")
    
    print(f"\n  Time Estimates:")
    print(f"    Download Time: ~{format_time(estimates['estimated_download_time'])}")
    print(f"    Frame Extraction: ~{format_time(estimates['estimated_extraction_time'])}")
    print(f"    PDF Creation: ~{format_time(estimates['estimated_pdf_time'])}")
    print(f"    Total Time: ~{format_time(estimates['total_estimated_time'])}")
    
    print(f"\n  Processing Estimates:")
    print(f"    Estimated Unique Frames: ~{estimates['estimated_unique_frames']}")
    
    # Ask user if they want to save video (only if not provided)
    if save_video is None:
        print("\n" + "-" * 70)
        print("  Video File Options:")
        print("    - YES: Video will be saved in the output folder (takes storage space)")
        print("    - NO:  Video will be deleted after PDF creation (saves storage space)")
        print("-" * 70)
        
        save_video = ask_user_to_save_video()
    else:
        print("\n" + "-" * 70)
        if save_video:
            print("  VIDEO WILL BE SAVED in the output folder")
        else:
            print("  VIDEO WILL BE DELETED after PDF creation")
        print("-" * 70)
    
    # Create output directory
    base_path = Path(output_base_dir)
    base_path.mkdir(parents=True, exist_ok=True)
    
    # Get video title for folder name
    print("\n[INITIALIZING] Setting up output folder...")
    try:
        sanitized_title = sanitize_filename(estimates['title'])
        output_folder = get_unique_folder_path(base_path, sanitized_title)
        output_folder.mkdir(parents=True, exist_ok=True)
        print(f"  ✓ Output folder: {output_folder.absolute()}")
    except Exception as e:
        print(f"  ⚠ Warning: Could not create output folder: {e}")
        output_folder = base_path / "output"
        output_folder.mkdir(parents=True, exist_ok=True)
        print(f"  ✓ Using default output folder: {output_folder.absolute()}")
    
    pdf_output_folder = output_folder / "pdf_output"
    
    # Process video
    pdf_path, description_path, transcript_path, video_path = stream_video_to_frames(
        youtube_url,
        str(pdf_output_folder),
        save_video=save_video,
        threshold=0.98,
        download_description=download_description,
        download_transcript=download_transcript,
        min_frame_gap=150,
        hash_threshold=22,
        lookback_frames=3,
        static_content_duration=0.8
    )
    
    if pdf_path:
        pdf_size_mb = Path(pdf_path).stat().st_size / (1024 * 1024)
        print("\n" + "=" * 70)
        print("CONVERSION COMPLETE!")
        print("=" * 70)
        print(f"PDF Location: {Path(pdf_path).absolute()}")
        print(f"PDF Size: {pdf_size_mb:.2f} MB")
        if video_path:
            video_size = Path(video_path).stat().st_size / (1024 * 1024)
            print(f"Video Location: {Path(video_path).absolute()}")
            print(f"Video Size: {video_size:.2f} MB")
        if description_path:
            print(f"Description: {Path(description_path).absolute()}")
        if transcript_path:
            print(f"Transcript: {Path(transcript_path).absolute()}")
        print(f"Output Folder: {output_folder.absolute()}")
        print("=" * 70)
    
    return (pdf_path, description_path, transcript_path, video_path)

if __name__ == "__main__":
    YOUTUBE_URL = "https://youtu.be/0onCpnf0_Os?si=ijfAxvB8WRV8o7gB"
    OUTPUT_DIR = "downloads"
    
    pdf_path, description_path, transcript_path, video_path = youtube_to_pdf_streaming(YOUTUBE_URL, OUTPUT_DIR)
    
    if pdf_path:
        print(f"\n✓ Success! Files created:")
        print(f"  PDF: {Path(pdf_path).absolute()}")
        if video_path:
            print(f"  Video: {Path(video_path).absolute()}")
        if description_path:
            print(f"  Description: {Path(description_path).absolute()}")
        if transcript_path:
            print(f"  Transcript: {Path(transcript_path).absolute()}")
    else:
        print("\n✗ Conversion failed. Please check the errors above.")
        sys.exit(1)