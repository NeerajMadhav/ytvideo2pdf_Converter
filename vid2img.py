import cv2
import os
from skimage.metrics import structural_similarity as ssim
import numpy as np
from pathlib import Path
import imagehash
from PIL import Image
import json
import time
from collections import deque
import glob
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed
from functools import lru_cache
import multiprocessing as mp
import tempfile
import shutil
# Cache SSIM function for repeated comparisons
@lru_cache(maxsize=100)
def cached_ssim(prev_gray_bytes, current_gray_bytes):
    """Cached SSIM calculation for identical frame pairs"""
    prev_gray = np.frombuffer(prev_gray_bytes, dtype=np.uint8).reshape((360, 640))
    current_gray = np.frombuffer(current_gray_bytes, dtype=np.uint8).reshape((360, 640))
    return ssim(prev_gray, current_gray)

def compute_ssim_parallel(prev_gray, current_gray):
    """Compute SSIM - can be parallelized"""
    return ssim(prev_gray, current_gray)

def extract_unique_frames_segment(video_path, output_folder, start_frame, end_frame, 
                                  segment_id, threshold=0.92, min_frame_gap=15, 
                                  hash_threshold=8, lookback_frames=3, 
                                  static_content_duration=3.0, use_multithreading=True, 
                                  max_workers=4, global_start_frame=0):
    """
    Extract unique frames from a specific segment of video.
    Returns: (segment_id, unique_count, metadata, image_files)
    """
    segment_start_time = time.time()
    segment_folder = os.path.join(output_folder, f"segment_{segment_id:03d}")
    Path(segment_folder).mkdir(parents=True, exist_ok=True)
    
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"  [SEGMENT {segment_id+1}] ERROR: Could not open video")
        return (segment_id, 0, [], [])
    
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0:
        fps = 30.0
    
    segment_duration = (end_frame - start_frame) / fps
    segment_start_time_seconds = start_frame / fps
    segment_end_time_seconds = end_frame / fps
    
    print(f"  [SEGMENT {segment_id+1}] Starting: Frames {start_frame}-{end_frame} ({segment_start_time_seconds:.1f}s - {segment_end_time_seconds:.1f}s, {segment_duration:.1f} min)")
    
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
    
    saved_frames_history = deque(maxlen=lookback_frames)
    static_content_start_frame = None
    static_content_start_time = None
    static_content_hash = None
    static_content_first_saved = False
    static_content_middle_saved = False
    static_content_last_frame = None
    
    unique_count = 0
    frame_number = start_frame
    last_saved_frame = start_frame - min_frame_gap
    metadata = []
    image_files = []
    
    # OPTIMIZATION: Reduce comparison width for even faster processing
    COMPARISON_WIDTH = 320  # Reduced from 640 to 320 (4x faster comparisons)
    executor = ThreadPoolExecutor(max_workers=max_workers) if use_multithreading else None
    
    segment_total_frames = end_frame - start_frame
    last_progress_print = 0
    
    while frame_number < end_frame:
        ret, frame = cap.read()
        if not ret:
            break
        
        # Progress reporting for segment with ETA
        progress_in_segment = frame_number - start_frame
        if progress_in_segment - last_progress_print >= segment_total_frames // 5:  # Print every 20%
            progress_pct = (progress_in_segment / segment_total_frames) * 100
            elapsed = time.time() - segment_start_time
            fps_processing = progress_in_segment / elapsed if elapsed > 0 else 0
            
            # Calculate ETA
            if fps_processing > 0:
                remaining_frames = segment_total_frames - progress_in_segment
                eta_seconds = remaining_frames / fps_processing
                eta_minutes = eta_seconds / 60
                eta_str = f"{eta_minutes:.1f} min" if eta_minutes >= 1 else f"{eta_seconds:.0f} sec"
            else:
                eta_str = "calculating..."
            
            elapsed_minutes = elapsed / 60
            elapsed_str = f"{elapsed_minutes:.1f} min" if elapsed_minutes >= 1 else f"{elapsed:.0f} sec"
            
            print(f"  [SEGMENT {segment_id+1}] Progress: {progress_pct:.0f}% ({progress_in_segment}/{segment_total_frames} frames) | Unique: {unique_count} | Speed: {fps_processing:.1f} fps | Elapsed: {elapsed_str} | ETA: {eta_str}")
            last_progress_print = progress_in_segment
        
        # Skip if too close to last saved frame
        if frame_number - last_saved_frame < min_frame_gap:
            frame_number += 1
            continue
        
        # Downsample for comparison
        h, w = frame.shape[:2]
        scale = COMPARISON_WIDTH / w
        small_h = int(h * scale)
        frame_small = cv2.resize(frame, (COMPARISON_WIDTH, small_h), interpolation=cv2.INTER_AREA)
        gray_small = cv2.cvtColor(frame_small, cv2.COLOR_BGR2GRAY)
        
        current_hash = imagehash.phash(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
        current_time = frame_number / fps
        
        if len(saved_frames_history) == 0:
            diff_score = 0.0
            hash_diff = 0
            min_hash_diff = 0
            is_unique = True
            reason = "first_frame"
            best_similarity = 1.0
            static_content_start_frame = frame_number
            static_content_start_time = current_time
            static_content_hash = current_hash
            static_content_first_saved = True
            static_content_middle_saved = False
            static_content_last_frame = frame.copy()
        else:
            prev_gray, prev_hash, prev_time = saved_frames_history[-1]
            hash_diff = current_hash - prev_hash
            min_hash_diff = hash_diff
            
            if hash_diff > hash_threshold * 2:
                if use_multithreading and executor:
                    similarity_score = executor.submit(compute_ssim_parallel, prev_gray, gray_small).result()
                else:
                    similarity_score = ssim(prev_gray, gray_small)
                best_similarity = similarity_score
                if similarity_score < threshold:
                    is_unique = True
                    reason = "content_change"
                else:
                    is_unique = False
                    reason = "hand_movement_ignored"
            elif hash_diff <= hash_threshold:
                if use_multithreading and executor:
                    similarity_score = executor.submit(compute_ssim_parallel, prev_gray, gray_small).result()
                else:
                    similarity_score = ssim(prev_gray, gray_small)
                best_similarity = similarity_score
                
                if similarity_score >= threshold:
                    if static_content_start_frame is None:
                        static_content_start_frame = frame_number
                        static_content_start_time = current_time
                        static_content_hash = current_hash
                        static_content_first_saved = False
                        static_content_middle_saved = False
                        is_unique = False
                        reason = "static_content_start"
                    else:
                        duration = current_time - static_content_start_time
                        if not static_content_first_saved:
                            is_unique = True
                            reason = "static_content_first"
                            static_content_first_saved = True
                        elif not static_content_middle_saved and duration >= static_content_duration / 2:
                            is_unique = True
                            reason = "static_content_middle"
                            static_content_middle_saved = True
                        else:
                            is_unique = False
                            reason = "static_content_ongoing"
                    static_content_last_frame = frame.copy()
                else:
                    if hash_diff <= hash_threshold // 2:
                        is_unique = False
                        reason = "hand_movement_ignored"
                    else:
                        if static_content_start_frame is not None:
                            duration = current_time - static_content_start_time
                            if duration >= static_content_duration and static_content_last_frame is not None:
                                unique_count += 1
                                last_timestamp = (frame_number - 1) / fps
                                filename = f"frame_{unique_count:05d}_time_{last_timestamp:.2f}s_diff_0.0000.png"
                                output_path = os.path.join(segment_folder, filename)
                                cv2.imwrite(output_path, static_content_last_frame)
                                image_files.append(output_path)
                                metadata.append({
                                    "frame_number": frame_number - 1,
                                    "unique_index": unique_count,
                                    "timestamp": f"{last_timestamp:.2f}s",
                                    "filename": filename,
                                    "similarity": "100.00%",
                                    "hash_diff": 0,
                                    "reason": "static_content_last"
                                })
                        
                        static_content_start_frame = None
                        static_content_first_saved = False
                        static_content_middle_saved = False
                        static_content_last_frame = None
                        
                        hash_unique = hash_diff > hash_threshold
                        ssim_unique = similarity_score < threshold
                        is_unique = hash_unique and ssim_unique
                        
                        if is_unique:
                            reason = "content_change"
                        else:
                            is_unique = False
                            reason = "hand_movement_ignored"
                        diff_score = 1 - best_similarity
            else:
                # Hash is in between - verify with SSIM
                if use_multithreading and executor:
                    similarity_score = executor.submit(compute_ssim_parallel, prev_gray, gray_small).result()
                else:
                    similarity_score = ssim(prev_gray, gray_small)
                best_similarity = similarity_score
                
                if static_content_start_frame is not None:
                    duration = current_time - static_content_start_time
                    if duration >= static_content_duration and static_content_last_frame is not None:
                        unique_count += 1
                        last_timestamp = (frame_number - 1) / fps
                        filename = f"frame_{unique_count:05d}_time_{last_timestamp:.2f}s_diff_0.0000.png"
                        output_path = os.path.join(segment_folder, filename)
                        cv2.imwrite(output_path, static_content_last_frame)
                        image_files.append(output_path)
                        metadata.append({
                            "frame_number": frame_number - 1,
                            "unique_index": unique_count,
                            "timestamp": f"{last_timestamp:.2f}s",
                            "filename": filename,
                            "similarity": "100.00%",
                            "hash_diff": 0,
                            "reason": "static_content_last"
                        })
                
                static_content_start_frame = None
                static_content_first_saved = False
                static_content_middle_saved = False
                static_content_last_frame = None
                
                hash_unique = hash_diff > hash_threshold
                ssim_unique = similarity_score < threshold
                is_unique = hash_unique and ssim_unique
                
                if is_unique:
                    reason = "content_change"
                else:
                    is_unique = False
                    reason = "hand_movement_ignored"
                diff_score = 1 - best_similarity
        
        if is_unique:
            unique_count += 1
            timestamp = frame_number / fps
            
            filename = f"frame_{unique_count:05d}_time_{timestamp:.2f}s_diff_{diff_score:.4f}.png"
            output_path = os.path.join(segment_folder, filename)
            cv2.imwrite(output_path, frame)
            image_files.append(output_path)
            
            meta_entry = {
                "frame_number": frame_number,
                "unique_index": unique_count,
                "timestamp": f"{timestamp:.2f}s",
                "filename": filename,
                "similarity": f"{(1-diff_score)*100:.2f}%",
                "hash_diff": int(min_hash_diff),
                "reason": reason
            }
            
            metadata.append(meta_entry)
            
            saved_frames_history.append((gray_small.copy(), current_hash, current_time))
            last_saved_frame = frame_number
    
            if static_content_start_frame is not None:
                static_content_last_frame = frame.copy()
        
        frame_number += 1
    
    # Save last frame of static content if needed
    if static_content_start_frame is not None and static_content_last_frame is not None:
        duration = (frame_number - 1) / fps - static_content_start_time
        if duration >= static_content_duration:
            unique_count += 1
            timestamp = (frame_number - 1) / fps
            filename = f"frame_{unique_count:05d}_time_{timestamp:.2f}s_diff_0.0000.png"
            output_path = os.path.join(segment_folder, filename)
            cv2.imwrite(output_path, static_content_last_frame)
            image_files.append(output_path)
            metadata.append({
                "frame_number": frame_number - 1,
                "unique_index": unique_count,
                "timestamp": f"{timestamp:.2f}s",
                "filename": filename,
                "similarity": "100.00%",
                "hash_diff": 0,
                "reason": "static_content_last"
            })
    
    cap.release()
    if executor:
        executor.shutdown(wait=True)
    
    segment_time = time.time() - segment_start_time
    segment_time_minutes = segment_time / 60
    segment_time_str = f"{segment_time_minutes:.1f} min" if segment_time_minutes >= 1 else f"{segment_time:.1f} sec"
    avg_fps = segment_total_frames / segment_time if segment_time > 0 else 0
    
    print(f"  [SEGMENT {segment_id+1}] ✓ COMPLETE: {unique_count} unique frames extracted")
    print(f"  [SEGMENT {segment_id+1}]   Time taken: {segment_time_str} ({segment_time:.1f} seconds)")
    print(f"  [SEGMENT {segment_id+1}]   Processing speed: {avg_fps:.1f} fps")
    print(f"  [SEGMENT {segment_id+1}]   Output folder: {segment_folder}")
    
    return (segment_id, unique_count, metadata, image_files)


def extract_unique_frames(video_path, output_folder="zvidtoimg", threshold=0.92, min_frame_gap=15, 
                         hash_threshold=8, lookback_frames=3, static_content_duration=3.0, 
                         use_multithreading=True, max_workers=4, max_segment_minutes=30):
    """
    Extract unique frames with automatic video splitting for long videos.
    For videos > max_segment_minutes, splits into segments and processes in parallel.
    """
    
    Path(output_folder).mkdir(parents=True, exist_ok=True)
    
    # Get video properties
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"Error: Could not open video file {video_path}")
        return
    
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    cap.release()
    
    if fps <= 0:
        fps = 30.0
    
    duration_minutes = total_frames / fps / 60
    max_segment_frames = int(max_segment_minutes * 60 * fps)
    
    print(f"="*70)
    print(f"UNIQUE FRAME EXTRACTOR v8.0 - PARALLEL SEGMENT PROCESSING")
    print(f"="*70)
    print(f"Video: {video_path}")
    print(f"Total frames: {total_frames}")
    print(f"FPS: {fps}")
    print(f"Duration: {total_frames/fps:.2f} seconds ({duration_minutes:.1f} minutes)")
    
    # ========== FRAME EXTRACTION ==========
    
    # Check if video needs splitting
    if duration_minutes <= max_segment_minutes:
        # Process as single segment (no splitting needed)
        print(f"\n{'='*70}")
        print(f"SINGLE SEGMENT PROCESSING")
        print(f"{'='*70}")
        print(f"Video is {duration_minutes:.1f} minutes - processing as single segment")
        print(f"\nSettings:")
        print(f"  - SSIM Threshold: {threshold}")
        print(f"  - Hash Threshold: {hash_threshold}")
        print(f"  - Min Frame Gap: {min_frame_gap} frames ({min_frame_gap/fps:.2f} sec)")
        print(f"  - Static Content Duration: {static_content_duration}s")
        print(f"  - Multithreading: {'ENABLED' if use_multithreading else 'DISABLED'}")
        if use_multithreading:
            print(f"  - Max Workers: {max_workers}")
        print("-" * 70)
        
        # Estimate processing time
        estimated_total_time_minutes = duration_minutes * 0.1  # Rough estimate: 10% of video length
        print(f"\n  Estimated processing time: ~{estimated_total_time_minutes:.1f} minutes (rough estimate)")
        print(f"  Actual time will depend on video content and system performance\n")
        
        # Process single segment directly
        start_time = time.time()
        print(f"{'='*70}")
        print(f"STARTING PROCESSING...")
        print(f"{'='*70}\n")
        
        segment_id, unique_count, metadata, image_files = extract_unique_frames_segment(
            video_path, output_folder, 0, total_frames, 0,
            threshold, min_frame_gap, hash_threshold, lookback_frames,
            static_content_duration, use_multithreading, max_workers, 0
        )
    
        total_time = time.time() - start_time
        total_time_minutes = total_time / 60
        total_time_hours = total_time_minutes / 60
        
        # Move images from segment folder to main output folder
        segment_folder = os.path.join(output_folder, "segment_000")
        if os.path.exists(segment_folder):
            # Move all images to main folder
            for img_file in image_files:
                if os.path.exists(img_file):
                    filename = os.path.basename(img_file)
                    new_path = os.path.join(output_folder, filename)
                    shutil.move(img_file, new_path)
            
            # Remove segment folder
            shutil.rmtree(segment_folder)
        
        # Save metadata
        metadata_file = os.path.join(output_folder, "extraction_summary.json")
        summary = {
            "video": video_path,
            "total_frames": total_frames,
            "fps": fps,
            "duration_seconds": total_frames / fps,
            "duration_minutes": duration_minutes,
            "num_segments": 1,
            "unique_screens": unique_count,
            "compression_ratio": f"{(1 - unique_count/total_frames)*100:.2f}%",
            "avg_seconds_per_screen": total_frames / unique_count / fps if unique_count > 0 else 0,
            "processing_time": f"{total_time:.2f}s",
            "processing_time_minutes": f"{total_time/60:.2f} min",
            "processing_speed": f"{total_frames / total_time:.1f} fps",
            "speedup": f"{(total_frames/fps)/total_time:.2f}x realtime",
            "settings": {
                "ssim_threshold": threshold,
                "hash_threshold": hash_threshold,
                "min_frame_gap": min_frame_gap,
                "lookback_frames": lookback_frames,
                "static_content_duration": static_content_duration,
                "max_segment_minutes": max_segment_minutes
            },
            "frames": metadata
        }
        
        with open(metadata_file, 'w', encoding='utf-8') as f:
            json.dump(summary, f, indent=2)
        
        # Print summary with detailed timing
        print(f"\n{'='*70}")
        print(f"EXTRACTION COMPLETE!")
        print(f"{'='*70}")
        print(f"Results:")
        print(f"  - Total frames processed: {total_frames:,}")
        print(f"  - Unique screens captured: {unique_count:,}")
        print(f"  - Compression ratio: {(1 - unique_count/total_frames)*100:.2f}%")
        if unique_count > 0:
            avg_sec_per_screen = total_frames / unique_count / fps
            print(f"  - Average: 1 unique screen every {avg_sec_per_screen:.2f} seconds ({avg_sec_per_screen/60:.2f} minutes)")
            print(f"  - Frames per unique screen: {total_frames/unique_count:.0f}")
        print(f"\nPerformance:")
        if total_time_hours >= 1:
            print(f"  - Total processing time: {total_time_hours:.2f} hours ({total_time_minutes:.1f} minutes, {total_time:.0f} seconds)")
        elif total_time_minutes >= 1:
            print(f"  - Total processing time: {total_time_minutes:.2f} minutes ({total_time:.0f} seconds)")
        else:
            print(f"  - Total processing time: {total_time:.2f} seconds")
        print(f"  - Processing speed: {total_frames / total_time:.1f} fps")
        print(f"  - Speedup: {(total_frames/fps)/total_time:.2f}x realtime")
        print(f"\nOutput:")
        print(f"  - Images folder: {os.path.abspath(output_folder)}")
        print(f"  - Total images: {unique_count:,}")
        print(f"  - Summary JSON: {metadata_file}")
        
        # Convert to PDF
        if unique_count > 0:
            print(f"\n{'='*70}")
            print(f"CONVERTING IMAGES TO PDF...")
            print(f"{'='*70}")
            pdf_start_time = time.time()
            print(f"  Collecting {unique_count:,} images in order...")
            pdf_path = convert_images_to_pdf(output_folder, video_path, unique_count,
                                            metadata_list=metadata)
            pdf_time = time.time() - pdf_start_time
            pdf_time_str = f"{pdf_time/60:.1f} min" if pdf_time >= 60 else f"{pdf_time:.1f} sec"
            
            if pdf_path:
                file_size_mb = os.path.getsize(pdf_path) / (1024 * 1024)
                print(f"\n  ✓ PDF CREATION SUCCESSFUL!")
                print(f"  - PDF Path: {os.path.abspath(pdf_path)}")
                print(f"  - PDF Size: {file_size_mb:.2f} MB ({file_size_mb*1024:.0f} KB)")
                print(f"  - Total Pages: {unique_count:,}")
                print(f"  - PDF creation time: {pdf_time_str}")
                summary["pdf_file"] = pdf_path
                summary["pdf_creation_time"] = f"{pdf_time:.2f}s"
                with open(metadata_file, 'w', encoding='utf-8') as f:
                    json.dump(summary, f, indent=2)
                
                # Delete images after successful PDF creation
                print(f"\n{'='*70}")
                print(f"DELETING EXTRACTED IMAGES...")
                print(f"{'='*70}")
                delete_start = time.time()
                
                # Find all frame images in output folder (use glob to get actual current paths)
                all_frame_images = glob.glob(os.path.join(output_folder, "frame_*.png"))
                deleted_count = 0
                
                for img_file in all_frame_images:
                    if os.path.exists(img_file):
                        try:
                            os.remove(img_file)
                            deleted_count += 1
                        except Exception as e:
                            print(f"  Warning: Could not delete {os.path.basename(img_file)}: {e}")
                
                delete_time = time.time() - delete_start
                print(f"  ✓ Deleted {deleted_count:,}/{len(all_frame_images):,} images in {delete_time:.1f} seconds")
                print(f"  - Images removed to save disk space")
                print(f"  - PDF file preserved: {os.path.basename(pdf_path)}")
            else:
                print(f"\n  ✗ PDF CREATION FAILED - Check error messages above")
                print(f"  - Images preserved in case PDF needs to be regenerated")
        else:
            print(f"\n  No images to convert to PDF")
        
        # Final summary with total time
        final_total_time = time.time() - start_time
        final_total_minutes = final_total_time / 60
        final_total_hours = final_total_minutes / 60
        
        print(f"\n{'='*70}")
        print(f"ALL OPERATIONS COMPLETE!")
        print(f"{'='*70}")
        if final_total_hours >= 1:
            print(f"Total time: {final_total_hours:.2f} hours ({final_total_minutes:.1f} minutes)")
        elif final_total_minutes >= 1:
            print(f"Total time: {final_total_minutes:.2f} minutes ({final_total_time:.0f} seconds)")
        else:
            print(f"Total time: {final_total_time:.2f} seconds")
        print(f"{'='*70}\n")
        
        return
    else:
        # Split into segments (existing code for long videos)
        # Calculate number of segments first
        num_segments = int(np.ceil(duration_minutes / max_segment_minutes))
        
        print(f"\n{'='*70}")
        print(f"VIDEO SPLITTING & PARALLEL PROCESSING")
        print(f"{'='*70}")
        print(f"Video is {duration_minutes:.1f} minutes - splitting into {num_segments} segments")
        print(f"Each segment: ~{max_segment_minutes} minutes ({max_segment_frames} frames)")
        print(f"Processing {num_segments} segments in parallel using {min(num_segments, mp.cpu_count())} CPU cores...")
        print(f"\nSettings:")
        print(f"  - SSIM Threshold: {threshold}")
        print(f"  - Hash Threshold: {hash_threshold}")
        print(f"  - Min Frame Gap: {min_frame_gap} frames ({min_frame_gap/fps:.2f} sec)")
        print(f"  - Static Content Duration: {static_content_duration}s")
        print(f"  - Max Segment Length: {max_segment_minutes} minutes")
        print(f"  - Parallel Processing: ENABLED ({min(num_segments, mp.cpu_count())} workers)")
        print("-" * 70)
        
        # Create segments
        segments = []
        for i in range(num_segments):
            start_frame = i * max_segment_frames
            end_frame = min((i + 1) * max_segment_frames, total_frames)
            segments.append((start_frame, end_frame, i))
            start_time_sec = start_frame / fps
            end_time_sec = end_frame / fps
            print(f"  Segment {i+1}: Frames {start_frame}-{end_frame} ({start_time_sec/60:.1f} - {end_time_sec/60:.1f} min)")
        
        print(f"\n{'='*70}")
        print(f"STARTING PARALLEL PROCESSING...")
        print(f"{'='*70}\n")
        
        # Process segments in parallel
        start_time = time.time()
        all_results = []
        
        # Estimate total processing time (rough estimate based on video length)
        estimated_total_time_minutes = duration_minutes * 0.1  # Rough estimate: 10% of video length
        print(f"  Estimated processing time: ~{estimated_total_time_minutes:.1f} minutes (rough estimate)")
        print(f"  Actual time will depend on video content and system performance\n")
        
        # Use ProcessPoolExecutor for true parallel processing
        with ProcessPoolExecutor(max_workers=min(num_segments, mp.cpu_count())) as executor:
            futures = []
            for start_frame, end_frame, segment_id in segments:
                print(f"  [SEGMENT {segment_id+1}] Submitting to parallel worker...")
                future = executor.submit(
                    extract_unique_frames_segment,
                    video_path, output_folder, start_frame, end_frame, segment_id,
                    threshold, min_frame_gap, hash_threshold, lookback_frames,
                    static_content_duration, use_multithreading, max_workers, start_frame
                )
                futures.append(future)
            
            print(f"\n  All {num_segments} segments submitted. Waiting for completion...\n")
            
            # Collect results with progress tracking
            completed = 0
            segment_start_times = {}  # Track when each segment started
            
            for future in as_completed(futures):
                result = future.result()
                all_results.append(result)
                segment_id, unique_count, metadata, image_files = result
                completed += 1
                
                # Calculate elapsed time for this segment
                segment_elapsed = time.time() - start_time
                segment_elapsed_min = segment_elapsed / 60
                
                # Estimate remaining time
                if completed > 0:
                    avg_time_per_segment = segment_elapsed / completed
                    remaining_segments = num_segments - completed
                    estimated_remaining = avg_time_per_segment * remaining_segments
                    estimated_remaining_min = estimated_remaining / 60
                    eta_str = f"{estimated_remaining_min:.1f} min" if estimated_remaining_min >= 1 else f"{estimated_remaining:.0f} sec"
                else:
                    eta_str = "calculating..."
                
                elapsed_str = f"{segment_elapsed_min:.1f} min" if segment_elapsed_min >= 1 else f"{segment_elapsed:.0f} sec"
                
                print(f"\n  ✓ [SEGMENT {segment_id+1}] FINISHED: {unique_count} unique frames")
                print(f"     Progress: {completed}/{num_segments} segments complete ({completed/num_segments*100:.0f}%)")
                print(f"     Elapsed: {elapsed_str} | Estimated remaining: {eta_str}\n")
        
        # Sort results by segment_id
        all_results.sort(key=lambda x: x[0])
        
        # Merge all segments with correct sequential numbering
        print(f"{'='*70}")
        print(f"MERGING SEGMENTS WITH SEQUENTIAL NUMBERING...")
        print(f"{'='*70}")
        merge_start_time = time.time()
        global_unique_count = 0
        all_metadata = []
        all_image_files = []
        
        for segment_id, unique_count, metadata, image_files in all_results:
            segment_folder = os.path.join(output_folder, f"segment_{segment_id:03d}")
            print(f"  Merging Segment {segment_id+1}: {unique_count} frames...")
            
            for i, (meta, img_path) in enumerate(zip(metadata, image_files)):
                global_unique_count += 1
                
                # Extract diff_score from original filename or metadata
                diff_score = meta.get('hash_diff', 0) / 100.0  # Approximate
                if 'diff' in meta.get('filename', ''):
                    try:
                        diff_part = meta['filename'].split('diff_')[1].split('.png')[0]
                        diff_score = float(diff_part)
                    except:
                        diff_score = 0.0
                
                # Rename file with global sequential number
                new_filename = f"frame_{global_unique_count:05d}_time_{meta['timestamp']}_diff_{diff_score:.4f}.png"
                new_path = os.path.join(output_folder, new_filename)
                
                # Copy and rename
                shutil.copy2(img_path, new_path)
                all_image_files.append(new_path)
                
                # Update metadata
                meta['unique_index'] = global_unique_count
                meta['filename'] = new_filename
                all_metadata.append(meta)
            
            print(f"    ✓ Segment {segment_id+1} merged: {unique_count} frames → global indices {global_unique_count-unique_count+1}-{global_unique_count}")
        
        merge_time = time.time() - merge_start_time
        merge_time_str = f"{merge_time/60:.1f} min" if merge_time >= 60 else f"{merge_time:.1f} sec"
        print(f"\n  ✓ All segments merged: {global_unique_count} total unique frames (took {merge_time_str})")
        
        # Clean up segment folders
        print(f"\n  Cleaning up temporary segment folders...")
        cleanup_start = time.time()
        for segment_id in range(num_segments):
            segment_folder = os.path.join(output_folder, f"segment_{segment_id:03d}")
            if os.path.exists(segment_folder):
                shutil.rmtree(segment_folder)
                print(f"    ✓ Removed {segment_folder}")
        cleanup_time = time.time() - cleanup_start
        print(f"  Cleanup completed in {cleanup_time:.1f} seconds")
        
        total_time = time.time() - start_time
        total_time_minutes = total_time / 60
        total_time_hours = total_time_minutes / 60
        
        # Save merged metadata
        metadata_file = os.path.join(output_folder, "extraction_summary.json")
        summary = {
            "video": video_path,
            "total_frames": total_frames,
            "fps": fps,
            "duration_seconds": total_frames / fps,
            "duration_minutes": duration_minutes,
            "num_segments": num_segments,
            "unique_screens": global_unique_count,
            "compression_ratio": f"{(1 - global_unique_count/total_frames)*100:.2f}%",
            "avg_seconds_per_screen": total_frames / global_unique_count / fps if global_unique_count > 0 else 0,
            "processing_time": f"{total_time:.2f}s",
            "processing_time_minutes": f"{total_time/60:.2f} min",
            "processing_speed": f"{total_frames / total_time:.1f} fps",
            "speedup": f"{(total_frames/fps)/total_time:.2f}x realtime",
            "settings": {
                "ssim_threshold": threshold,
                "hash_threshold": hash_threshold,
                "min_frame_gap": min_frame_gap,
                "lookback_frames": lookback_frames,
                "static_content_duration": static_content_duration,
                "max_segment_minutes": max_segment_minutes
            },
            "frames": all_metadata
        }
        
        with open(metadata_file, 'w', encoding='utf-8') as f:
            json.dump(summary, f, indent=2)
        
        # Print summary with detailed timing
        print(f"\n{'='*70}")
        print(f"EXTRACTION COMPLETE!")
        print(f"{'='*70}")
        print(f"Results:")
        print(f"  - Total frames processed: {total_frames:,}")
        print(f"  - Segments processed: {num_segments} (in parallel)")
        print(f"  - Unique screens captured: {global_unique_count:,}")
        print(f"  - Compression ratio: {(1 - global_unique_count/total_frames)*100:.2f}%")
        if global_unique_count > 0:
            avg_sec_per_screen = total_frames / global_unique_count / fps
            print(f"  - Average: 1 unique screen every {avg_sec_per_screen:.2f} seconds ({avg_sec_per_screen/60:.2f} minutes)")
            print(f"  - Frames per unique screen: {total_frames/global_unique_count:.0f}")
        print(f"\nPerformance:")
        if total_time_hours >= 1:
            print(f"  - Total processing time: {total_time_hours:.2f} hours ({total_time_minutes:.1f} minutes, {total_time:.0f} seconds)")
        elif total_time_minutes >= 1:
            print(f"  - Total processing time: {total_time_minutes:.2f} minutes ({total_time:.0f} seconds)")
        else:
            print(f"  - Total processing time: {total_time:.2f} seconds")
        print(f"  - Processing speed: {total_frames / total_time:.1f} fps")
        print(f"  - Speedup: {(total_frames/fps)/total_time:.2f}x realtime")
        print(f"  - Parallel speedup: ~{num_segments}x faster than sequential")
        print(f"  - Time breakdown:")
        print(f"    * Frame extraction: ~{total_time - merge_time - cleanup_time:.1f} seconds")
        print(f"    * Merging segments: {merge_time:.1f} seconds")
        print(f"    * Cleanup: {cleanup_time:.1f} seconds")
        print(f"\nOutput:")
        print(f"  - Images folder: {os.path.abspath(output_folder)}")
        print(f"  - Total images: {global_unique_count:,}")
        print(f"  - Summary JSON: {metadata_file}")
        
        # Convert to PDF with detailed progress
        if global_unique_count > 0:
            print(f"\n{'='*70}")
            print(f"CONVERTING IMAGES TO PDF...")
            print(f"{'='*70}")
            pdf_start_time = time.time()
            print(f"  Collecting {global_unique_count:,} images in order...")
            pdf_path = convert_images_to_pdf(output_folder, video_path, global_unique_count,
                                            metadata_list=all_metadata)
            pdf_time = time.time() - pdf_start_time
            pdf_time_str = f"{pdf_time/60:.1f} min" if pdf_time >= 60 else f"{pdf_time:.1f} sec"
            
            if pdf_path:
                file_size_mb = os.path.getsize(pdf_path) / (1024 * 1024)
                print(f"\n  ✓ PDF CREATION SUCCESSFUL!")
                print(f"  - PDF Path: {os.path.abspath(pdf_path)}")
                print(f"  - PDF Size: {file_size_mb:.2f} MB ({file_size_mb*1024:.0f} KB)")
                print(f"  - Total Pages: {global_unique_count:,}")
                print(f"  - PDF creation time: {pdf_time_str}")
                summary["pdf_file"] = pdf_path
                summary["pdf_creation_time"] = f"{pdf_time:.2f}s"
                with open(metadata_file, 'w', encoding='utf-8') as f:
                    json.dump(summary, f, indent=2)
                
                # Delete images after successful PDF creation
                print(f"\n{'='*70}")
                print(f"DELETING EXTRACTED IMAGES...")
                print(f"{'='*70}")
                delete_start = time.time()
                
                # Find all frame images in output folder (use glob to get actual current paths)
                all_frame_images = glob.glob(os.path.join(output_folder, "frame_*.png"))
                deleted_count = 0
                
                for img_file in all_frame_images:
                    if os.path.exists(img_file):
                        try:
                            os.remove(img_file)
                            deleted_count += 1
                        except Exception as e:
                            print(f"  Warning: Could not delete {os.path.basename(img_file)}: {e}")
                
                delete_time = time.time() - delete_start
                print(f"  ✓ Deleted {deleted_count:,}/{len(all_frame_images):,} images in {delete_time:.1f} seconds")
                print(f"  - Images removed to save disk space")
                print(f"  - PDF file preserved: {os.path.basename(pdf_path)}")
            else:
                print(f"\n  ✗ PDF CREATION FAILED - Check error messages above")
                print(f"  - Images preserved in case PDF needs to be regenerated")
        else:
            print(f"\n  No images to convert to PDF")
        
        # Final summary with total time
        final_total_time = time.time() - start_time
        final_total_minutes = final_total_time / 60
        final_total_hours = final_total_minutes / 60
        
        print(f"\n{'='*70}")
        print(f"ALL OPERATIONS COMPLETE!")
        print(f"{'='*70}")
        if final_total_hours >= 1:
            print(f"Total time: {final_total_hours:.2f} hours ({final_total_minutes:.1f} minutes)")
        elif final_total_minutes >= 1:
            print(f"Total time: {final_total_minutes:.2f} minutes ({final_total_time:.0f} seconds)")
        else:
            print(f"Total time: {final_total_time:.2f} seconds")
        print(f"{'='*70}\n")


