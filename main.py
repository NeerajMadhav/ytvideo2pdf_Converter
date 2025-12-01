"""
FastAPI Backend for YouTube Video Processing and PDF Conversion
Provides REST API and WebSocket endpoints for real-time progress updates.
"""

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, BackgroundTasks, HTTPException, UploadFile, File
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, HttpUrl
from typing import Optional, Dict
import asyncio
import uuid
import json
import os
from pathlib import Path
import threading
from datetime import datetime

# Import existing modules
from pdfconv import (
    youtube_to_pdf_streaming,
    get_video_estimates,
    download_description_and_transcript,
)
from yt2vid import (
    download_youtube_video,
    check_and_install_ytdlp,
    format_time,
    format_size,
    sanitize_filename,
    get_unique_folder_path,
)
from vid2img import extract_unique_frames

# Base paths and defaults
BASE_DIR = Path(__file__).parent.resolve()
DEFAULT_DOWNLOAD_DIR = (BASE_DIR / "downloads").resolve()


def normalize_output_path(user_path: Optional[str]) -> str:
    """
    Normalize a user-provided output path.

    - Accepts absolute or relative paths
    - Handles / and \\ automatically
    - Falls back to DEFAULT_DOWNLOAD_DIR when empty
    - Ensures the directory exists
    """
    if not user_path or not user_path.strip():
        target = DEFAULT_DOWNLOAD_DIR
    else:
        raw = user_path.strip().replace("\\", os.sep).replace("/", os.sep)
        path = Path(raw)
        if not path.is_absolute():
            path = BASE_DIR / path
        target = path.resolve()

    target.mkdir(parents=True, exist_ok=True)
    return str(target)


# Initialize FastAPI app
app = FastAPI(title="YouTube Video Processor", version="1.0.0")

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static files (UI folder)
app.mount("/ui", StaticFiles(directory="ui", html=True), name="ui")

# Task storage (in-memory, can be replaced with Redis for production)
tasks: Dict[str, Dict] = {}


class ConnectionManager:
    """Manage WebSocket connections keyed by task_id."""

    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}

    async def connect(self, websocket: WebSocket, task_id: str):
        await websocket.accept()
        self.active_connections[task_id] = websocket

    def disconnect(self, task_id: str):
        if task_id in self.active_connections:
            del self.active_connections[task_id]

    async def send_progress(self, task_id: str, data: dict):
        """Send a progress payload if the connection for this task is still open."""
        websocket = self.active_connections.get(task_id)
        if not websocket:
            return
        try:
            await websocket.send_json(data)
        except Exception:
            # Drop broken connection silently
            self.disconnect(task_id)


manager = ConnectionManager()

# Pydantic models for request/response
class YouTubeRequest(BaseModel):
    url: str
    output_path: Optional[str] = None
    save_video: bool = False
    download_video: bool = True
    download_description: bool = True
    download_transcript: bool = True
    convert_pdf: bool = False  # Keep video after PDF creation (for PDF modes)
    download_video: bool = True  # For pure download mode – whether to save video file
    download_description: bool = True
    download_transcript: bool = True

class VideoToPDFRequest(BaseModel):
    video_path: str
    output_path: Optional[str] = None

class EstimatesResponse(BaseModel):
    title: str
    duration: str
    estimated_storage: str
    estimated_download_time: str
    estimated_extraction_time: str
    estimated_pdf_time: str
    total_estimated_time: str
    estimated_unique_frames: int

class ProgressCallback:
    """Helper for sending structured progress updates over WebSocket."""

    def __init__(self, task_id: str):
        self.task_id = task_id
        self.last_percent: float = -1.0
        self.current_step: str = "Initializing"

    async def update(
        self,
        step: str,
        progress: float,
        message: str = "",
        eta: float = 0,
        **kwargs,
    ) -> None:
        """Send an async progress update."""
        self.current_step = step
        data = {
            "step": step,
            "progress": round(progress, 1),
            "message": message,
            "eta": round(eta, 1),
            "timestamp": datetime.now().isoformat(),
            **kwargs,
        }
        await manager.send_progress(self.task_id, data)

# API Endpoints

