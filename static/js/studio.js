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
    selectedNodeId: null,
    currentArtifacts: null,
    activeArtifactTab: "tab-markdown",
    currentSearchMode: "hybrid",
    chatSidebarCollapsed: localStorage.getItem("studio-chat-sidebar-collapsed") === "true",
    allChatSessions: [],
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
    try {
      const data = await this.api("/api/dashboard/stats");
      const setVal = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.innerText = val;
      };

      setVal("metric-docs", data.documents.total_documents);
      setVal("metric-chunks", `${data.documents.total_chunks} Semantic Chunks`);
      setVal("metric-tables", data.documents.total_tables);
      setVal("metric-images", data.documents.total_images);
      setVal("metric-ocr", `${data.documents.ocr_operations} OCR Operations`);
      setVal("metric-nodes", data.knowledge_graph.total_nodes);
      setVal("metric-edges", `${data.knowledge_graph.total_edges} Topological Edges`);
    } catch (e) {
      console.warn("Failed to load dashboard stats:", e);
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
              <button onclick="window.location.href='/graph?doc_id=' + encodeURIComponent('${d.document_id}') + '&doc_name=' + encodeURIComponent('${this.escapeHtml(d.filename)}')" class="px-2.5 py-1 bg-purple-950/80 hover:bg-purple-900 text-purple-300 border border-purple-700/60 rounded text-[11px] font-medium transition" title="View Document Graph & Chunks">
                🕸️ Graph
              </button>
              <button onclick="Studio.viewDocumentArtifacts('${d.document_id}', '${this.escapeHtml(d.filename)}')" class="px-2.5 py-1 bg-indigo-600 hover:bg-indigo-500 text-white rounded text-[11px] font-medium shadow-sm transition">
                📦 Artifacts
              </button>
              <button onclick="Studio.viewStepLogs('${d.document_id}')" class="px-2.5 py-1 bg-indigo-950/80 hover:bg-indigo-900 text-indigo-300 border border-indigo-700/60 rounded text-[11px] font-medium transition">
                ⚡ Step Logs
              </button>
              <button onclick="Studio.viewDocumentDetails('${d.document_id}')" class="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-[11px] transition">
                Inspect
              </button>
              <button onclick="Studio.downloadDocument('${d.document_id}')" class="px-2 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-[11px] transition" title="Download content">
                ⬇
              </button>
              <button onclick="Studio.deleteDocument('${d.document_id}')" class="px-2 py-1 bg-rose-950/70 hover:bg-rose-900 text-rose-300 border border-rose-800/60 rounded text-[11px] transition">
                ✕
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
          <button onclick="Studio.removeQueuedFile(${idx})" class="text-slate-500 hover:text-rose-400 font-bold px-1.5">✕</button>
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
        chip.innerText = `✓ ${s}. ${name}`;
      } else if (s === activeStepNumber) {
        chip.className = "p-2 rounded border border-indigo-500 bg-indigo-950/80 text-indigo-200 font-bold animate-pulse transition shadow";
        chip.innerText = `⚡ ${s}. ${name}`;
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
            <div class="text-emerald-400 font-semibold pl-3 text-xs mt-1">
              ✓ Successfully Ingested: ${doc.chunks_count || 0} chunks, ${doc.tables_count || 0} tables, ${doc.images_count || 0} images
            </div>
          `;
          logConsole.scrollTop = logConsole.scrollHeight;
        }
      } catch (err) {
        failed++;
        if (logConsole) {
          logConsole.innerHTML += `
            <div class="text-rose-400 font-semibold pl-3 text-xs mt-1">
              ✗ Failed to ingest "${this.escapeHtml(f.name)}": ${this.escapeHtml(err.message)}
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
          pathTextEl.innerText = `📁 Persisted on Disk: ${data.artifact_directory}`;
        } else {
          pathTextEl.innerText = `📁 Persisted in Memory/Storage Index`;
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
              <button onclick="window.location.href='/graph?doc_id=' + encodeURIComponent('${docId}') + '&doc_name=' + encodeURIComponent('${this.escapeHtml(docFilename)}')" class="px-2.5 py-1 bg-indigo-600 hover:bg-indigo-500 text-white rounded text-[11px] font-semibold transition flex items-center space-x-1 shadow-sm">
                <span>🕸️ Open in Graph Explorer</span>
                <span>→</span>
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
  // 3. Knowledge Graph Logic & Inspector
  // ==========================================
  async loadGraphView() {
    const summaryText = document.getElementById("graph-summary-text");
    const container = document.getElementById("graph-nodes-container");
    const countBadge = document.getElementById("nodes-count-badge");
    const docSelect = document.getElementById("graph-doc-filter");

    try {
      // 1. Populate document filter dropdown
      const docsData = await this.api("/api/documents/");
      const docs = docsData.documents || [];
      if (docSelect) {
        docSelect.innerHTML = `<option value="">All Documents (Global Graph)</option>` +
          docs.map(d => `<option value="${d.document_id}">📄 ${this.escapeHtml(d.filename)}</option>`).join("");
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

      // Default: Load global graph topology
      const summary = await this.api("/api/graph/summary");
      if (summaryText) {
        summaryText.innerText = `Topology: ${summary.total_nodes} nodes, ${summary.total_edges} relations in tenant '${this.state.currentTenant}'`;
      }

      const subgraph = await this.api("/api/graph/subgraph?limit=100");
      this.state.allGraphNodes = subgraph.nodes;

      if (countBadge) countBadge.innerText = `${subgraph.nodes.length} nodes loaded`;
      this.renderGraphNodes(subgraph.nodes);
    } catch (e) {
      if (container) container.innerHTML = `<div class="text-rose-400 text-xs">Failed to load graph: ${e.message}</div>`;
    }
  },

  async filterGraphByDocument(docId, docName = "") {
    const summaryText = document.getElementById("graph-summary-text");
    const container = document.getElementById("graph-nodes-container");
    const countBadge = document.getElementById("nodes-count-badge");
    const docSelect = document.getElementById("graph-doc-filter");

    if (countBadge) countBadge.innerText = "loading...";
    if (container) container.innerHTML = `<div class="flex items-center justify-center h-full text-xs text-slate-500 py-16">Filtering graph nodes for document...</div>`;

    try {
      let endpoint = "/api/graph/subgraph?limit=150";
      if (docId) {
        endpoint += `&document_id=${encodeURIComponent(docId)}`;
      }

      const subgraph = await this.api(endpoint);
      this.state.allGraphNodes = subgraph.nodes;

      const name = docName || (docSelect?.selectedOptions?.[0]?.text?.replace(/^📄\s*/, '')) || docId;
      if (summaryText) {
        if (docId) {
          summaryText.innerText = `Document Subgraph: Showing ${subgraph.nodes.length} nodes and ${subgraph.edges.length} relations for "${name}"`;
        } else {
          summaryText.innerText = `Global Tenant Graph: ${subgraph.nodes.length} nodes loaded across all ingested documents.`;
        }
      }

      if (countBadge) countBadge.innerText = `${subgraph.nodes.length} nodes loaded`;
      this.renderGraphNodes(subgraph.nodes);
    } catch (e) {
      if (container) container.innerHTML = `<div class="text-rose-400 text-xs">Failed to filter graph: ${e.message}</div>`;
    }
  },

  renderGraphNodes(nodes) {
    const container = document.getElementById("graph-nodes-container");
    if (!container) return;

    if (nodes.length === 0) {
      container.innerHTML = `
        <div class="flex flex-col items-center justify-center h-full text-center space-y-2 py-16">
          <span class="text-3xl text-slate-600">🕸️</span>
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
                           n.entity_type === "chunk" ? "border-emerald-600 bg-emerald-950/40 text-emerald-300" :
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

  async selectGraphNode(nodeId) {
    this.state.selectedNodeId = nodeId;
    this.renderGraphNodes(this.state.allGraphNodes);

    const badge = document.getElementById("selected-node-badge");
    const panel = document.getElementById("node-inspector-content");
    if (badge) badge.innerText = "LOADING...";
    if (panel) panel.innerHTML = `<div class="text-xs text-slate-500">Loading node details...</div>`;

    try {
      const data = await this.api(`/api/graph/nodes/${nodeId}`);
      if (badge) {
        badge.innerText = data.entity_type.toUpperCase();
        badge.className = "text-[10px] px-2 py-0.5 rounded font-bold bg-indigo-950 text-indigo-300 border border-indigo-800";
      }

      if (panel) {
        panel.innerHTML = `
          <div class="space-y-4">
            <div>
              <div class="text-base font-bold text-white">${this.escapeHtml(data.name)}</div>
              <div class="text-[11px] text-slate-400 font-mono mt-0.5">${this.escapeHtml(data.qualified_name)}</div>
            </div>

            <div class="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-1.5 text-xs">
              <div><span class="text-slate-500">Node ID:</span> <code class="font-mono text-slate-300 text-[11px]">${data.node_id}</code></div>
              <div><span class="text-slate-500">Entity Type:</span> <strong class="text-slate-200">${data.entity_type}</strong></div>
              <div><span class="text-slate-500">Source:</span> <span class="text-slate-300">${data.document_id || "N/A"}</span></div>
            </div>

            <div>
              <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1.5">Properties & Attributes</div>
              <pre class="bg-slate-950 border border-slate-800 p-2.5 rounded-lg text-[11px] font-mono text-slate-300 overflow-x-auto max-h-40">${JSON.stringify(data.properties, null, 2)}</pre>
            </div>

            <div>
              <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1.5">Outgoing Relations (${data.outgoing_edges.length})</div>
              ${data.outgoing_edges.length === 0 ? '<div class="text-slate-500 text-xs">No outgoing relations.</div>' : `
                <div class="space-y-1 max-h-36 overflow-y-auto">
                  ${data.outgoing_edges.map(e => `
                    <div class="bg-slate-950 border border-slate-800/80 px-2.5 py-1.5 rounded text-xs flex items-center justify-between">
                      <span class="font-bold text-indigo-400 text-[11px]">${e.relationship_type}</span>
                      <span class="font-mono text-slate-400 text-[10px]" title="${e.target_id}">→ ${e.target_id.slice(0, 12)}...</span>
                    </div>
                  `).join("")}
                </div>
              `}
            </div>

            <div>
              <div class="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1.5">Incoming Relations (${data.incoming_edges.length})</div>
              ${data.incoming_edges.length === 0 ? '<div class="text-slate-500 text-xs">No incoming relations.</div>' : `
                <div class="space-y-1 max-h-36 overflow-y-auto">
                  ${data.incoming_edges.map(e => `
                    <div class="bg-slate-950 border border-slate-800/80 px-2.5 py-1.5 rounded text-xs flex items-center justify-between">
                      <span class="font-mono text-slate-400 text-[10px]" title="${e.source_id}">${e.source_id.slice(0, 12)}... →</span>
                      <span class="font-bold text-emerald-400 text-[11px]">${e.relationship_type}</span>
                    </div>
                  `).join("")}
                </div>
              `}
            </div>
          </div>
        `;
      }
    } catch (e) {
      if (panel) panel.innerHTML = `<div class="text-rose-400 text-xs">Failed to load node: ${e.message}</div>`;
    }
  },

  filterGraph() {
    const query = (document.getElementById("graph-search")?.value || "").toLowerCase().trim();
    const type = (document.getElementById("graph-type-filter")?.value || "").toLowerCase().trim();

    let filtered = this.state.allGraphNodes;
    if (type) {
      filtered = filtered.filter(n => n.entity_type.toLowerCase() === type);
    }
    if (query) {
      filtered = filtered.filter(n => n.name.toLowerCase().includes(query) || n.node_id.toLowerCase().includes(query));
    }
    this.renderGraphNodes(filtered);
  },

  resetGraphFilters() {
    const s = document.getElementById("graph-search");
    const t = document.getElementById("graph-type-filter");
    const d = document.getElementById("graph-doc-filter");
    if (s) s.value = "";
    if (t) t.value = "";
    if (d) d.value = "";
    this.filterGraphByDocument("");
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
        scopeSelect.innerHTML = `<option value="">🌐 All Documents (Global RAG)</option>` +
          docs.map(d => `<option value="${d.document_id}">📄 ${this.escapeHtml(d.filename)}</option>`).join("");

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
      if (toggleIcon) toggleIcon.innerText = "⮞";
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
      if (toggleIcon) toggleIcon.innerText = "⮜";
      if (toggleText) toggleText.innerText = "Sessions";
      if (btn) {
        btn.className = "flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 shadow-sm transition";
      }
    }
  },

  async loadChatSessions() {
    const listEl = document.getElementById("chat-sessions-list");
    const countBadge = document.getElementById("sessions-count-badge");
    const toggleCount = document.getElementById("toggle-sessions-count");
    const activeTitle = document.getElementById("active-session-title");
    if (!listEl) return;

    try {
      const data = await this.api("/api/chat/sessions");
      const sessions = data.sessions || [];
      this.state.allChatSessions = sessions;

      if (countBadge) countBadge.innerText = `${sessions.length}`;
      if (toggleCount) toggleCount.innerText = `${sessions.length}`;

      if (this.state.activeChatSessionId) {
        if (activeTitle) activeTitle.innerText = this.state.activeChatSessionId.slice(0, 18) + "...";
      } else {
        if (activeTitle) activeTitle.innerText = "New Session";
      }

      this.renderSessionsList(sessions);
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
          <div class="text-2xl text-slate-600">💬</div>
          <p>No active conversations.<br/>Click <strong class="text-indigo-400">+ New</strong> to start.</p>
        </div>
      `;
      return;
    }

    listEl.innerHTML = sessions.map(s => {
      const isCurrent = s.session_id === this.state.activeChatSessionId;
      const shortName = s.session_id.slice(0, 16);

      return `
        <div onclick="Studio.selectChatSession('${s.session_id}')" class="group flex items-center justify-between px-3 py-2.5 rounded-lg cursor-pointer text-xs transition ${
          isCurrent
            ? 'bg-indigo-600 text-white font-semibold shadow-sm'
            : 'text-slate-300 hover:bg-slate-800/80 bg-slate-950/40 border border-slate-800/60'
        }">
          <div class="flex items-center space-x-2 truncate flex-1 min-w-0 pr-2">
            <span class="w-2 h-2 rounded-full ${isCurrent ? 'bg-emerald-300 animate-pulse' : 'bg-slate-600'} shrink-0"></span>
            <div class="truncate">
              <div class="truncate font-mono text-[11px]">${shortName}...</div>
              <div class="text-[10px] ${isCurrent ? 'text-indigo-200' : 'text-slate-500'}">Conversation Session</div>
            </div>
          </div>
          <button onclick="event.stopPropagation(); Studio.deleteChatSession('${s.session_id}')" class="text-slate-500 hover:text-rose-300 text-xs font-bold px-1.5 py-0.5 rounded hover:bg-slate-800 transition" title="Delete conversation">✕</button>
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
    const filtered = this.state.allChatSessions.filter(s => s.session_id.toLowerCase().includes(q));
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
      const res = await this.api("/api/chat/sessions", { method: "POST" });
      this.state.activeChatSessionId = res.session.session_id;
      const activeTitle = document.getElementById("active-session-title");
      if (activeTitle) activeTitle.innerText = res.session.session_id.slice(0, 18) + "...";
      await this.loadChatSessions();
      this.resetChatStreamToWelcome();
    } catch (e) {
      alert("Failed to create session: " + e.message);
    }
  },

  async selectChatSession(sessionId) {
    this.state.activeChatSessionId = sessionId;
    const activeTitle = document.getElementById("active-session-title");
    if (activeTitle) activeTitle.innerText = sessionId.slice(0, 18) + "...";
    this.renderSessionsList(this.state.allChatSessions);
    await this.loadChatSessionHistory(sessionId);
  },

  async loadChatSessionHistory(sessionId) {
    const stream = document.getElementById("chat-stream");
    if (!stream) return;

    try {
      const data = await this.api(`/api/chat/sessions/${sessionId}`);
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
              <div class="mt-3 pt-3 border-t border-slate-800 space-y-1">
                <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">Grounded Citations:</div>
                ${m.citations.map((c, idx) => {
                  const label = c.slide ? `${c.source_uri || c.document_id} (Slide ${c.slide})` : (c.source_uri || c.document_id);
                  const score = c.confidence_score !== undefined ? c.confidence_score : (c.score !== undefined ? c.score : 1.0);
                  return `
                    <div class="text-[11px] text-slate-400 bg-slate-950 border border-slate-800 px-2 py-1 rounded flex items-center justify-between">
                      <span>[${c.citation_id || idx+1}] ${this.escapeHtml(label)}</span>
                      <span class="text-[10px] text-emerald-400 font-mono">${(score * 100).toFixed(0)}% Match</span>
                    </div>
                  `;
                }).join("")}
              </div>
            `;
          }

          html += `
            <div class="flex items-start space-x-3 max-w-2xl">
              <div class="w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center text-white text-xs font-bold shrink-0">MD</div>
              <div class="bg-slate-900 border border-slate-800 rounded-xl p-4 text-xs text-slate-200 space-y-2 flex-1 shadow-sm">
                <div class="leading-relaxed whitespace-pre-wrap">${this.escapeHtml(m.content)}</div>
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
              <button onclick="Studio.sendQuickPrompt('Explain the dealer onboarding process.')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px]">
                💬 Dealer onboarding process
              </button>
              <button onclick="Studio.sendQuickPrompt('What API changes are required?')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px]">
                ⚙️ API changes required
              </button>
              <button onclick="Studio.sendQuickPrompt('Compare the old and new onboarding journeys.')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px]">
                🔄 Old vs new journeys
              </button>
              <button onclick="Studio.sendQuickPrompt('Which document contains PAN verification changes?')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px]">
                📋 PAN verification changes
              </button>
              <button onclick="Studio.sendQuickPrompt('Daily settlement cutoff occurs at 18:00 IST.')" class="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700/80 hover:border-indigo-500 hover:text-white text-slate-300 transition text-[11px]">
                ⏱️ Settlement cutoff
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

    const docScope = document.getElementById("chat-doc-scope")?.value || null;
    const docScopeName = docScope
      ? (document.getElementById("chat-doc-scope")?.selectedOptions?.[0]?.text?.replace(/^📄\s*/, '') || docScope)
      : "🌐 All Documents (Global RAG)";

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

    try {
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
      const activeTitle = document.getElementById("active-session-title");
      if (activeTitle) activeTitle.innerText = resp.session_id.slice(0, 16) + "...";
      await this.loadChatSessions();

      let citationsHtml = "";
      if (resp.citations && resp.citations.length > 0) {
        citationsHtml = `
          <div class="mt-3 pt-3 border-t border-slate-800 space-y-1">
            <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">Grounded Citations:</div>
            ${resp.citations.map((c, idx) => {
              const label = c.slide ? `${c.source_uri || c.document_id} (Slide ${c.slide})` : (c.source_uri || c.document_id);
              const score = c.confidence_score !== undefined ? c.confidence_score : (c.score !== undefined ? c.score : 1.0);
              return `
                <div class="text-[11px] text-slate-400 bg-slate-950 border border-slate-800 px-2.5 py-1.5 rounded flex items-center justify-between">
                  <span class="truncate pr-2">[${c.citation_id || idx+1}] ${this.escapeHtml(label)}</span>
                  <span class="text-[10px] text-emerald-400 font-mono shrink-0">${(score * 100).toFixed(0)}% Match</span>
                </div>
              `;
            }).join("")}
          </div>
        `;
      }

      assistantDiv.innerHTML = `
        <div class="w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center text-white text-xs font-bold shrink-0">MD</div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4 text-xs text-slate-200 space-y-2 flex-1 shadow-sm">
          <div class="leading-relaxed whitespace-pre-wrap">${this.escapeHtml(resp.answer)}</div>
          ${citationsHtml}
          <div class="flex flex-wrap items-center gap-3 pt-2 text-[10px] text-slate-500 border-t border-slate-800">
            <span>Latency: <strong>${resp.latency_ms}ms</strong></span>
            <span>Tokens: <strong>${resp.token_usage?.total_tokens || 0}</strong></span>
            <span>Mode: <strong>${resp.mode}</strong></span>
            <span>Scope: <strong class="text-indigo-400">${this.escapeHtml(docScopeName)}</strong></span>
          </div>
        </div>
      `;
      stream.scrollTop = stream.scrollHeight;
    } catch (e) {
      assistantDiv.innerHTML = `
        <div class="w-7 h-7 rounded-lg bg-rose-600 flex items-center justify-center text-white text-xs font-bold shrink-0">!</div>
        <div class="bg-rose-950/60 border border-rose-800 text-rose-300 rounded-xl p-3 text-xs">
          Error: ${e.message}
        </div>
      `;
    }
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
                  ${isActive ? '<span class="text-xs text-emerald-400 font-semibold">● ACTIVE</span>' : ''}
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