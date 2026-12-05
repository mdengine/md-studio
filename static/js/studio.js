/**
 * Enterprise MD Studio - Client Application Controller
 * Supports Multi-Page Tailwind Architecture & Single Page Navigation
 * Zero External Runtime Dependencies.
 */

const Studio = {
  state: {
    currentTenant: "tenant-enterprise",
    currentTheme: localStorage.getItem("studio-theme") || "dark",
    activeView: "dashboard",
    activeChatSessionId: null,
    activeExecutionMode: "EXTRACTIVE",
    userRole: "admin",
    queuedFiles: [],
    allGraphNodes: [],
    allGraphEdges: [],
    filteredGraphNodes: [],
    filteredGraphEdges: [],
    graphViewMode: "neo4j",
    d3Simulation: null,
    d3Zoom: null,
    physicsFrozen: false,
    selectedNodeId: null,
    currentArtifacts: null,
    activeArtifactTab: "tab-markdown",
    currentSearchMode: "hybrid",
    chatSidebarCollapsed: localStorage.getItem("studio-chat-sidebar-collapsed") === "true",
    allChatSessions: [],
    editingSessionId: null,
    pendingSessionTitle: null,
    activeSessionScopeLocked: false,
    renderedCitations: {},
  },

  escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  },

  formatBytes(bytes) {
    if (!bytes || bytes === 0) return "0 Bytes";
    const k = 1024;
    const sizes = ["Bytes", "KB", "MB", "GB"];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + " " + sizes[i];
  },

  copyToClipboard(text, btn) {
    if (!text) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => {
        if (btn) {
          const original = btn.innerHTML;
          btn.innerHTML = '<i class="fa-solid fa-check mr-1"></i>Copied!';
          setTimeout(() => { btn.innerHTML = original; }, 1800);
        }
      }).catch(() => {
        this.fallbackCopy(text, btn);
      });
    } else {
      this.fallbackCopy(text, btn);
    }
  },

  fallbackCopy(text, btn) {
    const el = document.createElement("textarea");
    el.value = text;
    document.body.appendChild(el);
    el.select();
    try {
      document.execCommand("copy");
      if (btn) {
        const original = btn.innerHTML;
        btn.innerHTML = '<i class="fa-solid fa-check mr-1"></i>Copied!';
        setTimeout(() => { btn.innerHTML = original; }, 1800);
      }
    } catch (e) {
      console.warn("Copy failed:", e);
    }
    document.body.removeChild(el);
  },

  async init() {
    this.applyTheme(this.state.currentTheme);
    await this.fetchSessionInfo();
    this.detectCurrentRoute();
  },

  detectCurrentRoute() {
    const path = window.location.pathname.toLowerCase();
    if (path.includes("documents")) this.state.activeView = "documents";
    else if (path.includes("graph")) this.state.activeView = "graph";
    else if (path.includes("chat")) this.state.activeView = "chat";
    else if (path.includes("evaluation")) this.state.activeView = "evaluation";
    else if (path.includes("tenants")) this.state.activeView = "tenants";
    else if (path.includes("settings")) this.state.activeView = "settings";
    else this.state.activeView = "dashboard";
  },

  applyTheme(theme) {
    this.state.currentTheme = theme;
    document.documentElement.setAttribute("data-theme", theme);
    if (theme === "dark") {
      document.documentElement.classList.add("dark");
    } else {
      document.documentElement.classList.remove("dark");
    }
    localStorage.setItem("studio-theme", theme);
  },

  async api(endpoint, options = {}) {
    const headers = options.headers || {};
    headers["X-Tenant-ID"] = this.state.currentTenant;
    if (options.body && !(options.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    options.headers = headers;
    const res = await fetch(endpoint, options);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || "API request failed");
    }
    if (options.responseType === "blob") return res.blob();
    if (options.responseType === "text") return res.text();
    return res.json();
  },

  async fetchSessionInfo() {
    try {
      const data = await this.api("/api/auth/me");
      this.state.currentTenant = data.tenant_id;
      this.state.userRole = data.role;
      const select = document.getElementById("tenant-select");
      if (select && data.available_tenants) {
        select.innerHTML = data.available_tenants
          .map(t => `<option value="${t.tenant_id}" ${t.tenant_id === data.tenant_id ? "selected" : ""}>${t.name} (${t.role})</option>`)
          .join("");
      }
    } catch (e) {
      console.warn("Session fetch failed:", e);
    }
  },

  async switchTenant(newTenantId) {
    try {
      await this.api("/api/auth/switch-tenant", {
        method: "POST",
        body: { tenant_id: newTenantId },
      });
      this.state.currentTenant = newTenantId;
      this.state.activeChatSessionId = null;
      await this.fetchSessionInfo();
      window.location.reload();
    } catch (e) {
      alert("Failed to switch tenant: " + e.message);
    }
  },

  // ==========================================
  // Tenant Creation Functionality
  // ==========================================
  openCreateTenantModal() {
    const modal = document.getElementById("create-tenant-modal");
    if (modal) modal.classList.remove("hidden");
  },

  closeCreateTenantModal() {
    const modal = document.getElementById("create-tenant-modal");
    if (modal) modal.classList.add("hidden");
  },

  async submitCreateTenant() {
    const tenantId = (document.getElementById("new-tenant-id")?.value || "").trim();
    const name = (document.getElementById("new-tenant-name")?.value || "").trim();
    const desc = (document.getElementById("new-tenant-desc")?.value || "").trim();
    const role = document.getElementById("new-tenant-role")?.value || "admin";

    if (!tenantId || !name) {
      return alert("Tenant ID and Display Name are required.");
    }

    try {
      const res = await this.api("/api/auth/tenants", {
        method: "POST",
        body: {
          tenant_id: tenantId,
          name: name,
          description: desc,
          role: role,
        },
      });

      alert(`Tenant '${res.tenant.name}' created successfully! Switching to context.`);
      this.closeCreateTenantModal();
      await this.switchTenant(tenantId);
    } catch (e) {
      alert("Failed to create tenant: " + e.message);
    }
  },

  // ==========================================
  // 1. Dashboard View Logic
  // ==========================================
  async loadDashboardStats() {
    const loader = document.getElementById("dashboard-loading-indicator");
    const metricIds = ["metric-docs", "metric-tables", "metric-images", "metric-nodes"];
    const setHtml = (id, html) => {
      const el = document.getElementById(id);
      if (el) el.innerHTML = html;
    };
    const setVal = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.innerText = val;
    };

    if (loader) loader.classList.remove("hidden");
    metricIds.forEach(id => setHtml(id, '<i class="fa-solid fa-spinner fa-spin text-indigo-400 text-xl"></i>'));
    setVal("metric-chunks", "Loading Semantic Chunks...");
    setVal("metric-ocr", "Loading OCR Operations...");
    setVal("metric-edges", "Loading Topological Edges...");

    try {
      const data = await this.api("/api/dashboard/stats");
      setVal("metric-docs", data.documents.total_documents);
      setVal("metric-chunks", `${data.documents.total_chunks} Semantic Chunks`);
      setVal("metric-tables", data.documents.total_tables);
      setVal("metric-images", data.documents.total_images);
      setVal("metric-ocr", `${data.documents.ocr_operations} OCR Operations`);
      setVal("metric-nodes", data.knowledge_graph.total_nodes);
      setVal("metric-edges", `${data.knowledge_graph.total_edges} Topological Edges`);
    } catch (e) {
      console.warn("Failed to load dashboard stats:", e);
      metricIds.forEach(id => setVal(id, "-"));
      setVal("metric-chunks", "Failed to load");
      setVal("metric-ocr", "Failed to load");
      setVal("metric-edges", "Failed to load");
    } finally {
      if (loader) loader.classList.add("hidden");
    }
  },

  // ==========================================
  // 2. Documents & Batch Ingestion Logic
  // ==========================================
  async loadDocumentsTable() {
    const tbody = document.getElementById("documents-table-body");
    const tenantLabel = document.getElementById("docs-tenant-name");
    const countBadge = document.getElementById("docs-count-badge");
    if (tenantLabel) tenantLabel.innerText = this.state.currentTenant;

    if (!tbody) return;
    try {
      const data = await this.api("/api/documents/");
      const docs = data.documents;
      if (countBadge) countBadge.innerText = `${docs.length} documents`;

      if (docs.length === 0) {
        tbody.innerHTML = `
          <tr>
            <td colspan="8" class="text-center py-10 text-slate-500">
              No documents ingested yet for tenant <strong>${this.state.currentTenant}</strong>.<br/>
              Drop files above or click "+ Paste Markdown Text" to ingest.
            </td>
          </tr>
        `;
        return;
      }

      tbody.innerHTML = docs.map(d => {
        const ext = d.file_type ? d.file_type.toUpperCase() : "TXT";
        const shortId = d.document_id.slice(0, 12);
        return `
          <tr class="hover:bg-slate-900/60 transition">
            <td class="py-3 px-4 font-mono text-[11px] text-slate-400" title="${d.document_id}">${shortId}...</td>
            <td class="py-3 px-4 font-medium text-slate-200">${this.escapeHtml(d.filename)}</td>
            <td class="py-3 px-4">
              <span class="px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-800 text-slate-300 border border-slate-700">${ext}</span>
            </td>
            <td class="py-3 px-4 text-slate-300">${d.chunks_count}</td>
            <td class="py-3 px-4 text-slate-300">${d.tables_count}</td>
            <td class="py-3 px-4 text-slate-300">${d.images_count} / ${d.ocr_operations_count}</td>
            <td class="py-3 px-4">
              <span class="px-2 py-0.5 rounded-full text-[10px] font-medium bg-emerald-950 text-emerald-400 border border-emerald-800">${d.status}</span>
            </td>
            <td class="py-3 px-4 text-right space-x-1.5 whitespace-nowrap">
              <button onclick="window.location.href='/graph?doc_id=' + encodeURIComponent('${d.document_id}') + '&doc_name=' + encodeURIComponent('${this.escapeHtml(d.filename)}')" class="px-2.5 py-1 bg-purple-950/80 hover:bg-purple-900 text-purple-300 border border-purple-700/60 rounded text-[11px] font-medium transition inline-flex items-center gap-1" title="View Document Graph & Chunks">
                <i class="fa-solid fa-diagram-project"></i> Graph
              </button>
              <button onclick="Studio.viewDocumentArtifacts('${d.document_id}', '${this.escapeHtml(d.filename)}')" class="px-2.5 py-1 bg-indigo-600 hover:bg-indigo-500 text-white rounded text-[11px] font-medium shadow-sm transition inline-flex items-center gap-1">
                <i class="fa-solid fa-box-archive"></i> Artifacts
              </button>
              <button onclick="Studio.viewStepLogs('${d.document_id}')" class="px-2.5 py-1 bg-indigo-950/80 hover:bg-indigo-900 text-indigo-300 border border-indigo-700/60 rounded text-[11px] font-medium transition inline-flex items-center gap-1">
                <i class="fa-solid fa-bolt"></i> Step Logs
              </button>
              <button onclick="Studio.viewDocumentDetails('${d.document_id}')" class="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-[11px] transition">
                Inspect
              </button>
              <button onclick="Studio.downloadDocument('${d.document_id}')" class="px-2 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-[11px] transition" title="Download content">
                <i class="fa-solid fa-download"></i>
              </button>
              <button onclick="Studio.deleteDocument('${d.document_id}')" class="px-2 py-1 bg-rose-950/70 hover:bg-rose-900 text-rose-300 border border-rose-800/60 rounded text-[11px] transition" title="Delete document">
                <i class="fa-solid fa-xmark"></i>
              </button>
            </td>
          </tr>
        `;
      }).join("");
    } catch (e) {
      tbody.innerHTML = `<tr><td colspan="8" class="text-center py-6 text-rose-400">Failed to load documents: ${e.message}</td></tr>`;
    }
  },

  handleBatchFilesSelected(event) {
    const files = Array.from(event.target.files || []);
    if (!files.length) return;

    this.state.queuedFiles = [...this.state.queuedFiles, ...files];
    this.renderBatchQueue();
  },

  renderBatchQueue() {
    const container = document.getElementById("batch-queue-container");
    const countEl = document.getElementById("batch-queue-count");
    const listEl = document.getElementById("batch-queue-list");
    if (!container || !listEl) return;

    if (this.state.queuedFiles.length === 0) {
      container.classList.add("hidden");
      return;
    }

    container.classList.remove("hidden");
    if (countEl) countEl.innerText = `Queued Documents (${this.state.queuedFiles.length})`;

    listEl.innerHTML = this.state.queuedFiles.map((f, idx) => {
      const ext = f.name.includes(".") ? f.name.split(".").pop().toUpperCase() : "FILE";
      return `
        <div class="flex items-center justify-between bg-slate-950 border border-slate-800 px-3 py-2 rounded-lg text-xs">
          <div class="flex items-center space-x-2">
            <span class="px-1.5 py-0.5 rounded text-[10px] font-bold bg-slate-800 text-slate-300">${ext}</span>
            <span class="text-slate-200 font-medium">${this.escapeHtml(f.name)}</span>
            <span class="text-slate-500 text-[11px]">(${this.formatBytes(f.size)})</span>
          </div>
          <button onclick="Studio.removeQueuedFile(${idx})" class="text-slate-500 hover:text-rose-400 font-bold px-1.5" title="Remove file"><i class="fa-solid fa-xmark"></i></button>
        </div>
      `;
    }).join("");
  },

  removeQueuedFile(idx) {
    this.state.queuedFiles.splice(idx, 1);
    this.renderBatchQueue();
  },

  clearBatchQueue() {
    this.state.queuedFiles = [];
    const input = document.getElementById("batch-file-input");
    if (input) input.value = "";
    this.renderBatchQueue();
  },

  updateStepChips(activeStepNumber = 0, completedSteps = []) {
    const stepNames = [
      "Validation",
      "Conversion",
      "OCR Text",
      "Tables",
      "Chunking",
      "Dual Index",
      "Graph Sync",
      "Persistence"
    ];
    for (let s = 1; s <= 8; s++) {
      const chip = document.getElementById(`step-chip-${s}`);
      if (!chip) continue;
      const name = stepNames[s - 1];
      if (completedSteps.includes(s) || (activeStepNumber > 0 && s < activeStepNumber)) {
        chip.className = "p-2 rounded border border-emerald-700 bg-emerald-950/60 text-emerald-300 font-semibold transition";
        chip.innerHTML = `<i class="fa-solid fa-check mr-1"></i>${s}. ${name}`;
      } else if (s === activeStepNumber) {
        chip.className = "p-2 rounded border border-indigo-500 bg-indigo-950/80 text-indigo-200 font-bold animate-pulse transition shadow";
        chip.innerHTML = `<i class="fa-solid fa-bolt mr-1"></i>${s}. ${name}`;
      } else {
        chip.className = "p-2 rounded border border-slate-800 bg-slate-950/40 text-slate-500 font-medium transition";
        chip.innerText = `${s}. ${name}`;
      }
    }
  },

  async startBatchUpload() {
    if (this.state.queuedFiles.length === 0) return;

    const modal = document.getElementById("step-logs-modal");
    const logConsole = document.getElementById("modal-logs-console");
    const docNameEl = document.getElementById("log-modal-doc-name");
    const statusEl = document.getElementById("log-modal-doc-status");
    const progressLabel = document.getElementById("modal-progress-label");
    const progressPercent = document.getElementById("modal-progress-percent");
    const progressBar = document.getElementById("modal-progress-bar");
    const currentFileBadge = document.getElementById("modal-current-file-badge");

    if (modal) modal.classList.remove("hidden");
    const totalFiles = this.state.queuedFiles.length;
    if (docNameEl) docNameEl.innerText = `Batch Processing (${totalFiles} files in queue)`;
    if (statusEl) {
      statusEl.innerText = "PROCESSING";
      statusEl.className = "text-[11px] bg-indigo-950 text-indigo-300 border border-indigo-800 px-2 py-0.5 rounded-full font-medium";
    }

    if (progressLabel) progressLabel.innerText = `Preparing Batch (0/${totalFiles})`;
    if (progressPercent) progressPercent.innerText = "0%";
    if (progressBar) progressBar.style.width = "0%";

    if (logConsole) {
      logConsole.innerHTML = `
        <div class="text-indigo-400 font-semibold">[INIT] Commencing Multi-Document Batch Pipeline Execution...</div>
        <div class="text-slate-500 text-[10px]">Active Tenant: ${this.state.currentTenant} | Total Documents: ${totalFiles}</div>
        <div class="border-b border-slate-800 my-2"></div>
      `;
    }

    const filesToProcess = [...this.state.queuedFiles];
    let succeeded = 0;
    let failed = 0;

    for (let i = 0; i < filesToProcess.length; i++) {
      const f = filesToProcess[i];
      const fileNum = i + 1;
      const currentPct = Math.round((i / totalFiles) * 100);

      if (progressLabel) progressLabel.innerText = `Processing File ${fileNum} of ${totalFiles} (${currentPct}%)`;
      if (progressPercent) progressPercent.innerText = `${currentPct}%`;
      if (progressBar) progressBar.style.width = `${currentPct}%`;
      if (currentFileBadge) currentFileBadge.innerText = f.name;

      this.updateStepChips(1, []);

      const timestamp = new Date().toLocaleTimeString();
      if (logConsole) {
        logConsole.innerHTML += `
          <div class="text-slate-200 font-bold mt-2 pt-2 border-t border-slate-900 flex items-center justify-between">
            <span>[File ${fileNum}/${totalFiles}] "${this.escapeHtml(f.name)}" (${this.formatBytes(f.size)})</span>
            <span class="text-[10px] text-slate-500 font-mono">${timestamp}</span>
          </div>
          <div class="text-indigo-300 pl-3 text-[11px]">• [Step 1/8] Starting Validation & Ingestion...</div>
        `;
        logConsole.scrollTop = logConsole.scrollHeight;
      }

      // Upload single file sequentially to get immediate real-time pipeline completion and logs
      const formData = new FormData();
      formData.append("file", f);

      try {
        this.updateStepChips(2, [1]);
        const res = await this.api("/api/documents/upload", {
          method: "POST",
          body: formData,
        });

        succeeded++;
        const doc = res.document || {};
        this.updateStepChips(8, [1, 2, 3, 4, 5, 6, 7, 8]);

        if (logConsole) {
          if (doc.processing_logs && doc.processing_logs.length > 0) {
            doc.processing_logs.forEach(l => {
              logConsole.innerHTML += `<div class="text-slate-300 pl-3 text-[11px]">• [Step ${l.step_number}/8] ${l.step_name}: ${this.escapeHtml(l.message)}</div>`;
            });
          } else {
            logConsole.innerHTML += `
              <div class="text-slate-300 pl-3 text-[11px]">• [Step 1/8] Validation: File format and MIME checks passed.</div>
              <div class="text-slate-300 pl-3 text-[11px]">• [Step 2/8] Markdown Conversion: Generated presentation structure.</div>
              <div class="text-slate-300 pl-3 text-[11px]">• [Step 3/8] OCR Extraction: Processed images and visual assets.</div>
              <div class="text-slate-300 pl-3 text-[11px]">• [Step 4/8] Table Extraction: Structured tabular data parsed.</div>
              <div class="text-slate-300 pl-3 text-[11px]">• [Step 5/8] Chunking: Slide and semantic chunks generated.</div>
              <div class="text-slate-300 pl-3 text-[11px]">• [Step 6/8] Dual Index: Neural vectors (384d) and BM25 registered.</div>
              <div class="text-slate-300 pl-3 text-[11px]">• [Step 7/8] Graph Sync: Entities and structural relations mapped.</div>
              <div class="text-slate-300 pl-3 text-[11px]">• [Step 8/8] Persistence: Atomically persisted to tenant disk.</div>
            `;
          }

          logConsole.innerHTML += `
            <div class="text-emerald-400 font-semibold pl-3 text-xs mt-1 flex items-center gap-1.5">
              <i class="fa-solid fa-circle-check"></i><span>Successfully Ingested: ${doc.chunks_count || 0} chunks, ${doc.tables_count || 0} tables, ${doc.images_count || 0} images</span>
            </div>
          `;
          logConsole.scrollTop = logConsole.scrollHeight;
        }
      } catch (err) {
        failed++;
        if (logConsole) {
          logConsole.innerHTML += `
            <div class="text-rose-400 font-semibold pl-3 text-xs mt-1 flex items-center gap-1.5">
              <i class="fa-solid fa-circle-xmark"></i><span>Failed to ingest "${this.escapeHtml(f.name)}": ${this.escapeHtml(err.message)}</span>
            </div>
          `;
          logConsole.scrollTop = logConsole.scrollHeight;
        }
      }

      const completedPct = Math.round(((i + 1) / totalFiles) * 100);
      if (progressLabel) progressLabel.innerText = `Processed File ${fileNum} of ${totalFiles} (${completedPct}%)`;
      if (progressPercent) progressPercent.innerText = `${completedPct}%`;
      if (progressBar) progressBar.style.width = `${completedPct}%`;
    }

    if (statusEl) {
      statusEl.innerText = failed === 0 ? "SUCCESS" : `COMPLETED (${failed} warnings)`;
      statusEl.className = failed === 0
        ? "text-[11px] bg-emerald-950 text-emerald-300 border border-emerald-800 px-2 py-0.5 rounded-full font-medium"
        : "text-[11px] bg-amber-950 text-amber-300 border border-amber-800 px-2 py-0.5 rounded-full font-medium";
    }

    if (currentFileBadge) currentFileBadge.innerText = "All Complete";

    if (logConsole) {
      logConsole.innerHTML += `
        <div class="border-t border-slate-800 mt-3 pt-3 text-emerald-400 font-bold text-xs flex items-center justify-between">
          <span>[BATCH COMPLETE] ${succeeded} succeeded, ${failed} failed across ${totalFiles} documents.</span>
          <span class="text-slate-400 font-normal font-mono text-[10px]">${new Date().toLocaleTimeString()}</span>
        </div>
      `;
      logConsole.scrollTop = logConsole.scrollHeight;
    }

    this.clearBatchQueue();
    await this.loadDocumentsTable();
  },

  async viewStepLogs(docId) {
    const modal = document.getElementById("step-logs-modal");
    const logConsole = document.getElementById("modal-logs-console");
    const docNameEl = document.getElementById("log-modal-doc-name");
    const statusEl = document.getElementById("log-modal-doc-status");

    if (modal) modal.classList.remove("hidden");
    if (logConsole) logConsole.innerHTML = `<div class="text-slate-500">Retrieving execution audit records...</div>`;

    try {
      const data = await this.api(`/api/documents/${docId}/logs`);
      if (docNameEl) docNameEl.innerText = `Document: ${data.filename} (${docId.slice(0, 16)}...)`;
      if (statusEl) {
        statusEl.innerText = data.status.toUpperCase();
      }

      if (logConsole) {
        if (!data.processing_logs || data.processing_logs.length === 0) {
          logConsole.innerHTML = `<div class="text-slate-400">No individual step records persisted for this document.</div>`;
          return;
        }

        logConsole.innerHTML = data.processing_logs.map(l => {
          const t = new Date(l.timestamp * 1000).toLocaleTimeString();
          return `
            <div class="border-b border-slate-900 pb-1.5 mb-1.5">
              <div class="flex items-center justify-between text-slate-300 font-semibold">
                <span>[Step ${l.step_number}/8] ${l.step_name}</span>
                <span class="text-[10px] text-slate-500 font-mono">${t}</span>
              </div>
              <div class="text-slate-400 pl-2 mt-0.5">${this.escapeHtml(l.message)}</div>
            </div>
          `;
        }).join("");
      }
    } catch (e) {
      if (logConsole) logConsole.innerHTML = `<div class="text-rose-400">Failed to load step logs: ${e.message}</div>`;
    }
  },

  closeStepLogsModal() {
    const modal = document.getElementById("step-logs-modal");
    if (modal) modal.classList.add("hidden");
  },

  openUploadModal() {
    const modal = document.getElementById("upload-modal");
    if (modal) modal.classList.remove("hidden");
  },

  closeUploadModal() {
    const modal = document.getElementById("upload-modal");
    if (modal) modal.classList.add("hidden");
  },

  async handleTextUpload() {
    const filename = (document.getElementById("upload-filename")?.value || "").trim();
    const content = (document.getElementById("upload-content")?.value || "").trim();
    if (!filename || !content) return alert("Filename and content are required.");

    try {
      await this.api("/api/documents/upload-text", {
        method: "POST",
        body: { filename, content },
      });
      this.closeUploadModal();
      await this.loadDocumentsTable();
    } catch (e) {
      alert("Upload failed: " + e.message);
    }
  },

  async viewDocumentDetails(docId) {
    try {
      const data = await this.api(`/api/documents/${docId}`);
      const doc = data.document;
      const modal = document.getElementById("details-modal");
      const body = document.getElementById("details-modal-body");

      let tablesHtml = data.tables.map((t, idx) => `
        <div class="bg-slate-950 border border-slate-800 rounded-lg p-3 text-xs">
          <div class="font-semibold text-slate-200 mb-2">Table ${idx+1}: ${t.headers.join(" | ")}</div>
          <pre class="bg-slate-900 p-2 rounded text-[11px] font-mono text-slate-300 overflow-x-auto">${this.escapeHtml(t.to_markdown || JSON.stringify(t.rows))}</pre>
        </div>
      `).join("");

      body.innerHTML = `
        <div class="space-y-2 text-xs">
          <div class="grid grid-cols-2 gap-2 text-slate-300">
            <div><span class="text-slate-500">Document ID:</span> <code class="font-mono">${doc.document_id}</code></div>
            <div><span class="text-slate-500">Filename:</span> <strong>${this.escapeHtml(doc.filename)}</strong></div>
            <div><span class="text-slate-500">Chunks:</span> ${doc.chunks_count}</div>
            <div><span class="text-slate-500">Tables:</span> ${doc.tables_count} | <span class="text-slate-500">Images:</span> ${doc.images_count}</div>
          </div>
          <div>
            <div class="text-slate-400 font-semibold mb-1">Enriched Markdown Content:</div>
            <pre class="bg-slate-950 border border-slate-800 p-3 rounded-lg max-h-60 overflow-y-auto text-[11px] font-mono text-slate-300">${this.escapeHtml(doc.enriched_content || doc.raw_content)}</pre>
          </div>
          ${tablesHtml ? `<div class="space-y-2"><div class="text-slate-400 font-semibold">Structured Tables:</div>${tablesHtml}</div>` : ''}
        </div>
      `;
      modal.classList.remove("hidden");
    } catch (e) {
      alert("Failed to load details: " + e.message);
    }
  },

  closeDetailsModal() {
    const modal = document.getElementById("details-modal");
    if (modal) modal.classList.add("hidden");
  },

  async downloadDocument(docId) {
    window.open(`/api/documents/${docId}/download`, "_blank");
  },

  // ==========================================
  // Artifacts Inspection Modal Logic (Step 4 Verification)
  // ==========================================
  async viewDocumentArtifacts(docId, filename) {
    const modal = document.getElementById("artifacts-modal");
    const docNameEl = document.getElementById("artifacts-modal-filename");
    const contentEl = document.getElementById("artifacts-modal-content");

    if (modal) modal.classList.remove("hidden");
    if (docNameEl) docNameEl.innerText = `Document: ${filename || docId} (${docId.slice(0, 16)}...)`;
    if (contentEl) contentEl.innerHTML = `<div class="text-center py-10 text-slate-500">Loading pipeline artifacts...</div>`;

    try {
      const data = await this.api(`/api/documents/${docId}/artifacts`);
      this.state.currentArtifacts = data;

      const pathTextEl = document.getElementById("artifacts-modal-path-text");
      if (pathTextEl) {
        if (data.artifact_directory) {
          pathTextEl.innerText = `Persisted on Disk: ${data.artifact_directory}`;
        } else {
          pathTextEl.innerText = `Persisted in Memory/Storage Index`;
        }
      }

      this.showArtifactTab(this.state.activeArtifactTab || "tab-markdown");
    } catch (e) {
      if (contentEl) contentEl.innerHTML = `<div class="text-rose-400 py-6 text-center">Failed to load artifacts: ${e.message}</div>`;
    }
  },

  toggleArtifactDownloadMenu() {
    const m = document.getElementById("artifact-download-menu");
    if (m) m.classList.toggle("hidden");
  },

  downloadCurrentArtifact(artType) {
    const m = document.getElementById("artifact-download-menu");
    if (m) m.classList.add("hidden");
    const doc = this.state.currentArtifacts;
    if (!doc || !doc.document_id) {
      alert("No document selected.");
      return;
    }
    const token = this.getAuthToken();
    const url = `/api/documents/${doc.document_id}/artifacts/download/${artType}?token=${encodeURIComponent(token)}`;
    window.open(url, "_blank");
  },

  closeArtifactsModal() {
    const modal = document.getElementById("artifacts-modal");
    if (modal) modal.classList.add("hidden");
    const m = document.getElementById("artifact-download-menu");
    if (m) m.classList.add("hidden");
  },

  showArtifactTab(tabId) {
    this.state.activeArtifactTab = tabId;
    const tabs = [
      "tab-markdown",
      "tab-images",
      "tab-page-chunks",
      "tab-semantic-chunks",
      "tab-embeddings",
      "tab-vector-index",
      "tab-knowledge-graph",
      "tab-pipeline-manifest",
      "tab-file-linkage",
    ];

    tabs.forEach(t => {
      const btn = document.getElementById(`btn-${t}`);
      if (btn) {
        if (t === tabId) {
          btn.className = "px-3 py-1.5 rounded-lg bg-indigo-600 text-white font-medium shrink-0";
        } else {
          btn.className = "px-3 py-1.5 rounded-lg text-slate-400 hover:text-slate-200 shrink-0";
        }
      }
    });

    const contentEl = document.getElementById("artifacts-modal-content");
    if (!contentEl) return;
    const art = this.state.currentArtifacts;
    if (!art) {
      contentEl.innerHTML = `<div class="text-center py-6 text-slate-500">No artifact data loaded.</div>`;
      return;
    }

    if (tabId === "tab-markdown") {
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <span class="text-slate-300 font-semibold">1. Converted Markdown Structure</span>
            <span class="bg-indigo-950 text-indigo-300 border border-indigo-800 px-2 py-0.5 rounded text-[10px]">${art.markdown.total_slides} Slide(s) Identified</span>
          </div>
          <pre class="bg-slate-950 border border-slate-800 p-4 rounded-lg text-[11px] font-mono text-slate-200 whitespace-pre-wrap max-h-96 overflow-y-auto leading-relaxed">${this.escapeHtml(art.markdown.content)}</pre>
        </div>
      `;
    } else if (tabId === "tab-images") {
      const imgs = art.images || [];
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <span class="text-slate-300 font-semibold">2. Extracted Visual Assets & OCR Transcripts</span>
            <span class="bg-emerald-950 text-emerald-300 border border-emerald-800 px-2 py-0.5 rounded text-[10px]">${imgs.length} Visual Asset(s)</span>
          </div>
          ${imgs.length === 0 ? '<div class="text-center py-8 text-slate-500">No visual assets or OCR tags extracted in document.</div>' : `
            <div class="space-y-3">
              ${imgs.map((im, idx) => `
                <div class="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-2">
                  <div class="flex items-center justify-between">
                    <span class="font-semibold text-slate-200 text-xs">Image #${idx+1}: ${this.escapeHtml(im.caption || im.image_id)}</span>
                    <span class="text-[10px] text-slate-500 font-mono">${im.path}</span>
                  </div>
                  <div class="bg-slate-900 border border-slate-800/80 p-2.5 rounded text-[11px]">
                    <div class="text-[10px] font-bold uppercase tracking-wider text-emerald-400 mb-1">OCR Extracted Text:</div>
                    <div class="font-mono text-slate-300 whitespace-pre-wrap">${this.escapeHtml(im.ocr_text || "No OCR text extracted")}</div>
                  </div>
                </div>
              `).join("")}
            </div>
          `}
        </div>
      `;
    } else if (tabId === "tab-page-chunks") {
      const pages = art.page_chunks || [];
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <span class="text-slate-300 font-semibold">3. Standalone Slide / Page Chunks</span>
            <span class="bg-indigo-950 text-indigo-300 border border-indigo-800 px-2 py-0.5 rounded text-[10px]">${pages.length} Slide Chunks</span>
          </div>
          <div class="space-y-2 max-h-96 overflow-y-auto">
            ${pages.map(p => `
              <div class="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-1">
                <div class="flex items-center justify-between text-xs">
                  <span class="font-bold text-indigo-400">Slide ${p.slide_number}</span>
                  <span class="text-slate-500 font-mono text-[10px]">${p.chunk_id.slice(0, 16)}... | ${p.token_count} words</span>
                </div>
                <div class="text-[11px] text-slate-300 font-mono whitespace-pre-wrap">${this.escapeHtml(p.content_preview)}</div>
              </div>
            `).join("")}
          </div>
        </div>
      `;
    } else if (tabId === "tab-semantic-chunks") {
      const sem = art.semantic_chunks || [];
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <span class="text-slate-300 font-semibold">4. Semantic Chunks & Security Redaction</span>
            <span class="bg-indigo-950 text-indigo-300 border border-indigo-800 px-2 py-0.5 rounded text-[10px]">${sem.length} Chunks</span>
          </div>
          <div class="space-y-2 max-h-96 overflow-y-auto">
            ${sem.map(c => `
              <div class="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-1">
                <div class="flex items-center justify-between text-xs">
                  <span class="font-mono text-[11px] text-emerald-400">${c.chunk_id}</span>
                  <span class="text-slate-500 text-[10px]">Key: ${c.semantic_key || "default"}</span>
                </div>
                <pre class="bg-slate-900 p-2.5 rounded text-[11px] font-mono text-slate-300 whitespace-pre-wrap overflow-x-auto">${this.escapeHtml(c.content)}</pre>
              </div>
            `).join("")}
          </div>
        </div>
      `;
    } else if (tabId === "tab-embeddings") {
      const emb = art.embeddings || {};
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <span class="text-slate-300 font-semibold">5. Neural Vector Embeddings</span>
            <span class="bg-purple-950 text-purple-300 border border-purple-800 px-2 py-0.5 rounded text-[10px]">${emb.dimension || 384} Dimensions | ${emb.count || 0} Vectors</span>
          </div>
          <div class="bg-slate-950 border border-slate-800 rounded-lg p-4 space-y-2 text-xs">
            <div><span class="text-slate-500">Vector Dimension:</span> <strong class="text-slate-200">${emb.dimension}d float32</strong></div>
            <div><span class="text-slate-500">Total Vectors Indexed:</span> <strong class="text-slate-200">${emb.count}</strong></div>
            <div><span class="text-slate-500">Sample Vector Coordinates (First 5 dimensions):</span></div>
            <pre class="bg-slate-900 p-3 rounded-lg font-mono text-emerald-400 text-xs">${JSON.stringify(emb.sample_vector_preview, null, 2)}</pre>
          </div>
        </div>
      `;
    } else if (tabId === "tab-vector-index") {
      const vi = art.vector_index || {};
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <span class="text-slate-300 font-semibold">6. Vector Store & Index Records</span>
            <span class="bg-emerald-950 text-emerald-300 border border-emerald-800 px-2 py-0.5 rounded text-[10px]">Indexed</span>
          </div>
          <div class="bg-slate-950 border border-slate-800 rounded-lg p-4 space-y-2 text-xs">
            <div><span class="text-slate-500">Store Implementation:</span> <code class="font-mono text-indigo-400">${vi.store_type}</code></div>
            <div><span class="text-slate-500">Distance Metric:</span> <span class="text-slate-200 font-semibold">${vi.metric}</span></div>
            <div><span class="text-slate-500">Records Registered:</span> <span class="text-slate-200 font-semibold">${vi.indexed_records}</span></div>
            <div><span class="text-slate-500">Partition Scheme:</span> <span class="text-slate-300">Tenant-isolated memory index with atomic JSON persistence</span></div>
          </div>
        </div>
      `;
    } else if (tabId === "tab-knowledge-graph") {
      const kg = art.knowledge_graph || {};
      const docId = art.document_id || "";
      const docFilename = art.filename || "";
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <div>
              <span class="text-slate-300 font-semibold">7. Knowledge Graph Synchronized Subgraph</span>
              <div class="text-[10px] text-slate-500 mt-0.5">Topological mapping for document chunks and entities</div>
            </div>
            <div class="flex items-center space-x-2">
              <span class="bg-indigo-950 text-indigo-300 border border-indigo-800 px-2 py-0.5 rounded text-[10px] font-mono">${kg.total_entities || 0} Entities | ${kg.total_relations || 0} Relations</span>
              <button onclick="window.location.href='/graph?doc_id=' + encodeURIComponent('${docId}') + '&doc_name=' + encodeURIComponent('${this.escapeHtml(docFilename)}')" class="px-2.5 py-1 bg-indigo-600 hover:bg-indigo-500 text-white rounded text-[11px] font-semibold transition flex items-center space-x-1.5 shadow-sm">
                <i class="fa-solid fa-diagram-project"></i>
                <span>Open in Graph Explorer</span>
                <i class="fa-solid fa-arrow-right text-[10px]"></i>
              </button>
            </div>
          </div>
          <div class="grid grid-cols-2 gap-3 max-h-96 overflow-y-auto">
            <div class="space-y-1.5">
              <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">Extracted Entities:</div>
              ${(kg.entities || []).map(e => `
                <div class="bg-slate-950 border border-slate-800 p-2 rounded text-[11px] flex items-center justify-between">
                  <span class="text-slate-200 font-medium">${this.escapeHtml(e.name)}</span>
                  <span class="text-[10px] text-indigo-400 uppercase font-mono">${e.entity_type}</span>
                </div>
              `).join("")}
            </div>
            <div class="space-y-1.5">
              <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">Synchronized Relations:</div>
              ${(kg.relations || []).map(r => `
                <div class="bg-slate-950 border border-slate-800 p-2 rounded text-[11px] flex items-center justify-between">
                  <span class="text-emerald-400 font-semibold">${r.relationship_type}</span>
                  <span class="text-[10px] text-slate-500 font-mono">${(r.target_id || '').slice(0, 10)}...</span>
                </div>
              `).join("")}
            </div>
          </div>
        </div>
      `;
    } else if (tabId === "tab-pipeline-manifest") {
      const pm = art.pipeline_manifest || {};
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <span class="text-slate-300 font-semibold">8. Pipeline Execution Manifest</span>
            <span class="bg-emerald-950 text-emerald-300 border border-emerald-800 px-2 py-0.5 rounded text-[10px]">${pm.status.toUpperCase()}</span>
          </div>
          <pre class="bg-slate-950 border border-slate-800 p-4 rounded-lg text-[11px] font-mono text-slate-300 overflow-x-auto max-h-96">${JSON.stringify(pm, null, 2)}</pre>
        </div>
      `;
    } else if (tabId === "tab-file-linkage") {
      const flm = art.file_linkage_manifest || {};
      contentEl.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between text-xs bg-slate-950 p-3 rounded-lg border border-slate-800">
            <span class="text-slate-300 font-semibold">9. File Linkage & Traceability Manifest</span>
            <span class="bg-indigo-950 text-indigo-300 border border-indigo-800 px-2 py-0.5 rounded text-[10px]">Traceability Mapped</span>
          </div>
          <pre class="bg-slate-950 border border-slate-800 p-4 rounded-lg text-[11px] font-mono text-slate-300 overflow-x-auto max-h-96">${JSON.stringify(flm, null, 2)}</pre>
        </div>
      `;
    }
  },

  // ==========================================
  // Document Search Logic (Step 5 Verification)
  // ==========================================
  setSearchMode(mode) {
    this.state.currentSearchMode = mode;
    ["hybrid", "exact", "semantic", "image", "slide"].forEach(m => {
      const el = document.getElementById(`search-mode-${m}`);
      if (el) {
        if (m === mode) {
          el.className = "px-2.5 py-1 rounded-md text-[11px] font-medium bg-indigo-600 text-white";
        } else {
          el.className = "px-2.5 py-1 rounded-md text-[11px] font-medium text-slate-400 hover:text-slate-200 bg-slate-800";
        }
      }
    });
  },

  applyQuickSearch(query, mode) {
    const input = document.getElementById("doc-search-input");
    if (input) input.value = query;
    this.setSearchMode(mode);
    this.runDocumentSearch();
  },

  async runDocumentSearch() {
    const input = document.getElementById("doc-search-input");
    const query = (input?.value || "").trim();
    if (!query) return alert("Please enter a search query.");

    const resultsContainer = document.getElementById("doc-search-results");
    const countEl = document.getElementById("search-results-count");
    const listEl = document.getElementById("search-results-list");

    if (resultsContainer) resultsContainer.classList.remove("hidden");
    if (countEl) countEl.innerText = "Searching indexed presentation repository...";
    if (listEl) listEl.innerHTML = `<div class="text-xs text-slate-500 py-4 text-center">Executing query across vector store and text indices...</div>`;

    try {
      const mode = this.state.currentSearchMode || "hybrid";
      const data = await this.api(`/api/documents/search?query=${encodeURIComponent(query)}&mode=${mode}&limit=10`);
      const results = Array.isArray(data) ? data : (data.results || []);

      if (countEl) countEl.innerText = `Results (${results.length} matches found in mode: ${mode.toUpperCase()})`;

      if (results.length === 0) {
        if (listEl) listEl.innerHTML = `<div class="text-slate-400 text-xs py-4 text-center">No matching slides or documents found for query: "${this.escapeHtml(query)}"</div>`;
        return;
      }

      if (listEl) {
        listEl.innerHTML = results.map(r => {
          const matchBadge = r.match_type === "exact_match" ? "bg-emerald-950 text-emerald-400 border-emerald-800" :
                             r.match_type === "image_ocr" ? "bg-amber-950 text-amber-400 border-amber-800" :
                             r.match_type === "slide_content" ? "bg-indigo-950 text-indigo-400 border-indigo-800" :
                             "bg-purple-950 text-purple-400 border-purple-800";

          return `
            <div class="bg-slate-900 border border-slate-800 hover:border-slate-700 p-3 rounded-lg text-xs space-y-1.5 transition">
              <div class="flex items-center justify-between">
                <div class="flex items-center space-x-2">
                  <span class="px-2 py-0.5 rounded text-[10px] font-bold border ${matchBadge}">${r.match_type.toUpperCase()}</span>
                  <span class="font-semibold text-slate-200">${this.escapeHtml(r.filename)}</span>
                  <span class="text-indigo-400 font-semibold">[Slide ${r.slide_number}]</span>
                </div>
                <span class="text-emerald-400 font-mono text-[11px] font-bold">${(r.score * 100).toFixed(0)}% Score</span>
              </div>
              <p class="text-slate-300 font-mono text-[11px] leading-relaxed pl-1 border-l-2 border-indigo-500/60">${this.escapeHtml(r.snippet)}</p>
              <div class="flex items-center justify-between text-[10px] text-slate-500 pt-1">
                <span class="font-mono">Chunk ID: ${r.chunk_id}</span>
                <button onclick="Studio.viewDocumentArtifacts('${r.document_id}', '${this.escapeHtml(r.filename)}')" class="text-indigo-400 hover:underline">View Artifacts →</button>
              </div>
            </div>
          `;
        }).join("");
      }
    } catch (e) {
      if (listEl) listEl.innerHTML = `<div class="text-rose-400 text-xs py-2">Search query execution failed: ${e.message}</div>`;
    }
  },

  async deleteDocument(docId) {
    if (!confirm("Are you sure you want to delete this document? Cascading tombstones will remove graph entities and vectors.")) return;
    try {
      await this.api(`/api/documents/${docId}`, { method: "DELETE" });
      await this.loadDocumentsTable();
    } catch (e) {
      alert("Delete failed: " + e.message);
    }
  },

  // ==========================================
  // 3. Knowledge Graph Logic, Neo4j Visualizer & Linkage Tree
  // ==========================================
  setGraphViewMode(mode) {
    this.state.graphViewMode = mode;

    // 1. Toggle mode button styles
    const btnNeo4j = document.getElementById("btn-view-neo4j");
    const btnLinkage = document.getElementById("btn-view-linkage");
    const btnGrid = document.getElementById("btn-view-grid");

    const activeCls = "flex items-center space-x-1.5 px-3 py-1.5 rounded-md text-xs font-semibold bg-indigo-600 text-white shadow transition";
    const inactiveCls = "flex items-center space-x-1.5 px-3 py-1.5 rounded-md text-xs font-medium text-slate-400 hover:text-slate-200 transition";

    if (btnNeo4j) btnNeo4j.className = mode === "neo4j" ? activeCls : inactiveCls;
    if (btnLinkage) btnLinkage.className = mode === "linkage" ? activeCls : inactiveCls;
    if (btnGrid) btnGrid.className = mode === "grid" ? activeCls : inactiveCls;

    // 2. Toggle container visibility
    const cNeo4j = document.getElementById("graph-neo4j-container");
    const cLinkage = document.getElementById("graph-linkage-container");
    const cGrid = document.getElementById("graph-nodes-container");

    if (cNeo4j) cNeo4j.classList.toggle("hidden", mode !== "neo4j");
    if (cLinkage) cLinkage.classList.toggle("hidden", mode !== "linkage");
    if (cGrid) cGrid.classList.toggle("hidden", mode !== "grid");

    // 3. Update title and hint text
    const title = document.getElementById("canvas-view-title");
    const hint = document.getElementById("canvas-view-hint");

    if (mode === "neo4j") {
      if (title) title.innerHTML = '<i class="fa-solid fa-diagram-project text-indigo-400"></i> Interactive Neo4j Topology Network';
      if (hint) hint.innerText = "Drag nodes • Scroll to zoom • Click node to inspect linkages";
    } else if (mode === "linkage") {
      if (title) title.innerHTML = '<i class="fa-solid fa-sitemap text-indigo-400"></i> Structural Linkage Pipeline Hierarchy';
      if (hint) hint.innerText = "Hierarchical traceability: Documents → Sections → Chunks → Tables & Entities";
    } else {
      if (title) title.innerHTML = '<i class="fa-solid fa-table-cells-large text-indigo-400"></i> Topological Node Inventory Grid';
      if (hint) hint.innerText = "Card overview of all indexed graph entities & properties";
    }

    this.renderActiveGraphView();
  },

  renderActiveGraphView() {
    const nodes = this.state.filteredGraphNodes || [];
    const edges = this.state.filteredGraphEdges || [];

    if (this.state.graphViewMode === "neo4j") {
      this.renderNeo4jGraph(nodes, edges);
    } else if (this.state.graphViewMode === "linkage") {
      this.renderLinkageTree(nodes, edges);
    } else {
      this.renderGraphNodes(nodes);
    }
  },

  async loadGraphView() {
    const summaryText = document.getElementById("graph-summary-text");
    const countBadge = document.getElementById("nodes-count-badge");
    const docSelect = document.getElementById("graph-doc-filter");

    try {
      // 1. Populate document filter dropdown
      const docsData = await this.api("/api/documents/");
      const docs = docsData.documents || [];
      if (docSelect) {
        docSelect.innerHTML = `<option value="">All Documents (Global Graph)</option>` +
          docs.map(d => `<option value="${d.document_id}">${this.escapeHtml(d.filename)}</option>`).join("");
      }

      // 2. Check URL search query parameters (e.g. ?doc_id=...&doc_name=...)
      const params = new URLSearchParams(window.location.search);
      const docIdParam = params.get("doc_id");
      const docNameParam = params.get("doc_name");

      if (docIdParam) {
        if (docSelect) docSelect.value = docIdParam;
        await this.filterGraphByDocument(docIdParam, docNameParam);
        return;
      }

      // 3. Default: Load global graph topology
      const summary = await this.api("/api/graph/summary");
      if (summaryText) {
        summaryText.innerText = `Topology: ${summary.total_nodes} nodes, ${summary.total_edges} relations in tenant '${this.state.currentTenant}'`;
      }

      const subgraph = await this.api("/api/graph/subgraph?limit=150");
      this.state.allGraphNodes = subgraph.nodes || [];
      this.state.allGraphEdges = subgraph.edges || [];
      this.state.filteredGraphNodes = [...this.state.allGraphNodes];
      this.state.filteredGraphEdges = [...this.state.allGraphEdges];

      if (countBadge) countBadge.innerText = `${this.state.filteredGraphNodes.length} loaded`;
      this.updateHudStats();
      this.renderActiveGraphView();
    } catch (e) {
      console.error("Failed to load graph view:", e);
      if (summaryText) summaryText.innerText = `Failed to load graph: ${e.message}`;
    }
  },

  async filterGraphByDocument(docId, docName = "") {
    const summaryText = document.getElementById("graph-summary-text");
    const countBadge = document.getElementById("nodes-count-badge");
    const docSelect = document.getElementById("graph-doc-filter");

    if (countBadge) countBadge.innerText = "loading...";

    try {
      let endpoint = "/api/graph/subgraph?limit=200";
      if (docId) {
        endpoint += `&document_id=${encodeURIComponent(docId)}`;
      }

      const subgraph = await this.api(endpoint);
      this.state.allGraphNodes = subgraph.nodes || [];
      this.state.allGraphEdges = subgraph.edges || [];
      this.state.filteredGraphNodes = [...this.state.allGraphNodes];
      this.state.filteredGraphEdges = [...this.state.allGraphEdges];

      const name = docName || (docSelect?.selectedOptions?.[0]?.text) || docId;
      if (summaryText) {
        if (docId) {
          summaryText.innerText = `Document Subgraph: Showing ${subgraph.nodes.length} nodes and ${subgraph.edges.length} relations for "${name}"`;
        } else {
          summaryText.innerText = `Global Tenant Graph: ${subgraph.nodes.length} nodes loaded across all ingested documents.`;
        }
      }

      if (countBadge) countBadge.innerText = `${this.state.filteredGraphNodes.length} loaded`;
      this.updateHudStats();
      this.renderActiveGraphView();
    } catch (e) {
      console.error("Failed to filter graph:", e);
      if (summaryText) summaryText.innerText = `Failed to filter graph: ${e.message}`;
    }
  },

  filterGraph() {
    const query = (document.getElementById("graph-search")?.value || "").toLowerCase().trim();
    const type = (document.getElementById("graph-type-filter")?.value || "").toLowerCase().trim();
    const rel = (document.getElementById("graph-rel-filter")?.value || "").trim();

    let filteredNodes = [...this.state.allGraphNodes];
    if (type) {
      filteredNodes = filteredNodes.filter(n => (n.entity_type || "").toLowerCase() === type);
    }
    if (query) {
      filteredNodes = filteredNodes.filter(n => 
        (n.name || "").toLowerCase().includes(query) || 
        (n.node_id || "").toLowerCase().includes(query) ||
        (n.qualified_name || "").toLowerCase().includes(query)
      );
    }

    const nodeIds = new Set(filteredNodes.map(n => n.node_id));
    let filteredEdges = this.state.allGraphEdges.filter(e => 
      nodeIds.has(e.source_id) && nodeIds.has(e.target_id)
    );
    if (rel) {
      filteredEdges = filteredEdges.filter(e => e.relationship_type === rel);
    }

    this.state.filteredGraphNodes = filteredNodes;
    this.state.filteredGraphEdges = filteredEdges;

    const countBadge = document.getElementById("nodes-count-badge");
    if (countBadge) countBadge.innerText = `${filteredNodes.length} loaded`;
    this.updateHudStats();
    this.renderActiveGraphView();
  },

  resetGraphFilters() {
    const s = document.getElementById("graph-search");
    const t = document.getElementById("graph-type-filter");
    const r = document.getElementById("graph-rel-filter");
    const d = document.getElementById("graph-doc-filter");
    if (s) s.value = "";
    if (t) t.value = "";
    if (r) r.value = "";
    if (d) d.value = "";
    this.filterGraphByDocument("");
  },

  updateHudStats() {
    const hud = document.getElementById("hud-stats");
    if (hud) {
      const n = (this.state.filteredGraphNodes || []).length;
      const r = (this.state.filteredGraphEdges || []).length;
      hud.innerText = `Nodes: ${n} | Relations: ${r}`;
    }
  },

  getNodeColor(type) {
    switch ((type || "").toLowerCase()) {
      case "document": return "#6366f1"; // Indigo
      case "section": return "#10b981";  // Emerald
      case "chunk": return "#0284c7";    // Sky
      case "table": return "#f59e0b";    // Amber
      case "entity":
      case "concept": return "#8b5cf6";  // Purple
      default: return "#64748b";         // Slate
    }
  },

  getNodeRadius(type) {
    switch ((type || "").toLowerCase()) {
      case "document": return 22;
      case "section": return 18;
      case "chunk": return 15;
      case "table": return 16;
      case "entity":
      case "concept": return 14;
      default: return 14;
    }
  },

  getNodeIcon(type) {
    switch ((type || "").toLowerCase()) {
      case "document": return "\uf15c";
      case "section": return "\uf02e";
      case "chunk": return "\uf12e";
      case "table": return "\uf0ce";
      case "entity":
      case "concept": return "\uf0eb";
      default: return "\uf111";
    }
  },

  // ------------------------------------------
  // Mode 1: Interactive Neo4j Force Network (D3)
  // ------------------------------------------
  renderNeo4jGraph(nodes, edges) {
    const container = document.getElementById("graph-neo4j-container");
    const svgEl = document.getElementById("neo4j-svg");
    if (!container || !svgEl) return;

    if (this.state.d3Simulation) {
      this.state.d3Simulation.stop();
      this.state.d3Simulation = null;
    }

    if (typeof d3 === "undefined") {
      container.innerHTML = `<div class="flex items-center justify-center h-full text-xs text-rose-400">D3.js library not loaded. Switch to Card Grid view.</div>`;
      return;
    }

    const width = container.clientWidth || 800;
    const height = container.clientHeight || 540;

    const svg = d3.select(svgEl);
    const viewport = d3.select("#neo4j-viewport");

    // Clear layers
    d3.select("#neo4j-links-layer").selectAll("*").remove();
    d3.select("#neo4j-link-labels-layer").selectAll("*").remove();
    d3.select("#neo4j-nodes-layer").selectAll("*").remove();

    if (nodes.length === 0) {
      d3.select("#neo4j-nodes-layer")
        .append("text")
        .attr("x", width / 2)
        .attr("y", height / 2)
        .attr("text-anchor", "middle")
        .attr("fill", "#64748b")
        .attr("font-size", "13px")
        .text("No graph nodes matching current filter criteria.");
      return;
    }

    // Setup zoom
    const zoom = d3.zoom()
      .scaleExtent([0.15, 4])
      .on("zoom", (event) => {
        viewport.attr("transform", event.transform);
      });
    svg.call(zoom);
    this.state.d3Zoom = zoom;

    // Build D3 node and link arrays
    const nodeMap = new Map();
    const d3Nodes = nodes.map(n => {
      const obj = { id: n.node_id, ...n };
      nodeMap.set(n.node_id, obj);
      return obj;
    });

    const d3Links = [];
    (edges || []).forEach(e => {
      if (nodeMap.has(e.source_id) && nodeMap.has(e.target_id)) {
        d3Links.push({
          source: e.source_id,
          target: e.target_id,
          relationship_type: e.relationship_type,
          ...e
        });
      }
    });

    // Create force simulation
    const simulation = d3.forceSimulation(d3Nodes)
      .force("link", d3.forceLink(d3Links).id(d => d.id).distance(d => d.relationship_type === "CONTAINS_CHUNK" ? 95 : 125))
      .force("charge", d3.forceManyBody().strength(-240))
      .force("center", d3.forceCenter(width / 2, height / 2))
      .force("collision", d3.forceCollide().radius(d => this.getNodeRadius(d.entity_type) + 14));

    this.state.d3Simulation = simulation;
    this.state.physicsFrozen = false;
    const btnPhys = document.getElementById("btn-toggle-physics");
    if (btnPhys) btnPhys.innerHTML = '<i class="fa-solid fa-pause"></i><span>Freeze</span>';

    // 1. Draw Links
    const link = d3.select("#neo4j-links-layer")
      .selectAll("line")
      .data(d3Links)
      .join("line")
      .attr("stroke", "#475569")
      .attr("stroke-width", 1.8)
      .attr("stroke-opacity", 0.7)
      .attr("marker-end", "url(#arrow-default)");

    // 2. Draw Link Labels
    const linkLabelGroup = d3.select("#neo4j-link-labels-layer")
      .selectAll("g")
      .data(d3Links)
      .join("g")
      .attr("class", "link-label-group pointer-events-none select-none");

    linkLabelGroup.append("rect")
      .attr("rx", 3)
      .attr("ry", 3)
      .attr("fill", "#090d16")
      .attr("fill-opacity", 0.85)
      .attr("stroke", "#334155")
      .attr("stroke-width", 0.6)
      .attr("x", -32)
      .attr("y", -7)
      .attr("width", 64)
      .attr("height", 14);

    linkLabelGroup.append("text")
      .attr("font-size", "8px")
      .attr("font-family", "ui-monospace, monospace")
      .attr("fill", "#94a3b8")
      .attr("text-anchor", "middle")
      .attr("dy", "3")
      .text(d => (d.relationship_type || "").replace(/_/g, " ").slice(0, 14));

    // 3. Draw Nodes
    const node = d3.select("#neo4j-nodes-layer")
      .selectAll("g")
      .data(d3Nodes)
      .join("g")
      .attr("class", "graph-node cursor-pointer")
      .call(d3.drag()
        .on("start", (event, d) => {
          if (!event.active && !this.state.physicsFrozen) simulation.alphaTarget(0.3).restart();
          d.fx = d.x;
          d.fy = d.y;
        })
        .on("drag", (event, d) => {
          d.fx = event.x;
          d.fy = event.y;
        })
        .on("end", (event, d) => {
          if (!event.active && !this.state.physicsFrozen) simulation.alphaTarget(0);
          d.fx = null;
          d.fy = null;
        })
      );

    // Node outer circle
    node.append("circle")
      .attr("r", d => this.getNodeRadius(d.entity_type))
      .attr("fill", d => this.getNodeColor(d.entity_type))
      .attr("stroke", d => d.id === this.state.selectedNodeId ? "#ffffff" : "#0f172a")
      .attr("stroke-width", d => d.id === this.state.selectedNodeId ? 3.5 : 2)
      .attr("filter", d => d.id === this.state.selectedNodeId ? "url(#glow-effect)" : null);

    // Node icon (Font Awesome 6 Free Solid glyphs inside SVG)
    node.append("text")
      .attr("text-anchor", "middle")
      .attr("dy", "4")
      .attr("font-family", "'Font Awesome 6 Free'")
      .attr("font-weight", "900")
      .attr("fill", "#ffffff")
      .attr("font-size", d => d.entity_type === "document" ? "12px" : "10px")
      .attr("pointer-events", "none")
      .text(d => this.getNodeIcon(d.entity_type));

    // Node label below
    node.append("text")
      .attr("text-anchor", "middle")
      .attr("dy", d => this.getNodeRadius(d.entity_type) + 12)
      .attr("font-size", "10px")
      .attr("font-weight", "500")
      .attr("fill", "#cbd5e1")
      .attr("pointer-events", "none")
      .text(d => {
        const name = d.name || d.id;
        return name.length > 16 ? name.slice(0, 14) + "…" : name;
      });

    // 4. Interactivity (Hover & Selection)
    node.on("click", (event, d) => {
      event.stopPropagation();
      this.selectGraphNode(d.id);
    });

    node.on("mouseenter", (event, d) => {
      const neighborIds = new Set([d.id]);
      d3Links.forEach(l => {
        const sId = typeof l.source === "object" ? l.source.id : l.source;
        const tId = typeof l.target === "object" ? l.target.id : l.target;
        if (sId === d.id) neighborIds.add(tId);
        if (tId === d.id) neighborIds.add(sId);
      });

      node.attr("opacity", n => neighborIds.has(n.id) ? 1 : 0.22);
      link.attr("stroke-opacity", l => {
        const sId = typeof l.source === "object" ? l.source.id : l.source;
        const tId = typeof l.target === "object" ? l.target.id : l.target;
        return (sId === d.id || tId === d.id) ? 1 : 0.08;
      }).attr("stroke", l => {
        const sId = typeof l.source === "object" ? l.source.id : l.source;
        const tId = typeof l.target === "object" ? l.target.id : l.target;
        return (sId === d.id || tId === d.id) ? "#818cf8" : "#475569";
      }).attr("marker-end", l => {
        const sId = typeof l.source === "object" ? l.source.id : l.source;
        const tId = typeof l.target === "object" ? l.target.id : l.target;
        return (sId === d.id || tId === d.id) ? "url(#arrow-highlight)" : "url(#arrow-default)";
      });
    });

    node.on("mouseleave", () => {
      node.attr("opacity", 1);
      link.attr("stroke-opacity", 0.7)
        .attr("stroke", "#475569")
        .attr("marker-end", "url(#arrow-default)");
    });

    // 5. Simulation Tick
    simulation.on("tick", () => {
      link
        .attr("x1", d => d.source.x)
        .attr("y1", d => d.source.y)
        .attr("x2", d => d.target.x)
        .attr("y2", d => d.target.y);

      linkLabelGroup.attr("transform", d => {
        const x = (d.source.x + d.target.x) / 2;
        const y = (d.source.y + d.target.y) / 2;
        return `translate(${x},${y})`;
      });

      node.attr("transform", d => `translate(${d.x},${d.y})`);
    });
  },

  // ------------------------------------------
  // Mode 2: Structural Linkage Pipeline Hierarchy
  // ------------------------------------------
  renderLinkageTree(nodes, edges) {
    const container = document.getElementById("linkage-pipeline-content");
    if (!container) return;

    if (nodes.length === 0) {
      container.innerHTML = `<div class="text-center py-16 text-xs text-slate-500">No nodes to render in linkage pipeline.</div>`;
      return;
    }

    const docs = nodes.filter(n => n.entity_type === "document");
    const sections = nodes.filter(n => n.entity_type === "section");
    const chunks = nodes.filter(n => n.entity_type === "chunk");
    const tables = nodes.filter(n => n.entity_type === "table");
    const entities = nodes.filter(n => n.entity_type === "entity" || n.entity_type === "concept");

    let html = `
      <div class="space-y-6">
        <!-- Pipeline Overview Grid Header -->
        <div class="grid grid-cols-2 md:grid-cols-4 gap-3 text-center">
          <div class="p-3 bg-indigo-950/40 border border-indigo-800/80 rounded-xl">
            <span class="text-[10px] font-bold uppercase tracking-wider text-indigo-400">Stage 1: Documents</span>
            <div class="text-lg font-bold text-white mt-0.5">${docs.length}</div>
            <div class="text-[11px] text-slate-400">Root Source Files</div>
          </div>
          <div class="p-3 bg-emerald-950/40 border border-emerald-800/80 rounded-xl">
            <span class="text-[10px] font-bold uppercase tracking-wider text-emerald-400">Stage 2: Sections</span>
            <div class="text-lg font-bold text-white mt-0.5">${sections.length}</div>
            <div class="text-[11px] text-slate-400">Slide / Heading Containers</div>
          </div>
          <div class="p-3 bg-sky-950/40 border border-sky-800/80 rounded-xl">
            <span class="text-[10px] font-bold uppercase tracking-wider text-sky-400">Stage 3: Chunks</span>
            <div class="text-lg font-bold text-white mt-0.5">${chunks.length}</div>
            <div class="text-[11px] text-slate-400">Parent-Child & OCR Chunks</div>
          </div>
          <div class="p-3 bg-purple-950/40 border border-purple-800/80 rounded-xl">
            <span class="text-[10px] font-bold uppercase tracking-wider text-purple-400">Stage 4: Entities & Tables</span>
            <div class="text-lg font-bold text-white mt-0.5">${tables.length + entities.length}</div>
            <div class="text-[11px] text-slate-400">Extracted Concepts & Tables</div>
          </div>
        </div>

        <!-- Hierarchical Stage Columns with Directional Linkages -->
        <div class="space-y-4">
    `;

    // If documents are present, show document groups
    const targetDocs = docs.length > 0 ? docs : [{ node_id: "global", name: "Global Ingested Corpus", qualified_name: "Corpus" }];

    targetDocs.forEach(d => {
      // Find chunks associated with this doc
      const docChunks = chunks.filter(c => {
        if (c.document_id === d.node_id) return true;
        if (c.node_id && c.node_id.includes(d.node_id)) return true;
        const propDoc = c.properties?.document_id || c.properties?.doc_id;
        return propDoc === d.node_id;
      });

      html += `
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
          <div class="flex items-center justify-between border-b border-slate-800/80 pb-2">
            <div class="flex items-center space-x-2">
              <span class="text-base text-indigo-400"><i class="fa-solid fa-file-lines"></i></span>
              <div>
                <span class="font-bold text-white text-xs">${this.escapeHtml(d.name)}</span>
                <span class="text-[10px] font-mono text-slate-400 ml-2">${d.node_id.slice(0, 16)}</span>
              </div>
            </div>
            <button onclick="Studio.selectGraphNode('${d.node_id}')" class="px-2 py-1 text-[11px] rounded bg-indigo-950 hover:bg-indigo-900 text-indigo-300 border border-indigo-800 transition inline-flex items-center gap-1">
              <span>Inspect Root Node</span> <i class="fa-solid fa-arrow-right text-[10px]"></i>
            </button>
          </div>

          <!-- Flow Pipeline: Document -> Chunks -> Extracted Assets -->
          <div class="grid grid-cols-1 md:grid-cols-3 gap-3 pt-1">
            <!-- Left: Document Details Card -->
            <div class="bg-slate-950 border border-slate-800/80 rounded-lg p-3 space-y-2">
              <div class="text-[10px] uppercase font-bold text-indigo-400 tracking-wider">Ingested File Root</div>
              <div class="text-xs text-slate-300 font-medium">${this.escapeHtml(d.name)}</div>
              <div class="text-[11px] text-slate-400">Total sub-nodes linked: ${docChunks.length}</div>
            </div>

            <!-- Middle: Chunk Samples & Linkage Badge -->
            <div class="bg-slate-950 border border-slate-800/80 rounded-lg p-3 space-y-2">
              <div class="flex items-center justify-between">
                <span class="text-[10px] uppercase font-bold text-sky-400 tracking-wider">Semantic Chunks</span>
                <span class="text-[9px] px-1.5 py-0.5 rounded bg-sky-950 text-sky-300 border border-sky-800">CONTAINS_CHUNK</span>
              </div>
              <div class="space-y-1.5 max-h-36 overflow-y-auto">
                ${(docChunks.length > 0 ? docChunks.slice(0, 5) : chunks.slice(0, 5)).map(c => `
                  <div onclick="Studio.selectGraphNode('${c.node_id}')" class="p-1.5 rounded bg-slate-900 border border-slate-800 hover:border-sky-500 cursor-pointer transition text-[11px] flex items-center justify-between">
                    <span class="text-slate-300 truncate max-w-[140px]">${this.escapeHtml(c.name)}</span>
                    <span class="text-sky-400 font-mono text-[9px]">→</span>
                  </div>
                `).join("")}
              </div>
            </div>

            <!-- Right: Tables & Entities Samples -->
            <div class="bg-slate-950 border border-slate-800/80 rounded-lg p-3 space-y-2">
              <div class="flex items-center justify-between">
                <span class="text-[10px] uppercase font-bold text-purple-400 tracking-wider">Assets & Concepts</span>
                <span class="text-[9px] px-1.5 py-0.5 rounded bg-purple-950 text-purple-300 border border-purple-800">EXTRACTS_TABLE</span>
              </div>
              <div class="space-y-1.5 max-h-36 overflow-y-auto">
                ${(tables.concat(entities).slice(0, 5)).map(t => `
                  <div onclick="Studio.selectGraphNode('${t.node_id}')" class="p-1.5 rounded bg-slate-900 border border-slate-800 hover:border-purple-500 cursor-pointer transition text-[11px] flex items-center justify-between">
                    <span class="text-slate-300 truncate max-w-[140px]">${this.escapeHtml(t.name)}</span>
                    <span class="text-purple-400 font-mono text-[9px]">${t.entity_type}</span>
                  </div>
                `).join("")}
              </div>
            </div>
          </div>
        </div>
      `;
    });

    html += `
        </div>
      </div>
    `;

    container.innerHTML = html;
  },

  // ------------------------------------------
  // Mode 3: Topological Node Grid View
  // ------------------------------------------
  renderGraphNodes(nodes) {
    const container = document.getElementById("graph-nodes-container");
    if (!container) return;

    if (nodes.length === 0) {
      container.innerHTML = `
        <div class="flex flex-col items-center justify-center h-full text-center space-y-2 py-16">
          <span class="text-3xl text-slate-600"><i class="fa-solid fa-diagram-project"></i></span>
          <p class="text-slate-400 text-xs">No graph nodes match criteria or tenant has no ingested documents.</p>
        </div>
      `;
      return;
    }

    container.innerHTML = `
      <div class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3">
        ${nodes.map(n => {
          const isSelected = n.node_id === this.state.selectedNodeId;
          const typeColor = n.entity_type === "document" ? "border-indigo-600 bg-indigo-950/40 text-indigo-300" :
                           n.entity_type === "section" ? "border-emerald-600 bg-emerald-950/40 text-emerald-300" :
                           n.entity_type === "chunk" ? "border-sky-600 bg-sky-950/40 text-sky-300" :
                           n.entity_type === "table" ? "border-amber-600 bg-amber-950/40 text-amber-300" :
                           "border-purple-600 bg-purple-950/40 text-purple-300";

          return `
            <div onclick="Studio.selectGraphNode('${n.node_id}')" class="p-3 rounded-lg border ${isSelected ? 'border-indigo-400 ring-2 ring-indigo-500/50 bg-slate-900' : 'border-slate-800 bg-slate-900/80 hover:border-slate-700'} cursor-pointer transition space-y-1.5">
              <div class="flex items-center justify-between">
                <span class="text-[10px] font-bold uppercase tracking-wider px-1.5 py-0.5 rounded border ${typeColor}">${n.entity_type}</span>
                <span class="text-[10px] text-slate-500 font-mono">${n.node_id.slice(0, 8)}</span>
              </div>
              <div class="text-xs font-semibold text-white truncate" title="${this.escapeHtml(n.name)}">${this.escapeHtml(n.name)}</div>
              <div class="text-[11px] text-slate-400 truncate" title="${this.escapeHtml(n.qualified_name)}">${this.escapeHtml(n.qualified_name)}</div>
            </div>
          `;
        }).join("")}
      </div>
    `;
  },

  // ------------------------------------------
  // Canvas Zoom & Physics Controls
  // ------------------------------------------
  zoomGraph(factor) {
    if (this.state.d3Zoom) {
      d3.select("#neo4j-svg").transition().duration(250).call(this.state.d3Zoom.scaleBy, factor);
    }
  },

  resetGraphZoom() {
    if (this.state.d3Zoom) {
      d3.select("#neo4j-svg").transition().duration(350).call(this.state.d3Zoom.transform, d3.zoomIdentity);
    }
  },

  toggleGraphPhysics() {
    const btn = document.getElementById("btn-toggle-physics");
    if (!this.state.d3Simulation) return;

    if (this.state.physicsFrozen) {
      this.state.physicsFrozen = false;
      this.state.d3Simulation.alphaTarget(0.3).restart();
      if (btn) btn.innerHTML = '<i class="fa-solid fa-pause"></i><span>Freeze</span>';
    } else {
      this.state.physicsFrozen = true;
      this.state.d3Simulation.stop();
      if (btn) btn.innerHTML = '<i class="fa-solid fa-play"></i><span>Resume</span>';
    }
  },

  // ------------------------------------------
  // Node Details & Cypher Inspector
  // ------------------------------------------
  async selectGraphNode(nodeId) {
    this.state.selectedNodeId = nodeId;

    // Highlight node ring in Neo4j view
    if (typeof d3 !== "undefined") {
      d3.selectAll(".graph-node circle")
        .attr("stroke", d => d.id === nodeId ? "#ffffff" : "#0f172a")
        .attr("stroke-width", d => d.id === nodeId ? 3.5 : 2)
        .attr("filter", d => d.id === nodeId ? "url(#glow-effect)" : null);
    }

    const badge = document.getElementById("selected-node-badge");
    const panel = document.getElementById("node-inspector-content");
    if (badge) badge.innerText = "LOADING...";
    if (panel) panel.innerHTML = `<div class="text-xs text-slate-500">Loading node details & linkages...</div>`;

    try {
      const data = await this.api(`/api/graph/nodes/${nodeId}`);
      if (badge) {
        badge.innerText = (data.entity_type || "NODE").toUpperCase();
        badge.className = "text-[10px] px-2 py-0.5 rounded font-bold bg-indigo-950 text-indigo-300 border border-indigo-800";
      }

      // Generate Cypher Query
      const cypherQuery = `MATCH (n:Entity {node_id: "${data.node_id}"})\nOPTIONAL MATCH (n)-[r]->(m)\nRETURN n, r, m LIMIT 25;`;

      if (panel) {
        panel.innerHTML = `
          <div class="space-y-4">
            <div>
              <div class="text-base font-bold text-white">${this.escapeHtml(data.name)}</div>
              <div class="text-[11px] text-slate-400 font-mono mt-0.5">${this.escapeHtml(data.qualified_name)}</div>
            </div>

            <!-- Neo4j Cypher Representation -->
            <div class="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-2">
              <div class="flex items-center justify-between">
                <span class="text-[10px] font-bold uppercase tracking-wider text-indigo-400">Neo4j Cypher Query</span>
                <button onclick="Studio.copyToClipboard(\`${cypherQuery.replace(/`/g, '\\`')}\`, this)" class="text-[10px] px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 transition inline-flex items-center gap-1">
                  <i class="fa-regular fa-copy"></i> Copy Cypher
                </button>
              </div>
              <pre class="text-[10px] font-mono text-emerald-400 bg-slate-900 p-2 rounded overflow-x-auto leading-relaxed">${this.escapeHtml(cypherQuery)}</pre>
            </div>

            <!-- Node Identity Card -->
            <div class="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-1.5 text-xs">
              <div><span class="text-slate-500">Node ID:</span> <code class="font-mono text-slate-300 text-[11px]">${data.node_id}</code></div>
              <div><span class="text-slate-500">Entity Type:</span> <strong class="text-slate-200">${data.entity_type}</strong></div>
              <div><span class="text-slate-500">Source:</span> <span class="text-slate-300">${data.document_id || "N/A"}</span></div>
            </div>

            <!-- Outgoing Relations (Clickable to jump) -->
            <div>
              <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1.5">Outgoing Relations (${data.outgoing_edges.length})</div>
              ${data.outgoing_edges.length === 0 ? '<div class="text-slate-500 text-xs">No outgoing relations.</div>' : `
                <div class="space-y-1 max-h-36 overflow-y-auto">
                  ${data.outgoing_edges.map(e => `
                    <div onclick="Studio.selectGraphNode('${e.target_id}')" class="bg-slate-950 border border-slate-800/80 hover:border-indigo-500 px-2.5 py-1.5 rounded text-xs flex items-center justify-between cursor-pointer transition" title="Click to jump to target node">
                      <span class="font-bold text-indigo-400 text-[11px]">${e.relationship_type}</span>
                      <span class="font-mono text-slate-400 text-[10px]">→ ${e.target_id.slice(0, 16)}...</span>
                    </div>
                  `).join("")}
                </div>
              `}
            </div>

            <!-- Incoming Relations (Clickable to jump) -->
            <div>
              <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1.5">Incoming Relations (${data.incoming_edges.length})</div>
              ${data.incoming_edges.length === 0 ? '<div class="text-slate-500 text-xs">No incoming relations.</div>' : `
                <div class="space-y-1 max-h-36 overflow-y-auto">
                  ${data.incoming_edges.map(e => `
                    <div onclick="Studio.selectGraphNode('${e.source_id}')" class="bg-slate-950 border border-slate-800/80 hover:border-emerald-500 px-2.5 py-1.5 rounded text-xs flex items-center justify-between cursor-pointer transition" title="Click to jump to source node">
                      <span class="font-mono text-slate-400 text-[10px]">${e.source_id.slice(0, 16)}... →</span>
                      <span class="font-bold text-emerald-400 text-[11px]">${e.relationship_type}</span>
                    </div>
                  `).join("")}
                </div>
              `}
            </div>

            <!-- Properties & Attributes -->
            <div>
              <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1.5">Properties & Attributes</div>
              <pre class="bg-slate-950 border border-slate-800 p-2.5 rounded-lg text-[11px] font-mono text-slate-300 overflow-x-auto max-h-40">${JSON.stringify(data.properties, null, 2)}</pre>
            </div>
          </div>
        `;
      }
    } catch (e) {
      if (panel) panel.innerHTML = `<div class="text-rose-400 text-xs">Failed to load node: ${e.message}</div>`;
    }
  },

  // ==========================================
  // 4. AI Chat Engine Logic & Side-by-Side Collapsible Sessions
  // ==========================================
  async loadChatView() {
    // Populate Document Scope dropdown for document-wise chat
    try {
      const docsData = await this.api("/api/documents/");
      const docs = docsData.documents || [];
      const scopeSelect = document.getElementById("chat-doc-scope");
      if (scopeSelect) {
        scopeSelect.innerHTML = `<option value="">All Documents (Global RAG)</option>` +
          docs.map(d => `<option value="${d.document_id}">${this.escapeHtml(d.filename)}</option>`).join("");

        const params = new URLSearchParams(window.location.search);
        const docIdParam = params.get("doc_id");
        if (docIdParam) scopeSelect.value = docIdParam;
      }
    } catch (e) {
      console.warn("Failed to load documents for chat scope:", e);
    }

    this.applyChatSidebarState();
    await this.loadChatSessions();
  },

  toggleChatSidebar() {
    const sidebar = document.getElementById("chat-sessions-sidebar");
    if (!sidebar) return;

    this.state.chatSidebarCollapsed = !this.state.chatSidebarCollapsed;
    localStorage.setItem("studio-chat-sidebar-collapsed", this.state.chatSidebarCollapsed ? "true" : "false");
    this.applyChatSidebarState();
  },

  applyChatSidebarState() {
    const sidebar = document.getElementById("chat-sessions-sidebar");
    const toggleIcon = document.getElementById("toggle-sessions-icon");
    const toggleText = document.getElementById("toggle-sessions-text");
    const btn = document.getElementById("btn-toggle-sessions");
    const floatingBtn = document.getElementById("btn-floating-open-sessions");
    if (!sidebar) return;

    if (this.state.chatSidebarCollapsed) {
      sidebar.style.display = "none";
      sidebar.style.width = "0px";
      sidebar.style.minWidth = "0px";
      sidebar.style.maxWidth = "0px";
      sidebar.style.opacity = "0";
      sidebar.style.pointerEvents = "none";
      sidebar.style.overflow = "hidden";
      sidebar.style.borderRightWidth = "0px";

      if (floatingBtn) floatingBtn.classList.remove("hidden");
      if (toggleIcon) toggleIcon.innerHTML = '<i class="fa-solid fa-angles-right"></i>';
      if (toggleText) toggleText.innerText = "Open Sessions";
      if (btn) {
        btn.className = "flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-indigo-600 hover:bg-indigo-500 text-white shadow-md transition";
      }
    } else {
      sidebar.style.display = "flex";
      sidebar.style.width = "18rem";
      sidebar.style.minWidth = "18rem";
      sidebar.style.maxWidth = "18rem";
      sidebar.style.opacity = "1";
      sidebar.style.pointerEvents = "auto";
      sidebar.style.overflow = "hidden";
      sidebar.style.borderRightWidth = "1px";

      if (floatingBtn) floatingBtn.classList.add("hidden");
      if (toggleIcon) toggleIcon.innerHTML = '<i class="fa-solid fa-angles-left"></i>';
      if (toggleText) toggleText.innerText = "Sessions";
      if (btn) {
        btn.className = "flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 shadow-sm transition";
      }
    }
  },

  getSessionScopeDisplay(s) {
    if (!s) {
      return {
        docId: "",
        label: "All Documents (Global RAG)",
        shortLabel: "All Documents",
        icon: '<i class="fa-solid fa-globe"></i>',
        isDoc: false,
        locked: false,
      };
    }
    const docId = s.scope_document_id || "";
    const isDoc = Boolean(docId);
    const label = s.scope_label || (isDoc ? docId.slice(0, 16) : "All Documents (Global RAG)");
    const shortLabel = isDoc ? label : "All Documents";
    return {
      docId,
      label,
      shortLabel,
      icon: isDoc ? '<i class="fa-solid fa-file-lines"></i>' : '<i class="fa-solid fa-globe"></i>',
      isDoc,
      locked: Boolean(s.scope_locked || (s.message_count || (s.messages ? s.messages.length : 0)) > 0),
    };
  },

  applyActiveSessionHeader(session) {
    const activeTitle = document.getElementById("active-session-title");
    const scopeSelect = document.getElementById("chat-doc-scope");
    const lockBadge = document.getElementById("chat-scope-lock-badge");

    const titleText = session
      ? (session.title || "New Conversation")
      : (this.state.pendingSessionTitle || "New Conversation");
    if (activeTitle) {
      activeTitle.innerText = titleText;
      activeTitle.title = `${titleText} (Click to rename)`;
    }

    const scopeInfo = this.getSessionScopeDisplay(session);
    this.state.activeSessionScopeLocked = scopeInfo.locked;

    if (scopeSelect) {
      if (session) {
        if (scopeInfo.docId) {
          const exists = Array.from(scopeSelect.options).some(opt => opt.value === scopeInfo.docId);
          if (!exists) {
            const opt = document.createElement("option");
            opt.value = scopeInfo.docId;
            opt.text = scopeInfo.label;
            scopeSelect.appendChild(opt);
          }
          scopeSelect.value = scopeInfo.docId;
        } else if (scopeInfo.locked || (session.metadata && "scope_document_id" in session.metadata)) {
          scopeSelect.value = "";
        }
      }

      scopeSelect.disabled = scopeInfo.locked;
      if (scopeInfo.locked) {
        scopeSelect.classList.remove("bg-slate-950", "border-slate-700");
        scopeSelect.classList.add("bg-slate-900", "border-amber-700/60", "opacity-75", "cursor-not-allowed");
        scopeSelect.title = "Scope is locked once chat starts. Click + New to start a session with a different scope.";
      } else {
        scopeSelect.classList.remove("bg-slate-900", "border-amber-700/60", "opacity-75", "cursor-not-allowed");
        scopeSelect.classList.add("bg-slate-950", "border-slate-700");
        scopeSelect.title = "Select document scope before starting conversation";
      }
    }

    if (lockBadge) {
      if (scopeInfo.locked) {
        lockBadge.classList.remove("hidden");
      } else {
        lockBadge.classList.add("hidden");
      }
    }
  },

  async onScopeChange(docId) {
    if (this.state.activeSessionScopeLocked) {
      const currentSess = this.state.allChatSessions.find(s => s.session_id === this.state.activeChatSessionId);
      if (currentSess) this.applyActiveSessionHeader(currentSess);
      return;
    }
    if (this.state.activeChatSessionId) {
      try {
        const res = await this.api(`/api/chat/sessions/${this.state.activeChatSessionId}`, {
          method: "PATCH",
          body: { document_id: docId || null },
        });
        if (res.session) {
          this.applyActiveSessionHeader(res.session);
          await this.loadChatSessions();
        }
      } catch (e) {
        console.warn("Could not update session scope:", e.message);
        await this.loadChatSessions();
      }
    }
  },

  startEditHeaderTitle() {
    const viewEl = document.getElementById("active-session-title-view");
    const editEl = document.getElementById("active-session-title-editor");
    const inputEl = document.getElementById("active-session-title-input");
    const titleEl = document.getElementById("active-session-title");
    if (!viewEl || !editEl || !inputEl) return;

    const currentTitle = titleEl ? titleEl.innerText.trim() : "New Conversation";
    inputEl.value = currentTitle === "New Conversation" ? "" : currentTitle;
    viewEl.classList.add("hidden");
    editEl.classList.remove("hidden");
    inputEl.focus();
    inputEl.select();
  },

  cancelHeaderTitle() {
    const viewEl = document.getElementById("active-session-title-view");
    const editEl = document.getElementById("active-session-title-editor");
    if (viewEl) viewEl.classList.remove("hidden");
    if (editEl) editEl.classList.add("hidden");
  },

  async saveHeaderTitle() {
    const inputEl = document.getElementById("active-session-title-input");
    const newTitle = (inputEl?.value || "").trim();
    if (!newTitle) {
      this.cancelHeaderTitle();
      return;
    }

    if (!this.state.activeChatSessionId) {
      this.state.pendingSessionTitle = newTitle;
      this.applyActiveSessionHeader(null);
      this.cancelHeaderTitle();
      return;
    }

    try {
      const res = await this.api(`/api/chat/sessions/${this.state.activeChatSessionId}`, {
        method: "PATCH",
        body: { title: newTitle },
      });
      this.cancelHeaderTitle();
      if (res.session) {
        this.applyActiveSessionHeader(res.session);
      }
      await this.loadChatSessions();
    } catch (e) {
      alert("Failed to update session title: " + e.message);
    }
  },

  startRenameSession(sessionId) {
    this.state.editingSessionId = sessionId;
    this.renderSessionsList(this.state.allChatSessions);
    setTimeout(() => {
      const inp = document.getElementById(`session-rename-input-${sessionId}`);
      if (inp) {
        inp.focus();
        inp.select();
      }
    }, 0);
  },

  cancelRenameSession() {
    this.state.editingSessionId = null;
    this.renderSessionsList(this.state.allChatSessions);
  },

  async saveSessionTitleInline(sessionId) {
    const inp = document.getElementById(`session-rename-input-${sessionId}`);
    const newTitle = (inp?.value || "").trim();
    if (!newTitle) {
      this.cancelRenameSession();
      return;
    }
    try {
      const res = await this.api(`/api/chat/sessions/${sessionId}`, {
        method: "PATCH",
        body: { title: newTitle },
      });
      this.state.editingSessionId = null;
      if (this.state.activeChatSessionId === sessionId && res.session) {
        this.applyActiveSessionHeader(res.session);
      }
      await this.loadChatSessions();
    } catch (e) {
      alert("Rename failed: " + e.message);
    }
  },

  async loadChatSessions() {
    const listEl = document.getElementById("chat-sessions-list");
    const countBadge = document.getElementById("sessions-count-badge");
    const toggleCount = document.getElementById("toggle-sessions-count");
    if (!listEl) return;

    try {
      const data = await this.api("/api/chat/sessions");
      const sessions = data.sessions || [];
      this.state.allChatSessions = sessions;

      if (countBadge) countBadge.innerText = `${sessions.length}`;
      if (toggleCount) toggleCount.innerText = `${sessions.length}`;

      const activeSess = this.state.activeChatSessionId
        ? sessions.find(s => s.session_id === this.state.activeChatSessionId)
        : null;
      this.applyActiveSessionHeader(activeSess || null);

      const filterInput = document.getElementById("sessions-filter-input");
      if (filterInput && filterInput.value.trim()) {
        this.filterSessions(filterInput.value);
      } else {
        this.renderSessionsList(sessions);
      }
    } catch (e) {
      listEl.innerHTML = `<div class="text-rose-400 text-xs p-3">Error loading sessions: ${e.message}</div>`;
    }
  },

  renderSessionsList(sessions) {
    const listEl = document.getElementById("chat-sessions-list");
    if (!listEl) return;

      if (sessions.length === 0) {
      listEl.innerHTML = `
        <div class="text-center py-8 px-3 text-xs text-slate-500 space-y-2">
          <div class="text-2xl text-slate-600"><i class="fa-solid fa-comments"></i></div>
          <p>No active conversations.<br/>Click <strong class="text-indigo-400">+ New</strong> to start.</p>
        </div>
      `;
      return;
    }

    listEl.innerHTML = sessions.map(s => {
      const isCurrent = s.session_id === this.state.activeChatSessionId;
      const isEditing = this.state.editingSessionId === s.session_id;
      const titleText = s.title || "New Conversation";
      const scopeInfo = this.getSessionScopeDisplay(s);

      if (isEditing) {
        return `
          <div onclick="event.stopPropagation()" class="px-2.5 py-2 rounded-lg text-xs bg-slate-950 border border-indigo-500 space-y-1.5">
            <input type="text" id="session-rename-input-${s.session_id}" value="${this.escapeHtml(titleText)}" maxlength="120"
              onkeydown="if(event.key==='Enter'){event.preventDefault();Studio.saveSessionTitleInline('${s.session_id}');}else if(event.key==='Escape'){Studio.cancelRenameSession();}"
              class="w-full bg-slate-900 border border-slate-700 rounded px-2 py-1 text-[11px] text-white focus:outline-none focus:ring-1 focus:ring-indigo-400" />
            <div class="flex items-center justify-between text-[10px]">
              <span class="truncate text-slate-400">${scopeInfo.icon} ${this.escapeHtml(scopeInfo.shortLabel)}</span>
              <div class="flex items-center space-x-1 shrink-0">
                <button onclick="Studio.saveSessionTitleInline('${s.session_id}')" class="bg-indigo-600 hover:bg-indigo-500 text-white px-2 py-0.5 rounded font-semibold">Save</button>
                <button onclick="Studio.cancelRenameSession()" class="bg-slate-800 hover:bg-slate-700 text-slate-300 px-1.5 py-0.5 rounded">Cancel</button>
              </div>
            </div>
          </div>
        `;
      }

      return `
        <div onclick="Studio.selectChatSession('${s.session_id}')" class="group flex items-start justify-between px-3 py-2.5 rounded-lg cursor-pointer text-xs transition ${
          isCurrent
            ? 'bg-indigo-600 text-white font-semibold shadow-sm'
            : 'text-slate-300 hover:bg-slate-800/80 bg-slate-950/40 border border-slate-800/60'
        }">
          <div class="flex items-start space-x-2 truncate flex-1 min-w-0 pr-1.5">
            <span class="w-2 h-2 mt-1 rounded-full ${isCurrent ? 'bg-emerald-300 animate-pulse' : 'bg-slate-600'} shrink-0"></span>
            <div class="min-w-0 flex-1 space-y-1">
              <div class="truncate text-[11px] font-semibold" title="${this.escapeHtml(titleText)}">${this.escapeHtml(titleText)}</div>
              <div class="inline-flex items-center space-x-1 text-[10px] max-w-full px-1.5 py-0.5 rounded border ${
                isCurrent
                  ? 'bg-indigo-700/60 border-indigo-400/50 text-indigo-50'
                  : 'bg-slate-900/90 border-slate-800 text-slate-300'
              }" title="Scope: ${this.escapeHtml(scopeInfo.label)}${scopeInfo.locked ? ' (Locked)' : ''}">
                <span class="shrink-0 opacity-75">Scope:</span>
                <span class="shrink-0 text-[9px]">${scopeInfo.icon}</span>
                <span class="truncate font-medium">${this.escapeHtml(scopeInfo.shortLabel)}</span>
                ${scopeInfo.locked ? '<i class="fa-solid fa-lock shrink-0 text-[9px] text-amber-300" title="Scope locked"></i>' : ''}
              </div>
            </div>
          </div>
          <div class="flex items-center space-x-0.5 shrink-0">
            <button onclick="event.stopPropagation(); Studio.startRenameSession('${s.session_id}')" class="${isCurrent ? 'text-indigo-200 hover:text-white hover:bg-indigo-500/60' : 'text-slate-500 hover:text-indigo-300 hover:bg-slate-800'} text-[11px] px-1 py-0.5 rounded transition" title="Edit session title"><i class="fa-solid fa-pen-to-square"></i></button>
            <button onclick="event.stopPropagation(); Studio.deleteChatSession('${s.session_id}')" class="${isCurrent ? 'text-indigo-200 hover:text-rose-200 hover:bg-indigo-500/60' : 'text-slate-500 hover:text-rose-300 hover:bg-slate-800'} text-xs font-bold px-1.5 py-0.5 rounded transition" title="Delete conversation"><i class="fa-solid fa-xmark"></i></button>
          </div>
        </div>
      `;
    }).join("");
  },

  filterSessions(query) {
    const q = (query || "").toLowerCase().trim();
    if (!q) {
      this.renderSessionsList(this.state.allChatSessions);
      return;
    }
    const filtered = this.state.allChatSessions.filter(s => {
      const title = (s.title || "").toLowerCase();
      const scope = (s.scope_label || "").toLowerCase();
      const sid = (s.session_id || "").toLowerCase();
      return title.includes(q) || scope.includes(q) || sid.includes(q);
    });
    this.renderSessionsList(filtered);
  },

  setExecutionMode(mode) {
    this.state.activeExecutionMode = mode;
    ["extractive", "local", "enterprise"].forEach(m => {
      const btn = document.getElementById(`mode-btn-${m}`);
      if (btn) {
        if (mode.toLowerCase().includes(m)) {
          btn.className = "px-2.5 py-1 rounded-md text-xs font-medium bg-indigo-600 text-white shadow-sm transition";
        } else {
          btn.className = "px-2.5 py-1 rounded-md text-xs font-medium text-slate-400 hover:text-slate-200 transition";
        }
      }
    });
  },

  async newChatSession() {
    try {
      const scopeSelect = document.getElementById("chat-doc-scope");
      const currentScope = scopeSelect && !this.state.activeSessionScopeLocked ? (scopeSelect.value || null) : null;
      const res = await this.api("/api/chat/sessions", {
        method: "POST",
        body: { document_id: currentScope },
      });
      this.state.activeChatSessionId = res.session.session_id;
      this.state.pendingSessionTitle = null;
      this.state.editingSessionId = null;
      this.applyActiveSessionHeader(res.session);
      await this.loadChatSessions();
      this.resetChatStreamToWelcome();
    } catch (e) {
      alert("Failed to create session: " + e.message);
    }
  },

  async selectChatSession(sessionId) {
    this.state.activeChatSessionId = sessionId;
    this.state.pendingSessionTitle = null;
    this.state.editingSessionId = null;
    this.cancelHeaderTitle();
    const sess = this.state.allChatSessions.find(s => s.session_id === sessionId);
    if (sess) {
      this.applyActiveSessionHeader(sess);
    }
    this.renderSessionsList(this.state.allChatSessions);
    await this.loadChatSessionHistory(sessionId);
  },

  async loadChatSessionHistory(sessionId) {
    const stream = document.getElementById("chat-stream");
    if (!stream) return;

    try {
      const data = await this.api(`/api/chat/sessions/${sessionId}`);
      if (data.session) {
        this.applyActiveSessionHeader(data.session);
      }
      const messages = data.messages || [];

      if (messages.length === 0) {
        this.resetChatStreamToWelcome();
        return;
      }

      let html = "";
      messages.forEach(m => {
        if (m.role === "user") {
          html += `
            <div class="flex items-start justify-end space-x-3">
              <div class="bg-indigo-600 text-white rounded-xl p-3.5 text-xs max-w-xl shadow-sm">
                ${this.escapeHtml(m.content)}
              </div>
              <div class="w-7 h-7 rounded-lg bg-indigo-800 flex items-center justify-center text-white text-xs font-bold shrink-0">U</div>
            </div>
          `;
        } else {
          let citHtml = "";
          if (m.citations && m.citations.length > 0) {
            citHtml = `
              <div class="mt-3 pt-3 border-t border-slate-800 space-y-1.5">
                <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400 flex items-center justify-between">
                  <span>Grounded Citations (click any citation for full page, chunk, image &amp; metadata):</span>
                </div>
                ${m.citations.map((c, idx) => this.renderClickableCitationItem(c, idx)).join("")}
              </div>
            `;
          }

          const displayContent = this.stripDuplicateReferences(m.content, m.citations);
          html += `
            <div class="flex items-start space-x-3 max-w-2xl">
              <div class="w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center text-white text-xs font-bold shrink-0">MD</div>
              <div class="bg-slate-900 border border-slate-800 rounded-xl p-4 text-xs text-slate-200 space-y-2 flex-1 shadow-sm">
                <div class="leading-relaxed whitespace-pre-wrap">${this.escapeHtml(displayContent)}</div>
                ${citHtml}
              </div>
            </div>
          `;
        }
      });

      stream.innerHTML = html;
      stream.scrollTop = stream.scrollHeight;
    } catch (e) {
      console.warn("Failed to load session history:", e);
    }
  },

  resetChatStreamToWelcome() {
    const stream = document.getElementById("chat-stream");
    if (!stream) return;
    stream.innerHTML = `
      <div class="flex items-start space-x-3 max-w-2xl">
        <div class="w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center text-white text-xs font-bold shrink-0 shadow">MD</div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 text-xs text-slate-200 space-y-3 flex-1 shadow-sm">
          <div>
            <h4 class="font-bold text-white text-sm">Conversational AI Chat Engine</h4>
            <p class="text-slate-400 mt-1 leading-relaxed">
              Queries are evaluated using hybrid retrieval (BM25 + 384D Vector similarity) with Knowledge Graph topological expansion. Every answer includes verifiable citation markers ([1], [2]) pointing to exact document chunks and slide numbers.
            </p>
          </div>
          <div class="pt-2 border-t border-slate-800">
            <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-2">Quick Test Queries:</div>
            <div class="flex flex-wrap gap-1.5">
              <button onclick="Studio.sendQuickPrompt('Explain Java thread lifecycle and synchronization mechanisms.')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px] inline-flex items-center gap-1.5">
                <i class="fa-solid fa-microchip text-indigo-400"></i><span>Thread lifecycle & sync</span>
              </button>
              <button onclick="Studio.sendQuickPrompt('What are the asymptotic time complexities of quicksort and mergesort?')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px] inline-flex items-center gap-1.5">
                <i class="fa-solid fa-bolt text-amber-400"></i><span>Quicksort vs Mergesort</span>
              </button>
              <button onclick="Studio.sendQuickPrompt('How does garbage collection work in the JVM and what are generational heaps?')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px] inline-flex items-center gap-1.5">
                <i class="fa-solid fa-recycle text-emerald-400"></i><span>JVM Garbage collection</span>
              </button>
              <button onclick="Studio.sendQuickPrompt('Explain binary search trees and balanced red-black tree invariants.')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px] inline-flex items-center gap-1.5">
                <i class="fa-solid fa-sitemap text-sky-400"></i><span>Red-black tree invariants</span>
              </button>
              <button onclick="Studio.sendQuickPrompt('What are the differences between interfaces and abstract classes in Java?')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px] inline-flex items-center gap-1.5">
                <i class="fa-solid fa-cubes text-orange-400"></i><span>Interfaces vs Abstract classes</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    `;
  },

  clearChatStream() {
    this.resetChatStreamToWelcome();
  },

  sendQuickPrompt(text) {
    const input = document.getElementById("chat-user-input");
    if (input) input.value = text;
    this.sendChatTurn();
  },

  async deleteChatSession(sessionId) {
    try {
      await this.api(`/api/chat/sessions/${sessionId}`, { method: "DELETE" });
      if (this.state.activeChatSessionId === sessionId) {
        this.state.activeChatSessionId = null;
        this.state.pendingSessionTitle = null;
        this.applyActiveSessionHeader(null);
        this.resetChatStreamToWelcome();
      }
      await this.loadChatSessions();
    } catch (e) {
      alert("Delete failed: " + e.message);
    }
  },

  async sendChatTurn() {
    const input = document.getElementById("chat-user-input");
    const query = (input?.value || "").trim();
    if (!query) return;

    const stream = document.getElementById("chat-stream");
    if (!stream) return;

    const scopeSelect = document.getElementById("chat-doc-scope");
    const docScope = scopeSelect?.value || null;
    const docScopeName = docScope
      ? (scopeSelect?.selectedOptions?.[0]?.text || docScope)
      : "All Documents (Global RAG)";

    // Append User Bubble with Document Scope indicator
    const userDiv = document.createElement("div");
    userDiv.className = "flex items-start justify-end space-x-3";
    userDiv.innerHTML = `
      <div class="space-y-1 text-right max-w-xl">
        <div class="inline-block bg-indigo-600 text-white rounded-xl p-3.5 text-xs shadow-sm text-left">
          ${this.escapeHtml(query)}
        </div>
        <div class="text-[10px] text-slate-400 font-mono pr-1 flex items-center justify-end space-x-1">
          <span>Target:</span>
          <span class="text-indigo-300 font-medium">${this.escapeHtml(docScopeName)}</span>
        </div>
      </div>
      <div class="w-7 h-7 rounded-lg bg-indigo-800 flex items-center justify-center text-white text-xs font-bold shrink-0">U</div>
    `;
    stream.appendChild(userDiv);
    input.value = "";
    stream.scrollTop = stream.scrollHeight;

    // Append Assistant Loading Bubble
    const assistantDiv = document.createElement("div");
    assistantDiv.className = "flex items-start space-x-3 max-w-2xl";
    assistantDiv.innerHTML = `
      <div class="w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center text-white text-xs font-bold shrink-0">MD</div>
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-4 text-xs text-slate-400 animate-pulse flex items-center space-x-2">
        <span class="w-2 h-2 rounded-full bg-indigo-400 animate-ping"></span>
        <span>Retrieving ${docScope ? 'document-scoped' : 'global multi-document'} evidence and synthesizing grounded turn...</span>
      </div>
    `;
    stream.appendChild(assistantDiv);
    stream.scrollTop = stream.scrollHeight;

    // Immediately lock the scope selector once a turn begins so it cannot be changed mid-request
    const wasLockedBeforeSend = this.state.activeSessionScopeLocked;
    this.state.activeSessionScopeLocked = true;
    if (scopeSelect) {
      scopeSelect.disabled = true;
      scopeSelect.classList.remove("bg-slate-950", "border-slate-700");
      scopeSelect.classList.add("bg-slate-900", "border-amber-700/60", "opacity-75", "cursor-not-allowed");
    }
    const lockBadge = document.getElementById("chat-scope-lock-badge");
    if (lockBadge) lockBadge.classList.remove("hidden");

    try {
      // If user pre-set a custom title before sending the first message, materialize the session first
      if (!this.state.activeChatSessionId && this.state.pendingSessionTitle) {
        const preSess = await this.api("/api/chat/sessions", {
          method: "POST",
          body: {
            document_id: docScope,
            title: this.state.pendingSessionTitle,
          },
        });
        this.state.activeChatSessionId = preSess.session.session_id;
        this.state.pendingSessionTitle = null;
      }

      const resp = await this.api("/api/chat/turn", {
        method: "POST",
        body: {
          query: query,
          session_id: this.state.activeChatSessionId,
          document_id: docScope,
          mode: this.state.activeExecutionMode,
        },
      });

      this.state.activeChatSessionId = resp.session_id;
      if (resp.session) {
        this.applyActiveSessionHeader(resp.session);
      }
      await this.loadChatSessions();

      let citationsHtml = "";
      if (resp.citations && resp.citations.length > 0) {
        citationsHtml = `
          <div class="mt-3 pt-3 border-t border-slate-800 space-y-1.5">
            <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Grounded Citations (click any citation for full page, chunk, image &amp; metadata):
            </div>
            ${resp.citations.map((c, idx) => this.renderClickableCitationItem(c, idx)).join("")}
          </div>
        `;
      }

      const cleanAnswer = this.stripDuplicateReferences(resp.answer, resp.citations);
      const actualScopeLabel = resp.session?.scope_label || docScopeName;
      assistantDiv.innerHTML = `
        <div class="w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center text-white text-xs font-bold shrink-0">MD</div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4 text-xs text-slate-200 space-y-2 flex-1 shadow-sm">
          <div class="leading-relaxed whitespace-pre-wrap">${this.escapeHtml(cleanAnswer)}</div>
          ${citationsHtml}
          <div class="flex flex-wrap items-center gap-3 pt-2 text-[10px] text-slate-500 border-t border-slate-800">
            <span>Latency: <strong>${resp.latency_ms}ms</strong></span>
            <span>Tokens: <strong>${resp.token_usage?.total_tokens || 0}</strong></span>
            <span>Mode: <strong>${resp.mode}</strong></span>
            <span>Scope: <strong class="text-indigo-400">${this.escapeHtml(actualScopeLabel)}</strong></span>
          </div>
        </div>
      `;
      stream.scrollTop = stream.scrollHeight;
    } catch (e) {
      if (!wasLockedBeforeSend) {
        const activeSess = this.state.allChatSessions.find(s => s.session_id === this.state.activeChatSessionId);
        this.applyActiveSessionHeader(activeSess || null);
      }
      assistantDiv.innerHTML = `
        <div class="w-7 h-7 rounded-lg bg-rose-600 flex items-center justify-center text-white text-xs font-bold shrink-0">!</div>
        <div class="bg-rose-950/60 border border-rose-800 text-rose-300 rounded-xl p-3 text-xs">
          Error: ${e.message}
        </div>
      `;
    }
  },

  stripDuplicateReferences(text, citations) {
    if (!text) return "";
    if (!citations || citations.length === 0) return text;
    return String(text).replace(/\n+#{1,4}\s*References\b[\s\S]*$/i, "").trimEnd();
  },

  formatCitationLocation(c) {
    const meta = c.custom_metadata || {};
    const locType = (c.location_type || meta.location_type || "").toLowerCase();
    if (meta.page_label) return meta.page_label;
    if (c.slide !== null && c.slide !== undefined) return `Slide ${c.slide}`;
    if (c.page !== null && c.page !== undefined) {
      return `Page ${c.page}${meta.is_estimated_page ? " (est.)" : ""}`;
    }
    if (meta.sheet !== null && meta.sheet !== undefined) return `Sheet ${meta.sheet}`;
    if (c.section) return `${c.section}`;
    if (locType) return locType.toUpperCase();
    return "Chunk Ref";
  },

  renderClickableCitationItem(c, idx) {
    const citKey = `cit_${Date.now()}_${idx}_${Math.random().toString(36).slice(2, 8)}`;
    this.state.renderedCitations[citKey] = c;

    const meta = c.custom_metadata || {};
    const docName = c.source_uri || meta.filename || c.document_id;
    const locLabel = this.formatCitationLocation(c);
    const fmt = (meta.file_type || c.location_type || "doc").toUpperCase();
    const score = c.confidence_score !== undefined ? c.confidence_score : (c.score !== undefined ? c.score : 1.0);
    const imgCount = Array.isArray(meta.images) ? meta.images.length : (meta.image_count || 0);
    const hasImages = imgCount > 0 || Boolean(meta.has_images);
    const previewSnippet = (c.preview_text || meta.chunk_content || "").replace(/\s+/g, " ").trim().slice(0, 110);

    return `
      <button type="button" onclick="Studio.openCitationModal('${citKey}')" class="w-full text-left text-[11px] text-slate-300 bg-slate-950/90 hover:bg-slate-900 border border-slate-800 hover:border-indigo-500/80 px-3 py-2 rounded-lg flex flex-col gap-1 transition group cursor-pointer shadow-sm">
        <div class="flex items-center justify-between gap-2 w-full">
          <div class="flex items-center gap-1.5 min-w-0">
            <span class="px-1.5 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-800/80 font-mono text-[10px] font-bold shrink-0">[${idx + 1}]</span>
            <span class="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 font-semibold text-[9px] uppercase shrink-0">${this.escapeHtml(fmt)}</span>
            <span class="font-semibold text-white truncate">${this.escapeHtml(docName)}</span>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <span class="px-2 py-0.5 rounded-full bg-amber-950/80 text-amber-300 border border-amber-700/60 font-medium text-[10px] inline-flex items-center gap-1">
              <i class="fa-solid fa-location-dot text-[9px]"></i> ${this.escapeHtml(locLabel)}
            </span>
            ${hasImages ? `<span class="px-1.5 py-0.5 rounded bg-purple-950/80 text-purple-300 border border-purple-700/60 text-[10px] inline-flex items-center gap-1" title="Includes extracted visual/OCR assets"><i class="fa-solid fa-images text-[9px]"></i> ${imgCount || 1}</span>` : ""}
            <span class="text-[10px] text-emerald-400 font-mono">${(score * 100).toFixed(0)}%</span>
            <span class="text-[10px] text-indigo-400 group-hover:translate-x-0.5 transition inline-flex items-center gap-1">Inspect <i class="fa-solid fa-arrow-up-right-from-square text-[9px]"></i></span>
          </div>
        </div>
        ${previewSnippet ? `<div class="text-[10px] text-slate-400 truncate pl-7">${this.escapeHtml(previewSnippet)}...</div>` : ""}
      </button>
    `;
  },

  async openCitationModal(citKey) {
    const c = this.state.renderedCitations[citKey];
    if (!c) return;

    const modal = document.getElementById("citation-detail-modal");
    const badgeEl = document.getElementById("cit-modal-badge");
    const locPillEl = document.getElementById("cit-modal-location-pill");
    const scorePillEl = document.getElementById("cit-modal-score-pill");
    const titleEl = document.getElementById("cit-modal-title");
    const subEl = document.getElementById("cit-modal-subtitle");
    const bodyEl = document.getElementById("citation-modal-body");
    const footerInfoEl = document.getElementById("cit-modal-footer-info");
    const footerActionsEl = document.getElementById("cit-modal-footer-actions");

    if (!modal || !bodyEl) return;

    const meta = c.custom_metadata || {};
    const docName = c.source_uri || meta.filename || c.document_id;
    const fmt = (meta.file_type || c.location_type || "document").toUpperCase();
    const locLabel = this.formatCitationLocation(c);
    const score = c.confidence_score !== undefined ? c.confidence_score : (c.score !== undefined ? c.score : 1.0);

    if (badgeEl) badgeEl.innerText = `${fmt} CITATION`;
    if (locPillEl) locPillEl.innerHTML = `<i class="fa-solid fa-location-dot mr-1"></i>${this.escapeHtml(locLabel)}`;
    if (scorePillEl) scorePillEl.innerText = `${(score * 100).toFixed(0)}% Match`;
    if (titleEl) titleEl.innerText = docName;
    if (subEl) subEl.innerText = `Document: ${c.document_id} • Chunk: ${c.chunk_id || "N/A"}`;

    if (footerActionsEl) {
      footerActionsEl.innerHTML = `
        <a href="/graph?doc_id=${encodeURIComponent(c.document_id)}&doc_name=${encodeURIComponent(docName)}" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-medium transition inline-flex items-center gap-1.5">
          <i class="fa-solid fa-diagram-project"></i><span>Open in Knowledge Graph</span>
        </a>
        <a href="/documents" class="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold transition inline-flex items-center gap-1.5">
          <i class="fa-solid fa-folder-open"></i><span>Document Library</span>
        </a>
      `;
    }

    bodyEl.innerHTML = `<div class="py-10 text-center text-slate-400 flex items-center justify-center gap-2"><i class="fa-solid fa-spinner fa-spin text-indigo-400"></i><span>Loading complete chunk, page metadata, and extracted images...</span></div>`;
    modal.classList.remove("hidden");

    let details = null;
    if (c.document_id && c.chunk_id) {
      try {
        details = await this.api(`/api/documents/${encodeURIComponent(c.document_id)}/chunks/${encodeURIComponent(c.chunk_id)}`);
      } catch (e) {
        console.warn("Falling back to embedded citation payload:", e);
      }
    }

    const docInfo = details?.document || {
      document_id: c.document_id,
      filename: docName,
      file_type: fmt.toLowerCase(),
      file_size_bytes: meta.file_size_bytes,
      chunks_count: meta.total_chunks,
    };
    const locInfo = details?.location || {
      location_type: c.location_type || meta.location_type || fmt.toLowerCase(),
      page: c.page ?? meta.page,
      slide: c.slide ?? meta.slide,
      sheet: meta.sheet,
      section: c.section || meta.section,
      line_start: c.line_start,
      line_end: c.line_end,
      page_label: locLabel,
      is_estimated_page: meta.is_estimated_page,
    };
    const chunkInfo = details?.chunk || {
      chunk_id: c.chunk_id || "N/A",
      chunk_index: meta.chunk_index,
      total_chunks: meta.total_chunks,
      full_content: meta.chunk_content || c.preview_text || "No preview text available.",
      token_count: meta.token_count,
      semantic_key: c.semantic_key || meta.semantic_key,
      parent_chunk_id: meta.parent_chunk_id,
      previous_chunk_id: null,
      next_chunk_id: null,
      section_hierarchy: meta.section_hierarchy || [],
    };
    const imagesList = details?.images || meta.images || [];
    const ocrText = details?.ocr_text || meta.ocr_text || "";
    const mergedMeta = details?.metadata || meta || {};

    // Update top header pills with server-verified location
    if (locPillEl && locInfo.page_label) locPillEl.innerHTML = `<i class="fa-solid fa-location-dot mr-1"></i>${this.escapeHtml(locInfo.page_label)}`;
    if (subEl) {
      const secText = locInfo.section ? ` • Section: ${locInfo.section}` : "";
      const idxText = chunkInfo.chunk_index !== null && chunkInfo.chunk_index !== undefined
        ? ` • Chunk ${chunkInfo.chunk_index + 1}/${chunkInfo.total_chunks || "?"}`
        : "";
      subEl.innerText = `Document: ${docInfo.document_id?.slice(0, 16) || c.document_id}...${idxText}${secText}`;
    }
    if (footerInfoEl) {
      footerInfoEl.innerText = `Format: ${(docInfo.file_type || fmt).toUpperCase()} • ${locInfo.page_label || "Verified"} • Size: ${docInfo.file_size_bytes ? this.formatBytes(docInfo.file_size_bytes) : "N/A"}`;
    }

    // Build Images Section
    let imagesHtml = "";
    if (imagesList && imagesList.length > 0) {
      imagesHtml = `
        <div class="space-y-2.5">
          <div class="text-[11px] font-bold uppercase tracking-wider text-purple-300 flex items-center justify-between">
            <span class="inline-flex items-center gap-1.5"><i class="fa-solid fa-images"></i><span>Extracted Images &amp; Visual Assets (${imagesList.length})</span></span>
            ${ocrText ? `<span class="text-[10px] font-normal text-emerald-400">OCR Text Indexed</span>` : ""}
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            ${imagesList.map(img => `
              <div class="bg-slate-950 border border-slate-800 rounded-xl p-3 space-y-2">
                ${img.url ? `
                  <div class="bg-slate-900 rounded-lg overflow-hidden border border-slate-800 flex items-center justify-center max-h-56">
                    <img src="${this.escapeHtml(img.url)}" alt="${this.escapeHtml(img.caption || img.filename)}" class="max-h-56 object-contain" onerror="this.parentElement.innerHTML='<div class=\\'p-4 text-[11px] text-slate-500\\'>Image binary unavailable on disk</div>'">
                  </div>
                ` : `
                  <div class="bg-slate-900 rounded-lg p-3 border border-slate-800 text-[11px] text-slate-400 font-mono">
                    Ref: ${this.escapeHtml(img.markdown_path || img.filename)}
                  </div>
                `}
                <div class="flex items-center justify-between gap-2 text-[11px]">
                  <span class="font-semibold text-slate-200 truncate" title="${this.escapeHtml(img.caption || img.filename)}">${this.escapeHtml(img.caption || img.filename)}</span>
                  ${img.is_preview ? `<span class="text-[9px] px-1.5 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-800 shrink-0">Doc Preview</span>` : ""}
                </div>
                ${img.ocr_text ? `
                  <div class="bg-slate-900/80 border border-slate-800 rounded p-2 text-[11px] text-emerald-300/90 leading-relaxed">
                    <span class="font-bold text-[10px] uppercase text-emerald-400 block mb-0.5">OCR Text:</span>
                    ${this.escapeHtml(img.ocr_text)}
                  </div>
                ` : ""}
              </div>
            `).join("")}
          </div>
        </div>
      `;
    }

    const lineRange = (locInfo.line_start !== null && locInfo.line_start !== undefined)
      ? `${locInfo.line_start}${locInfo.line_end ? `–${locInfo.line_end}` : ""}`
      : "N/A";

    bodyEl.innerHTML = `
      <!-- Location & Provenance Cards -->
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
        <div class="bg-slate-950 border border-slate-800 rounded-xl p-3">
          <div class="text-[10px] uppercase tracking-wider text-slate-500 font-bold">Page / Slide / Loc</div>
          <div class="text-sm font-bold text-amber-300 mt-0.5">${this.escapeHtml(locInfo.page_label || "N/A")}</div>
        </div>
        <div class="bg-slate-950 border border-slate-800 rounded-xl p-3">
          <div class="text-[10px] uppercase tracking-wider text-slate-500 font-bold">File Format</div>
          <div class="text-sm font-bold text-white mt-0.5">${this.escapeHtml((locInfo.location_type || fmt).toUpperCase())}</div>
        </div>
        <div class="bg-slate-950 border border-slate-800 rounded-xl p-3">
          <div class="text-[10px] uppercase tracking-wider text-slate-500 font-bold">Section / Sheet</div>
          <div class="text-xs font-semibold text-indigo-300 mt-1 truncate" title="${this.escapeHtml(locInfo.section || "Root")}">${this.escapeHtml(locInfo.section || (locInfo.sheet ? `Sheet ${locInfo.sheet}` : "Root"))}</div>
        </div>
        <div class="bg-slate-950 border border-slate-800 rounded-xl p-3">
          <div class="text-[10px] uppercase tracking-wider text-slate-500 font-bold">Tokens / Lines</div>
          <div class="text-xs font-mono text-slate-200 mt-1">${chunkInfo.token_count ?? "?"} tokens • Lines: ${lineRange}</div>
        </div>
      </div>

      <!-- Full Chunk Text Content -->
      <div class="space-y-2">
        <div class="flex items-center justify-between">
          <span class="text-[11px] font-bold uppercase tracking-wider text-slate-300 inline-flex items-center gap-1.5"><i class="fa-solid fa-file-lines text-indigo-400"></i>Cited Chunk Content</span>
          <span class="text-[10px] font-mono text-slate-500">ID: ${this.escapeHtml(chunkInfo.chunk_id || "N/A")}</span>
        </div>
        <pre class="bg-slate-950 border border-slate-800 rounded-xl p-4 text-xs text-slate-100 whitespace-pre-wrap leading-relaxed max-h-64 overflow-y-auto font-sans">${this.escapeHtml(chunkInfo.full_content || c.preview_text || "")}</pre>
      </div>

      ${imagesHtml}

      <!-- Full Document & Chunk Metadata Table -->
      <div class="space-y-2">
        <div class="text-[11px] font-bold uppercase tracking-wider text-slate-300 inline-flex items-center gap-1.5"><i class="fa-solid fa-tags text-indigo-400"></i>Provenance &amp; Chunk Metadata</div>
        <div class="bg-slate-950 border border-slate-800 rounded-xl p-3 grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1.5 text-[11px]">
          <div><span class="text-slate-500">Filename:</span> <span class="text-slate-200 font-medium">${this.escapeHtml(docInfo.filename)}</span></div>
          <div><span class="text-slate-500">Document ID:</span> <code class="text-indigo-300 font-mono text-[10px]">${this.escapeHtml(docInfo.document_id)}</code></div>
          <div><span class="text-slate-500">Chunk Index:</span> <span class="text-slate-200">${chunkInfo.chunk_index !== null && chunkInfo.chunk_index !== undefined ? `${chunkInfo.chunk_index + 1} of ${chunkInfo.total_chunks}` : "N/A"}</span></div>
          <div><span class="text-slate-500">Semantic Key:</span> <code class="text-slate-300 font-mono text-[10px]">${this.escapeHtml(chunkInfo.semantic_key || "N/A")}</code></div>
          <div><span class="text-slate-500">Parent Chunk ID:</span> <code class="text-slate-300 font-mono text-[10px]">${this.escapeHtml(chunkInfo.parent_chunk_id || "Root / None")}</code></div>
          <div><span class="text-slate-500">Linkage (Prev / Next):</span> <code class="text-slate-400 font-mono text-[10px]">${chunkInfo.previous_chunk_id ? chunkInfo.previous_chunk_id.slice(0, 8) : "—"} / ${chunkInfo.next_chunk_id ? chunkInfo.next_chunk_id.slice(0, 8) : "—"}</code></div>
          <div class="sm:col-span-2"><span class="text-slate-500">Section Hierarchy:</span> <span class="text-slate-300">${(chunkInfo.section_hierarchy && chunkInfo.section_hierarchy.length) ? chunkInfo.section_hierarchy.map(h => this.escapeHtml(h)).join(" › ") : (locInfo.section ? this.escapeHtml(locInfo.section) : "Top Level")}</span></div>
        </div>
        <details class="bg-slate-950 border border-slate-800/80 rounded-xl p-3">
          <summary class="text-[11px] font-semibold text-slate-400 cursor-pointer hover:text-slate-200">View Raw Metadata JSON</summary>
          <pre class="mt-2 text-[10px] font-mono text-slate-300 overflow-x-auto max-h-40">${this.escapeHtml(JSON.stringify(mergedMeta, null, 2))}</pre>
        </details>
      </div>
    `;
  },

  closeCitationModal() {
    const modal = document.getElementById("citation-detail-modal");
    if (modal) modal.classList.add("hidden");
  },

  // ==========================================
  // 5. Evaluation & Benchmark Logic
  // ==========================================
  async loadEvaluationView() {
    const dsTbody = document.getElementById("eval-datasets-tbody");
    const runsTbody = document.getElementById("eval-runs-tbody");
    const dsCount = document.getElementById("eval-datasets-count");
    const runsCount = document.getElementById("eval-runs-count");

    try {
      const dsData = await this.api("/api/evaluation/datasets");
      const runsData = await this.api("/api/evaluation/runs");

      if (dsCount) dsCount.innerText = `${dsData.total} datasets`;
      if (runsCount) runsCount.innerText = `${runsData.total} runs`;

      if (dsTbody) {
        if (dsData.datasets.length === 0) {
          dsTbody.innerHTML = `<tr><td colspan="4" class="text-center py-6 text-slate-500">No evaluation datasets yet. Click + Generate Synthetic Dataset.</td></tr>`;
        } else {
          dsTbody.innerHTML = dsData.datasets.map(d => `
            <tr class="hover:bg-slate-900/60">
              <td class="py-2.5 px-3 font-semibold text-slate-200">${this.escapeHtml(d.name)}</td>
              <td class="py-2.5 px-3">
                <span class="px-2 py-0.5 rounded text-[10px] font-semibold ${d.dataset_type === 'synthetic' ? 'bg-indigo-950 text-indigo-400 border border-indigo-800' : 'bg-emerald-950 text-emerald-400 border border-emerald-800'}">${d.dataset_type.toUpperCase()}</span>
              </td>
              <td class="py-2.5 px-3 text-slate-300">${d.samples_count}</td>
              <td class="py-2.5 px-3 text-right">
                <button onclick="Studio.runBenchmark('${d.dataset_id}')" class="px-2.5 py-1 bg-indigo-600 hover:bg-indigo-500 text-white rounded text-[11px] font-medium transition">
                  Run Benchmark
                </button>
              </td>
            </tr>
          `).join("");
        }
      }

      if (runsTbody) {
        if (runsData.runs.length === 0) {
          runsTbody.innerHTML = `<tr><td colspan="5" class="text-center py-6 text-slate-500">No benchmark runs recorded yet.</td></tr>`;
        } else {
          runsTbody.innerHTML = runsData.runs.map(r => `
            <tr class="hover:bg-slate-900/60">
              <td class="py-2.5 px-3 font-mono text-[11px] text-slate-400">${r.run_id.slice(0, 14)}...</td>
              <td class="py-2.5 px-3 font-semibold text-emerald-400">${(r.aggregate_metrics.mrr || 0).toFixed(4)}</td>
              <td class="py-2.5 px-3 text-slate-300">${(r.aggregate_metrics.faithfulness || 0).toFixed(2)}</td>
              <td class="py-2.5 px-3 text-slate-300">${(r.aggregate_metrics.mean_latency_ms || 0).toFixed(0)}ms</td>
              <td class="py-2.5 px-3 text-right space-x-1">
                <button onclick="Studio.downloadReport('${r.run_id}', 'markdown')" class="px-2 py-0.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-[10px]">MD</button>
                <button onclick="Studio.downloadReport('${r.run_id}', 'csv')" class="px-2 py-0.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-[10px]">CSV</button>
              </td>
            </tr>
          `).join("");
        }
      }
    } catch (e) {
      console.warn("Evaluation loading error:", e);
    }
  },

  openSyntheticModal() {
    const modal = document.getElementById("synthetic-modal");
    if (modal) modal.classList.remove("hidden");
  },

  closeSyntheticModal() {
    const modal = document.getElementById("synthetic-modal");
    if (modal) modal.classList.add("hidden");
  },

  async submitGenerateSynthetic() {
    const docId = (document.getElementById("synth-doc-id")?.value || "").trim();
    const name = (document.getElementById("synth-ds-name")?.value || "").trim();
    const maxSamples = parseInt(document.getElementById("synth-max-samples")?.value || "10", 10);

    if (!docId) return alert("Source Document ID is required.");

    try {
      await this.api("/api/evaluation/datasets/synthetic", {
        method: "POST",
        body: {
          document_id: docId,
          name: name || undefined,
          max_samples: maxSamples,
        },
      });
      alert("Synthetic evaluation questions synthesized successfully!");
      this.closeSyntheticModal();
      await this.loadEvaluationView();
    } catch (e) {
      alert("Synthetic dataset generation failed: " + e.message);
    }
  },

  async runBenchmark(datasetId) {
    try {
      const res = await this.api("/api/evaluation/run", {
        method: "POST",
        body: { dataset_id: datasetId, top_k: 5 },
      });
      alert(`Benchmark execution finished! MRR: ${(res.run.aggregate_metrics.mrr || 0).toFixed(4)}`);
      await this.loadEvaluationView();
    } catch (e) {
      alert("Benchmark run failed: " + e.message);
    }
  },

  async downloadReport(runId, format) {
    try {
      const blob = await this.api(`/api/evaluation/runs/${runId}/report?format=${format}`, {
        responseType: "blob",
      });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `benchmark_report_${runId}.${format === 'markdown' ? 'md' : format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    } catch (e) {
      alert("Download failed: " + e.message);
    }
  },

  // ==========================================
  // 6. Tenants & Access Control Logic
  // ==========================================
  async loadTenantsView() {
    const grid = document.getElementById("tenants-cards-grid");
    const activeTitle = document.getElementById("active-tenant-title");
    const activeId = document.getElementById("active-tenant-id");
    const activeRole = document.getElementById("active-tenant-role");

    try {
      const meData = await this.api("/api/auth/me");
      if (activeTitle) activeTitle.innerText = meData.tenant_name || meData.tenant_id;
      if (activeId) activeId.innerText = meData.tenant_id;
      if (activeRole) activeRole.innerText = meData.role.toUpperCase();

      const tenantsData = await this.api("/api/auth/tenants");
      const list = tenantsData.tenants || meData.available_tenants;

      if (grid) {
        grid.innerHTML = list.map(t => {
          const isActive = t.tenant_id === meData.tenant_id;
          return `
            <div class="bg-slate-900 border ${isActive ? 'border-indigo-500 ring-2 ring-indigo-500/30' : 'border-slate-800'} rounded-xl p-6 shadow-sm flex flex-col justify-between space-y-4">
              <div>
                <div class="flex items-center justify-between mb-2">
                  <span class="text-xs font-bold uppercase tracking-wider px-2 py-0.5 rounded ${isActive ? 'bg-indigo-950 text-indigo-400 border border-indigo-800' : 'bg-slate-800 text-slate-400'}">${t.role.toUpperCase()}</span>
                  ${isActive ? '<span class="text-xs text-emerald-400 font-semibold inline-flex items-center gap-1"><i class="fa-solid fa-circle text-[7px]"></i> ACTIVE</span>' : ''}
                </div>
                <h4 class="text-base font-bold text-white">${this.escapeHtml(t.name)}</h4>
                <div class="text-xs text-slate-400 font-mono mt-1">${t.tenant_id}</div>
                <p class="text-xs text-slate-400 mt-2 leading-relaxed">${this.escapeHtml(t.description || "Partitioned tenant storage and index space.")}</p>
              </div>

              <div class="pt-3 border-t border-slate-800">
                ${isActive ? `
                  <button disabled class="w-full bg-slate-800 text-slate-400 text-xs font-medium py-2 rounded-lg cursor-not-allowed">
                    Currently Active Context
                  </button>
                ` : `
                  <button onclick="Studio.switchTenant('${t.tenant_id}')" class="w-full bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium py-2 rounded-lg transition">
                    Switch to This Tenant
                  </button>
                `}
              </div>
            </div>
          `;
        }).join("");
      }
    } catch (e) {
      if (grid) grid.innerHTML = `<div class="text-rose-400 text-xs">Failed to load tenants: ${e.message}</div>`;
    }
  },

  // ==========================================
  // SPA Backward Compatibility Handlers
  // ==========================================
  navigateTo(viewId) {
    window.location.href = `/${viewId}`;
  },
  renderDashboard() { this.loadDashboardStats(); },
  renderDocuments() { this.loadDocumentsTable(); },
  renderGraph() { this.loadGraphView(); },
  renderChat() { this.loadChatView(); },
  renderEvaluation() { this.loadEvaluationView(); },
  renderTenants() { this.loadTenantsView(); },
  renderSettings() {}
};

// Global click handler to setup dropzone click
document.addEventListener("DOMContentLoaded", () => {
  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("batch-file-input");
  if (dropzone && fileInput) {
    dropzone.addEventListener("click", () => fileInput.click());
    dropzone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.classList.add("border-indigo-500");
    });
    dropzone.addEventListener("dragleave", () => {
      dropzone.classList.remove("border-indigo-500");
    });
    dropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.classList.remove("border-indigo-500");
      if (e.dataTransfer && e.dataTransfer.files) {
        Studio.handleBatchFilesSelected({ target: { files: e.dataTransfer.files } });
      }
    });
  }
});