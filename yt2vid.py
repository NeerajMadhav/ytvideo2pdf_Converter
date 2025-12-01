import subprocess
import sys
import json
from pathlib import Path
import re
import shutil
import time

def check_and_install_ytdlp():
    """
    Check if yt-dlp is installed. If not, attempt to install it using winget.
    
    Returns:
        True if yt-dlp is available, False otherwise
    """
    # Check if yt-dlp is already available
    if shutil.which("yt-dlp"):
        return True
    
    print("=" * 70)
    print("yt-dlp not found. Attempting to install...")
    print("=" * 70)
    
    # Check if winget is available
    if not shutil.which("winget"):
        print("ERROR: winget not found. Please install yt-dlp manually:")
        print("  1. Download from: https://github.com/yt-dlp/yt-dlp/releases")
        print("  2. Or install winget first, then run this script again")
        return False
    
    print("\nInstalling yt-dlp using winget...")
    print("This may take a few minutes. Please wait...\n")
    
    try:
        # Install yt-dlp using winget
        install_cmd = ["winget", "install", "yt-dlp", "--accept-package-agreements", "--accept-source-agreements"]
        
        result = subprocess.run(
            install_cmd,
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        print("✓ yt-dlp installed successfully!")
        print("\nNote: You may need to restart your terminal for the changes to take effect.")
        print("If yt-dlp is still not found, please restart your terminal and try again.\n")
        
        # Wait a moment for PATH to update
        time.sleep(2)
        
        # Check again
        if shutil.which("yt-dlp"):
            return True
        else:
            print("WARNING: yt-dlp was installed but not found in PATH.")
            print("Please restart your terminal and run this script again.")
            return False
            
    except subprocess.CalledProcessError as e:
        print(f"ERROR: Failed to install yt-dlp")
        print(f"Error output: {e.stderr}")
        print("\nPlease install yt-dlp manually:")
        print("  winget install yt-dlp")
        return False
    except Exception as e:
        print(f"ERROR: Unexpected error during installation: {e}")
        return False

def format_size(size_bytes):
    """Convert bytes to human-readable format (MB, GB, etc.)"""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} PB"

