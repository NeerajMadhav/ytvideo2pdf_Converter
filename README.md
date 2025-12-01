# YouTube Video Processor

Web-based tool for:

- Downloading YouTube videos (plus description + transcript)
- Converting YouTube videos to PDFs made from *unique* video frames
- Converting local video files to PDFs
- Tracking detailed real‑time progress in the browser

The goal: **paste a YouTube link or choose a local video → select options → wait → get a folder with exactly the files you wanted**.

---

## 1. Features Overview

- **YouTube Download**
  - Download **video** file
  - Download **description** as `description_<title>.txt`
  - Download **transcript/subtitles** as `transcription_<title>.txt` (when available)
  - All three can be toggled individually in the UI.

- **YouTube to PDF**
  - Downloads video (internally), extracts *unique* frames with `OpenCV` + `image hashing` + SSIM.
  - Creates a multi-page **PDF** from these frames.
  - Optionally also downloads **description** and **transcript**.
  - Optionally **keeps or deletes** the video after PDF creation.

- **YouTube PDF Only**
  - Like “YouTube to PDF” but **never keeps** the video file – only PDF is saved.

- **Local Video to PDF**
  - Convert any local video file (e.g. `C:\path\video.mp4`) into a PDF of unique frames.
  - Each run creates a **unique folder** per video name (`video`, `video (1)`, `video (2)`, …) to avoid overwriting.

- **Smart Output Folder Handling**
  - For YouTube URLs: creates a folder named after the video title inside the chosen output directory.
    - If a folder with that name already exists, it creates `Title (1)`, `Title (2)`, etc.
  - For local videos: same logic based on the **video file name**.

- **Real-Time Progress (WebSockets)**
  - Each long-running task runs in a FastAPI **background task**.
  - A WebSocket (`/ws/progress/{task_id}`) streams JSON progress updates:
    - Step name (e.g. “Downloading video…”, “Extracting frames…”)
    - Percent complete
    - ETA (approximate)
    - Timestamp & status messages

- **Path Utilities in UI**
  - Result panel shows **absolute Windows paths** (e.g. `C:\Users\...\downloads\...`).
  - Each path is:
    - **Clickable** → opens folder or file via `file:///` URL.
    - Has a **📋 Copy** button → copies the path, which you can paste directly into File Explorer.

---

## 2. Requirements

### OS and Tools

- Windows 10/11 (designed and tested on Windows)
- Python 3.10+ (3.12 recommended)
- Command line with `pip` available

### Python Dependencies

Install from `requirements.txt`:

```bash
pip install -r requirements.txt
```

Key libraries:

- `fastapi`, `uvicorn` – backend API and server
- `pydantic` – request/response models
- `websockets` / Starlette – WebSocket support
- `opencv-python` (`cv2`) – video frame extraction
- `Pillow` – image handling and PDF creation
- `scikit-image`, `imagehash`, `numpy` – image similarity + hashing

### External Tools (handled automatically when possible)

- **yt-dlp** – YouTube downloading & metadata
- **FFmpeg** – used by `yt-dlp` for merging streams
- **Deno** – used by `yt-dlp` for solving YouTube’s JS challenges

The script `yt2vid.py` uses `winget` to auto-install `yt-dlp` (and its FFmpeg/Deno dependencies) the first time you run a YouTube download if they are not already present.

> If `winget` is not available on your system, install `yt-dlp` + its FFmpeg build manually from their official GitHub releases.

---

## 3. How to Run the App (End‑to‑End)

1. **Clone / open the project directory** (`v2pdf/`).

2. **Install Python dependencies**:

   ```bash
   pip install -r requirements.txt
   ```

3. **(Optional) Install `yt-dlp` manually**  
   If you don’t want auto-install via `winget`, install `yt-dlp` and ensure it’s in your `PATH`. Otherwise, the app will attempt to install it for you on first use.

4. **Start the FastAPI server**:

   ```bash
   python main.py
   ```

   - The server runs with **auto‑reload** enabled:
     - Any code changes will restart the server automatically.
   - You’ll see something like:

   ```text
   Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
   ```

5. **Open the UI in your browser**:

   Go to:

   ```text
   http://localhost:8000
   ```