@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve the main UI page"""
    with open("ui/index.html", "r", encoding="utf-8") as f:
        return f.read()

@app.get("/api/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "ok",
        "yt_dlp_installed": check_and_install_ytdlp(),
        "default_download_dir": str(DEFAULT_DOWNLOAD_DIR),
    }


@app.get("/api/config")
async def get_config():
    """Return configuration values for the UI (paths, defaults)."""
    return {
        "default_download_dir": str(DEFAULT_DOWNLOAD_DIR),
    }

@app.get("/api/estimates/youtube")
async def get_youtube_estimates(url: str):
    """Get video estimates before processing"""
    try:
        estimates = get_video_estimates(url)
        if not estimates:
            raise HTTPException(status_code=400, detail="Failed to get video information")
        
        from yt2vid import format_time, format_size
        
        return EstimatesResponse(
            title=estimates['title'],
            duration=format_time(estimates['duration']),
            estimated_storage=format_size(estimates['filesize']),
            estimated_download_time=format_time(estimates['estimated_download_time']),
            estimated_extraction_time=format_time(estimates['estimated_extraction_time']),
            estimated_pdf_time=format_time(estimates['estimated_pdf_time']),
            total_estimated_time=format_time(estimates['total_estimated_time']),
            estimated_unique_frames=estimates['estimated_unique_frames']
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/process/youtube-download")
async def process_youtube_download(request: YouTubeRequest, background_tasks: BackgroundTasks):
    """Download YouTube video + description + transcription (based on selections)"""
    task_id = str(uuid.uuid4())
    tasks[task_id] = {
        "status": "queued",
        "type": "youtube-download",
        "created_at": datetime.now().isoformat()
    }
    
    normalized_output = normalize_output_path(request.output_path)

    background_tasks.add_task(
        process_youtube_download_task,
        task_id,
        request.url,
        normalized_output,
        request.save_video,
        request.download_video,
        request.download_description,
        request.download_transcript
    )
    
    return {"task_id": task_id, "status": "queued"}

@app.post("/api/process/youtube-to-pdf")
async def process_youtube_to_pdf(request: YouTubeRequest, background_tasks: BackgroundTasks):
    """Download YouTube video + description + transcription + PDF"""
    task_id = str(uuid.uuid4())
    tasks[task_id] = {
        "status": "queued",
        "type": "youtube-to-pdf",
        "created_at": datetime.now().isoformat()
    }
    
    normalized_output = normalize_output_path(request.output_path)

    background_tasks.add_task(
        process_youtube_to_pdf_task,
        task_id,
        request.url,
        normalized_output,
        request.save_video,
        request.download_video,
        request.download_description,
        request.download_transcript
    )
    
    return {"task_id": task_id, "status": "queued"}

@app.post("/api/process/youtube-pdf-only")
async def process_youtube_pdf_only(request: YouTubeRequest, background_tasks: BackgroundTasks):
    """Convert YouTube video to PDF only (no video saved)"""
    task_id = str(uuid.uuid4())
    tasks[task_id] = {
        "status": "queued",
        "type": "youtube-pdf-only",
        "created_at": datetime.now().isoformat()
    }
    
    normalized_output = normalize_output_path(request.output_path)

    background_tasks.add_task(
        process_youtube_pdf_only_task,
        task_id,
        request.url,
        normalized_output
    )
    
    return {"task_id": task_id, "status": "queued"}

@app.post("/api/process/video-to-pdf")
async def process_video_to_pdf(request: VideoToPDFRequest, background_tasks: BackgroundTasks):
    """Convert local video file to PDF"""
    task_id = str(uuid.uuid4())
    tasks[task_id] = {
        "status": "queued",
        "type": "video-to-pdf",
        "created_at": datetime.now().isoformat()
    }
    
    normalized_output = normalize_output_path(request.output_path)

    background_tasks.add_task(
        process_video_to_pdf_task,
        task_id,
        request.video_path,
        normalized_output
    )
    
    return {"task_id": task_id, "status": "queued"}

@app.get("/api/task/{task_id}")
async def get_task_status(task_id: str):
    """Get task status"""
    if task_id not in tasks:
        raise HTTPException(status_code=404, detail="Task not found")
    return tasks[task_id]

@app.websocket("/ws/progress/{task_id}")
async def websocket_progress(websocket: WebSocket, task_id: str):
    """WebSocket endpoint for real-time progress updates"""
    await manager.connect(websocket, task_id)
    try:
        while True:
            # Check if task exists
            if task_id not in tasks:
                # Task doesn't exist yet, wait a bit
                await asyncio.sleep(0.5)
                continue
            
            task = tasks[task_id]
            status = task.get("status")
            
            # Send current status
            try:
                await websocket.send_json({
                    "type": "status",
                    "data": task
                })
            except (WebSocketDisconnect, RuntimeError, ConnectionError) as e:
                # Connection closed - this is normal when client disconnects
                break
            except Exception as e:
                # Other errors - log and disconnect
                print(f"WebSocket send error for {task_id}: {e}")
                break
            
            # If task is completed or failed, send final message and close after delay
            if status in ["completed", "failed"]:
                try:
                    # Send final status one more time
                    await websocket.send_json({
                        "type": "status",
                        "data": task
                    })
                    # Keep connection open briefly to ensure client receives final message
                    await asyncio.sleep(2)
                except:
                    pass  # Ignore errors on final send
                break
            
            # Wait before next update
            await asyncio.sleep(1)
            
    except WebSocketDisconnect:
        pass  # Normal disconnect - client closed connection
    except Exception as e:
        # Log unexpected errors but don't crash
        print(f"WebSocket error for {task_id}: {type(e).__name__}: {e}")
    finally:
        manager.disconnect(task_id)

# Background task functions

async def process_youtube_download_task(task_id: str, url: str, output_path: str, save_video: bool, 
                                       download_video: bool, download_description: bool, download_transcript: bool):
    """Background task for YouTube download - respects user selections"""
    callback = ProgressCallback(task_id)
    try:
        tasks[task_id]["status"] = "processing"
        loop = asyncio.get_event_loop()
        
        # Get video metadata first
        await callback.update("Fetching video information", 5, "Getting video metadata...")
        import subprocess
        import json
        from yt2vid import format_time, format_size, sanitize_filename, get_unique_folder_path
        
        metadata_cmd = ["yt-dlp", "--dump-json", "--no-download", url]
        result = await loop.run_in_executor(
            None,
            lambda: subprocess.run(metadata_cmd, capture_output=True, text=True, check=True)
        )
        video_info = json.loads(result.stdout)
        video_title = video_info.get('title', 'Untitled')
        video_id = video_info.get('id', 'unknown')
        
        # Create output folder
        base_path = Path(output_path)
        base_path.mkdir(parents=True, exist_ok=True)
        sanitized_title = sanitize_filename(video_title)
        output_folder = get_unique_folder_path(base_path, sanitized_title)
        output_folder.mkdir(parents=True, exist_ok=True)
        
        folder_abs = str(output_folder.resolve())
        video_path = None
        description_path = None
        transcript_path = None
        
        # Step 1: Download video if selected
        if download_video:
            await callback.update("Downloading video", 30, "Downloading video file...")
            folder = await loop.run_in_executor(
                None,
                lambda: download_youtube_video(url, str(output_folder))
            )
            
            if not folder:
                tasks[task_id]["status"] = "failed"
                tasks[task_id]["error"] = "Failed to download video"
                await callback.update("Failed", 0, "Download failed")
                return
            
            # Find the video file
            video_files = list(output_folder.glob("*.mp4")) + list(output_folder.glob("*.webm")) + list(output_folder.glob("*.mkv"))
            if video_files:
                video_path = str(video_files[0].resolve())
        else:
            await callback.update("Skipping video download", 10, "Video download not selected...")
        
        # Step 2: Download description and/or transcript if selected
        if download_description or download_transcript:
            progress_msg = "Downloading "
            if download_description and download_transcript:
                progress_msg += "description and transcript"
            elif download_description:
                progress_msg += "description"
            else:
                progress_msg += "transcript"
            
            await callback.update(progress_msg, 60 if download_video else 40, f"Fetching {progress_msg.lower()}...")
            
            desc_path, trans_path = await loop.run_in_executor(
                None,
                lambda: download_description_and_transcript(
                    url, str(output_folder), 
                    video_title, video_id,
                    video_info.get('duration', 0),
                    video_info.get('filesize', 0) or video_info.get('filesize_approx', 0)
                )
            )
            
            # Only keep files that were selected
            if download_description and desc_path:
                description_path = str(Path(desc_path).resolve())
            elif desc_path:
                # Delete description if not selected
                try:
                    Path(desc_path).unlink()
                except:
                    pass
            
            if download_transcript and trans_path:
                transcript_path = str(Path(trans_path).resolve())
            elif trans_path:
                # Delete transcript if not selected
                try:
                    Path(trans_path).unlink()
                except:
                    pass
        else:
            await callback.update("Skipping metadata", 50 if download_video else 30, "Description and transcript not selected...")
        
        # Clean up: Delete video if downloaded but shouldn't be saved
        if download_video and not save_video:
            if video_path and Path(video_path).exists():
                try:
                    Path(video_path).unlink()
                    video_path = None
                except:
                    pass
        
        await callback.update("Complete", 100, "Download completed successfully!")
        
        tasks[task_id]["status"] = "completed"
        tasks[task_id]["result"] = {
            "folder": folder_abs,
            "video": video_path if (download_video and save_video) else None,
            "description": description_path if download_description else None,
            "transcript": transcript_path if download_transcript else None
        }
        
    except Exception as e:
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["error"] = str(e)
        await callback.update("Failed", 0, f"Error: {str(e)}")

async def process_youtube_to_pdf_task(task_id: str, url: str, output_path: str, save_video: bool,
                                     download_video: bool, download_description: bool, download_transcript: bool):
    """Background task for YouTube to PDF conversion - respects user selections"""
    callback = ProgressCallback(task_id)
    try:
        tasks[task_id]["status"] = "processing"
        await callback.update("Starting", 5, "Initializing YouTube to PDF conversion...")
        
        # Run in thread to avoid blocking
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: youtube_to_pdf_streaming(url, output_path, save_video=save_video,
                                            download_description=download_description,
                                            download_transcript=download_transcript)
        )
        
        pdf_path, description_path, transcript_path, video_path = result
        
        if pdf_path:
            # Convert all paths to absolute
            pdf_path_abs = str(Path(pdf_path).resolve()) if pdf_path else None
            description_path_abs = str(Path(description_path).resolve()) if description_path else None
            transcript_path_abs = str(Path(transcript_path).resolve()) if transcript_path else None
            video_path_abs = str(Path(video_path).resolve()) if video_path else None
            
            tasks[task_id]["status"] = "completed"
            tasks[task_id]["result"] = {
                "pdf": pdf_path_abs,
                "description": description_path_abs,
                "transcript": transcript_path_abs,
                "video": video_path_abs if save_video else None
            }
            await callback.update("Complete", 100, "Conversion completed successfully!")
        else:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["error"] = "Failed to create PDF"
            await callback.update("Failed", 0, "PDF creation failed")
            
    except Exception as e:
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["error"] = str(e)
        await callback.update("Failed", 0, f"Error: {str(e)}")

async def process_youtube_pdf_only_task(task_id: str, url: str, output_path: str):
    """Background task for YouTube PDF only (no video saved)"""
    callback = ProgressCallback(task_id)
    try:
        tasks[task_id]["status"] = "processing"
        await callback.update("Starting", 5, "Initializing PDF-only conversion...")
        
        # Run in thread to avoid blocking
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: youtube_to_pdf_streaming(url, output_path, save_video=False)
        )
        
        pdf_path, description_path, transcript_path, video_path = result
        
        if pdf_path:
            tasks[task_id]["status"] = "completed"
            tasks[task_id]["result"] = {
                "pdf": pdf_path,
                "description": description_path,
                "transcript": transcript_path
            }
            await callback.update("Complete", 100, "PDF created successfully!")
        else:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["error"] = "Failed to create PDF"
            await callback.update("Failed", 0, "PDF creation failed")
            
    except Exception as e:
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["error"] = str(e)
        await callback.update("Failed", 0, f"Error: {str(e)}")

async def process_video_to_pdf_task(task_id: str, video_path: str, output_path: str):
    """Background task for local video to PDF conversion (uses unique output folders)."""
    callback = ProgressCallback(task_id)
    try:
        tasks[task_id]["status"] = "processing"
        await callback.update("Validating video", 10, "Checking video file...")

        if not os.path.exists(video_path):
            raise FileNotFoundError(f"Video file not found: {video_path}")

        # Base output directory
        base_path = Path(output_path)
        base_path.mkdir(parents=True, exist_ok=True)

        # Derive a unique folder name from the video filename
        video_title = Path(video_path).stem
        sanitized_title = sanitize_filename(video_title)
        video_output_folder = get_unique_folder_path(base_path, sanitized_title)
        video_output_folder.mkdir(parents=True, exist_ok=True)

        # For local videos, write the PDF directly into the unique folder
        # (no extra pdf_output/ subfolder)
        output_folder = video_output_folder
        output_folder.mkdir(parents=True, exist_ok=True)

        await callback.update("Extracting frames", 30, "Processing video frames...")

        # Extract frames and create PDF (run in thread to avoid blocking)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: extract_unique_frames(
                video_path=video_path,
                output_folder=str(output_folder),
                threshold=0.98,
                min_frame_gap=150,
                hash_threshold=22,
                lookback_frames=3,
                static_content_duration=0.8,
                use_multithreading=True,
                max_segment_minutes=30,
                max_workers=4,
            ),
        )

        # Find PDF (directly under the unique video folder)
        pdf_files = list(video_output_folder.glob("*.pdf"))
        if pdf_files:
            pdf_path_abs = str(pdf_files[0].resolve())
            await callback.update("Complete", 100, "PDF created successfully!")

            tasks[task_id]["status"] = "completed"
            tasks[task_id]["result"] = {
                "pdf": pdf_path_abs,
                "output_folder": str(video_output_folder.resolve()),
                "video_path": str(Path(video_path).resolve()),
            }
        else:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["error"] = "PDF file not found"
            await callback.update("Failed", 0, "PDF file not found")

    except Exception as e:
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["error"] = str(e)
        await callback.update("Failed", 0, f"Error: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    # Enable auto-reload for development
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=True)