def format_time(seconds):
    """Convert seconds to human-readable format"""
    if seconds < 60:
        return f"{seconds:.1f}s"
    elif seconds < 3600:
        minutes = int(seconds // 60)
        secs = int(seconds % 60)
        return f"{minutes}m {secs}s"
    else:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        return f"{hours}h {minutes}m"

def parse_progress_line(line):
    """
    Parse yt-dlp progress output to extract download information.
    Returns dict with progress info or None.
    """
    # Pattern: [download]   X.X% of Y.YMiB at Z.ZMiB/s ETA MM:SS
    # Example: [download]  45.2% of   34.47MiB at 16.69MiB/s ETA 00:01
    
    progress_pattern = r'\[download\]\s+(\d+\.?\d*)%\s+of\s+(\d+\.?\d*)([KMGT]?i?B)\s+at\s+(\d+\.?\d*)([KMGT]?i?B)/s\s+ETA\s+(\d+):(\d+)'
    match = re.search(progress_pattern, line)
    
    if match:
        percent = float(match.group(1))
        size_num = float(match.group(2))
        size_unit = match.group(3)
        speed_num = float(match.group(4))
        speed_unit = match.group(5)
        eta_min = int(match.group(6))
        eta_sec = int(match.group(7))
        
        # Convert to bytes for consistent handling
        size_multiplier = {'B': 1, 'KB': 1024, 'MB': 1024**2, 'GB': 1024**3, 'TB': 1024**4}
        size_bytes = size_num * size_multiplier.get(size_unit.upper().replace('i', ''), 1)
        speed_bytes = speed_num * size_multiplier.get(speed_unit.upper().replace('i', ''), 1)
        
        return {
            'percent': percent,
            'size': size_bytes,
            'speed': speed_bytes,
            'eta': eta_min * 60 + eta_sec
        }
    
    # Pattern for completed download
    if '[download] 100%' in line or '[download] Destination:' in line:
        return {'percent': 100.0, 'size': 0, 'speed': 0, 'eta': 0}
    
    return None

def sanitize_filename(filename):
    """
    Remove invalid characters from filename for Windows.
    """
    # Remove invalid characters: < > : " / \ | ? *
    invalid_chars = r'[<>:"/\\|?*]'
    sanitized = re.sub(invalid_chars, '_', filename)
    # Remove leading/trailing spaces and dots
    sanitized = sanitized.strip(' .')
    # Limit length to avoid path issues
    if len(sanitized) > 200:
        sanitized = sanitized[:200]
    return sanitized

def get_unique_folder_path(base_path, folder_name):
    """
    Get a unique folder path by finding the highest existing number and incrementing.
    Checks for patterns like: name, name (1), name (2), ..., name (17), etc.
    
    Args:
        base_path: Base directory Path object
        folder_name: Desired folder name
    
    Returns:
        Path object with unique folder name
    """
    # Check if base folder name exists
    base_folder = base_path / folder_name
    if not base_folder.exists():
        return base_folder
    
    # Pattern to match: folder_name (number)
    pattern = re.compile(r'^' + re.escape(folder_name) + r'\s+\((\d+)\)$')
    
    max_number = -1
    
    # Scan all existing folders to find the highest number
    for existing_folder in base_path.iterdir():
        if existing_folder.is_dir():
            folder_match = pattern.match(existing_folder.name)
            if folder_match:
                # Found a numbered folder, extract the number
                number = int(folder_match.group(1))
                max_number = max(max_number, number)
            elif existing_folder.name == folder_name:
                # The base folder exists, so we need at least (1)
                max_number = max(max_number, 0)
    
    # Create new folder with next number
    next_number = max_number + 1
    if next_number == 0:
        # Base folder exists, use (1)
        new_folder_name = f"{folder_name} (1)"
    else:
        new_folder_name = f"{folder_name} ({next_number})"
    
    return base_path / new_folder_name

def download_youtube_video(url, base_download_dir="downloads"):
    """
    Download YouTube video and description to a folder named after the video.
    
    Args:
        url: YouTube video URL
        base_download_dir: Base directory where video folders will be created
    
    Returns:
        Path to the created folder, or None if failed
    """
    # Check and install yt-dlp if needed
    if not check_and_install_ytdlp():
        print("\n✗ Cannot proceed without yt-dlp. Please install it manually.")
        return None
    
    # Create base downloads directory
    base_path = Path(base_download_dir)
    base_path.mkdir(parents=True, exist_ok=True)
    
    print(f"\n{'=' * 70}")
    print(f"YouTube Video Downloader")
    print(f"{'=' * 70}")
    print(f"URL: {url}")
    print(f"Base directory: {base_path.absolute()}")
    print("-" * 70)
    
    # Step 1: Get video metadata (title, description, etc.)
    print("\n[1/4] Fetching video information...")
    try:
        metadata_cmd = [
            "yt-dlp",
            "--dump-json",
            "--no-download",
            url
        ]
        
        result = subprocess.run(
            metadata_cmd,
            capture_output=True,
            text=True,
            check=True
        )
        
        video_info = json.loads(result.stdout)
        video_title = video_info.get('title', 'Untitled Video')
        video_description = video_info.get('description', 'No description available.')
        video_id = video_info.get('id', 'unknown')
        duration = video_info.get('duration', 0)  # in seconds
        filesize = video_info.get('filesize') or video_info.get('filesize_approx', 0)
        
        print(f"  ✓ Title: {video_title}")
        print(f"  ✓ Video ID: {video_id}")
        print(f"  ✓ Duration: {format_time(duration)}")
        if filesize:
            print(f"  ✓ Estimated size: {format_size(filesize)}")
        
    except subprocess.CalledProcessError as e:
        print(f"  ✗ ERROR: Failed to fetch video information")
        print(f"  Error: {e.stderr}")
        return None
    except FileNotFoundError:
        print("  ✗ ERROR: yt-dlp not found after installation attempt.")
        print("  Please restart your terminal and try again.")
        return None
    except json.JSONDecodeError as e:
        print(f"  ✗ ERROR: Failed to parse video information")
        print(f"  Error: {e}")
        return None
    
    # Step 2: Create folder with sanitized video title
    sanitized_title = sanitize_filename(video_title)
    video_folder = get_unique_folder_path(base_path, sanitized_title)
    video_folder.mkdir(parents=True, exist_ok=True)
    
    if video_folder.name != sanitized_title:
        print(f"\n[2/5] Folder '{sanitized_title}' already exists. Using: {video_folder.name}")
    else:
        print(f"\n[2/5] Creating folder: {video_folder.name}")
    print(f"  Full path: {video_folder.absolute()}")
    
    # Step 3: Download video to the folder with progress tracking
    print(f"\n[3/4] Downloading video...")
    print("-" * 70)
    
    try:
        # Output template: folder/video_title.extension
        output_template = str(video_folder / "%(title)s.%(ext)s")
        
        download_cmd = [
            "yt-dlp",
            "-o", output_template,
            "--no-playlist",  # Only download single video, not playlist
            "--newline",  # Print progress on new lines for easier parsing
            url
        ]
        
        # Start download process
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
        
        # Read output line by line to show progress
        for line in process.stdout:
            # Print all output (for debugging and info)
            sys.stdout.write(line)
            sys.stdout.flush()
            
            # Parse progress information
            progress = parse_progress_line(line)
            if progress:
                last_progress = progress
                # Additional formatted progress display
                if progress['percent'] < 100:
                    print(f"\r  Progress: {progress['percent']:.1f}% | "
                          f"Size: {format_size(progress['size'])} | "
                          f"Speed: {format_size(progress['speed'])}/s | "
                          f"ETA: {format_time(progress['eta'])}", end='', flush=True)
        
        # Wait for process to complete
        process.wait()
        
        if process.returncode != 0:
            print(f"\n  ✗ ERROR: Download failed with return code {process.returncode}")
            return None
        
        elapsed_time = time.time() - start_time
        print(f"\n  ✓ Video downloaded successfully!")
        print(f"  ✓ Download time: {format_time(elapsed_time)}")
        if last_progress and last_progress['size'] > 0:
            avg_speed = last_progress['size'] / elapsed_time if elapsed_time > 0 else 0
            print(f"  ✓ Average speed: {format_size(avg_speed)}/s")
        
    except subprocess.CalledProcessError as e:
        print(f"\n  ✗ ERROR: Failed to download video")
        print(f"  Error: {e.stderr if hasattr(e, 'stderr') else str(e)}")
        return None
    except Exception as e:
        print(f"\n  ✗ ERROR: Unexpected error during download: {e}")
        return None
    
    # Step 4: Save description to txt file
    print(f"\n[4/5] Saving description...")
    description_file = video_folder / "description.txt"
    try:
        with open(description_file, 'w', encoding='utf-8') as f:
            f.write(f"YouTube Video Information\n")
            f.write(f"{'=' * 70}\n\n")
            f.write(f"Title: {video_title}\n")
            f.write(f"Video ID: {video_id}\n")
            f.write(f"URL: {url}\n")
            f.write(f"Duration: {format_time(duration)}\n")
            if filesize:
                f.write(f"File Size: {format_size(filesize)}\n")
            f.write(f"\n{'=' * 70}\n")
            f.write(f"Description:\n")
            f.write(f"{'=' * 70}\n\n")
            f.write(video_description)
            f.write(f"\n")
        
        print(f"  ✓ Description saved to: description.txt")
        
    except Exception as e:
        print(f"  ⚠ WARNING: Failed to save description: {e}")
    
    # Summary
    print("\n" + "=" * 70)
    print("DOWNLOAD COMPLETE!")
    print("=" * 70)
    print(f"Folder: {video_folder.absolute()}")
    print(f"Contents:")
    print(f"  - Video file")
    print(f"  - description.txt")
    print("=" * 70)
    
    return video_folder

if __name__ == "__main__":
    # YouTube URL
    YOUTUBE_URL = "https://youtu.be/0onCpnf0_Os?si=ijfAxvB8WRV8o7gB"
    
    # Download directory (relative to script location)
    DOWNLOAD_DIR = "downloads"
    
    # Download the video
    result_folder = download_youtube_video(YOUTUBE_URL, DOWNLOAD_DIR)
    
    if result_folder:
        print(f"\n✓ Success! Video saved to: {result_folder}")
    else:
        print("\n✗ Download failed. Please check the errors above.")
        sys.exit(1)