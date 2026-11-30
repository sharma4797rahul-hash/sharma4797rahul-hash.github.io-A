
const API_URL = "";

const videoInput = document.getElementById("videoInput");
const dropArea = document.getElementById("dropArea");
const fileInfo = document.getElementById("fileInfo");
const fileName = document.getElementById("fileName");
const fileSize = document.getElementById("fileSize");
const startBtn = document.getElementById("startBtn");
const progressSection = document.getElementById("progressSection");
const resultSection = document.getElementById("resultSection");

const MAX_SIZE = 500 * 1024 * 1024;
const MAX_DURATION = 7 * 60;

let selectedFile = null;
let polling = false;

function formatSize(bytes) {
  return (bytes / (1024 * 1024)).toFixed(2) + " MB";
}

function setMessage(message) {
  document.getElementById("progressMessage").textContent = message;
}

function setProgress(value) {
  const percent = Math.max(0, Math.min(100, Number(value) || 0));
  document.getElementById("progressPercent").textContent =
    Math.round(percent) + "%";
  document.getElementById("progressFill").style.width = percent + "%";
}

function setStatus(status) {
  document.getElementById("jobStatus").textContent = status;
}

function showError(message) {
  alert(message);
}

function updateFileDisplay(file) {
  selectedFile = file;

  fileName.textContent = file.name;
  fileSize.textContent = formatSize(file.size);

  fileInfo.classList.remove("hidden");
  startBtn.disabled = false;

  progressSection.classList.add("hidden");
  resultSection.classList.add("hidden");
}

async function validateVideo(file) {
  if (!file) return false;

  if (!file.type.startsWith("video/")) {
    showError("Please select a valid video file.");
    return false;
  }

  if (file.size > MAX_SIZE) {
    showError("The maximum video file size is 500 MB.");
    return false;
  }

  const temporaryUrl = URL.createObjectURL(file);

  try {
    const duration = await new Promise((resolve, reject) => {
      const video = document.createElement("video");
      video.preload = "metadata";

      video.onloadedmetadata = () => {
        resolve(video.duration);
        URL.revokeObjectURL(temporaryUrl);
      };

      video.onerror = () => {
        URL.revokeObjectURL(temporaryUrl);
        reject(new Error("Unable to read this video."));
      };

      video.src = temporaryUrl;
    });

    if (!Number.isFinite(duration) || duration <= 0) {
      showError("This video has an invalid duration.");
      return false;
    }

    if (duration > MAX_DURATION) {
      showError("Your video must be 7 minutes or shorter.");
      return false;
    }

    return true;
  } catch (error) {
    showError(error.message || "Unable to read this video.");
    return false;
  }
}

videoInput.addEventListener("change", async () => {
  const file = videoInput.files[0];

  if (!file) return;

  startBtn.disabled = true;

  if (await validateVideo(file)) {
    updateFileDisplay(file);
  } else {
    videoInput.value = "";
    selectedFile = null;
    fileInfo.classList.add("hidden");
  }
});

document.getElementById("removeFile").addEventListener("click", () => {
  selectedFile = null;
  videoInput.value = "";
  fileInfo.classList.add("hidden");
  startBtn.disabled = true;
  progressSection.classList.add("hidden");
  resultSection.classList.add("hidden");
});

["dragenter", "dragover"].forEach(eventName => {
  dropArea.addEventListener(eventName, event => {
    event.preventDefault();
    dropArea.classList.add("dragging");
  });
});

["dragleave", "drop"].forEach(eventName => {
  dropArea.addEventListener(eventName, event => {
    event.preventDefault();
    dropArea.classList.remove("dragging");
  });
});

dropArea.addEventListener("drop", async event => {
  const file = event.dataTransfer.files[0];

  if (!file) return;

  startBtn.disabled = true;

  if (await validateVideo(file)) {
    updateFileDisplay(file);

    try {
      const transfer = new DataTransfer();
      transfer.items.add(file);
      videoInput.files = transfer.files;
    } catch (_) {
      // The selected file is still available through selectedFile.
    }
  }
});

async function checkJob(jobId) {
  if (polling) return;
  polling = true;

  try {
    const response = await fetch(
      `${API_URL}/api/jobs/${encodeURIComponent(jobId)}`
    );

    if (!response.ok) {
      throw new Error("Unable to check the processing status.");
    }

    const job = await response.json();

    setProgress(job.progress);
    setStatus(job.status === "completed"
      ? "Dubbing completed!"
      : job.status === "failed"
        ? "Processing failed"
        : "Processing your video...");

    setMessage(job.message || "Your video is being processed.");

    if (job.status === "completed") {
      polling = false;
      progressSection.classList.add("hidden");
      resultSection.classList.remove("hidden");

      document.getElementById("downloadVideo").href =
        API_URL + job.video_url;

      document.getElementById("downloadSubtitle").href =
        API_URL + job.subtitle_url;

      return;
    }

    if (job.status === "failed") {
      polling = false;
      showError(job.message || "Dubbing failed. Please try again.");
      return;
    }

  } catch (error) {
    setMessage(error.message || "Connection problem. Retrying...");
  }

  polling = false;
  setTimeout(() => checkJob(jobId), 2500);
}

startBtn.addEventListener("click", async () => {
  if (!selectedFile) {
    showError("Please select a video first.");
    return;
  }

  const apiKey = typeof window.getGeminiApiKey === "function"
    ? window.getGeminiApiKey()
    : "";

  if (!apiKey) {
    showError("Please add your Gemini API key in Settings first.");
    document.getElementById("settingsButton").click();
    return;
  }

  startBtn.disabled = true;
  resultSection.classList.add("hidden");
  progressSection.classList.remove("hidden");

  setProgress(0);
  setStatus("Uploading your video...");
  setMessage("Sending your video to the cloud.");

  const formData = new FormData();

  formData.append("file", selectedFile);
  formData.append("source_language",
    document.getElementById("sourceLanguage").value);
  formData.append("target_language",
    document.getElementById("targetLanguage").value);
  formData.append("translation_style", "natural");
  formData.append("voice_strategy", "distinct");
  formData.append("gemini_api_key", apiKey);

  try {
    const response = await fetch(`${API_URL}/api/jobs`, {
      method: "POST",
      body: formData
    });

    const result = await response.json();

    if (!response.ok) {
      throw new Error(result.detail || "Unable to start dubbing.");
    }

    setStatus("Video received!");
    setMessage("Your video is now being processed.");

    await checkJob(result.job_id);

  } catch (error) {
    showError(error.message || "Something went wrong.");
    progressSection.classList.add("hidden");
  } finally {
    startBtn.disabled = false;
  }
});
