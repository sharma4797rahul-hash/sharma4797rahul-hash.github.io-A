
const API_URL = ""; 
// Leave empty when the website and backend use the same domain.
// Otherwise, enter your backend URL, e.g. https://your-backend.example.com

const videoInput = document.getElementById("videoInput");
const dropArea = document.getElementById("dropArea");
const fileInfo = document.getElementById("fileInfo");
const fileName = document.getElementById("fileName");
const fileSize = document.getElementById("fileSize");
const startBtn = document.getElementById("startBtn");

const progressSection = document.getElementById("progressSection");
const resultSection = document.getElementById("resultSection");

let selectedFile = null;
let activeJob = null;
let pollTimer = null;

const MAX_DURATION = 7 * 60;
const MAX_SIZE = 500 * 1024 * 1024;

function formatSize(bytes) {
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

function showError(message) {
  alert(message);
}

async function validateVideo(file) {
  if (!file) return false;

  if (!file.type.startsWith("video/")) {
    showError("Please select a valid video file.");
    return false;
  }

  if (file.size > MAX_SIZE) {
    showError("Video is too large. Maximum upload size is 500 MB.");
    return false;
  }

  const video = document.createElement("video");
  video.preload = "metadata";

  const duration = await new Promise((resolve) => {
    video.onloadedmetadata = () => resolve(video.duration);
    video.onerror = () => resolve(null);
    video.src = URL.createObjectURL(file);
  });

  if (duration === null) {
    showError("Unable to read this video. Try another file.");
    return false;
  }

  if (duration > MAX_DURATION) {
    showError("Your video must be 7 minutes or shorter.");
    return false;
  }

  return true;
}

async function setVideo(file) {
  if (!(await validateVideo(file))) return;

  selectedFile = file;
  fileName.textContent = file.name;
  fileSize.textContent = formatSize(file.size);

  fileInfo.classList.remove("hidden");
  startBtn.disabled = false;

  resultSection.classList.add("hidden");
  progressSection.classList.add("hidden");
}

videoInput.addEventListener("change", (event) => {
  const file = event.target.files[0];
  if (file) setVideo(file);
});

document.getElementById("removeFile").addEventListener("click", () => {
  selectedFile = null;
  videoInput.value = "";
  fileInfo.classList.add("hidden");
  startBtn.disabled = true;
});

["dragenter", "dragover"].forEach((eventName) => {
  dropArea.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropArea.classList.add("dragging");
  });
});

["dragleave", "drop"].forEach((eventName) => {
  dropArea.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropArea.classList.remove("dragging");
  });
});

dropArea.addEventListener("drop", (event) => {
  const file = event.dataTransfer.files[0];
  if (file) setVideo(file);
});

function updateProgress(progress, status, message) {
  const safeProgress = Math.max(0, Math.min(100, Number(progress) || 0));

  document.getElementById("progressFill").style.width = safeProgress + "%";
  document.getElementById("progressPercent").textContent =
    Math.round(safeProgress) + "%";

  document.getElementById("jobStatus").textContent =
    status || "Processing...";

  document.getElementById("progressMessage").textContent =
    message || "Your video is being processed in the cloud.";
}

async function startDubbing() {
  if (!selectedFile) return;

  startBtn.disabled = true;
  resultSection.classList.add("hidden");
  progressSection.classList.remove("hidden");

  updateProgress(2, "Uploading video...", "Sending your video to the cloud.");

  try {
    const formData = new FormData();

    formData.append("video", selectedFile);
    formData.append(
      "source_language",
      document.getElementById("sourceLanguage").value
    );
    formData.append(
      "target_language",
      document.getElementById("targetLanguage").value
    );
    formData.append("translation_style", "natural");
    formData.append("voice_strategy", "distinct");

    const response = await fetch(`${API_URL}/api/jobs`, {
      method: "POST",
      body: formData
    });

    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.detail || "Unable to start the dubbing job.");
    }

    activeJob = data.job_id;
    updateProgress(5, "Video uploaded", "Cloud processing has started.");

    pollTimer = setInterval(checkJob, 3000);

  } catch (error) {
    updateProgress(0, "Something went wrong", error.message);
    startBtn.disabled = false;
  }
}

async function checkJob() {
  if (!activeJob) return;

  try {
    const response = await fetch(`${API_URL}/api/jobs/${activeJob}`);
    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.detail || "Unable to check job status.");
    }

    updateProgress(
      data.progress,
      data.status,
      data.message
    );

    if (data.state === "completed") {
      clearInterval(pollTimer);

      document.getElementById("downloadVideo").href =
        `${API_URL}${data.video_url}`;

      document.getElementById("downloadSubtitle").href =
        `${API_URL}${data.subtitle_url}`;

      resultSection.classList.remove("hidden");
      document.getElementById("resultMessage").textContent =
        "Your dubbed MP4 and subtitle file are ready.";

      updateProgress(100, "Dubbing complete", "Your files are ready to download.");
      startBtn.disabled = false;
    }

    if (data.state === "failed") {
      clearInterval(pollTimer);
      updateProgress(0, "Dubbing failed", data.message || "Please try again.");
      startBtn.disabled = false;
    }

  } catch (error) {
    clearInterval(pollTimer);
    updateProgress(0, "Connection error", error.message);
    startBtn.disabled = false;
  }
}

startBtn.addEventListener("click", startDubbing);
