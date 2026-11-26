/**
 * Enterprise MD Studio - Single Page Application Client
 * Pure JavaScript, Zero External Runtime Dependencies.
 */

const Studio = {
  state: {
    currentTenant: "tenant-enterprise",
    currentTheme: localStorage.getItem("studio-theme") || "dark",
    activeView: "dashboard",
    activeChatSessionId: null,
    activeExecutionMode: "EXTRACTIVE",
    userRole: "admin",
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

  async init() {
    this.applyTheme(this.state.currentTheme);
    this.bindEvents();
    await this.fetchSessionInfo();
    this.navigateTo(this.state.activeView);
  },

  applyTheme(theme) {
    this.state.currentTheme = theme;
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("studio-theme", theme);
    const btn = document.getElementById("theme-toggle-btn");
    if (btn) btn.innerHTML = theme === "dark" ? "☀️ Light" : "🌙 Dark";
  },

  toggleTheme() {
    const next = this.state.currentTheme === "dark" ? "light" : "dark";
    this.applyTheme(next);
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
      if (select) {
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
      this.navigateTo(this.state.activeView);
    } catch (e) {
      alert("Failed to switch tenant: " + e.message);
    }
  },

  bindEvents() {
    // Navigation items
    document.querySelectorAll(".nav-item").forEach(item => {
      item.addEventListener("click", () => {
        const view = item.getAttribute("data-view");
        if (view) this.navigateTo(view);
      });
    });

    // Theme toggle
    const themeBtn = document.getElementById("theme-toggle-btn");
    if (themeBtn) themeBtn.addEventListener("click", () => this.toggleTheme());

    // Tenant switcher
    const tenantSelect = document.getElementById("tenant-select");
    if (tenantSelect) {
      tenantSelect.addEventListener("change", (e) => this.switchTenant(e.target.value));
    }
  },

  navigateTo(viewId) {
    this.state.activeView = viewId;
    document.querySelectorAll(".nav-item").forEach(el => {
      el.classList.toggle("active", el.getAttribute("data-view") === viewId);
    });
    document.querySelectorAll(".view-container").forEach(el => {
      el.classList.toggle("active", el.id === `view-${viewId}`);
    });

    const titleEl = document.getElementById("current-view-title");
    if (titleEl) {
      titleEl.innerText = viewId.charAt(0).toUpperCase() + viewId.slice(1).replace("-", " ");
    }

    // Trigger renderers
    if (viewId === "dashboard") this.renderDashboard();
    else if (viewId === "documents") this.renderDocuments();
    else if (viewId === "graph") this.renderGraph();
    else if (viewId === "chat") this.renderChat();
    else if (viewId === "evaluation") this.renderEvaluation();
    else if (viewId === "tenants") this.renderTenants();
    else if (viewId === "settings") this.renderSettings();
  },

  // 1. Dashboard Renderer
  async renderDashboard() {
    const container = document.getElementById("view-dashboard");
    if (!container) return;
    try {
      const data = await this.api("/api/dashboard/stats");
      container.innerHTML = `
        <div class="stats-grid">
          <div class="card">
            <div class="card-title">Ingested Documents <span>📁</span></div>
            <div class="card-value">${data.documents.total_documents}</div>
            <div class="card-subtitle">${data.documents.total_chunks} Semantic Chunks</div>
          </div>
          <div class="card">
            <div class="card-title">Extracted Tables <span>📊</span></div>
            <div class="card-value">${data.documents.total_tables}</div>
            <div class="card-subtitle">Preserved Columns & Rows</div>
          </div>
          <div class="card">
            <div class="card-title">Images & OCR Blocks <span>🖼️</span></div>
            <div class="card-value">${data.documents.total_images}</div>
            <div class="card-subtitle">${data.documents.ocr_operations} OCR Operations</div>
          </div>
          <div class="card">
            <div class="card-title">Knowledge Graph Nodes <span>🕸️</span></div>
            <div class="card-value">${data.knowledge_graph.total_nodes}</div>
            <div class="card-subtitle">${data.knowledge_graph.total_edges} Topological Edges</div>
          </div>
        </div>

        <div class="card" style="margin-bottom: 24px;">
          <h3 style="margin-bottom: 12px; font-size: 15px;">System & Engine Health</h3>
          <p style="color: var(--text-muted); margin-bottom: 12px;">Engine status: <strong>${data.system_health.status.toUpperCase()}</strong> | Mode: <strong>${data.system_health.offline_mode ? "100% Offline (Zero-AI)" : "Online"}</strong> | Embeddings: <strong>${data.system_health.embedding_dimension}D</strong></p>
          <div style="display: flex; gap: 8px;">
            <button class="btn btn-primary btn-sm" onclick="Studio.navigateTo('documents')">Upload Document</button>
            <button class="btn btn-outline btn-sm" onclick="Studio.navigateTo('chat')">Start Chat Turn</button>
            <button class="btn btn-outline btn-sm" onclick="Studio.navigateTo('evaluation')">View Benchmarks</button>
          </div>
        </div>
      `;
    } catch (e) {
      container.innerHTML = `<div class="card" style="color: var(--accent-danger);">Failed to load dashboard: ${e.message}</div>`;
    }
  },

  // 2. Documents Renderer
  async renderDocuments() {
    const container = document.getElementById("view-documents");
    if (!container) return;
    try {
      const data = await this.api("/api/documents/");
      const docs = data.documents;

      container.innerHTML = `
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px;">
          <div>
            <h3 style="font-size: 16px;">Document Management</h3>
            <p style="font-size: 12px; color: var(--text-muted);">Tenant: <strong>${this.state.currentTenant}</strong></p>
          </div>
          <div style="display: flex; gap: 8px;">
            <button class="btn btn-primary" onclick="Studio.openUploadModal()">+ Ingest Document</button>
          </div>
        </div>

        <div class="table-wrapper">
          <table class="data-table">
            <thead>
              <tr>
                <th>Document ID</th>
                <th>Filename</th>
                <th>Type</th>
                <th>Chunks</th>
                <th>Tables</th>
                <th>OCR Images</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              ${docs.length === 0 ? '<tr><td colspan="8" style="text-align: center; padding: 24px; color: var(--text-muted);">No documents ingested yet for this tenant.</td></tr>' : ''}
              ${docs.map(d => `
                <tr>
                  <td><code>${this.escapeHtml(d.document_id.slice(0, 12))}...</code></td>
                  <td><strong>${this.escapeHtml(d.filename)}</strong></td>
                  <td><span class="badge" style="background: var(--bg-hover);">${this.escapeHtml(d.file_type.toUpperCase())}</span></td>
                  <td>${d.chunks_count}</td>
                  <td>${d.tables_count}</td>
                  <td>${d.images_count}</td>
                  <td><span class="badge badge-success">${this.escapeHtml(d.status)}</span></td>
                  <td>
                    <button class="btn btn-outline btn-sm" onclick="Studio.viewDocumentDetails('${this.escapeHtml(d.document_id)}')">Inspect</button>
                    <button class="btn btn-danger btn-sm" onclick="Studio.deleteDocument('${this.escapeHtml(d.document_id)}')">Delete</button>
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      `;
    } catch (e) {
      container.innerHTML = `<div class="card" style="color: var(--accent-danger);">${e.message}</div>`;
    }
  },

  openUploadModal() {
    const modal = document.getElementById("upload-modal");
    if (modal) modal.classList.add("open");
  },

  closeUploadModal() {
    const modal = document.getElementById("upload-modal");
    if (modal) modal.classList.remove("open");
  },

  async handleTextUpload() {
    const filename = document.getElementById("upload-filename").value.trim();
    const content = document.getElementById("upload-content").value.trim();
    if (!filename || !content) return alert("Filename and content are required.");

    try {
      await this.api("/api/documents/upload-text", {
        method: "POST",
        body: { filename, content },
      });
      this.closeUploadModal();
      this.renderDocuments();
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
        <div style="margin-bottom: 16px;">
          <h4>Table ${idx+1}: ${t.headers.join(" | ")}</h4>
          <pre style="background: var(--bg-input); padding: 8px; border-radius: 4px; overflow-x: auto; font-family: var(--font-mono); font-size: 12px;">${t.to_markdown ? t.to_markdown : JSON.stringify(t.rows)}</pre>
        </div>
      `).join("");

      body.innerHTML = `
        <div style="margin-bottom: 16px;">
          <p><strong>Document ID:</strong> <code>${this.escapeHtml(doc.document_id)}</code></p>
          <p><strong>Filename:</strong> ${this.escapeHtml(doc.filename)}</p>
          <p><strong>Chunks:</strong> ${doc.chunks_count} | <strong>Tables:</strong> ${doc.tables_count} | <strong>Images:</strong> ${doc.images_count}</p>
        </div>
        <h4 style="margin-bottom: 8px;">Enriched Markdown Preview</h4>
        <pre style="background: var(--bg-input); padding: 12px; border-radius: var(--radius-sm); max-height: 250px; overflow-y: auto; font-family: var(--font-mono); font-size: 12px; margin-bottom: 16px;">${this.escapeHtml(doc.enriched_content || doc.raw_content)}</pre>
        ${tablesHtml ? `<h4 style="margin-bottom: 8px;">Extracted Structured Tables</h4>${tablesHtml}` : ''}
      `;
      modal.classList.add("open");
    } catch (e) {
      alert("Failed to load details: " + e.message);
    }
  },

  closeDetailsModal() {
    const modal = document.getElementById("details-modal");
    if (modal) modal.classList.remove("open");
  },

  async deleteDocument(docId) {
    if (!confirm("Delete this document and all associated chunks and graph references?")) return;
    try {
      await this.api(`/api/documents/${docId}`, { method: "DELETE" });
      this.renderDocuments();
    } catch (e) {
      alert("Delete failed: " + e.message);
    }
  },

  // 3. Knowledge Graph Renderer
  async renderGraph() {
    const container = document.getElementById("view-graph");
    if (!container) return;
    try {
      const summary = await this.api("/api/graph/summary");
      const subgraph = await this.api("/api/graph/subgraph?limit=30");

      container.innerHTML = `
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px;">
          <div>
            <h3 style="font-size: 16px;">Knowledge Graph Explorer</h3>
            <p style="font-size: 12px; color: var(--text-muted);">${summary.total_nodes} Nodes | ${summary.total_edges} Relationships</p>
          </div>
          <div style="display: flex; gap: 8px;">
            <input type="text" id="graph-search-input" placeholder="Search entity name..." class="chat-input" style="width: 200px; padding: 6px 10px;" />
            <button class="btn btn-outline btn-sm" onclick="Studio.searchGraph()">Filter</button>
          </div>
        </div>

        <div style="display: grid; grid-template-columns: 2fr 1fr; gap: 16px;">
          <div class="card" style="height: 500px; display: flex; flex-direction: column;">
            <h4 style="font-size: 13px; margin-bottom: 10px; color: var(--text-muted);">Interactive Topological Subgraph</h4>
            <div id="graph-canvas-container" style="flex: 1; background: var(--bg-input); border: 1px solid var(--border-color); border-radius: var(--radius-sm); overflow: auto; padding: 16px;">
              ${subgraph.nodes.length === 0 ? '<p style="color: var(--text-muted); text-align: center; margin-top: 150px;">No graph nodes present for this tenant.</p>' : ''}
              <div style="display: flex; flex-wrap: wrap; gap: 8px;">
                ${subgraph.nodes.map(n => `
                  <div onclick="Studio.viewNodeDetails('${n.node_id}')" style="padding: 6px 12px; background: var(--bg-card); border: 1px solid var(--accent-primary); border-radius: 16px; cursor: pointer; font-size: 12px;">
                    <strong>[${n.entity_type.toUpperCase()}]</strong> ${n.name}
                  </div>
                `).join("")}
              </div>
            </div>
          </div>
          <div class="card" id="graph-node-details-card" style="height: 500px; overflow-y: auto;">
            <h4 style="font-size: 13px; margin-bottom: 10px; color: var(--text-muted);">Entity Provenance & Attributes</h4>
            <p style="color: var(--text-dim); font-size: 12px;">Click a node to inspect provenance, attributes, and relationships.</p>
          </div>
        </div>
      `;
    } catch (e) {
      container.innerHTML = `<div class="card" style="color: var(--accent-danger);">${e.message}</div>`;
    }
  },

  async viewNodeDetails(nodeId) {
    try {
      const data = await this.api(`/api/graph/nodes/${nodeId}`);
      const panel = document.getElementById("graph-node-details-card");
      if (!panel) return;
      panel.innerHTML = `
        <h4 style="font-size: 14px; margin-bottom: 8px; color: var(--accent-primary);">${data.name}</h4>
        <p><strong>Type:</strong> ${data.entity_type}</p>
        <p><strong>Node ID:</strong> <code style="font-size: 11px;">${data.node_id}</code></p>
        <p><strong>Qualified Name:</strong> ${data.qualified_name}</p>
        <h5 style="margin-top: 12px; margin-bottom: 6px;">Properties</h5>
        <pre style="background: var(--bg-input); padding: 8px; border-radius: 4px; font-size: 11px; overflow-x: auto;">${JSON.stringify(data.properties, null, 2)}</pre>
        <h5 style="margin-top: 12px; margin-bottom: 6px;">Relationships (${data.outgoing_edges.length})</h5>
        <ul style="list-style: none; font-size: 12px;">
          ${data.outgoing_edges.map(e => `<li>- <strong>${e.relationship_type}</strong> -> ${e.target_id.slice(0, 16)}...</li>`).join("")}
        </ul>
      `;
    } catch (e) {
      console.warn("Failed to load node details:", e);
    }
  },

  // 4. AI Chat Renderer
  async renderChat() {
    const container = document.getElementById("view-chat");
    if (!container) return;

    try {
      const data = await this.api("/api/chat/sessions");
      const sessions = data.sessions;

      container.innerHTML = `
        <div class="chat-layout">
          <div class="chat-sessions-sidebar">
            <div class="chat-sessions-header">
              <span style="font-weight: 600; font-size: 13px;">Conversations</span>
              <button class="btn btn-primary btn-sm" onclick="Studio.newChatSession()">+ New</button>
            </div>
            <ul class="chat-sessions-list" id="chat-sessions-list">
              ${sessions.length === 0 ? '<li style="padding: 12px; font-size: 12px; color: var(--text-muted); text-align: center;">No active chats</li>' : ''}
              ${sessions.map(s => `
                <li class="chat-session-item ${s.session_id === this.state.activeChatSessionId ? 'active' : ''}" onclick="Studio.selectChatSession('${s.session_id}')">
                  <span style="font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">${s.session_id.slice(0, 14)}...</span>
                  <button class="btn btn-sm" style="padding: 2px 4px; background: transparent; color: var(--accent-danger);" onclick="event.stopPropagation(); Studio.deleteChatSession('${s.session_id}')">×</button>
                </li>
              `).join("")}
            </ul>
          </div>

          <div class="chat-main">
            <div class="chat-controls-bar">
              <div class="mode-pills">
                <span class="mode-pill ${this.state.activeExecutionMode === 'EXTRACTIVE' ? 'active' : ''}" onclick="Studio.setExecutionMode('EXTRACTIVE')">Extractive (Zero-AI)</span>
                <span class="mode-pill ${this.state.activeExecutionMode === 'LOCAL_LLM' ? 'active' : ''}" onclick="Studio.setExecutionMode('LOCAL_LLM')">Local LLM</span>
                <span class="mode-pill ${this.state.activeExecutionMode === 'ENTERPRISE' ? 'active' : ''}" onclick="Studio.setExecutionMode('ENTERPRISE')">Enterprise Cloud</span>
              </div>
              <span style="font-size: 12px; color: var(--text-muted);">Evidence Grounded</span>
            </div>

            <div class="chat-stream" id="chat-stream">
              <div class="chat-bubble assistant">
                Welcome to <strong>MD Studio AI Chat</strong>. Ask questions against your ingested documents. Grounded citations with source locations will be extracted deterministically.
              </div>
            </div>

            <div class="chat-input-row">
              <input type="text" id="chat-user-input" class="chat-input" placeholder="Ask a question against your documents..." onkeydown="if(event.key === 'Enter') Studio.sendChatTurn()" />
              <button class="btn btn-primary" onclick="Studio.sendChatTurn()">Send</button>
            </div>
          </div>
        </div>
      `;
    } catch (e) {
      container.innerHTML = `<div class="card" style="color: var(--accent-danger);">${e.message}</div>`;
    }
  },

  setExecutionMode(mode) {
    this.state.activeExecutionMode = mode;
    document.querySelectorAll(".mode-pill").forEach(p => {
      p.classList.toggle("active", p.innerText.toUpperCase().includes(mode));
    });
  },

  async newChatSession() {
    try {
      const res = await this.api("/api/chat/sessions", { method: "POST" });
      this.state.activeChatSessionId = res.session.session_id;
      this.renderChat();
    } catch (e) {
      alert("Failed to create chat session: " + e.message);
    }
  },

  selectChatSession(sessionId) {
    this.state.activeChatSessionId = sessionId;
    document.querySelectorAll(".chat-session-item").forEach(item => {
      item.classList.toggle("active", item.innerText.includes(sessionId.slice(0, 14)));
    });
  },

  async deleteChatSession(sessionId) {
    try {
      await this.api(`/api/chat/sessions/${sessionId}`, { method: "DELETE" });
      if (this.state.activeChatSessionId === sessionId) this.state.activeChatSessionId = null;
      this.renderChat();
    } catch (e) {
      alert("Delete failed: " + e.message);
    }
  },

  async sendChatTurn() {
    const input = document.getElementById("chat-user-input");
    const query = input.value.trim();
    if (!query) return;

    const stream = document.getElementById("chat-stream");
    // Append user bubble
    const userDiv = document.createElement("div");
    userDiv.className = "chat-bubble user";
    userDiv.innerText = query;
    stream.appendChild(userDiv);
    input.value = "";
    stream.scrollTop = stream.scrollHeight;

    // Loading indicator
    const assistantDiv = document.createElement("div");
    assistantDiv.className = "chat-bubble assistant";
    assistantDiv.innerText = "Retrieving evidence and synthesizing answer...";
    stream.appendChild(assistantDiv);
    stream.scrollTop = stream.scrollHeight;

    try {
      const resp = await this.api("/api/chat/turn", {
        method: "POST",
        body: {
          query: query,
          session_id: this.state.activeChatSessionId,
          mode: this.state.activeExecutionMode,
        },
      });

      this.state.activeChatSessionId = resp.session_id;
      assistantDiv.innerHTML = `
        <div style="margin-bottom: 8px;">${this.escapeHtml(resp.answer).replace(/\n/g, '<br/>')}</div>
        <div style="display: flex; gap: 8px; font-size: 11px; color: var(--text-dim); margin-top: 8px; border-top: 1px solid var(--border-color); padding-top: 6px;">
          <span>Latency: ${resp.latency_ms}ms</span>
          <span>Tokens: ${resp.token_usage.total_tokens || 0}</span>
          <span>Mode: ${this.escapeHtml(resp.mode)}</span>
        </div>
      `;
      stream.scrollTop = stream.scrollHeight;
    } catch (e) {
      assistantDiv.innerHTML = `<span style="color: var(--accent-danger);">❌ Error: ${e.message}</span>`;
    }
  },

  // 5. Evaluation & Benchmark Renderer
  async renderEvaluation() {
    const container = document.getElementById("view-evaluation");
    if (!container) return;

    try {
      const dsData = await this.api("/api/evaluation/datasets");
      const runsData = await this.api("/api/evaluation/runs");

      container.innerHTML = `
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px;">
          <div>
            <h3 style="font-size: 16px;">Evaluation & Benchmark Dashboard</h3>
            <p style="font-size: 12px; color: var(--text-muted);">Measure retrieval accuracy, faithfulness, evidence grounding & regression.</p>
          </div>
          <div style="display: flex; gap: 8px;">
            <button class="btn btn-outline" onclick="Studio.generateSyntheticDatasetPrompt()">+ Synthetic Dataset</button>
          </div>
        </div>

        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 24px;">
          <div class="card">
            <h4 style="font-size: 14px; margin-bottom: 12px;">Evaluation Datasets (${dsData.total})</h4>
            <div class="table-wrapper">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Type</th>
                    <th>Samples</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  ${dsData.datasets.length === 0 ? '<tr><td colspan="4" style="text-align: center; color: var(--text-muted);">No datasets yet.</td></tr>' : ''}
                  ${dsData.datasets.map(d => `
                    <tr>
                      <td><strong>${d.name}</strong></td>
                      <td><span class="badge ${d.dataset_type === 'synthetic' ? 'badge-synthetic' : 'badge-curated'}">${d.dataset_type.toUpperCase()}</span></td>
                      <td>${d.samples_count}</td>
                      <td>
                        <button class="btn btn-primary btn-sm" onclick="Studio.runBenchmark('${d.dataset_id}')">Run Benchmark</button>
                      </td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <h4 style="font-size: 14px; margin-bottom: 12px;">Historical Runs (${runsData.total})</h4>
            <div class="table-wrapper">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Run ID</th>
                    <th>MRR</th>
                    <th>Faithfulness</th>
                    <th>Latency</th>
                    <th>Export</th>
                  </tr>
                </thead>
                <tbody>
                  ${runsData.runs.length === 0 ? '<tr><td colspan="5" style="text-align: center; color: var(--text-muted);">No benchmark runs yet.</td></tr>' : ''}
                  ${runsData.runs.map(r => `
                    <tr>
                      <td><code>${r.run_id.slice(0, 16)}...</code></td>
                      <td><strong>${(r.aggregate_metrics.mrr || 0).toFixed(4)}</strong></td>
                      <td>${(r.aggregate_metrics.faithfulness || 0).toFixed(2)}</td>
                      <td>${(r.aggregate_metrics.mean_latency_ms || 0).toFixed(0)}ms</td>
                      <td>
                        <button class="btn btn-outline btn-sm" onclick="Studio.downloadReport('${r.run_id}', 'markdown')">MD</button>
                        <button class="btn btn-outline btn-sm" onclick="Studio.downloadReport('${r.run_id}', 'csv')">CSV</button>
                      </td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div id="benchmark-report-container"></div>
      `;
    } catch (e) {
      container.innerHTML = `<div class="card" style="color: var(--accent-danger);">${e.message}</div>`;
    }
  },

  async runBenchmark(datasetId) {
    try {
      const res = await this.api("/api/evaluation/run", {
        method: "POST",
        body: { dataset_id: datasetId, top_k: 5 },
      });
      alert("Benchmark execution completed!");
      this.renderEvaluation();
    } catch (e) {
      alert("Benchmark failed: " + e.message);
    }
  },

  async generateSyntheticDatasetPrompt() {
    const docId = prompt("Enter Document ID to synthesize questions from:");
    if (!docId) return;
    try {
      await this.api("/api/evaluation/datasets/synthetic", {
        method: "POST",
        body: { document_id: docId.trim(), max_samples: 10 },
      });
      alert("Synthetic evaluation dataset created!");
      this.renderEvaluation();
    } catch (e) {
      alert("Failed to synthesize dataset: " + e.message);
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
      alert("Failed to download report: " + e.message);
    }
  },

  // 6. Tenants & Permissions Renderer
  async renderTenants() {
    const container = document.getElementById("view-tenants");
    if (!container) return;
    try {
      const data = await this.api("/api/auth/me");
      container.innerHTML = `
        <div style="margin-bottom: 18px;">
          <h3 style="font-size: 16px;">Tenants & Access Control</h3>
          <p style="font-size: 12px; color: var(--text-muted);">Current Active Tenant: <strong>${data.tenant_id}</strong> | Role: <strong>${data.role.toUpperCase()}</strong></p>
        </div>

        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px;">
          ${data.available_tenants.map(t => `
            <div class="card" style="border-top: 3px solid ${t.tenant_id === data.tenant_id ? 'var(--accent-primary)' : 'var(--border-color)'};">
              <h4 style="font-size: 15px; margin-bottom: 6px;">${t.name}</h4>
              <p style="font-size: 12px; color: var(--text-muted); margin-bottom: 12px;">ID: <code>${t.tenant_id}</code></p>
              <p style="font-size: 12px; margin-bottom: 14px;">Assigned Role: <strong>${t.role.toUpperCase()}</strong></p>
              ${t.tenant_id === data.tenant_id ?
                '<span class="badge badge-success">ACTIVE CONTEXT</span>' :
                `<button class="btn btn-outline btn-sm" onclick="Studio.switchTenant('${t.tenant_id}')">Switch to Tenant</button>`
              }
            </div>
          `).join("")}
        </div>
      `;
    } catch (e) {
      container.innerHTML = `<div class="card" style="color: var(--accent-danger);">${e.message}</div>`;
    }
  },

  // 7. Settings Renderer
  renderSettings() {
    const container = document.getElementById("view-settings");
    if (!container) return;
    container.innerHTML = `
      <div style="margin-bottom: 18px;">
        <h3 style="font-size: 16px;">Studio & Engine Settings</h3>
        <p style="font-size: 12px; color: var(--text-muted);">Configure embedding models, OCR chains, and hybrid retrieval weights.</p>
      </div>

      <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 16px;">
        <div class="card">
          <h4 style="font-size: 14px; margin-bottom: 10px;">Embedding Registry</h4>
          <p style="font-size: 12px; color: var(--text-muted); margin-bottom: 8px;">Active Model: <strong>deterministic-384d</strong> (Mock/Fallback)</p>
          <p style="font-size: 12px; color: var(--text-muted); margin-bottom: 8px;">Dimension: <strong>384</strong> | Similarity: <strong>Cosine</strong></p>
          <p style="font-size: 12px; color: var(--text-muted);">Strict Offline Enforcement: <strong>ENABLED</strong></p>
        </div>

        <div class="card">
          <h4 style="font-size: 14px; margin-bottom: 10px;">OCR Engine Configuration</h4>
          <p style="font-size: 12px; color: var(--text-muted); margin-bottom: 8px;">Priority Fallback Chain: <strong>Tesseract -> PaddleOCR -> EasyOCR</strong></p>
          <p style="font-size: 12px; color: var(--text-muted); margin-bottom: 8px;">Two-Tier Caching: <strong>Active (SHA-256 Content-Keyed)</strong></p>
          <p style="font-size: 12px; color: var(--text-muted);">Automatic Downloads: <strong>DISABLED (Zero-AI Offline)</strong></p>
        </div>
      </div>
    `;
  }
};

document.addEventListener("DOMContentLoaded", () => {
  Studio.init();
});
