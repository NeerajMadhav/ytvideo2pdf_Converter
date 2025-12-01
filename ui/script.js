// API Base URL
const API_BASE = window.location.origin;
let currentWebSocket = null;
let currentTaskId = null;
let taskStartTime = null;
let defaultDownloadDir = null;

// Helper function to open file/folder path
function openPath(path) {
    // For Windows, use explorer
    if (navigator.platform.indexOf('Win') > -1) {
        // Try to open folder or file
        const isFolder = !path.match(/\.(pdf|mp4|webm|mkv|txt)$/i);
        if (isFolder) {
            // Open folder in explorer
            window.open(`file:///${path.replace(/\\/g, '/')}`);
        } else {
            // Open file - try to open parent folder and select file
            const pathParts = path.replace(/\\/g, '/').split('/');
            const fileName = pathParts.pop();
            const folderPath = pathParts.join('/');
            // Use explorer to open folder with file selected
            window.open(`file:///${folderPath}`);
        }
    } else {
        // For other OS, just open the path
        window.open(`file:///${path.replace(/\\/g, '/')}`);
    }
}

// Helper function to copy path to clipboard
function copyToClipboard(event, elementId, text) {
    const btn = event.target;
    const doSuccessFlash = () => {
        const originalText = btn.textContent;
        btn.textContent = '✓';
        btn.style.color = '#4caf50';
        setTimeout(() => {
            btn.textContent = originalText;
            btn.style.color = '';
        }, 2000);
    };

    // Prefer modern clipboard API when available
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(() => {
            doSuccessFlash();
        }).catch(() => {
            // Fallback to legacy method below
            fallbackCopyText(text, doSuccessFlash);
        });
    } else {
        // Fallback for older browsers
        fallbackCopyText(text, doSuccessFlash);
    }
}

// Legacy clipboard fallback
function fallbackCopyText(text, onSuccess) {
    try {
        // Fallback for older browsers
        const textArea = document.createElement('textarea');
        textArea.value = text;
        textArea.style.position = 'fixed';
        textArea.style.opacity = '0';
        document.body.appendChild(textArea);
        textArea.select();
        const successful = document.execCommand('copy');
        if (successful && typeof onSuccess === 'function') {
            onSuccess();
        } else {
            alert('Failed to copy path');
        }
        document.body.removeChild(textArea);
    } catch (err) {
        alert('Failed to copy path');
    }
}

// Tab switching
document.querySelectorAll('.tab-button').forEach(button => {
    button.addEventListener('click', () => {
        const tabId = button.dataset.tab;
        
        // Update buttons
        document.querySelectorAll('.tab-button').forEach(btn => btn.classList.remove('active'));
        button.classList.add('active');
        
        // Update content
        document.querySelectorAll('.tab-content').forEach(content => content.classList.remove('active'));
        document.getElementById(tabId).classList.add('active');
        
        // Hide progress/results
        hideAllSections();
    });
});

// Fetch config (default paths) on load
async function initConfig() {
    try {
        const res = await fetch(`${API_BASE}/api/config`);
        if (!res.ok) return;
        const data = await res.json();
        defaultDownloadDir = data.default_download_dir || null;

        const display = document.getElementById('default-path-display');
        const displayVideo = document.getElementById('default-path-video-display');
        if (defaultDownloadDir) {
            if (display) display.textContent = defaultDownloadDir;
            if (displayVideo) displayVideo.textContent = defaultDownloadDir;
        } else {
            if (display) display.textContent = 'downloads';
            if (displayVideo) displayVideo.textContent = 'downloads';
        }
    } catch (err) {
        console.error('Failed to load config', err);
        const display = document.getElementById('default-path-display');
        const displayVideo = document.getElementById('default-path-video-display');
        if (display) display.textContent = 'downloads';
        if (displayVideo) displayVideo.textContent = 'downloads';
    }
}

// Update info box based on selected options
function updateInfoBox() {
    const downloadVideo = document.getElementById('opt-download-video').checked;
    const downloadDesc = document.getElementById('opt-download-description').checked;
    const downloadTrans = document.getElementById('opt-download-transcript').checked;
    const convertPDF = document.getElementById('opt-convert-pdf').checked;
    
    const infoBox = document.getElementById('info-box');
    const infoList = document.getElementById('info-list');
    const saveVideoGroup = document.getElementById('save-video-group');
    const btnText = document.getElementById('btn-text');
    
    // Show/hide save video option
    if (convertPDF && downloadVideo) {
        saveVideoGroup.style.display = 'block';
    } else {
        saveVideoGroup.style.display = 'none';
    }
    
    // Build info list
    infoList.innerHTML = '';
    let hasOptions = false;
    
    if (downloadVideo) {
        const li = document.createElement('li');
        li.textContent = '📥 Download video file';
        infoList.appendChild(li);
        hasOptions = true;
    }
    
    if (downloadDesc) {
        const li = document.createElement('li');
        li.textContent = '📝 Download video description';
        infoList.appendChild(li);
        hasOptions = true;
    }
    
    if (downloadTrans) {
        const li = document.createElement('li');
        li.textContent = '📄 Download video transcript/subtitles';
        infoList.appendChild(li);
        hasOptions = true;
    }
    
    if (convertPDF) {
        const li = document.createElement('li');
        li.textContent = '📑 Convert video frames to PDF';
        infoList.appendChild(li);
        hasOptions = true;
    }
    
    if (!hasOptions) {
        infoBox.style.display = 'none';
        btnText.textContent = 'Start Processing';
    } else {
        infoBox.style.display = 'block';
        if (convertPDF) {
            btnText.textContent = 'Download & Convert to PDF';
        } else {
            btnText.textContent = 'Download Selected Items';
        }
    }
}