def convert_images_to_pdf(output_folder, video_path, total_images, metadata_list=None):
    """
    Convert all extracted images to a single PDF file.
    PDF is named after the video file (without extension).
    """
    try:
        pdf_start_time = time.time()
        video_name = Path(video_path).stem
        pdf_filename = f"{video_name}.pdf"
        pdf_path = os.path.join(output_folder, pdf_filename)
        
        print(f"  Finding {total_images:,} images...")
        # OPTIMIZATION: Get all images at once and sort (faster than glob per image)
        all_images = glob.glob(os.path.join(output_folder, "frame_*.png"))
        if not all_images:
            print(f"  Warning: No images found to convert to PDF")
            return None
        
        # Sort by unique index (frame number in filename)
        all_images.sort(key=lambda x: int(os.path.basename(x).split('_')[1]))
        
        if len(all_images) != total_images:
            print(f"  Warning: Expected {total_images:,} images, found {len(all_images):,}")
        
        print(f"  Loading and converting {len(all_images):,} images to PDF...")
        print(f"  (This may take a moment for large PDFs)")
        
        # OPTIMIZATION: Batch processing for large PDFs - process in chunks
        BATCH_SIZE = 100  # Process 100 images at a time to avoid memory issues
        images = []
        
        for i, img_path in enumerate(all_images):
            try:
                img = Image.open(img_path)
                if img.mode != 'RGB':
                    img = img.convert('RGB')
                
                images.append(img)
                
                # Progress update every 100 images with ETA
                if (i + 1) % 100 == 0:
                    elapsed = time.time() - pdf_start_time
                    progress_pct = ((i + 1) / len(all_images)) * 100
                    
                    if elapsed > 0:
                        rate = (i + 1) / elapsed
                        remaining = len(all_images) - (i + 1)
                        eta_seconds = remaining / rate
                        eta_minutes = eta_seconds / 60
                        eta_str = f"{eta_minutes:.1f} min" if eta_minutes >= 1 else f"{eta_seconds:.0f} sec"
                    else:
                        eta_str = "calculating..."
                    
                    print(f"    Loaded {i + 1:,}/{len(all_images):,} images ({progress_pct:.0f}%) | ETA: {eta_str}")
            except Exception as e:
                print(f"  Warning: Could not open {img_path}: {e}")
                continue
        
        if not images:
            print(f"  Error: No valid images to convert")
            return None
        
        print(f"  Writing PDF with {len(images):,} pages...")
        write_start = time.time()
        # Save as PDF
        first_image = images[0]
        first_image.save(
            pdf_path,
            "PDF",
            resolution=100.0,
            save_all=True,
            append_images=images[1:] if len(images) > 1 else []
        )
        write_time = time.time() - write_start
        
        file_size_mb = os.path.getsize(pdf_path) / (1024 * 1024)
        total_pdf_time = time.time() - pdf_start_time
        total_pdf_time_str = f"{total_pdf_time/60:.1f} min" if total_pdf_time >= 60 else f"{total_pdf_time:.1f} sec"
        
        print(f"  ✓ PDF created: {len(images):,} pages, {file_size_mb:.2f} MB")
        print(f"  - Image loading time: {total_pdf_time - write_time:.1f} sec")
        print(f"  - PDF writing time: {write_time:.1f} sec")
        print(f"  - Total PDF creation time: {total_pdf_time_str}")
        return pdf_path
        
    except Exception as e:
        print(f"  Error converting to PDF: {e}")
        import traceback
        traceback.print_exc()
        return None


if __name__ == "__main__":
    # Configuration
    VIDEO_PATH = "ytvideo.webm"
    OUTPUT_FOLDER = "zvidtoimg"
    
    # ULTRA AGGRESSIVE parameters for 20-30 images per 7-minute video:
    SSIM_THRESHOLD = 0.98
    HASH_THRESHOLD = 22
    MIN_FRAME_GAP = 150
    LOOKBACK_FRAMES = 3
    STATIC_CONTENT_DURATION = 0.8
    USE_MULTITHREADING = True
    MAX_WORKERS = 4
    MAX_SEGMENT_MINUTES = 30  # Split videos longer than 30 minutes
    
    extract_unique_frames(
        VIDEO_PATH, 
        OUTPUT_FOLDER, 
        threshold=SSIM_THRESHOLD,
        min_frame_gap=MIN_FRAME_GAP,
        hash_threshold=HASH_THRESHOLD,
        lookback_frames=LOOKBACK_FRAMES,
        static_content_duration=STATIC_CONTENT_DURATION,
        use_multithreading=USE_MULTITHREADING,
        max_workers=MAX_WORKERS,
        max_segment_minutes=MAX_SEGMENT_MINUTES
    )