6. **Use the interface**:

   - **YouTube tab**
     - Paste a YouTube URL.
     - Select what you want:
       - **Download Video**
       - **Download Description**
       - **Download Transcript**
       - **Convert to PDF**
     - If **Convert to PDF** is selected:
       - Check/uncheck **“Keep video file after processing”**.
     - Optionally set an output folder (otherwise uses `downloads/` in the project).
     - Click **Start Processing**.

   - **Local Video to PDF tab**
     - Set the **Video File Path** (you can also select via the file picker).
     - Optionally set an output folder (otherwise uses `downloads/`).
     - Click **Convert to PDF**.

7. **Watch progress**

   - The **Processing Progress** section shows:
     - Current step
     - Percentage
     - ETA (approximate)
     - Elapsed time
     - Detailed status messages streamed via WebSocket.

8. **Review results**

   - The **Processing Complete** box will show:
     - **PDF** path
     - **Video** path (if saved)
     - **Description** path (if requested)
     - **Transcript** path (if requested)
     - **Output Folder**
   - Each has:
     - A clickable path (opens Explorer / file).
     - A 📋 **Copy** button to copy the full absolute path.

---

## 4. Folder & File Naming Rules

### YouTube Flows (`youtube-download`, `youtube-to-pdf`, `youtube-pdf-only`)

- The app fetches video metadata first:
  - Title, ID, duration, approximate file size, estimated frame count, etc.
- It sanitizes the title for Windows filenames and creates a folder under the chosen output directory:

  - `downloads/<Title>/`
  - If that folder already exists: `downloads/<Title> (1)/`, `downloads/<Title> (2)/`, …

- Inside that folder:
  - **Video file** (if saved): `<Title>.mp4` or `.webm` (depending on format).
  - **Description**: `description_<Title>.txt` (with metadata header + description).
  - **Transcript**: `transcription_<Title>.txt` (plain text transcript from subtitles).
  - **PDF** (for PDF flows): in a `pdf_output/` subfolder:
    - `pdf_output/<Title>.pdf`

### Local Video to PDF (`video-to-pdf`)

- Uses the video filename (without extension) as the base name:

  - `downloads/<VideoName>/`
  - If exists, then: `downloads/<VideoName> (1)/`, `downloads/<VideoName> (2)/`, …

- The **PDF is written directly into that folder**:

  - `downloads/<VideoName>/<VideoName>.pdf`

---

## 5. Backend Flow by File

### `main.py` – FastAPI Backend & WebSocket Server

- Creates the FastAPI app, mounts static UI (`/ui`), and configures CORS.
- Provides **REST endpoints**:
  - `GET /` – serve `ui/index.html`.
  - `GET /api/health` – health + `yt-dlp` availability + default download dir.
  - `GET /api/config` – configuration for the UI (e.g., default downloads path).
  - `GET /api/estimates/youtube?url=...` – calls `get_video_estimates` in `pdfconv.py` and formats results.
  - `POST /api/process/youtube-download` – starts a background YouTube download task, respecting which checkboxes are selected (video/description/transcript).
  - `POST /api/process/youtube-to-pdf` – starts a combined download + PDF task.
  - `POST /api/process/youtube-pdf-only` – starts a PDF‑only task (no video persisted).
  - `POST /api/process/video-to-pdf` – starts a local video → PDF task.
  - `GET /api/task/{task_id}` – fetch task status from in‑memory `tasks` dict.
  - `WS /ws/progress/{task_id}` – WebSocket that pushes progress/status JSON.

- Uses `BackgroundTasks` for long operations so HTTP requests return immediately with a `task_id`.
- `ProgressCallback` class sends structured progress updates over the WebSocket.
- Each `process_*_task` function:
  - Updates `tasks[task_id]` with `status`, `result`, `error`.
  - Calls into `pdfconv.py`, `yt2vid.py`, or `vid2img.py` as appropriate.

### `pdfconv.py` – YouTube to PDF Orchestrator

Core responsibilities:

- `get_video_estimates(youtube_url)`  
  Calls `yt-dlp` to get metadata and **estimates**:
  - Duration, approximate filesize, estimated unique frames, estimated download / extraction / PDF times.

- `download_with_progress(...)`  
  Robust YouTube downloader with:
  - Unique temporary filenames.
  - Removal of stale partial files.
  - `--no-cache-dir` to avoid cache issues.
  - Validation that the video is actually playable and has frames.

