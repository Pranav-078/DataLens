import axios from "axios";

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || "/api",
  timeout: 120000,
  withCredentials: true
});

export const getApiError = error =>
  error?.response?.data?.error?.message ||
  error?.response?.data?.message ||
  error?.message ||
  "Something went wrong. Please try again.";

export const checkApiReadiness = () => api.get("/health/ready");
export const getProjectSummary = projectId => api.get("/projects/" + projectId);
export const getProjectVersions = projectId => api.get("/projects/" + projectId + "/versions");

export const uploadFiles = (files, projectId, profileMode = "full") => {
  const body = new FormData();
  files.forEach(file => body.append("files", file));
  if (projectId) body.append("projectId", projectId);
  body.append("profileMode", profileMode);
  // Profiling can take several minutes for large related CSV datasets.
  // Keep the longer timeout scoped to ingestion, not ordinary API requests.
  // Let the browser set the multipart boundary automatically.
  return api.post("/uploads/validate", body, { timeout: 300000 });
};

export const getVersionTables = (p, v) => api.get("/projects/" + p + "/versions/" + v + "/tables");
export const getVersionIssues = (p, v, page = 1, pageSize = 100, severity, search) =>
  api.get("/projects/" + p + "/versions/" + v + "/issues", {
    params: { page, pageSize, ...(severity && severity !== "all" ? { severity } : {}), ...(search ? { search } : {}) }
  });
export const getVersionRelationships = (p, v) => api.get("/projects/" + p + "/versions/" + v + "/relationships");
export const updateVersionRelationshipStatus = (p, v, relationshipId, status) =>
  api.patch(
    "/projects/" + p + "/versions/" + v + "/relationships/" + relationshipId + "/status",
    { status }
  );
export const rebuildVersionRelationships = (p, v) =>
  api.post("/projects/" + p + "/versions/" + v + "/relationships/recompute", {}, { timeout: 300000 });
export const getQualityScore = (p, v) => api.get("/projects/" + p + "/versions/" + v + "/quality-score");

export const uploadKnowledgeDocument = (projectId, file) => {
  const body = new FormData();
  body.append("file", file);
  return api.post("/projects/" + projectId + "/knowledge", body, { timeout: 180000 });
};
export const sendAiMessage = (projectId, payload) =>
  api.post("/projects/" + projectId + "/ai/chat", payload, { timeout: 180000 });

export const listAiSessions = projectId =>
  api.get("/projects/" + projectId + "/ai/sessions");
export const getAiSession = (projectId, sessionId) =>
  api.get("/projects/" + projectId + "/ai/sessions/" + sessionId);


/**
 * Read a server-sent event stream from the authenticated DataLens API.
 * The browser only receives transcript text; the Gemini key stays server-side.
 */
export const streamAiMessage = async (projectId, payload, onEvent) => {
  const baseURL = (api.defaults.baseURL || "/api").replace(/\/$/, "");
  const response = await fetch(
    baseURL + "/projects/" + encodeURIComponent(projectId) + "/ai/chat/stream",
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(payload),
    }
  );

  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body?.error?.message || "The AI request could not be completed.");
  }
  if (!response.body) throw new Error("Streaming is not supported by this browser.");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const dispatch = block => {
    const data = block.split(/\r?\n/)
      .filter(line => line.startsWith("data:"))
      .map(line => line.slice(5).trim())
      .join("\n");
    if (!data) return;
    let event;
    try { event = JSON.parse(data); }
    catch { return; }
    onEvent?.(event);
    if (event.type === "error") throw new Error(event.message || "The AI response could not be completed.");
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (value) buffer += decoder.decode(value, { stream: !done });
      let boundary;
      while ((boundary = buffer.search(/\r?\n\r?\n/)) !== -1) {
        const block = buffer.slice(0, boundary);
        const delimiterMatch = buffer.slice(boundary).match(/^\r?\n\r?\n/);
        if (!delimiterMatch) break;
        const delimiter = delimiterMatch[0];
        buffer = buffer.slice(boundary + delimiter.length);
        dispatch(block);
      }
      if (done) break;
    }
    if (buffer.trim()) dispatch(buffer);
  } finally {
    reader.releaseLock();
  }
};

export const getAuthSession = () => api.get("/auth/session");
export const registerUser = credentials => api.post("/auth/register", credentials);
export const loginUser = credentials => api.post("/auth/login", credentials);
export const logoutUser = () => api.post("/auth/logout");

/** Analyze a ZIP archive of images without persisting the upload. */
export const analyzeImageArchive = file => {
  const body = new FormData();
  body.append("archive", file);
  return api.post("/images/analyze", body, { timeout: 300000 });
};

/** Request a new ZIP with only user-selected exact duplicate copies removed. */
export const downloadCleanedImageArchive = (file, removePaths) => {
  const body = new FormData();
  body.append("archive", file);
  body.append("removePaths", JSON.stringify(removePaths));
  return api.post("/images/clean", body, {
    timeout: 300000,
    responseType: "blob",
  });
};