// Add event listeners to checkboxes (if present on this page)
const optVideo = document.getElementById('opt-download-video');
const optDesc = document.getElementById('opt-download-description');
const optTrans = document.getElementById('opt-download-transcript');
const optPdf = document.getElementById('opt-convert-pdf');

if (optVideo && optDesc && optTrans && optPdf) {
    optVideo.addEventListener('change', updateInfoBox);
    optDesc.addEventListener('change', updateInfoBox);
    optTrans.addEventListener('change', updateInfoBox);
    optPdf.addEventListener('change', updateInfoBox);
    // Initialize info box once DOM is ready
    updateInfoBox();
}

// Initialize configuration
initConfig();

// File picker for video to PDF
document.getElementById('video-pdf-file').addEventListener('change', (e) => {
    const file = e.target.files[0];
    if (file) {
        // Note: In a real implementation, you'd need to upload the file first
        // For now, we'll just show the file name
        document.getElementById('video-pdf-path').value = file.name;
    }
});

// Hide all result sections
function hideAllSections() {
    document.getElementById('progress-section').style.display = 'none';
    document.getElementById('results-section').style.display = 'none';
    document.getElementById('error-section').style.display = 'none';
}

// Show progress section
function showProgress() {
    hideAllSections();
    document.getElementById('progress-section').style.display = 'block';
    document.getElementById('progress-bar').style.width = '0%';
    document.getElementById('progress-text').textContent = '0%';
    document.getElementById('current-step').textContent = 'Initializing...';
    document.getElementById('eta').textContent = 'Calculating...';
    document.getElementById('elapsed').textContent = '0s';
    document.getElementById('status-messages').innerHTML = '';
    taskStartTime = Date.now();
}

// Update progress
function updateProgress(step, progress, message, eta) {
    document.getElementById('progress-bar').style.width = progress + '%';
    document.getElementById('progress-text').textContent = progress.toFixed(1) + '%';
    document.getElementById('current-step').textContent = step;
    
    // Elapsed time
    if (taskStartTime) {
        const elapsedMs = Date.now() - taskStartTime;
        const elapsedSec = Math.floor(elapsedMs / 1000);
        const minutes = Math.floor(elapsedSec / 60);
        const seconds = elapsedSec % 60;
        document.getElementById('elapsed').textContent = `${minutes}m ${seconds}s`;
    }

    if (eta > 0) {
        const minutes = Math.floor(eta / 60);
        const seconds = Math.floor(eta % 60);
        document.getElementById('eta').textContent = `${minutes}m ${seconds}s`;
    } else {
        document.getElementById('eta').textContent = 'Calculating...';
    }
    
    if (message) {
        const messagesDiv = document.getElementById('status-messages');
        const messageDiv = document.createElement('div');
        messageDiv.className = 'status-message';
        messageDiv.textContent = `[${new Date().toLocaleTimeString()}] ${message}`;
        messagesDiv.appendChild(messageDiv);
        messagesDiv.scrollTop = messagesDiv.scrollHeight;
    }
}

// Show results
function showResults(result) {
    hideAllSections();
    const resultsDiv = document.getElementById('results-content');
    resultsDiv.innerHTML = '';
    
    // Helper function to create clickable file/folder links with copy button
    function createFileLink(label, path) {
        if (!path) return null;
        const div = document.createElement('div');
        div.className = 'result-item';
        // Escape path for HTML
        const escapedPath = path.replace(/\\/g, '\\\\').replace(/'/g, "\\'").replace(/"/g, '&quot;');
        const pathId = 'path-' + Math.random().toString(36).substr(2, 9);
        div.innerHTML = `
            <div class="result-header">
                <strong>${label}:</strong>
                <button class="copy-btn" onclick="copyToClipboard(event, '${pathId}', '${escapedPath}')" title="Copy path to clipboard">📋 Copy</button>
            </div>
            <div class="result-path" onclick="openPath('${escapedPath}')" title="Click to open in file explorer">
                ${path}
            </div>
            <span id="${pathId}" style="display: none;">${path}</span>
        `;
        return div;
    }
    
    if (result.pdf) {
        const pdfDiv = createFileLink('PDF', result.pdf);
        if (pdfDiv) resultsDiv.appendChild(pdfDiv);
    }
    
    if (result.video) {
        const videoDiv = createFileLink('Video', result.video);
        if (videoDiv) resultsDiv.appendChild(videoDiv);
    }
    
    if (result.description) {
        const descDiv = createFileLink('Description', result.description);
        if (descDiv) resultsDiv.appendChild(descDiv);
    }
    
    if (result.transcript) {
        const transDiv = createFileLink('Transcript', result.transcript);
        if (transDiv) resultsDiv.appendChild(transDiv);
    }
    
    if (result.folder) {
        const folderDiv = createFileLink('Output Folder', result.folder);
        if (folderDiv) resultsDiv.appendChild(folderDiv);
    }
    
    document.getElementById('results-section').style.display = 'block';
}