- `download_description_and_transcript(...)`  
  Downloads:
  - `description_<sanitized_title>.txt` and
  - `transcription_<sanitized_title>.txt` when subtitles exist.

- `stream_video_to_frames(...)`  
  Orchestrates:
  - Video download (temp or permanent based on `save_video`).
  - Verification of the video file.
  - Unique frame extraction via `extract_unique_frames(...)` from `vid2img.py`.
  - PDF creation.
  - Optional cleanup of images and/or temp video.

- `youtube_to_pdf_streaming(...)`  
  High-level “YouTube URL → PDF + optional text files” pipeline used by FastAPI:
  - Logs a detailed, step‑by‑step CLI output (helpful if run standalone).
  - Accepts flags for `save_video`, `download_description`, `download_transcript`.
  - Returns `(pdf_path, description_path, transcript_path, video_path)` to the backend.

### `yt2vid.py` – YouTube Downloader & Helpers

Key responsibilities:

- `check_and_install_ytdlp()` – checks for `yt-dlp` and, if missing, installs it via `winget` (along with FFmpeg & Deno).
- `download_youtube_video(url, base_download_dir)` – downloads the selected format(s), merges them (via FFmpeg), and returns the created folder path.
- `sanitize_filename`, `get_unique_folder_path` – clean filenames and implement the `Name`, `Name (1)`, `Name (2)`, … logic used across the app.
- `format_time`, `format_size` – helper formatting for human‑readable output.

### `vid2img.py` – Unique Frame Extraction & PDF Maker

Responsibilities:

- `extract_unique_frames(...)`  
  - Opens the video with OpenCV.
  - Uses a combination of:
    - Frame hashing (`imagehash`)
    - Structural similarity (SSIM) via `skimage`
    - Time/ frame-gap thresholds
  - To detect and keep only *unique* frames (slides / scene changes).
  - Supports:
    - Single‑segment or multi‑segment processing.
    - Parallel (process pool) execution for long videos.
  - Saves frames as images and then calls `convert_images_to_pdf`.

- `convert_images_to_pdf(output_folder, video_path, ...)`  
  - Loads the extracted images in order.
  - Converts them to a multi‑page PDF using Pillow.
  - Writes one PDF per video/segment, then cleans up the intermediate images if configured.

---

## 6. Frontend (`ui/` Folder)

### `ui/index.html`

- Main UI markup:
  - Header
  - Tabs:
    - **YouTube Video** (combined YouTube Download / To PDF / PDF Only)
    - **Local Video to PDF**
  - Forms for URLs, local paths, output paths, and checkboxes.
  - Progress, results, and error sections.

### `ui/styles.css`

- Styling for:
  - Gradient background container
  - Tab buttons
  - Forms, inputs, and buttons
  - Progress bar and status messages
  - Results panel (green “Processing Complete!” box)
  - Copy buttons and clickable path styling.

### `ui/script.js`

- Handles:
  - Tab switching.
  - Fetching `/api/config` and showing the default downloads folder.
  - Starting processes via the appropriate `/api/process/*` endpoints.
  - Opening a WebSocket to `/ws/progress/{task_id}` and updating:
    - Step, percentage, ETA, elapsed time.
    - Status message log.
  - Rendering results:
    - Creates “PDF”, “Video”, “Description”, “Transcript”, and “Output Folder” entries with:
      - Click‑to‑open behavior (`openPath`).
      - Copy‑to‑clipboard behavior (`copyToClipboard`).

---

## 7. Tips & Gotchas

- **Clipboard access**:  
  Modern browsers may prompt once for clipboard permission. If copy fails, allow clipboard for `http://localhost:8000` and try again.

- **File Explorer usage**:  
  After clicking **Copy**, you can:
  - Open File Explorer → click the address bar → paste → Enter.
  - Or press `Win + R` → paste → Enter.

- **Long videos**:  
  For very long videos, frame extraction can take time. The progress messages in the console (server) are more detailed than the percentage shown in the UI.

- **Disk space**:  
  PDFs are small, but videos and temp files can be large. Use the **“Keep video file after processing”** checkbox wisely, especially for very large tutorials/lectures.

---

With this README, someone new to the project should be able to:

- Understand what the app does.
- Install all prerequisites.
- Run the server.
- Use every UI option correctly.
- Know where files are saved and how folders are named.
- Understand which Python file controls which part of the flow. 🎯