// Show error
function showError(message) {
    hideAllSections();
    document.getElementById('error-message').textContent = message;
    document.getElementById('error-section').style.display = 'block';
}

// Connect WebSocket for progress updates
function connectWebSocket(taskId) {
    if (currentWebSocket) {
        currentWebSocket.close();
    }
    
    // Use wss:// for HTTPS, ws:// for HTTP
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${protocol}//${window.location.host}/ws/progress/${taskId}`);
    currentWebSocket = ws;
    currentTaskId = taskId;
    
    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        
        if (data.step) {
            updateProgress(
                data.step,
                data.progress || 0,
                data.message || '',
                data.eta || 0
            );
        }
        
        if (data.type === 'status' && data.data) {
            const taskData = data.data;
            if (taskData.status === 'completed') {
                ws.close();
                showResults(taskData.result || {});
            } else if (taskData.status === 'failed') {
                ws.close();
                showError(taskData.error || 'Processing failed');
            }
        }
    };
    
    ws.onerror = (error) => {
        console.error('WebSocket error:', error);
    };
    
    ws.onclose = () => {
        currentWebSocket = null;
    };
}

// Process YouTube Video (Combined function)
async function processYouTube() {
    const url = document.getElementById('yt-url').value.trim();
    const outputPath = document.getElementById('yt-output').value.trim() || null;
    
    const downloadVideo = document.getElementById('opt-download-video').checked;
    const downloadDesc = document.getElementById('opt-download-description').checked;
    const downloadTrans = document.getElementById('opt-download-transcript').checked;
    const convertPDF = document.getElementById('opt-convert-pdf').checked;
    const saveVideo = document.getElementById('save-video').checked;
    
    if (!url) {
        alert('Please enter a YouTube URL');
        return;
    }
    
    if (!downloadVideo && !downloadDesc && !downloadTrans && !convertPDF) {
        alert('Please select at least one option');
        return;
    }
    
    showProgress();
    updateProgress('Starting', 0, 'Initializing...', 0);
    
    try {
        let endpoint;
        let requestBody;
        
        // Determine which endpoint to use based on selections
        if (convertPDF) {
            // Convert to PDF (with optional downloads) - respect selections
            endpoint = '/api/process/youtube-to-pdf';
            requestBody = {
                url: url,
                output_path: outputPath,
                save_video: saveVideo && downloadVideo,
                download_video: downloadVideo,
                download_description: downloadDesc,
                download_transcript: downloadTrans,
                convert_pdf: true
            };
        } else if (downloadVideo || downloadDesc || downloadTrans) {
            // Just download (video + description + transcript) - respect selections
            endpoint = '/api/process/youtube-download';
            requestBody = {
                url: url,
                output_path: outputPath,
                save_video: downloadVideo,
                download_video: downloadVideo,
                download_description: downloadDesc,
                download_transcript: downloadTrans,
                convert_pdf: false
            };
        } else {
            showError('Please select at least one option');
            return;
        }
        
        const response = await fetch(`${API_BASE}${endpoint}`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify(requestBody)
        });
        
        const data = await response.json();
        
        if (data.task_id) {
            connectWebSocket(data.task_id);
        } else {
            showError('Failed to start processing');
        }
    } catch (error) {
        showError('Error: ' + error.message);
    }
}

// Process Video to PDF
async function processVideoToPDF() {
    const videoPath = document.getElementById('video-pdf-path').value.trim();
    const outputPath = document.getElementById('video-pdf-output').value.trim() || null;
    
    if (!videoPath) {
        alert('Please enter a video file path');
        return;
    }
    
    showProgress();
    updateProgress('Starting', 0, 'Initializing video conversion...', 0);
    
    try {
        const response = await fetch(`${API_BASE}/api/process/video-to-pdf`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                video_path: videoPath,
                output_path: outputPath
            })
        });
        
        const data = await response.json();
        
        if (data.task_id) {
            connectWebSocket(data.task_id);
        } else {
            showError('Failed to start processing');
        }
    } catch (error) {
        showError('Error: ' + error.message);
    }
}

// Get estimates for YouTube URL (optional feature)
async function getEstimates(url) {
    try {
        const response = await fetch(`${API_BASE}/api/estimates/youtube?url=${encodeURIComponent(url)}`);
        const data = await response.json();
        return data;
    } catch (error) {
        console.error('Error getting estimates:', error);
        return null;
    }
}
